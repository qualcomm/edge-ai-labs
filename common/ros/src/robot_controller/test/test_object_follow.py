# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

import pytest

from robot_controller.behaviors.object_follow import (
    compute_follow_twist,
    is_close,
    is_turn,
    motion_intent_to_twist,
    MotionIntent,
    should_resume,
    target_x_to_motion_intent,
)


def test_is_close_at_and_above_threshold():
    assert is_close(0.75, 0.75)
    assert is_close(0.9, 0.75)


def test_is_close_below_threshold():
    assert not is_close(0.5, 0.75)


def test_is_close_disabled_by_non_positive_threshold():
    assert not is_close(1.0, 0.0)
    assert not is_close(1.0, -0.5)


def test_is_close_without_height():
    assert not is_close(None, 0.75)


def test_should_resume_after_person_gone_long_enough():
    assert should_resume(1.5, 1.0, arrival_pending=False)


def test_should_not_resume_too_soon():
    assert not should_resume(0.5, 1.0, arrival_pending=False)


def test_should_not_resume_while_arrival_action_runs():
    assert not should_resume(5.0, 1.0, arrival_pending=True)


def test_should_not_resume_when_disabled():
    assert not should_resume(100.0, 0.0, arrival_pending=False)


def test_motion_intent_unchanged():
    assert target_x_to_motion_intent(0.2, 0.4, 0.6) is MotionIntent.TURN_LEFT
    assert target_x_to_motion_intent(0.5, 0.4, 0.6) is MotionIntent.MOVE_FORWARD
    assert target_x_to_motion_intent(0.8, 0.4, 0.6) is MotionIntent.TURN_RIGHT


def test_twist_unchanged():
    forward = motion_intent_to_twist(MotionIntent.MOVE_FORWARD, 1.0, 0.5)
    right = motion_intent_to_twist(MotionIntent.TURN_RIGHT, 1.0, 0.5)
    assert forward.linear.x == pytest.approx(1.0)
    assert right.angular.z == pytest.approx(-0.5)


def test_follow_twist_without_gain_matches_fixed_turn():
    intent, twist = compute_follow_twist(0.8, 0.4, 0.6, 1.0, 0.5, 0.0)
    assert intent is MotionIntent.TURN_RIGHT
    assert twist.angular.z == pytest.approx(-0.5)
    assert twist.linear.x == pytest.approx(0.0)


def test_follow_twist_turn_is_proportional():
    _, small = compute_follow_twist(0.3, 0.4, 0.6, 1.0, 0.7, 2.5)
    _, large = compute_follow_twist(0.2, 0.4, 0.6, 1.0, 0.7, 2.5)
    assert small.angular.z == pytest.approx(0.5)  # 2.5 * (0.5 - 0.3), left
    assert large.angular.z == pytest.approx(0.7)  # 0.75 capped
    _, right = compute_follow_twist(0.7, 0.4, 0.6, 1.0, 0.7, 2.5)
    assert right.angular.z == pytest.approx(-0.5)


def test_follow_twist_capped_at_turn_angular_z():
    _, twist = compute_follow_twist(0.0, 0.4, 0.6, 1.0, 0.7, 10.0)
    assert twist.angular.z == pytest.approx(0.7)


def test_follow_twist_forward_inside_band():
    intent, twist = compute_follow_twist(0.55, 0.35, 0.65, 1.0, 0.7, 2.5)
    assert intent is MotionIntent.MOVE_FORWARD
    assert twist.linear.x == pytest.approx(1.0)
    assert twist.angular.z == pytest.approx(0.0)
    assert not is_turn(twist)


def test_is_turn():
    _, turn = compute_follow_twist(0.1, 0.4, 0.6, 1.0, 0.5, 0.0)
    assert is_turn(turn)
