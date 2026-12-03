# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

import socket
import threading
import time

import numpy as np

from ventuno_inference.camera import FrameGrabber, _probe


class FakeCapture:
    """Yields `frames` frames, then fails every read (a dropped stream)."""

    def __init__(self, frames, value=0):
        self.remaining = frames
        self.value = value
        self.released = threading.Event()

    def read(self):
        time.sleep(0.001)
        if self.remaining <= 0:
            return False, None
        self.remaining -= 1
        return True, np.full((2, 2, 3), self.value, dtype=np.uint8)

    def release(self):
        self.released.set()


def wait_for(condition, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.005)
    return False


def test_frames_arrive_with_increasing_seq():
    grabber = FrameGrabber(lambda: FakeCapture(1000))
    try:
        assert wait_for(lambda: grabber.latest() is not None)
        _, t1, seq1 = grabber.latest()
        assert wait_for(lambda: grabber.latest()[2] > seq1)
        _, t2, seq2 = grabber.latest()
        assert seq2 > seq1
        assert t2 >= t1
    finally:
        grabber.close()


def test_reconnects_after_read_failure():
    captures = []

    def open_capture():
        # First capture drops after 3 frames; the reconnect gets a working one.
        capture = FakeCapture(3 if not captures else 1000, value=len(captures))
        captures.append(capture)
        return capture

    grabber = FrameGrabber(open_capture, reconnect_delay_sec=0.01)
    try:
        assert wait_for(lambda: grabber.latest() is not None and grabber.latest()[0][0, 0, 0] == 1)
        assert captures[0].released.is_set()
        # seq keeps counting across the reconnect.
        assert grabber.latest()[2] > 3
    finally:
        grabber.close()


def test_open_failure_is_retried():
    attempts = []

    def open_capture():
        attempts.append(1)
        if len(attempts) < 3:
            raise RuntimeError("stream not up yet")
        return FakeCapture(1000)

    grabber = FrameGrabber(open_capture, reconnect_delay_sec=0.01)
    try:
        assert wait_for(lambda: grabber.latest() is not None)
        assert len(attempts) == 3
    finally:
        grabber.close()


def test_frozen_stream_keeps_old_capture_time():
    # A stream that stops delivering leaves latest() frozen; the consumer's
    # age check (time.monotonic() - capture_time) is what catches it.
    grabber = FrameGrabber(lambda: FakeCapture(5), reconnect_delay_sec=10.0)
    try:
        assert wait_for(lambda: grabber.latest() is not None and grabber.latest()[2] == 5)
        _, capture_time, _ = grabber.latest()
        time.sleep(0.1)
        assert grabber.latest()[1] == capture_time
        assert time.monotonic() - capture_time >= 0.1
    finally:
        grabber.close(timeout=0.5)


def test_close_stops_thread_and_releases_capture():
    capture = FakeCapture(10**9)
    grabber = FrameGrabber(lambda: capture, capture=capture)
    assert wait_for(lambda: grabber.latest() is not None)
    grabber.close()
    assert not grabber._thread.is_alive()
    assert capture.released.is_set()


def test_open_failures_are_logged_once_until_the_error_changes():
    attempts = []
    logs = []

    def open_capture():
        attempts.append(1)
        if len(attempts) <= 5:
            raise RuntimeError("refused")
        if len(attempts) <= 8:
            raise RuntimeError("timed out")
        return FakeCapture(1000)

    grabber = FrameGrabber(open_capture, reconnect_delay_sec=0.001, log=logs.append)
    try:
        assert wait_for(lambda: grabber.latest() is not None)
        failed = [line for line in logs if line.startswith("camera open failed")]
        assert len(failed) == 2
        assert "refused" in failed[0] and "timed out" in failed[1]
        assert logs[-1] == "camera opened after 8 failed attempts"
    finally:
        grabber.close()


def test_probe_reports_refused_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # bound but not listening: connects are refused
        assert "refused" in _probe(f"http://127.0.0.1:{port}/stream")


def test_probe_reports_listening_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert "accepts connections" in _probe(f"http://127.0.0.1:{s.getsockname()[1]}/stream")


def test_probe_defaults_to_port_80():
    assert "127.0.0.1:80 " in _probe("http://127.0.0.1/stream", timeout_sec=0.2)
