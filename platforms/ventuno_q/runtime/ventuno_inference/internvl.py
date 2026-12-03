# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""
Reusable InternVL3-2B runtime: the three QNN contexts (vision encoder, token embedding, decoder) loaded once
into a persistent `qnn_multimodal_persistent --stream` process, then one image + prompt per request over
stdin. Each request resets the runner, so there is no conversation carryover between describes.

Extracted from `platforms/executorch/examples/depth_describe/depth_describe_boxes_demo.py` so the
`object_detector` ROS node can describe the scene next to RF-DETR and Depth Anything. The demos stay
self-contained; this module is the shared copy for everything else. Protocol: runners/README.md
(`qnn_multimodal_persistent`).

Timing is measured on the Python side from the stream itself (time to first token = encode + prefill,
then decode), not from the runner's `PyTorchObserver` stats line: that line goes through block-buffered
stdio into the stderr log and can't be tied to a request reliably.

No torch here. Runner dir defaults to `platforms/ventuno_q/runners` ($VENTUNO_RUNNERS_DIR); the model dir
to $INTERNVL_2B_DIR or ~/derrjohn_local/models/InternVL3-2B_QCS8275_ctxt_1000.
"""

import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

_EXECUTORCH_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RUNNERS_DIR = os.environ.get("VENTUNO_RUNNERS_DIR") or os.path.join(_EXECUTORCH_DIR, "runners")
VLM_RUNNER = os.path.join(RUNNERS_DIR, "qnn_multimodal_persistent")
MODEL_DIR = os.environ.get("INTERNVL_2B_DIR") or os.path.expanduser(
    "~/derrjohn_local/models/InternVL3-2B_QCS8275_ctxt_1000")

# The LLM runners want /lib for both, unlike qnn_executor_runner's /usr/lib/dsp/cdsp (runners/README.md).
# Both are proven to co-load in one process tree.
VLM_ENV = {"ADSP_LIBRARY_PATH": "/lib", "LD_LIBRARY_PATH": "/lib"}

INPUT_HW = (448, 448)
INPUT_NBYTES = 1 * 3 * 448 * 448 * 4   # 2408448 -- the runner rejects any other size
# seq_len must exceed the prompt-token count (one 448^2 image is ~260 tokens on its own, ~290 with a
# short prompt); at or below it the runner stops writing to stdout while staying alive. 1000 = context.
MIN_SEQ_LEN = 320
MAX_SEQ_LEN = 1000
STDERR_LOG_MAX_BYTES = 1 << 20         # the runner logs every request; cap the /dev/shm file

_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)   # ImageNet
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
_READY_RE = re.compile(r"RESULT_READY \d+ tokens=(\d+) tps=([0-9.eE+-]+)")


@dataclass
class DescribeResult:
    text: str
    tokens: int          # generated tokens
    tps: float           # decode tok/s, as reported by the runner
    preprocess_s: float
    ttft_s: float        # request sent -> first answer byte: vision encode + prefill + first token
    wall_s: float        # request sent -> RESULT_READY


def resolve_model_paths(model_dir=None):
    """(decoder, encoder, tok_embedding, tokenizer) paths, named after the model dir."""
    model_dir = os.path.abspath(os.path.expanduser(model_dir or MODEL_DIR))
    stem = os.path.join(model_dir, os.path.basename(model_dir))
    paths = (stem + ".pte", stem + "_vision_encoder_qnn.pte", stem + "_tok_embedding_qnn.pte",
             os.path.join(model_dir, "tokenizer.json"))
    missing = [p for p in paths if not os.path.isfile(p)]
    if missing:
        raise FileNotFoundError(f"InternVL3 model files missing: {', '.join(missing)}")
    return paths


def preprocess(frame_bgr):
    """BGR frame -> (1,3,448,448) float32 contiguous. PIL BICUBIC to match the shipped-verified InternVL
    transform (cv2 bicubic drifts); /255; ImageNet norm."""
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    img = Image.fromarray(rgb).resize(INPUT_HW, Image.BICUBIC)
    x = (np.asarray(img, dtype=np.float32) / 255.0 - _MEAN) / _STD
    x = np.transpose(x, (2, 0, 1))[None]
    return np.ascontiguousarray(x, dtype=np.float32)


def _tail(path, n=40):
    """Last `n` lines of a (possibly still-open) log file, for crash diagnostics."""
    try:
        with open(path, "r", errors="replace") as f:
            lines = f.read().splitlines()
        return "\n".join(lines[-n:]) or "(stderr log empty)"
    except OSError as e:
        return f"(could not read {path}: {e})"


class PersistentVLMRunner:
    """One qnn_multimodal_persistent (InternVL3, --stream) alive for the session. The constructor blocks
    until the model is warm (~3 s solo, ~5-6 s with other HTP contexts up). Requests are serialized."""

    def __init__(self, workspace, model_dir=None, runner_path=None):
        decoder, encoder, tok_embedding, tokenizer = resolve_model_paths(model_dir)
        os.makedirs(workspace, exist_ok=True)
        self.snap_raw = os.path.join(workspace, "snapshot.raw")
        self.log_path = os.path.join(workspace, "stderr.log")
        self._lock = threading.Lock()

        t0 = time.monotonic()
        # Never an unread PIPE (a full pipe deadlocks the child). Append mode, so truncating the file from
        # here (see _cap_log) doesn't leave the child writing at a stale offset.
        self._log_fh = open(self.log_path, "a")
        self.proc = subprocess.Popen(
            [runner_path or VLM_RUNNER, "-decoder_model_version", "internvl3", "--stream",
             "-decoder_path", decoder,
             "-encoder_path", encoder,
             "-tok_embedding_path", tok_embedding,
             "-tokenizer_path", tokenizer,
             "-eval_mode", "1", "-temperature", "0",
             "-output_path", os.path.join(workspace, "out.txt")],
            cwd=workspace, env={**os.environ, **VLM_ENV},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log_fh,
            text=True, bufsize=1,
        )
        while True:
            line = self.proc.stdout.readline()
            if not line:
                self.close()
                raise RuntimeError(
                    f"qnn_multimodal_persistent exited before READY. stderr tail:\n{_tail(self.log_path)}")
            if line.strip() == "READY":
                break
        self.load_s = time.monotonic() - t0

    @property
    def pid(self):
        return self.proc.pid

    def _died(self, where):
        self.proc.poll()
        rc = self.proc.returncode
        how = f"exited (code {rc})" if rc is not None else "closed its output while still running"
        return RuntimeError(
            f"qnn_multimodal_persistent {where}: {how}. stderr tail:\n{_tail(self.log_path)}")

    @staticmethod
    def _clean(buf):
        """Answer text so far: drop a trailing '\\n' + (partial) 'RESULT_*' framing fragment, drop
        <|im_end|>, strip."""
        i = buf.rfind("\n")
        if i != -1:
            frag = buf[i + 1:]
            if frag == "" or "RESULT_READY ".startswith(frag) or "RESULT_ERROR ".startswith(frag):
                buf = buf[:i]
        return buf.replace("<|im_end|>", "").strip()

    def _cap_log(self):
        try:
            if os.path.getsize(self.log_path) > STDERR_LOG_MAX_BYTES:
                os.truncate(self.log_path, 0)
        except OSError:
            pass

    def describe(self, frame_bgr, prompt, seq_len, on_token=None):
        """Describe one BGR frame. `prompt` must not contain tabs or newlines. `on_token(text_so_far)`
        fires as the answer streams in. Returns a DescribeResult; raises RuntimeError on a runner error
        or death."""
        prompt = " ".join(prompt.split())  # the protocol is one TSV line
        seq_len = min(max(int(seq_len), MIN_SEQ_LEN), MAX_SEQ_LEN)
        with self._lock:
            t0 = time.monotonic()
            preprocess(frame_bgr).tofile(self.snap_raw)
            t_sent = time.monotonic()
            try:
                self.proc.stdin.write(f"{self.snap_raw}\t{prompt}\t{seq_len}\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError):
                raise self._died("died before the request")

            # 1) the RESULT_STREAM <n> marker line (framing, not answer text)
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    raise self._died("exited during describe")
                s = line.strip()
                if s.startswith("RESULT_STREAM"):
                    break
                if s.startswith("RESULT_ERROR"):
                    raise RuntimeError(f"VLM error: {s}")

            # 2) raw answer bytes until a line begins 'RESULT_READY '/'RESULT_ERROR ' (a generated token
            #    producing that exact line-start is astronomically unlikely -- see runners/README.md)
            buf = ""
            t_first = None
            while True:
                ch = self.proc.stdout.read(1)
                if ch == "":
                    raise self._died("exited mid-stream")
                if t_first is None:
                    t_first = time.monotonic()
                buf += ch
                after_nl = buf.rsplit("\n", 1)[-1]
                if after_nl.startswith("RESULT_READY ") or after_nl.startswith("RESULT_ERROR "):
                    term = (after_nl + self.proc.stdout.readline()).strip()
                    t_end = time.monotonic()
                    if term.startswith("RESULT_ERROR"):
                        raise RuntimeError(f"VLM error: {term}")
                    answer = buf[: buf.rfind("\n" + after_nl)].replace("<|im_end|>", "").strip()
                    m = _READY_RE.match(term)
                    self._cap_log()
                    return DescribeResult(
                        text=answer,
                        tokens=int(m.group(1)) if m else 0,
                        tps=float(m.group(2)) if m else 0.0,
                        preprocess_s=t_sent - t0,
                        ttft_s=t_first - t_sent,
                        wall_s=t_end - t_sent,
                    )
                if after_nl and ("RESULT_READY ".startswith(after_nl)
                                 or "RESULT_ERROR ".startswith(after_nl)):
                    continue  # still an ambiguous 'RESULT...' prefix -- hold, don't emit
                if on_token is not None:
                    on_token(self._clean(buf))

    def close(self):
        try:
            self.proc.stdin.close()
        except (BrokenPipeError, ValueError, OSError):
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        try:
            self._log_fh.close()
        except OSError:
            pass
