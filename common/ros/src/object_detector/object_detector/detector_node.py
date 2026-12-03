# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

import shutil
import tempfile
import threading
import time
from contextlib import nullcontext

import cv2
import numpy as np
import rclpy
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node

from robot_controller_interfaces.srv import Describe
from std_msgs.msg import Float32
from transformers import AutoImageProcessor, RfDetrConfig
from pathlib import Path

from ventuno_inference.camera import FrameGrabber, open_stream
from ventuno_inference.mjpeg_server import MjpegServer
from ventuno_inference.visualize import (
    banner,
    colorize_depth,
    draw_boxes,
    put_lines,
    side_by_side,
)

from .target import merge_touching_boxes, obstacle_area, target_from_box
from ventuno_inference.depth_anything import (
    PersistentDepthRunner,
    center_depth_ratio,
    depth_worker,
    person_depth_ratio,
    resolve_depth_pte_path
)
from ventuno_inference.rfdetr import (
    LatestValue,
    PersistentBackboneRunner,
    PersistentDecoderRunner,
    inference_worker,
    resolve_backbone_pte_path,
    resolve_config_dir,
    resolve_decoder_pte_path
)
from ventuno_inference.internvl import MODEL_DIR as VLM_MODEL_DIR, PersistentVLMRunner
from ventuno_inference.pause_gate import PauseGate
from ventuno_inference.sysstats import mem_available_mb, proc_rss_mb

# How long the debug stream keeps showing the last description.
DESCRIPTION_OVERLAY_SEC = 10.0


