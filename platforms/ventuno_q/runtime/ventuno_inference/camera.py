# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""
Background camera reader for local devices and network streams (e.g. the PuppyPi's MJPEG stream from
web_video_server).

A FrameGrabber thread reads frames back-to-back and keeps only the newest one, stamped with its capture
time and a sequence number. Reading continuously matters for network streams: FFMPEG buffers incoming
frames, and a consumer that reads only when it is ready falls further and further behind the live
picture. On a read failure (Wi-Fi drop, the Pi's stack restarting, a USB replug) the grabber releases
the capture and reopens it until it works again.

Consumers decide what "too old" means: `latest()` returns the capture time, so a robot can stop acting
on a frozen stream instead of on the last frame it happened to receive.

Kept free of torch/transformers so it imports cheaply.
"""

import socket
import threading
import time
from urllib.parse import urlsplit

import cv2


def open_stream(url, open_timeout_sec=5.0, read_timeout_sec=2.0):
    """Open a network stream (http://, rtsp://, ...) with FFMPEG, bounding how long open and each read may
    block, so a stalled stream turns into a read failure (and a reconnect) instead of a hung thread."""
    cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG, [
        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(open_timeout_sec * 1000),
        cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(read_timeout_sec * 1000),
    ])
    if not cap.isOpened():
        cap.release()
        raise RuntimeError(f"could not open stream {url} ({_probe(url)})")
    return cap


def _probe(url, timeout_sec=1.0):
    """Why a stream didn't open, from a plain TCP connect to its host:port: tells a wrong address from a
    server that isn't running, which FFMPEG's open failure doesn't."""
    parts = urlsplit(url)
    try:
        port = parts.port or {"https": 443, "rtsp": 554}.get(parts.scheme, 80)
    except ValueError:
        return "bad port in URL"
    address = f"{parts.hostname}:{port}"
    try:
        with socket.create_connection((parts.hostname, port), timeout=timeout_sec):
            return f"{address} accepts connections; check the path/topic"
    except ConnectionRefusedError:
        return f"{address} refused: host is up, nothing serving on that port"
    except socket.timeout:
        return f"{address} timed out: wrong address, or host off/unreachable"
    except OSError as exc:
        return f"{address} unreachable: {exc.strerror or exc}"


class FrameGrabber:
    """Reads frames from `open_capture()` in a daemon thread; `latest()` returns the newest one.

    `open_capture` is a callable returning an opened cv2.VideoCapture (or anything with read()/release());
    it is called again to reconnect after a read failure, and may raise to signal "not available yet".
    Pass `capture` to start from an already-opened capture (e.g. one opened up front to fail fast).
    """

    # While opening keeps failing the same way, log it again only this often.
    REPEAT_LOG_SEC = 30.0

    def __init__(self, open_capture, capture=None, reconnect_delay_sec=1.0, log=None):
        self._open_capture = open_capture
        self._capture = capture
        self._reconnect_delay_sec = reconnect_delay_sec
        self._log = log or (lambda message: None)

        self._lock = threading.Lock()
        self._latest = None
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def latest(self):
        """(frame, capture_time, seq), or None before the first frame. capture_time is time.monotonic();
        seq increases by one per frame, so a consumer can tell a new frame from one it already has."""
        with self._lock:
            return self._latest

    def close(self, timeout=2.0):
        self._stop_event.set()
        self._thread.join(timeout=timeout)

    def _run(self):
        seq = 0
        failures = 0
        last_error = None
        last_logged = 0.0
        try:
            while not self._stop_event.is_set():
                if self._capture is None:
                    try:
                        self._capture = self._open_capture()
                        self._log("camera opened" + (f" after {failures} failed attempts" if failures else ""))
                        failures, last_error = 0, None
                    except Exception as exc:
                        failures += 1
                        now = time.monotonic()
                        if str(exc) != last_error or now - last_logged >= self.REPEAT_LOG_SEC:
                            last_error, last_logged = str(exc), now
                            self._log(f"camera open failed (attempt {failures}): {exc}; "
                                      f"retrying every {self._reconnect_delay_sec:.1f}s")
                        self._stop_event.wait(self._reconnect_delay_sec)
                        continue

                ok, frame = self._capture.read()
                if not ok:
                    self._log(f"camera read failed; reconnecting in {self._reconnect_delay_sec:.1f}s")
                    self._release()
                    self._stop_event.wait(self._reconnect_delay_sec)
                    continue

                seq += 1
                with self._lock:
                    self._latest = (frame, time.monotonic(), seq)
        finally:
            # Released here, not in close(): read() may still be running on this thread.
            self._release()

    def _release(self):
        if self._capture is not None:
            self._capture.release()
            self._capture = None
