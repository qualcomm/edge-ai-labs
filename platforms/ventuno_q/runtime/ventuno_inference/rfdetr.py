# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""
Reusable RF-DETR split-inference runtime: DINOv2 backbone ("encoder") on HTP via a persistent
qnn_executor_runner, projector + decoder on CPU via a persistent XNNPACK-delegated
xnnpack_executor_runner. Both stages run through persistent C++ processes -- no PyTorch/transformers
decoder weights are loaded in Python at all.

Extracted from the standalone `live_camera_demo.py` example so both that demo and the `object_detector`
ROS node can share one implementation instead of duplicating it. See
`platforms/executorch/examples/rfdetr/live_camera_demo.py` for the interactive, single-camera-window consumer
of this module, and `platforms/ventuno_q/runners/README.md` / `backends/executorch/recipes/vision/rfdetr/` for what
the runners and .pte files are.

Model and runner directories default to `backends/executorch/models` and `platforms/ventuno_q/runners` (located from this file, so
they do not depend on the current working directory). Override with $VENTUNO_MODELS_DIR / $VENTUNO_RUNNERS_DIR,
or per call via the `models_dir` / `runner_path` arguments.
"""

import glob
import os
import subprocess
import threading
import time
from contextlib import nullcontext

import cv2
import numpy as np
import torch
from PIL import Image
from transformers.models.rf_detr.modeling_rf_detr import RfDetrObjectDetectionOutput

_EXECUTORCH_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODELS_DIR = os.environ.get("VENTUNO_MODELS_DIR") or os.path.abspath(os.path.join(_EXECUTORCH_DIR, "..", "..", "backends", "executorch", "models"))
RUNNERS_DIR = os.environ.get("VENTUNO_RUNNERS_DIR") or os.path.join(_EXECUTORCH_DIR, "runners")
BACKBONE_RUNNER = os.path.join(RUNNERS_DIR, "qnn_executor_runner")
DECODER_RUNNER = os.path.join(RUNNERS_DIR, "xnnpack_executor_runner")
ADSP_LIBRARY_PATH = "/usr/lib/dsp/cdsp"
DECODER_CPU_THREADS = "8"  # not optional in practice -- see runners/README.md


def resolve_backbone_pte_path(model, models_dir=None):
    models_dir = models_dir or MODELS_DIR
    matches = sorted(glob.glob(os.path.join(models_dir, f"rfdetr_{model}_backbone_htp_*.pte")))
    if not matches:
        raise FileNotFoundError(
            f"No backbone .pte found for --model {model} (looked for "
            f"{models_dir}/rfdetr_{model}_backbone_htp_*.pte). Build one first with "
            f"backends/executorch/recipes/vision/rfdetr/rfdetr_split_export.py (edit MODEL_ID to "
            f"Roboflow/rf-detr-{model}), or point $VENTUNO_MODELS_DIR at a directory that has it."
        )
    if len(matches) > 1:
        print(f"Warning: {len(matches)} .pte files match --model {model}, using {matches[0]}:")
        for m in matches:
            print(f"  {m}")
    return matches[0]


def resolve_decoder_pte_path(model, models_dir=None):
    # The decoder .pte is per-variant too, not universal -- XNNPACK bakes the feature-map shape in
    # statically at export time (no dynamic shapes in delegated subgraphs), so nano's (1,384,24,24)
    # cannot be fed into a decoder .pte exported against medium's (1,384,36,36), or any other mismatched
    # pair. See backends/executorch/recipes/vision/rfdetr/rfdetr_decoder_xnnpack_export.py's docstring for the full story.
    models_dir = models_dir or MODELS_DIR
    matches = sorted(glob.glob(os.path.join(models_dir, f"rfdetr_{model}_decoder_xnnpack_*.pte")))
    if not matches:
        raise FileNotFoundError(
            f"No decoder .pte found for --model {model} (looked for "
            f"{models_dir}/rfdetr_{model}_decoder_xnnpack_*.pte). Build one first with "
            f"backends/executorch/recipes/vision/rfdetr/rfdetr_decoder_xnnpack_export.py (edit MODEL_ID to "
            f"Roboflow/rf-detr-{model}), or point $VENTUNO_MODELS_DIR at a directory that has it."
        )
    if len(matches) > 1:
        print(f"Warning: {len(matches)} .pte files match --model {model}, using {matches[0]}:")
        for m in matches:
            print(f"  {m}")
    return matches[0]


def resolve_config_dir(model, models_dir=None):
    # Local copy of the Hub's config.json (id2label) and preprocessor_config.json (input size,
    # normalization), so from_pretrained() never touches the network -- the robot may be off-grid.
    models_dir = models_dir or MODELS_DIR
    config_dir = os.path.join(models_dir, "model_configs", f"rf-detr-{model}")
    if not os.path.isfile(os.path.join(config_dir, "preprocessor_config.json")):
        raise FileNotFoundError(
            f"No RF-DETR configs found for --model {model} (looked in {config_dir}). Copy "
            f"config.json and preprocessor_config.json from the Hub's Roboflow/rf-detr-{model} "
            f"(e.g. ~/.cache/huggingface/hub/models--Roboflow--rf-detr-{model}/snapshots/*/) into it."
        )
    return config_dir


class LatestValue:
    """Thread-safe single-slot holder: always overwrites, never queues. Consumers get whatever's freshest
    when they ask, not a backlog -- correct for both "latest camera frame" (inference should always work
    on the newest one, not fall behind processing old ones) and "latest detections" (the display loop
    should always draw the newest result, not a queue of stale ones)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._value = None

    def set(self, value):
        with self._lock:
            self._value = value

    def get(self):
        with self._lock:
            return self._value