class ObjectDetector(Node):

    def __init__(self):
        super().__init__("object_detector")

        self.declare_parameter("model", "medium")
        self.declare_parameter("threshold", 0.55)
        self.declare_parameter("camera_index", 1)
        self.declare_parameter("camera_fallback_indices", [2])
        # URL (e.g. the PuppyPi's MJPEG stream) or device path; overrides
        # camera_index / camera_fallback_indices when set.
        self.declare_parameter("camera_source", "")
        # Publish nothing while the newest frame is older than this, so a
        # frozen stream stops the robot (controller watchdog) instead of
        # repeating the last detection.
        self.declare_parameter("max_frame_age_sec", 0.5)
        # Merge person boxes that touch the best one or lie within this
        # fraction of the frame width (e.g. two legs seen separately up
        # close). Negative disables.
        self.declare_parameter("merge_gap", 0.05)
        self.declare_parameter("workspace_root", "/dev/shm")
        # Run Depth-Anything-V2 next to RF-DETR and publish /detections/target_depth.
        self.declare_parameter("depth_enabled", False)
        # > 0: serve the camera with person boxes (and the depth map, if
        # enabled) side by side as MJPEG on http://<host>:<port>/. Rendered
        # only while a browser is connected.
        self.declare_parameter("debug_stream_port", 0)
        # Width of the center band, as a fraction of the frame, in which any
        # detected object counts as in front of the robot (/detections/obstacle_area).
        self.declare_parameter("obstacle_center_band", 0.5)
        # InternVL3-2B scene description on /object_detector/describe. Loaded at
        # startup next to RF-DETR and depth (~2.7 s warm, ~1.6 GB RSS).
        self.declare_parameter("vlm_enabled", False)
        self.declare_parameter("vlm_model_dir", VLM_MODEL_DIR)
        self.declare_parameter("vlm_prompt", "Describe the environment in two sentences.")
        # Must exceed the prompt tokens (~290 for one image + short prompt); clamped to 320..1000.
        self.declare_parameter("vlm_seq_len", 384)
        # Pause RF-DETR and depth for the whole describe. Detections go silent,
        # so the controller stops the robot until the answer is done.
        self.declare_parameter("vlm_pause_perception", True)

        model = self.get_parameter("model").value
        threshold = self.get_parameter("threshold").value
        camera_index = self.get_parameter("camera_index").value
        camera_fallback_indices = self.get_parameter("camera_fallback_indices").value
        camera_source = self.get_parameter("camera_source").value
        self.max_frame_age_sec = self.get_parameter("max_frame_age_sec").value
        self.merge_gap = self.get_parameter("merge_gap").value
        workspace_root = self.get_parameter("workspace_root").value
        self.depth_enabled = self.get_parameter("depth_enabled").value
        self.obstacle_center_band = self.get_parameter("obstacle_center_band").value

        self.publisher = self.create_publisher(
            Float32,
            "/detections/target_x",
            10
        )
        # Box area / frame area: keeps growing as the person gets closer, even
        # after their box is clipped top and bottom.
        self.area_publisher = self.create_publisher(
            Float32,
            "/detections/target_area",
            10
        )
        # Person/scene inverse-depth ratio from Depth Anything: > 1 = nearer than the scene.
        self.depth_publisher = self.create_publisher(
            Float32,
            "/detections/target_depth",
            10
        )
        # Obstacle signals for forward walks, published for every inference
        # result (0.0 = nothing in front), so silence means the detector is down.
        # Largest area fraction of any object in the center band.
        self.obstacle_area_publisher = self.create_publisher(
            Float32,
            "/detections/obstacle_area",
            10
        )
        # Center/scene inverse-depth ratio from Depth Anything: > 1 = nearer than the scene.
        self.obstacle_depth_publisher = self.create_publisher(
            Float32,
            "/detections/obstacle_depth",
            10
        )

        # Open the camera before starting the runner processes, so a camera failure
        # doesn't leave them (and their /dev/shm workspace) orphaned.
        self.grabber = self._start_grabber(camera_source, [camera_index, *camera_fallback_indices])
        self.last_frame_seq = None
        self.last_result = None

        config_dir = resolve_config_dir(model)
        self.processor = AutoImageProcessor.from_pretrained(config_dir)
        self.config = RfDetrConfig.from_pretrained(config_dir)

        backbone_pte = resolve_backbone_pte_path(model)
        decoder_pte = resolve_decoder_pte_path(model)

        height = self.processor.size["height"]
        width = self.processor.size["width"]

        feature_map_shape = (1, 384, height // 16, width // 16)

        self.workspace = tempfile.mkdtemp(
            prefix="rfdetr_ros_",
            dir=workspace_root
        )

        self.backbone_runner = PersistentBackboneRunner(backbone_pte, feature_map_shape, Path(self.workspace) / "backbone")
        self.decoder_runner = PersistentDecoderRunner(decoder_pte, self.config.num_queries, self.config.num_labels, Path(self.workspace) / "decoder")

        self.latest_frame = LatestValue()
        self.latest_detections = LatestValue()
        self.stop_event = threading.Event()
        # Closed by a describe (when vlm_pause_perception) so the VLM has the HTP to itself.
        self.gate = PauseGate()

        self.worker = threading.Thread(
            target = inference_worker,
            args = (
                self.backbone_runner,
                self.decoder_runner,
                self.processor,
                threshold,
                self.latest_frame,
                self.latest_detections,
                self.stop_event,
                self.gate
            ),
            daemon=True
        )

        self.worker.start()

        # Depth gets its own stop event: if its runner dies, detection carries on without it.
        self.latest_depth = LatestValue()
        self.depth_stop_event = threading.Event()
        self.depth_runner = None
        self.depth_thread = None

        if self.depth_enabled:
            depth_pte = resolve_depth_pte_path()
            self.depth_runner = PersistentDepthRunner(depth_pte, str(Path(self.workspace) / "depth"))
            self.depth_thread = threading.Thread(
                target=depth_worker,
                args=(self.depth_runner, self.latest_frame, self.latest_depth, self.depth_stop_event,
                      self.gate),
                daemon=True
            )
            self.depth_thread.start()
            self.get_logger().info(f"Depth enabled: {depth_pte}")

        # Last, so its load time and RSS show what it costs on top of the others.
        self.vlm_runner = None
        self.vlm_lock = threading.Lock()
        self.describing = False
        self.debug_description = None   # (text, latency_sec, monotonic time shown)
        self.resume_time = None         # set after a paused describe; logs the first results after it
        if self.get_parameter("vlm_enabled").value:
            self._start_vlm()
        self._log_resources()
        self.describe_service = self.create_service(
            Describe, "~/describe", self.handle_describe,
            callback_group=MutuallyExclusiveCallbackGroup())

        # Overlay state from the latest inference result (debug stream only).
        self.debug_people = []
        self.debug_target = None
        self.debug_lines = []
        self.debug_result_time = None
        self.debug_stale_shown = False
        self.debug_placeholder_time = None
        self.debug_server = None

        debug_stream_port = self.get_parameter("debug_stream_port").value
        if debug_stream_port > 0:
            try:
                self.debug_server = MjpegServer(debug_stream_port)
                self.get_logger().info(f"Debug stream on http://<this host>:{debug_stream_port}/")
            except OSError as exc:
                # A debug view is not worth failing the detector over.
                self.get_logger().error(f"Debug stream port {debug_stream_port} unavailable: {exc}")

        self.timer = self.create_timer(0.03, self.process_frame)

        self.get_logger().info("Object detector started")

    def _start_vlm(self):
        model_dir = self.get_parameter("vlm_model_dir").value
        try:
            self.vlm_runner = PersistentVLMRunner(str(Path(self.workspace) / "vlm"), model_dir=model_dir)
        except (RuntimeError, OSError) as exc:
            # Detection is worth more than describe: carry on without it.
            self.get_logger().error(f"InternVL3 failed to load, describe disabled: {exc}")
            return
        self.get_logger().info(f"InternVL3 loaded in {self.vlm_runner.load_s:.1f} s: {model_dir}")

    def _log_resources(self):
        runners = [("backbone", self.backbone_runner), ("decoder", self.decoder_runner),
                   ("depth", self.depth_runner), ("internvl3", self.vlm_runner)]
        rss = "  ".join(f"{name} {proc_rss_mb(r.proc.pid) or 0:.0f}"
                        for name, r in runners if r is not None)
        self.get_logger().info(f"Runner RSS MB: {rss}  MemAvailable {mem_available_mb() or 0:.0f} MB")

    def handle_describe(self, request, response):
        t0 = time.monotonic()
        response.success = False
        if self.vlm_runner is None:
            response.message = "describe unavailable: vlm_enabled is false or InternVL3 failed to load"
            return response
        latest = self.grabber.latest()
        if latest is None or t0 - latest[1] > self.max_frame_age_sec:
            response.message = "no fresh camera frame"
            return response
        if not self.vlm_lock.acquire(blocking=False):
            response.message = "a describe is already running"
            return response

        prompt = request.prompt.strip() or self.get_parameter("vlm_prompt").value
        pause = self.get_parameter("vlm_pause_perception").value
        self.describing = True
        try:
            with self.gate.exclusive() if pause else nullcontext(0.0) as drain_s:
                result = self.vlm_runner.describe(
                    latest[0], prompt, self.get_parameter("vlm_seq_len").value)
        except RuntimeError as exc:
            self.get_logger().error(f"Describe failed: {exc}")
            response.message = f"describe failed: {exc}"
            return response
        finally:
            self.describing = False
            self.vlm_lock.release()
            if pause:
                self.resume_time = time.monotonic()

        latency = time.monotonic() - t0
        self.debug_description = (result.text, latency, time.monotonic())
        self.get_logger().info(
            f"describe {latency:.2f} s: drain {drain_s * 1000:.0f} ms  preprocess "
            f"{result.preprocess_s * 1000:.0f} ms  ttft {result.ttft_s:.2f} s  vlm {result.wall_s:.2f} s  "
            f"{result.tokens} tok @ {result.tps:.1f} tok/s  paused={pause}  "
            f"vlm rss {proc_rss_mb(self.vlm_runner.pid) or 0:.0f} MB  "
            f"MemAvailable {mem_available_mb() or 0:.0f} MB")
        self.get_logger().info(f"describe [{prompt}]: {result.text}")
        response.success = True
        response.message = "ok"
        response.description = result.text
        response.latency_sec = latency
        return response

    def _start_grabber(self, camera_source, indices):
        log = self.get_logger().info

        if "://" in camera_source:
            # A network stream may come up after this node (Pi still booting):
            # the grabber keeps retrying instead of failing startup.
            self.get_logger().info(f"Using camera stream {camera_source}")
            return FrameGrabber(lambda: open_stream(camera_source), log=log)

        if camera_source:
            indices = [camera_source]
        open_capture = lambda: self._open_camera(indices)  # noqa: E731
        return FrameGrabber(open_capture, capture=open_capture(), log=log)

    def _open_camera(self, indices):
        # Try each index in order. Some /dev/videoN nodes (UVC metadata, ISP management)
        # open fine but never deliver frames, so require one successful read too.
        candidates = list(dict.fromkeys(indices))

        for i, index in enumerate(candidates):
            cap = cv2.VideoCapture(index)

            if cap.isOpened() and cap.read()[0]:
                self.get_logger().info(f"Using camera index {index}")
                return cap

            cap.release()

            if i + 1 < len(candidates):
                self.get_logger().warning(
                    f"Camera index {index} unavailable, trying {candidates[i + 1]}"
                )

        raise RuntimeError(
            f"Could not open any camera (tried indices {candidates})"
        )

    def select_person_target(self, detections, id2label, image_width, image_height):
        people = []

        for label, score, box in zip(
            detections["labels"],
            detections["scores"],
            detections["boxes"],
        ):
            if id2label[label.item()] == "person":
                people.append((score.item(), tuple(box.tolist())))

        self.debug_people = [("person", score, box) for score, box in people]
        self.debug_target = None

        if not people:
            return None

        people.sort(key=lambda person: person[0], reverse=True)
        best_box = people[0][1]
        gap = self.merge_gap * image_width if self.merge_gap >= 0 else -1.0
        box = merge_touching_boxes(best_box, [b for _, b in people[1:]], gap)

        target_x, area_fraction = target_from_box(box, image_width, image_height)
        self.debug_target = box
        return target_x, area_fraction, box

    def publish_obstacle(self, detections, image_width, image_height):
        """Publish /detections/obstacle_area (and _depth); returns the overlay line."""
        boxes = [tuple(box.tolist()) for box in detections["boxes"]]
        area = obstacle_area(boxes, image_width, image_height, self.obstacle_center_band)
        self.obstacle_area_publisher.publish(Float32(data=area))
        text = f"obstacle {area:.2f}"
        depth_result = self.latest_depth.get() if self.depth_enabled else None
        if depth_result is not None:
            ratio = center_depth_ratio(depth_result[0])
            self.obstacle_depth_publisher.publish(Float32(data=ratio))
            text += f"  center depth {ratio:.2f}"
        return text

    def publish_debug_placeholder(self, text):
        """Dark frame with a banner, once a second, so the page says why
        there is no video instead of staying blank."""
        if self.debug_server is None or not self.debug_server.has_clients:
            return
        now = time.monotonic()
        if self.debug_placeholder_time is not None and now - self.debug_placeholder_time < 1.0:
            return
        self.debug_placeholder_time = now
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        put_lines(frame, [self.get_parameter("camera_source").value or "local camera"])
        self.debug_server.publish(banner(frame, text))

    def publish_debug_frame(self, frame, stale_sec=None):
        """[ camera + boxes | depth map ] to the debug stream. Boxes come from
        the latest result, which may be up to one inference older than frame."""
        left = draw_boxes(frame.copy(), self.debug_people, self.debug_target)

        lines = list(self.debug_lines)
        if self.debug_result_time is not None:
            lines.append(f"boxes {time.monotonic() - self.debug_result_time:.1f}s old")
        put_lines(left, lines or ["waiting for first detection"])
        if stale_sec is not None:
            banner(left, f"STREAM STALE {stale_sec:.1f}s")
        elif self.describing:
            banner(left, "DESCRIBING...")
        description = self.debug_description
        if description is not None and time.monotonic() - description[2] < DESCRIPTION_OVERLAY_SEC:
            text, latency, _ = description
            words = text.split()
            caption = [f"describe {latency:.1f}s:"]
            while words and len(caption) < 6:
                line = words.pop(0)
                while words and len(line) + 1 + len(words[0]) <= 60:
                    line += " " + words.pop(0)
                caption.append(line)
            if words:
                caption[-1] += " ..."
            put_lines(left, caption, origin=(8, left.shape[0] - 26 * len(caption) - 8))

        right = None
        depth_result = self.latest_depth.get() if self.depth_enabled else None
        if depth_result is not None:
            right = colorize_depth(depth_result[0], (frame.shape[1], frame.shape[0]))
            draw_boxes(right, [], self.debug_target)
            put_lines(right, [f"depth {depth_result[1] * 1000:.0f} ms"])

        self.debug_server.publish(side_by_side(left, right))

    def process_frame(self):
        latest = self.grabber.latest()

        if latest is None:
            self.get_logger().warning("Waiting for the first camera frame", throttle_duration_sec=2.0)
            self.publish_debug_placeholder("WAITING FOR CAMERA")
            return

        frame, capture_time, seq = latest
        frame_age = time.monotonic() - capture_time

        debug = self.debug_server is not None and self.debug_server.has_clients

        if frame_age > self.max_frame_age_sec:
            self.get_logger().warning(
                f"Camera stream stale ({frame_age:.1f}s since last frame), not publishing",
                throttle_duration_sec=2.0
            )
            if debug and not self.debug_stale_shown:
                self.debug_stale_shown = True
                self.publish_debug_frame(frame, stale_sec=frame_age)
            return

        self.debug_stale_shown = False

        if seq != self.last_frame_seq:
            self.last_frame_seq = seq
            self.latest_frame.set(frame.copy())
            if debug:
                self.publish_debug_frame(frame)

        result = self.latest_detections.get()

        # One message per inference result: the controller treats each one as
        # a new measurement, so repeating a result would replay stale data.
        if result is None or result is self.last_result:
            return

        self.last_result = result

        detections, infer_s = result

        if self.resume_time is not None:
            # First result after a paused describe: what resuming costs.
            depth_result = self.latest_depth.get() if self.depth_enabled else None
            depth_text = f"  depth {depth_result[1] * 1000:.0f} ms" if depth_result is not None else ""
            self.get_logger().info(
                f"first detection after describe: {time.monotonic() - self.resume_time:.2f} s after "
                f"resume, inference {infer_s * 1000:.0f} ms{depth_text}")
            self.resume_time = None

        obstacle_text = self.publish_obstacle(detections, frame.shape[1], frame.shape[0])

        target = self.select_person_target(
            detections, self.config.id2label, frame.shape[1], frame.shape[0])
        self.debug_result_time = time.monotonic()

        if target is None:
            self.debug_lines = [f"no person  inference {infer_s * 1000:.0f} ms", obstacle_text]
            return

        target_x, area_fraction, box = target

        depth_text = ""
        depth_result = self.latest_depth.get() if self.depth_enabled else None
        if depth_result is not None:
            depth_ratio = person_depth_ratio(depth_result[0], box, frame.shape[1], frame.shape[0])
            if depth_ratio is not None:
                self.depth_publisher.publish(Float32(data=depth_ratio))
                depth_text = f"depth={depth_ratio:.2f} "

        self.debug_lines = [
            f"target_x {target_x:.2f}  area {area_fraction:.2f}  {depth_text}".rstrip(),
            f"inference {infer_s * 1000:.0f} ms  people {len(self.debug_people)}",
            obstacle_text,
        ]

        # Area (and depth) first, so the controller holds matching values when target_x arrives.
        self.area_publisher.publish(Float32(data=area_fraction))
        self.publisher.publish(Float32(data=target_x))

        self.get_logger().info(
            f"target_x={target_x:.2f} area={area_fraction:.2f} {depth_text}"
            f"inference={infer_s * 1000:.0f} ms"
        )
    
    def cleanup(self):
        self.stop_event.set()
        self.depth_stop_event.set()
        self.worker.join(timeout=2)
        if self.depth_thread is not None:
            self.depth_thread.join(timeout=2)

        self.grabber.close()
        if self.debug_server is not None:
            self.debug_server.close()
        self.backbone_runner.close()
        self.decoder_runner.close()
        if self.depth_runner is not None:
            self.depth_runner.close()
        if self.vlm_runner is not None:
            self.vlm_runner.close()

        shutil.rmtree(self.workspace, ignore_errors=True)

def main(args=None):
    rclpy.init(args=args)

    node = ObjectDetector()

    # Multi-threaded so a describe (seconds) in its own callback group doesn't
    # stall the frame timer and debug stream.
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    finally:
        node.cleanup()
        node.destroy_node()
        rclpy.try_shutdown()

if __name__ == "__main__":
    main()