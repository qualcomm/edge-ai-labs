# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""
Minimal MJPEG-over-HTTP server for debug video, viewable in any browser (stdlib only, plus cv2 for JPEG).

    server = MjpegServer(8090)
    server.publish(frame_bgr)        # from any thread, as often as frames are ready
    ...
    server.close()

`/` is a page showing the stream; `/stream` is the raw multipart/x-mixed-replace feed (also opens in
cv2.VideoCapture). `has_clients` lets the producer skip rendering when nobody is watching.
"""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2

BOUNDARY = "frame"
_PAGE = (b"<!doctype html><title>Detector debug</title>"
         b"<body style='margin:0;background:#111'>"
         b"<img src='/stream' style='width:100%;height:auto;display:block'></body>")


class MjpegServer:

    def __init__(self, port, host="0.0.0.0", quality=80):
        self._quality = int(quality)
        self._cond = threading.Condition()
        self._jpeg = None
        self._seq = 0
        self._clients = 0
        self._closed = False

        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep request noise out of the node's log
                pass

            def do_GET(self):
                if self.path in ("/", "/index.html"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(_PAGE)))
                    self.end_headers()
                    self.wfile.write(_PAGE)
                elif self.path.startswith("/stream"):
                    server._serve_stream(self)
                else:
                    self.send_error(404)

        self._httpd = ThreadingHTTPServer((host, port), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]  # actual port (useful with port=0)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def has_clients(self):
        return self._clients > 0

    def publish(self, frame_bgr):
        ok, buf = cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, self._quality])
        if not ok:
            return
        with self._cond:
            self._jpeg = buf.tobytes()
            self._seq += 1
            self._cond.notify_all()

    def close(self):
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        self._httpd.shutdown()
        self._httpd.server_close()

    def _serve_stream(self, handler):
        handler.send_response(200)
        handler.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={BOUNDARY}")
        handler.send_header("Cache-Control", "no-cache")
        handler.end_headers()

        with self._cond:
            self._clients += 1
        try:
            last_seq = 0
            while True:
                with self._cond:
                    # Timeout so a closed server is noticed even if nothing is published.
                    self._cond.wait_for(lambda: self._closed or self._seq != last_seq, timeout=1.0)
                    if self._closed:
                        return
                    if self._seq == last_seq:
                        continue
                    jpeg, last_seq = self._jpeg, self._seq
                handler.wfile.write(
                        f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\n"
                        f"Content-Length: {len(jpeg)}\r\n\r\n".encode())
                handler.wfile.write(jpeg)
                handler.wfile.write(b"\r\n")
                handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # browser closed the page
        finally:
            with self._cond:
                self._clients -= 1
