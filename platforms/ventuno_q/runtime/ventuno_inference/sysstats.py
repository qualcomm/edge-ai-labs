# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""
Cheap /proc readers for watching what the persistent runners cost while they share the board: system
MemAvailable and per-process resident memory. Linux only; each returns None instead of raising when the
value can't be read (process gone, field missing), so callers can log them unconditionally.
"""


def mem_available_mb():
    """System MemAvailable in MB (what the kernel thinks can still be allocated without swapping --
    this board has no swap, so this is the real headroom)."""
    return _read_kb_field("/proc/meminfo", "MemAvailable:")


def proc_rss_mb(pid):
    """Resident set size (VmRSS) of `pid` in MB."""
    return _read_kb_field(f"/proc/{pid}/status", "VmRSS:")


def _read_kb_field(path, field):
    try:
        with open(path) as f:
            for line in f:
                if line.startswith(field):
                    return int(line.split()[1]) / 1024.0
    except (OSError, ValueError, IndexError):
        return None
    return None
