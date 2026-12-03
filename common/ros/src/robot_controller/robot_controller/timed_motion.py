# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""Timed /cmd_vel motions: turn by an angle, walk for a duration.

The planning math and the person-stop counter live here, free of rclpy, so
they test cheaply; ModeManager publishes the Twists and owns the timing.
"""
import math

from geometry_msgs.msg import Twist

from .behaviors.object_follow import is_close


def turn_plan(degrees, angular_z, yaw_deg_per_sec, max_degrees):
    """Twist and duration for an open-loop turn. Positive degrees = left
    (counter-clockwise, REP-103). yaw_deg_per_sec is the robot's measured
    yaw rate when commanded angular_z: there is no odometry to close the
    loop, so accuracy is whatever the calibration gives."""
    if degrees == 0.0:
        raise ValueError("degrees must be non-zero")
    if abs(degrees) > max_degrees:
        raise ValueError(f"|degrees| must be at most {max_degrees:g}")
    if angular_z <= 0.0 or yaw_deg_per_sec <= 0.0:
        raise ValueError("turn.angular_z and turn.yaw_deg_per_sec must be positive")

    twist = Twist()
    twist.angular.z = math.copysign(angular_z, degrees)
    return twist, abs(degrees) / yaw_deg_per_sec


def walk_plan(seconds, backward, linear_x, max_seconds):
    """Twist and duration for a straight walk."""
    if seconds <= 0.0:
        raise ValueError("seconds must be positive")
    if seconds > max_seconds:
        raise ValueError(f"seconds must be at most {max_seconds:g}")
    if linear_x <= 0.0:
        raise ValueError("walk.linear_x must be positive")

    twist = Twist()
    twist.linear.x = -linear_x if backward else linear_x
    return twist, float(seconds)


def count_close(close_count, area, arrive_area_fraction):
    """Consecutive close detections: the same count object_follow keeps
    before it arrives, so a timed motion stops at the follow stop distance."""
    return close_count + 1 if is_close(area, arrive_area_fraction) else 0


def blocked(close_count, arrive_frames):
    return close_count >= arrive_frames


# Readings older than this no longer count as close when perception_timeout
# is disabled (0), so an old reading can't block a walk forever.
STALE_READING_SEC = 1.5


class ObstacleWatch:
    """One obstacle signal (object area or center depth) for forward walks:
    consecutive close readings, plus the latest reading and when it arrived."""

    def __init__(self, label):
        self.label = label
        self.count = 0
        self.value = None
        self.time = None

    def update(self, value, threshold, now):
        self.count = count_close(self.count, value, threshold)
        self.value = value
        self.time = now

    def fresh(self, now, max_age):
        return self.time is not None and now - self.time <= max_age


def ahead_blocked(area, depth, now, area_threshold, depth_threshold, frames,
                  perception_timeout, starting):
    """Why a forward walk must not start (starting=True) or must stop, or
    None. Blind = no object-area reading within perception_timeout (0 skips
    that check); close = frames consecutive close readings on either signal."""
    max_age = perception_timeout if perception_timeout > 0.0 else STALE_READING_SEC
    if perception_timeout > 0.0 and not area.fresh(now, perception_timeout):
        return "can't see ahead (no detections)" if starting else "lost camera view"
    for watch, threshold in ((area, area_threshold), (depth, depth_threshold)):
        if threshold > 0.0 and watch.fresh(now, max_age) and blocked(watch.count, frames):
            where = "something is in front of me" if starting else "something close in front"
            return f"{where}: {watch.label} {watch.value:.2f} >= {threshold:.2f}"
    return None
