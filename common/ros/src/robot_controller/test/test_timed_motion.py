# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

import pytest

from robot_controller.timed_motion import (
    ObstacleWatch, ahead_blocked, blocked, count_close, turn_plan, walk_plan)

TURN = dict(angular_z=0.7, yaw_deg_per_sec=40.0, max_degrees=360.0)
WALK = dict(linear_x=1.0, max_seconds=10.0)


def test_turn_left_is_positive_angular_z_and_duration_from_rate():
    twist, duration = turn_plan(90.0, **TURN)
    assert twist.angular.z == pytest.approx(0.7)
    assert twist.linear.x == 0.0
    assert duration == pytest.approx(2.25)


def test_turn_right_is_negative_angular_z_same_duration():
    twist, duration = turn_plan(-90.0, **TURN)
    assert twist.angular.z == pytest.approx(-0.7)
    assert duration == pytest.approx(2.25)


@pytest.mark.parametrize("degrees", [0.0, 361.0, -361.0])
def test_turn_rejects_zero_and_over_cap(degrees):
    with pytest.raises(ValueError):
        turn_plan(degrees, **TURN)


def test_turn_rejects_non_positive_rate_params():
    with pytest.raises(ValueError):
        turn_plan(90.0, **dict(TURN, yaw_deg_per_sec=0.0))
    with pytest.raises(ValueError):
        turn_plan(90.0, **dict(TURN, angular_z=-0.7))


def test_walk_forward_and_backward():
    twist, duration = walk_plan(2.0, False, **WALK)
    assert twist.linear.x == pytest.approx(1.0)
    assert twist.angular.z == 0.0
    assert duration == pytest.approx(2.0)
    twist, _ = walk_plan(2.0, True, **WALK)
    assert twist.linear.x == pytest.approx(-1.0)


@pytest.mark.parametrize("seconds", [0.0, -1.0, 10.5])
def test_walk_rejects_non_positive_and_over_cap(seconds):
    with pytest.raises(ValueError):
        walk_plan(seconds, False, **WALK)


def test_close_count_trips_on_consecutive_close_detections():
    count = count_close(0, 0.5, 0.42)
    assert count == 1 and not blocked(count, 2)
    count = count_close(count, 0.55, 0.42)
    assert count == 2 and blocked(count, 2)


def test_close_count_resets_on_a_far_detection():
    count = count_close(1, 0.2, 0.42)
    assert count == 0


def test_close_count_disabled_like_is_close():
    assert count_close(5, 0.9, 0.0) == 0
    assert count_close(5, None, 0.42) == 0


AHEAD = dict(area_threshold=0.42, depth_threshold=1.6, frames=2, perception_timeout=1.5)


def watches(area_values=(0.1,), depth_values=(), at=0.0):
    area, depth = ObstacleWatch("object area"), ObstacleWatch("center depth")
    for value in area_values:
        area.update(value, AHEAD["area_threshold"], at)
    for value in depth_values:
        depth.update(value, AHEAD["depth_threshold"], at)
    return area, depth


def test_clear_path_is_not_blocked():
    assert ahead_blocked(*watches(), now=0.5, starting=True, **AHEAD) is None


def test_object_close_for_two_readings_blocks():
    reason = ahead_blocked(*watches((0.5, 0.5)), now=0.5, starting=False, **AHEAD)
    assert reason == "something close in front: object area 0.50 >= 0.42"


def test_one_close_reading_is_not_enough():
    assert ahead_blocked(*watches((0.1, 0.5)), now=0.5, starting=False, **AHEAD) is None


def test_depth_close_blocks_start():
    reason = ahead_blocked(*watches(depth_values=(2.0, 2.0)), now=0.5, starting=True, **AHEAD)
    assert reason == "something is in front of me: center depth 2.00 >= 1.60"


def test_no_recent_detection_is_blind():
    area, depth = watches(at=0.0)
    assert ahead_blocked(area, depth, now=2.0, starting=True, **AHEAD) == "can't see ahead (no detections)"
    assert ahead_blocked(area, depth, now=2.0, starting=False, **AHEAD) == "lost camera view"
    assert ahead_blocked(ObstacleWatch("a"), depth, now=0.0, starting=True, **AHEAD) is not None


def test_zero_thresholds_and_timeout_disable_checks():
    area, depth = watches((0.9, 0.9), (3.0, 3.0), at=0.0)
    disabled = dict(AHEAD, area_threshold=0.0, depth_threshold=0.0, perception_timeout=0.0)
    assert ahead_blocked(area, depth, now=5.0, starting=False, **disabled) is None


def test_stale_close_reading_does_not_block_without_timeout():
    area, depth = watches((0.9, 0.9), at=0.0)
    no_timeout = dict(AHEAD, perception_timeout=0.0)
    assert ahead_blocked(area, depth, now=5.0, starting=True, **no_timeout) is None