class PersistentBackboneRunner:
    """Keeps one qnn_executor_runner process alive for the whole session, feeding it one frame per line
    over stdin and reading "FRAME_READY <n>" back over stdout -- avoids paying QNN context init/teardown
    on every frame the way relaunching a fresh subprocess per frame would."""

    def __init__(self, pte_path, feature_map_shape, workspace, runner_path=None, adsp_library_path=None):
        self.workspace = workspace
        self.feature_map_shape = feature_map_shape
        self.outputs_dir = os.path.join(workspace, "outputs")
        os.makedirs(self.outputs_dir, exist_ok=True)
        self.input_path = os.path.join(workspace, "input_0_0.raw")

        runner_path = runner_path or BACKBONE_RUNNER
        adsp_library_path = adsp_library_path or ADSP_LIBRARY_PATH

        env = {**os.environ, "ADSP_LIBRARY_PATH": adsp_library_path}
        self.proc = subprocess.Popen(
            [
                runner_path,
                "--model_path", os.path.abspath(pte_path),
                "--output_folder_path", self.outputs_dir,
                "--input_list_path=-",
                "--etdump_path", os.path.join(workspace, "etdump.etdp"),
                "--method_index", "0",
            ],
            cwd=workspace,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            # Never leave stderr as an unread PIPE on a long-lived process: the QNN backend logs
            # substantially per frame, and an unread pipe fills its OS buffer and deadlocks the child
            # on its next write. DEVNULL discards it; nothing here currently needs it after startup.
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )

    def run(self, pixel_values):
        pixel_values.detach().numpy().tofile(self.input_path)
        self.proc.stdin.write("input_0_0.raw\n")
        self.proc.stdin.flush()

        # The very first call can have a stray startup-log line ahead of the real marker in the pipe;
        # discard anything that isn't our marker rather than assuming the first line read is it.
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError(
                    "qnn_executor_runner exited unexpectedly (persistent backbone process died)"
                )
            if line.startswith("FRAME_READY"):
                break

        feature_maps = []
        for i in range(4):
            arr = np.fromfile(os.path.join(self.outputs_dir, f"output_0_{i}.raw"), dtype=np.float32)
            feature_maps.append(torch.from_numpy(arr).reshape(self.feature_map_shape))
        return tuple(feature_maps)

    def close(self):
        try:
            self.proc.stdin.close()
        except (BrokenPipeError, ValueError):
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


