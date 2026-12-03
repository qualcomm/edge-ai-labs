# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""
Debug drawing for detection and depth: person boxes on the camera frame, the Depth Anything map
colorized next to it. Adapted from the demos' `draw_detections` (examples/rfdetr/live_camera_demo.py) and
`render_side_by_side` (examples/depth_anything/depthanything_camera_demo.py), which stay self-contained.

Takes plain lists and numpy arrays (no torch), so it imports cheaply.
"""

import cv2
import numpy as np

FONT = cv2.FONT_HERSHEY_SIMPLEX
BOX_COLOR = (0, 255, 0)        # every person box (BGR)
TARGET_COLOR = (0, 255, 255)   # the box the robot follows
WARN_COLOR = (0, 0, 255)


def _ints(box):
    return tuple(int(round(v)) for v in box)


def draw_boxes(frame, people, target_box=None):
    """Draw in place. `people`: list of (label, score, (x0, y0, x1, y1)) in pixels; `target_box`: the
    (merged) box being followed, drawn thick on top."""
    for label, score, box in people:
        x0, y0, x1, y1 = _ints(box)
        cv2.rectangle(frame, (x0, y0), (x1, y1), BOX_COLOR, 1)
        cv2.putText(frame, f"{label} {score:.2f}", (x0 + 2, max(y1 - 6, 12)), FONT, 0.45, BOX_COLOR, 1)
    if target_box is not None:
        x0, y0, x1, y1 = _ints(target_box)
        cv2.rectangle(frame, (x0, y0), (x1, y1), TARGET_COLOR, 3)
    return frame


def colorize_depth(depth, size, colormap=cv2.COLORMAP_INFERNO):
    """Relative inverse depth -> BGR image of `size` (width, height). Per-frame min-max, so bright =
    near within this frame; colors are not comparable across frames."""
    d = depth.astype(np.float32)
    lo, hi = float(d.min()), float(d.max())
    d8 = ((d - lo) / (hi - lo + 1e-8) * 255.0).astype(np.uint8)
    return cv2.resize(cv2.applyColorMap(d8, colormap), size, interpolation=cv2.INTER_CUBIC)


def put_lines(img, lines, origin=(8, 8), color=(255, 255, 255), scale=0.55):
    """Text block on a dark backing rectangle (readable on any background). Draws in place."""
    if not lines:
        return img
    line_h = int(26 * scale / 0.55)
    width = max(cv2.getTextSize(line, FONT, scale, 1)[0][0] for line in lines)
    x, y = origin
    cv2.rectangle(img, (x - 4, y - 4), (x + width + 6, y + line_h * len(lines) + 2), (0, 0, 0), -1)
    for i, line in enumerate(lines):
        cv2.putText(img, line, (x, y + line_h * (i + 1) - 8), FONT, scale, color, 1, cv2.LINE_AA)
    return img


def banner(img, text, color=WARN_COLOR):
    """Full-width warning bar across the middle. Draws in place."""
    h, w = img.shape[:2]
    cv2.rectangle(img, (0, h // 2 - 24), (w, h // 2 + 24), color, -1)
    (tw, _), _ = cv2.getTextSize(text, FONT, 1.0, 2)
    cv2.putText(img, text, ((w - tw) // 2, h // 2 + 10), FONT, 1.0, (255, 255, 255), 2, cv2.LINE_AA)
    return img


def side_by_side(left, right):
    """[ left | right ]; just `left` when right is None (e.g. depth disabled)."""
    if right is None:
        return left
    return np.hstack([left, right])
