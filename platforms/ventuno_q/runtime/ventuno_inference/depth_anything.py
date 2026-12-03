# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""
Reusable Depth-Anything-V2-small runtime: one 256x256 8a8w model on the HTP via a persistent
qnn_executor_runner (loaded once, fed one frame per line over stdin; ~5 ms/inference measured).

Extracted from `platforms/executorch/examples/depth_anything/depthanything_camera_demo.py` so the
`object_detector` ROS node can run depth next to RF-DETR. The demos stay self-contained (they re-exec
into the venv and have no project imports); this module is the shared copy for everything else.

The model outputs RELATIVE INVERSE depth: bigger = nearer, no metric scale, and the scale can drift
between frames. `person_depth_ratio` turns that into a per-frame-normalized "how much nearer than the
scene is this box" value.

No torch/transformers here, so importing it stays cheap. Model and runner directories default to
`backends/executorch/models` and `platforms/ventuno_q/runners`; override with $VENTUNO_MODELS_DIR / $VENTUNO_RUNNERS_DIR, or
per call via `models_dir` / `runner_path`.
"""

import glob
import os
import subprocess
import time
from contextlib import nullcontext

import cv2
import numpy as np

_EXECUTORCH_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODELS_DIR = os.environ.get("VENTUNO_MODELS_DIR") or os.path.abspath(os.path.join(_EXECUTORCH_DIR, "..", "..", "backends", "executorch", "models"))
RUNNERS_DIR = os.environ.get("VENTUNO_RUNNERS_DIR") or os.path.join(_EXECUTORCH_DIR, "runners")
DEPTH_RUNNER = os.path.join(RUNNERS_DIR, "qnn_executor_runner")
ADSP_LIBRARY_PATH = "/usr/lib/dsp/cdsp"

INPUT_HW = (256, 256)                  # model input W,H
OUTPUT_HW = (252, 252)                 # model output H,W (patch_size 14 -> 256//14*14)
INPUT_NBYTES = 1 * 3 * 256 * 256 * 4   # 786432 -- runner ET_CHECKs this exactly

_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)   # ImageNet, matches 8a8w calibration
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
_EPS = 1e-6


def resolve_depth_pte_path(models_dir=None):
    models_dir = models_dir or MODELS_DIR
    matches = sorted(glob.glob(os.path.join(models_dir, "depthanything_v2_*.pte")))
    if not matches:
        raise FileNotFoundError(
            f"No Depth-Anything-V2 .pte found (looked for {models_dir}/depthanything_v2_*.pte). "
            f"Copy or symlink the exported model there, or set $VENTUNO_MODELS_DIR."
        )
    return matches[0]


class PersistentDepthRunner:
    """One qnn_executor_runner process kept alive for the session: one frame per line over stdin,
    'FRAME_READY <n>' back over stdout -- avoids paying QNN context init on every frame. See
    platforms/ventuno_q/runners/README.md."""

    def __init__(self, pte_path, workspace, runner_path=None, adsp_library_path=None):
        self.workspace = workspace
        self.outputs_dir = os.path.join(workspace, "outputs")
        os.makedirs(self.outputs_dir, exist_ok=True)
        self.input_path = os.path.join(workspace, "input_0_0.raw")
        self.output_path = os.path.join(self.outputs_dir, "output_0_0.raw")

        runner_path = runner_path or DEPTH_RUNNER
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
            # Never leave stderr as an unread PIPE on a long-lived process: the QNN backend logs per
            # frame and a full pipe deadlocks the child. DEVNULL discards it.
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )

    def run(self, chw):
        """chw: np.float32, C-contiguous, shape (1,3,256,256). Returns the (252,252) inverse-depth map."""
        if chw.nbytes != INPUT_NBYTES:
            raise ValueError(f"input is {chw.nbytes} B, runner requires exactly {INPUT_NBYTES}")
        chw.tofile(self.input_path)
        self.proc.stdin.write("input_0_0.raw\n")
        self.proc.stdin.flush()

        # A stray startup-log line can precede the first real marker; discard anything that isn't
        # 'FRAME_READY' rather than assuming line 1 is it.
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("qnn_executor_runner exited unexpectedly (depth process died)")
            if line.startswith("FRAME_READY"):
                break

        return np.fromfile(self.output_path, dtype=np.float32).reshape(OUTPUT_HW)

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


def preprocess(frame_bgr):
    """BGR frame -> (1,3,256,256) float32 contiguous, matching the 8a8w calibration
    (torchvision Resize = bilinear, no aspect preservation; /255; ImageNet norm)."""
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    rgb = cv2.resize(rgb, INPUT_HW, interpolation=cv2.INTER_LINEAR)
    x = rgb.astype(np.float32) / 255.0
    x = (x - _MEAN) / _STD
    x = np.transpose(x, (2, 0, 1))[None]
    return np.ascontiguousarray(x, dtype=np.float32)  # transpose broke contiguity


def depth_worker(runner, latest_frame, latest_depth, stop_event, gate=None):
    """Continuously depth the freshest captured frame; publish (depth, elapsed_s) to `latest_depth`.
    Both holders are single-slot LatestValue-style objects (get/set). No throttle: inference (~5 ms)
    is far faster than frames arrive. `gate`: optional `pause_gate.PauseGate`, waited on per frame."""
    while not stop_event.is_set():
        # Read the frame inside the gate: one taken before a pause would be seconds stale after it.
        with gate.worker() if gate is not None else nullcontext():
            frame = latest_frame.get()
            if frame is None:
                time.sleep(0.01)
                continue
            t0 = time.time()
            try:
                depth = runner.run(preprocess(frame))
            except RuntimeError:
                stop_event.set()
                raise
        latest_depth.set((depth, time.time() - t0))


def person_depth_ratio(depth, box, image_width, image_height):
    """Median inverse depth inside `box` (x0, y0, x1, y1 in image pixels) over the median of the
    whole map. > 1 means the box is nearer than the scene. None if the box misses the map.

    The model resizes the full frame without preserving aspect, so the box scales per axis."""
    map_h, map_w = depth.shape
    sx = map_w / image_width
    sy = map_h / image_height
    x0, y0, x1, y1 = box

    c0 = max(0, int(np.floor(x0 * sx)))
    r0 = max(0, int(np.floor(y0 * sy)))
    c1 = min(map_w, int(np.ceil(x1 * sx)))
    r1 = min(map_h, int(np.ceil(y1 * sy)))
    if c1 <= c0 or r1 <= r0:
        return None

    person = float(np.median(depth[r0:r1, c0:c1]))
    scene = float(np.median(depth))
    return person / (scene + _EPS)


def center_depth_ratio(depth):
    """Median inverse depth of the frame's center (middle third across, middle half down) over the
    median of the whole map. > 1 means something in front is nearer than the scene. Relative, so a
    wall filling the whole frame reads about 1."""
    map_h, map_w = depth.shape
    center = depth[map_h // 4:map_h * 3 // 4, map_w // 3:map_w * 2 // 3]
    return float(np.median(center)) / (float(np.median(depth)) + _EPS)
