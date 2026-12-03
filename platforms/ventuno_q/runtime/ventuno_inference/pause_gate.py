# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""
PauseGate: lets one exclusive HTP job (an InternVL3 describe) pause the continuous perception workers
(RF-DETR, Depth Anything) and wait for their in-flight inference to finish, without serializing those
workers against each other.

Workers wrap each inference in `with gate.worker():` -- it blocks while the gate is closed and counts
in-flight inferences. The exclusive job wraps its work in `with gate.exclusive():` -- it closes the gate,
waits until nothing is in flight, and reopens the gate on exit. A reader/writer lock with the workers as
readers.
"""

import threading
import time
from contextlib import contextmanager


class PauseGate:

    def __init__(self):
        self._cond = threading.Condition()
        self._closed = 0       # exclusive holders (and waiters); > 0 = workers wait
        self._in_flight = 0

    @property
    def closed(self):
        with self._cond:
            return self._closed > 0

    @contextmanager
    def worker(self):
        with self._cond:
            while self._closed:
                self._cond.wait()
            self._in_flight += 1
        try:
            yield
        finally:
            with self._cond:
                self._in_flight -= 1
                self._cond.notify_all()

    @contextmanager
    def exclusive(self):
        """Yields the seconds spent waiting for in-flight worker inferences to drain."""
        t0 = time.monotonic()
        with self._cond:
            self._closed += 1
            while self._in_flight:
                self._cond.wait()
        try:
            yield time.monotonic() - t0
        finally:
            with self._cond:
                self._closed -= 1
                self._cond.notify_all()
