# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

import threading
import time

from ventuno_inference.pause_gate import PauseGate


def test_workers_run_concurrently_while_open():
    gate = PauseGate()
    with gate.worker():
        with gate.worker():
            assert not gate.closed


def test_exclusive_waits_for_in_flight_worker():
    gate = PauseGate()
    worker_done = threading.Event()

    def worker():
        with gate.worker():
            time.sleep(0.1)
        worker_done.set()

    t = threading.Thread(target=worker)
    t.start()
    time.sleep(0.02)
    with gate.exclusive() as drain_s:
        assert worker_done.is_set()
        assert drain_s > 0.05
    t.join()


def test_worker_blocks_while_closed_and_resumes_after():
    gate = PauseGate()
    entered = threading.Event()

    def worker():
        with gate.worker():
            entered.set()

    with gate.exclusive():
        assert gate.closed
        t = threading.Thread(target=worker)
        t.start()
        assert not entered.wait(0.1)
    assert entered.wait(1.0)
    t.join()
    assert not gate.closed
