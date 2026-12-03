# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

import threading
import time
import urllib.error
import urllib.request

import numpy as np

from ventuno_inference.mjpeg_server import BOUNDARY, MjpegServer


def wait_for(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_page_and_stream():
    server = MjpegServer(0, host="127.0.0.1")
    try:
        base = f"http://127.0.0.1:{server.port}"
        page = urllib.request.urlopen(base + "/", timeout=3).read()
        assert b"/stream" in page

        assert not server.has_clients
        response = urllib.request.urlopen(base + "/stream", timeout=3)
        assert response.headers["Content-Type"] == f"multipart/x-mixed-replace; boundary={BOUNDARY}"
        assert wait_for(lambda: server.has_clients)

        # Keep publishing until the reader has a frame (it may subscribe after the first one).
        stop = threading.Event()

        def produce():
            while not stop.is_set():
                server.publish(np.full((48, 64, 3), 128, dtype=np.uint8))
                time.sleep(0.02)

        producer = threading.Thread(target=produce, daemon=True)
        producer.start()
        try:
            data = b""
            while b"\xff\xd9" not in data:  # JPEG end-of-image
                data += response.read1(4096)
        finally:
            stop.set()
            producer.join()

        assert data.startswith(f"--{BOUNDARY}\r\nContent-Type: image/jpeg".encode())
        assert b"\r\n\r\n\xff\xd8" in data  # JPEG start-of-image after the part headers

        response.close()
        # Next publish hits the closed socket and the handler ends.
        assert wait_for(lambda: (server.publish(np.zeros((8, 8, 3), np.uint8)), not server.has_clients)[1])
    finally:
        t0 = time.monotonic()
        server.close()
        assert time.monotonic() - t0 < 3.0


def test_unknown_path_is_404():
    server = MjpegServer(0, host="127.0.0.1")
    try:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{server.port}/nope", timeout=3)
            assert False, "expected 404"
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
    finally:
        server.close()
