# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

import numpy as np

from ventuno_inference.visualize import (
    TARGET_COLOR,
    banner,
    colorize_depth,
    draw_boxes,
    put_lines,
    side_by_side,
)


def blank(w=640, h=480):
    return np.zeros((h, w, 3), dtype=np.uint8)


def test_side_by_side_doubles_width():
    out = side_by_side(blank(), blank())
    assert out.shape == (480, 1280, 3)


def test_side_by_side_without_depth_is_one_pane():
    left = blank()
    assert side_by_side(left, None) is left


def test_colorize_depth_resizes_and_survives_constant_map():
    out = colorize_depth(np.full((252, 252), 3.0, dtype=np.float32), (640, 480))
    assert out.shape == (480, 640, 3)
    assert out.dtype == np.uint8


def test_colorize_depth_near_is_brighter():
    depth = np.zeros((252, 252), dtype=np.float32)
    depth[:, 126:] = 1.0  # right half nearer (inverse depth)
    out = colorize_depth(depth, (640, 480))
    assert out[:, 400:].mean() > out[:, :200].mean()


def test_draw_boxes_draws_target_outline():
    frame = draw_boxes(blank(), [("person", 0.9, (100, 100, 300, 400))], (90, 90, 310, 410))
    assert tuple(frame[90, 200]) == TARGET_COLOR
    assert frame[250, 200].sum() == 0  # inside stays untouched


def test_text_helpers_draw_something():
    img = put_lines(blank(), ["target_x 0.50  area 0.69"])
    assert img[:40, :300].any()
    img = banner(blank(), "STREAM STALE")
    assert img[240].any()
