# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

import threading
import time

import rclpy
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node

from geometry_msgs.msg import Twist
from std_msgs.msg import Float32
from robot_controller_interfaces.srv import GetMode, SwitchMode, Turn, Walk

from .behaviors.idle import IdleBehavior
from .behaviors.object_follow import ObjectFollowBehavior
from .timed_motion import (ObstacleWatch, ahead_blocked, blocked, count_close, turn_plan,
                           walk_plan)


class ModeManager(Node):

    def __init__(self):
        super().__init__("robot_controller")

        self.cmd_vel_publisher = self.create_publisher(Twist, "/cmd_vel", 10)

        # Mode active at startup; set per robot in its config (idle = wait for a mode switch).
        self.declare_parameter("default_mode", "object_follow")

        # Timed motions (~/turn, ~/walk): a fixed Twist on /cmd_vel for a
        # computed duration, only while idle. Magnitudes default to the
        # follow behavior's; set per robot in its config.
        self.declare_parameter("turn.angular_z", 0.5)
        # Measured yaw rate at turn.angular_z, through the driver's scaling
        # (nominal degrees(angular_z * angular_scale_rad_s)). Turns are open
        # loop (no odometry), so this is the calibration; see puppypi/README.md.
        self.declare_parameter("turn.yaw_deg_per_sec", 28.6)
        self.declare_parameter("turn.max_degrees", 360.0)
        self.declare_parameter("walk.linear_x", 0.5)
        self.declare_parameter("walk.max_seconds", 10.0)
        # Re-publish rate: a driver stops when Twists pause (puppypi: 0.5 s).
        self.declare_parameter("timed_motion.command_rate_hz", 10.0)
        # Forward walks only: stop (or refuse to start) when any object in
        # front fills this much of the frame, or the center of the depth map
        # is this much nearer than the scene, for obstacle_frames readings in
        # a row; and when detections stop for perception_timeout_sec. 0 disables each.
        self.declare_parameter("walk.obstacle_area_fraction", 0.0)
        self.declare_parameter("walk.obstacle_depth_ratio", 0.0)
        self.declare_parameter("walk.obstacle_frames", 2)
        self.declare_parameter("walk.perception_timeout_sec", 0.0)

        self.behaviors = {}
        self._register(IdleBehavior(self, self.cmd_vel_publisher))
        self._register(ObjectFollowBehavior(self, self.cmd_vel_publisher))

        default_mode = self.get_parameter("default_mode").value
        if default_mode not in self.behaviors:
            raise ValueError(
                    f"default_mode '{default_mode}' is not a mode; "
                    f"use one of: {', '.join(self.behaviors)}"
                    )

        # A timed motion blocks its service thread; this lock guards the
        # state it shares with switch_mode and the person-stop subscription.
        self.state_lock = threading.Lock()
        self.motion_running = None       # label of the motion in progress
        self.motion_cancel = threading.Event()
        self.motion_cancel_reason = ""
        self.close_count = 0
        self.watch_ahead = False         # the motion in progress is a forward walk
        self.obstacle_area = ObstacleWatch("object area")
        self.obstacle_depth = ObstacleWatch("center depth")

        self.active_behavior = None
        self.active_mode_name = None
        self._activate_mode(default_mode)

        self.switch_mode_service = self.create_service(
                SwitchMode,
                "~/switch_mode",
                self.switch_mode_callback
                )
        self.get_mode_service = self.create_service(
                GetMode,
                "~/get_mode",
                self.get_mode_callback
                )

        # Turn/walk block for the motion's duration. Their own group keeps
        # them off the default group (mode services, behavior timers) and
        # runs one timed motion at a time.
        self.timed_motion_group = MutuallyExclusiveCallbackGroup()
        self.turn_service = self.create_service(
                Turn,
                "~/turn",
                self.turn_callback,
                callback_group=self.timed_motion_group
                )
        self.walk_service = self.create_service(
                Walk,
                "~/walk",
                self.walk_callback,
                callback_group=self.timed_motion_group
                )

        # Person in the way: a timed motion stops on the follow behavior's
        # arrival criterion (object_follow.arrive_*), from the same topic.
        # The detector only reports people, so this is not a general
        # obstacle sensor; no detections = nothing in the way.
        self.target_area_subscription = self.create_subscription(
                Float32,
                "/detections/target_area",
                self.target_area_callback,
                10
                )

        # Anything in front, for forward walks (see walk.obstacle_*). Kept up
        # to date between motions too, so a walk into an obstacle never starts.
        self.obstacle_area_subscription = self.create_subscription(
                Float32,
                "/detections/obstacle_area",
                lambda msg: self._observe_obstacle(
                        self.obstacle_area, msg.data, "walk.obstacle_area_fraction"),
                10
                )
        self.obstacle_depth_subscription = self.create_subscription(
                Float32,
                "/detections/obstacle_depth",
                lambda msg: self._observe_obstacle(
                        self.obstacle_depth, msg.data, "walk.obstacle_depth_ratio"),
                10
                )

        self.get_logger().info(f"Mode manager started in '{default_mode}' mode")

    def _register(self, behavior):
        self.behaviors[behavior.name] = behavior

    def _activate_mode(self, mode_name):
        behavior = self.behaviors[mode_name]
        behavior.activate()
        self.active_behavior = behavior
        self.active_mode_name = mode_name

    def _deactivate_active(self):
        if self.active_behavior is not None:
            self.active_behavior.deactivate()
            self.cmd_vel_publisher.publish(Twist())
        self.active_behavior = None
        self.active_mode_name = None

    def switch_mode_callback(self, request, response):
        requested = request.mode

        if requested not in self.behaviors:
            response.success = False
            response.message = f"Unknown mode '{requested}'. Available: {list(self.behaviors)}"
            response.active_mode = self.active_mode_name or ""
            return response

        # Every switch, idle -> idle included, ends a timed motion: this is
        # how a stop interrupts a turn or walk.
        self._cancel_motion(f"mode switch to '{requested}'")
        with self.state_lock:
            self._deactivate_active()
            self._activate_mode(requested)

        response.success = True
        response.message = f"Switched to mode '{requested}'"
        response.active_mode = self.active_mode_name
        self.get_logger().info(response.message)
        return response

    def get_mode_callback(self, request, response):
        response.active_mode = self.active_mode_name or ""
        response.available_modes = list(self.behaviors.keys())
        return response

    # --- timed motions -----------------------------------------------------

    def turn_callback(self, request, response):
        try:
            twist, duration_sec = turn_plan(
                    request.degrees,
                    self.get_parameter("turn.angular_z").value,
                    self.get_parameter("turn.yaw_deg_per_sec").value,
                    self.get_parameter("turn.max_degrees").value,
                    )
        except ValueError as exc:
            response.success, response.message, response.duration_sec = False, str(exc), 0.0
            return response

        response.success, response.message, response.duration_sec = self._run_timed(
                f"turn {request.degrees:+.1f} deg", twist, duration_sec)
        return response

    def walk_callback(self, request, response):
        try:
            twist, duration_sec = walk_plan(
                    request.seconds,
                    request.backward,
                    self.get_parameter("walk.linear_x").value,
                    self.get_parameter("walk.max_seconds").value,
                    )
        except ValueError as exc:
            response.success, response.message = False, str(exc)
            return response

        label = f"walk {'backward' if request.backward else 'forward'} {request.seconds:.1f} s"
        response.success, response.message, _ = self._run_timed(
                label, twist, duration_sec, watch_ahead=not request.backward)
        return response

    def _run_timed(self, label, twist, duration_sec, watch_ahead=False):
        """Publish twist at command_rate_hz for duration_sec, then a stop.
        Returns (success, message, elapsed_sec); success is False when a
        mode switch or a person in the way cut the motion short, or, with
        watch_ahead (forward walks), something in front or lost perception."""
        with self.state_lock:
            if self.active_mode_name != IdleBehavior.name:
                return (False,
                        f"mode '{self.active_mode_name}' is active; switch to idle first",
                        0.0)
            if self.motion_running is not None:
                return False, f"{self.motion_running} in progress", 0.0
            if watch_ahead and (reason := self._ahead_blocked(starting=True)):
                self.get_logger().warning(f"{label} refused: {reason}")
                return False, reason, 0.0
            self.motion_running = label
            self.watch_ahead = watch_ahead
            self.motion_cancel.clear()
            self.motion_cancel_reason = ""
            self.close_count = 0

        period = 1.0 / self.get_parameter("timed_motion.command_rate_hz").value
        self.get_logger().info(
                f"{label} -> linear.x={twist.linear.x:.2f}, angular.z={twist.angular.z:.2f} "
                f"for {duration_sec:.2f} s"
                )

        start = time.monotonic()
        deadline = start + duration_sec
        try:
            while True:
                self.cmd_vel_publisher.publish(twist)
                remaining = deadline - time.monotonic()
                if remaining <= 0.0 or self.motion_cancel.wait(min(period, remaining)):
                    break
                if watch_ahead:
                    with self.state_lock:
                        reason = self._ahead_blocked(starting=False)
                    if reason:
                        self._cancel_motion(reason)
                        break
        finally:
            self.cmd_vel_publisher.publish(Twist())
            elapsed = time.monotonic() - start
            with self.state_lock:
                cancelled = self.motion_cancel.is_set()
                reason = self.motion_cancel_reason
                self.motion_running = None
                self.watch_ahead = False

        if cancelled:
            message = f"stopped after {elapsed:.1f} s: {reason}"
            self.get_logger().warning(f"{label} {message}")
            return False, message, elapsed

        message = f"{label} done in {elapsed:.2f} s"
        self.get_logger().info(message)
        return True, message, elapsed

    def _cancel_motion(self, reason):
        with self.state_lock:
            if self.motion_running is None or self.motion_cancel.is_set():
                return
            self.motion_cancel_reason = reason
            self.motion_cancel.set()

    def target_area_callback(self, msg):
        arrive_area_fraction = self.get_parameter("object_follow.arrive_area_fraction").value
        arrive_frames = self.get_parameter("object_follow.arrive_frames").value

        with self.state_lock:
            if self.motion_running is None:
                return
            self.close_count = count_close(self.close_count, msg.data, arrive_area_fraction)
            if not blocked(self.close_count, arrive_frames):
                return

        self._cancel_motion(
                f"person within stop distance (area {msg.data:.2f} >= {arrive_area_fraction:.2f})")

    def _observe_obstacle(self, watch, value, threshold_param):
        with self.state_lock:
            watch.update(value, self.get_parameter(threshold_param).value, time.monotonic())

    def _ahead_blocked(self, starting):
        """Caller holds state_lock."""
        return ahead_blocked(
                self.obstacle_area,
                self.obstacle_depth,
                time.monotonic(),
                self.get_parameter("walk.obstacle_area_fraction").value,
                self.get_parameter("walk.obstacle_depth_ratio").value,
                self.get_parameter("walk.obstacle_frames").value,
                self.get_parameter("walk.perception_timeout_sec").value,
                starting,
                )


def main(args=None):
    rclpy.init(args=args)

    try:
        node = ModeManager()
    except ValueError as exc:
        rclpy.logging.get_logger("robot_controller").fatal(str(exc))
        rclpy.try_shutdown()
        return 1

    executor = MultiThreadedExecutor()
    executor.add_node(node)

    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
