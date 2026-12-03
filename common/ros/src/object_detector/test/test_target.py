# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

import pytest

from object_detector.target import merge_touching_boxes, obstacle_area, target_from_box

W, H = 640, 480


def test_two_legs_merge_into_one_box():
    # Calibration frame, 2026-10-05: left leg alone, and both legs.
    left_leg = (30, 0, 190, 390)
    right_leg = (330, 0, 560, 390)
    both = (40, 0, 560, 480)
    merged = merge_touching_boxes(left_leg, [right_leg, both], 0.05 * W)
    assert merged == (30, 0, 560, 480)


def test_nearby_box_merges_through_gap():
    merged = merge_touching_boxes((0, 0, 100, 100), [(120, 0, 200, 100)], 32)
    assert merged == (0, 0, 200, 100)


def test_far_person_stays_separate():
    merged = merge_touching_boxes((0, 0, 100, 400), [(400, 0, 500, 400)], 32)
    assert merged == (0, 0, 100, 400)


def test_chain_merges_transitively():
    boxes = [(300, 0, 400, 100), (190, 0, 290, 100)]
    merged = merge_touching_boxes((0, 0, 180, 100), boxes, 15)
    assert merged == (0, 0, 400, 100)


def test_negative_gap_disables():
    merged = merge_touching_boxes((0, 0, 100, 100), [(50, 50, 150, 150)], -1)
    assert merged == (0, 0, 100, 100)


def test_target_from_box():
    x, area = target_from_box((0, 0, 320, 480), W, H)
    assert x == pytest.approx(0.25)
    assert area == pytest.approx(0.5)


def test_obstacle_area_takes_largest_box_in_center_band():
    boxes = [(300, 200, 340, 240), (200, 0, 440, 480)]
    assert obstacle_area(boxes, W, H, 0.5) == pytest.approx(240 * 480 / (W * H))


def test_obstacle_area_ignores_boxes_outside_band():
    # Band is x 160..480; a big box on the left edge is not in front.
    assert obstacle_area([(0, 0, 150, 480)], W, H, 0.5) == 0.0
    assert obstacle_area([(0, 0, 170, 480)], W, H, 0.5) > 0.0


def test_obstacle_area_empty_is_zero():
    assert obstacle_area([], W, H, 0.5) == 0.0