class PersistentDecoderRunner:
    """Keeps one xnnpack_executor_runner process alive for the whole session via its built-in
    --server_mode (upstream ExecuTorch feature -- unlike the QNN runner's stdin protocol, which is a
    custom patch, this one already existed; the only patch here is an explicit FRAME_READY stdout marker
    to match). --inputs paths are fixed at startup and re-read from the same files on every trigger."""

    def __init__(self, pte_path, num_queries, num_labels, workspace, runner_path=None, cpu_threads=None):
        self.workspace = workspace
        os.makedirs(workspace, exist_ok=True)
        self.logits_shape = (1, num_queries, num_labels)
        self.pred_boxes_shape = (1, num_queries, 4)
        self.input_paths = [os.path.join(workspace, f"input_{i}.raw") for i in range(5)]
        self.output_prefix = os.path.join(workspace, "output")

        runner_path = runner_path or DECODER_RUNNER
        cpu_threads = cpu_threads or DECODER_CPU_THREADS

        self.proc = subprocess.Popen(
            [
                runner_path,
                "--model_path", os.path.abspath(pte_path),
                "--server_mode",
                "--inputs", ",".join(self.input_paths),
                "--output_file", self.output_prefix,
                "--cpu_threads", cpu_threads,
            ],
            cwd=workspace,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,  # same rationale as PersistentBackboneRunner
            text=True,
            bufsize=1,
        )

    def run(self, pixel_values, feature_maps):
        pixel_values.detach().numpy().tofile(self.input_paths[0])
        for fm, path in zip(feature_maps, self.input_paths[1:]):
            fm.detach().numpy().tofile(path)

        self.proc.stdin.write("\n")
        self.proc.stdin.flush()

        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError(
                    "xnnpack_executor_runner exited unexpectedly (persistent decoder process died)"
                )
            if line.startswith("FRAME_READY"):
                break

        logits = torch.from_numpy(
            np.fromfile(f"{self.output_prefix}-0.bin", dtype=np.float32)
        ).reshape(self.logits_shape)
        pred_boxes = torch.from_numpy(
            np.fromfile(f"{self.output_prefix}-1.bin", dtype=np.float32)
        ).reshape(self.pred_boxes_shape)
        return logits, pred_boxes

    def close(self):
        try:
            self.proc.stdin.close()
        except (BrokenPipeError, ValueError):
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


def inference_worker(backbone_runner, decoder_runner, processor, threshold, latest_frame, latest_detections, stop_event,
                     gate=None):
    """Runs continuously in a background thread: always processes the most recently captured frame, never
    a backlog. No sleep/throttle beyond waiting for the first frame to arrive -- runs back-to-back by
    design (see module docstring for why that's the right call, not a bug).

    `gate`: optional `pause_gate.PauseGate`; each inference waits while it is closed (an exclusive HTP job
    such as an InternVL3 describe is running)."""
    while not stop_event.is_set():
        # Read the frame inside the gate: one taken before a pause would be seconds stale after it.
        with gate.worker() if gate is not None else nullcontext():
            frame = latest_frame.get()
            if frame is None:
                time.sleep(0.01)
                continue
            t0 = time.time()
            rgb_image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            pixel_values = processor(images=rgb_image, return_tensors="pt")["pixel_values"]
            feature_maps = backbone_runner.run(pixel_values)
            logits, pred_boxes = decoder_runner.run(pixel_values, feature_maps)
        outputs = RfDetrObjectDetectionOutput(logits=logits, pred_boxes=pred_boxes)
        target_sizes = torch.tensor([rgb_image.size[::-1]])
        detections = processor.post_process_object_detection(
            outputs, threshold=threshold, target_sizes=target_sizes
        )[0]
        latest_detections.set((detections, time.time() - t0))
