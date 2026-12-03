# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

from enum import Enum

from rclpy.duration import Duration
from std_msgs.msg import Float32
from std_srvs.srv import Trigger
from geometry_msgs.msg import Twist

from ..behavior import Behavior

THRESHOLD_EPSILON = 1e-4


class MotionIntent(Enum):
    TURN_LEFT = "turn_left"
    MOVE_FORWARD = "move_forward"
    TURN_RIGHT = "turn_right"


def target_x_to_motion_intent(target_x, left_threshold, right_threshold):
    if target_x < left_threshold - THRESHOLD_EPSILON:
        return MotionIntent.TURN_LEFT
    elif target_x > right_threshold + THRESHOLD_EPSILON:
        return MotionIntent.TURN_RIGHT
    else:
        return MotionIntent.MOVE_FORWARD


def is_close(area_fraction, arrive_area_fraction):
    # A threshold <= 0 disables arrival.
    if arrive_area_fraction <= 0.0 or area_fraction is None:
        return False
    return area_fraction >= arrive_area_fraction


def should_resume(seen_elapsed_sec, resume_after_sec, arrival_pending):
    # A resume_after_sec <= 0 keeps the robot at its arrival pose.
    if resume_after_sec <= 0.0 or arrival_pending:
        return False
    return seen_elapsed_sec > resume_after_sec


def motion_intent_to_twist(intent, forward_linear_x, turn_angular_z):
    twist = Twist()

    if intent is MotionIntent.MOVE_FORWARD:
        twist.linear.x = forward_linear_x
    elif intent is MotionIntent.TURN_LEFT:
        twist.angular.z = turn_angular_z
    elif intent is MotionIntent.TURN_RIGHT:
        twist.angular.z = -turn_angular_z

    return twist


def compute_follow_twist(target_x, left_threshold, right_threshold,
                         forward_linear_x, turn_angular_z, turn_gain):
    """Intent and Twist for one measurement. turn_gain > 0 makes turns
    proportional to how far the target is from center, capped at
    turn_angular_z; 0 keeps the fixed turn_angular_z."""
    intent = target_x_to_motion_intent(target_x, left_threshold, right_threshold)
    twist = motion_intent_to_twist(intent, forward_linear_x, turn_angular_z)

    if intent is not MotionIntent.MOVE_FORWARD and turn_gain > 0.0:
        angular_z = turn_gain * (0.5 - target_x)
        twist.angular.z = max(-turn_angular_z, min(turn_angular_z, angular_z))

    return intent, twist


def is_turn(twist):
    return twist.angular.z != 0.0 and twist.linear.x == 0.0


class ObjectFollowBehavior(Behavior):

    name = "object_follow"

    def __init__(self, node, cmd_vel_publisher):
        super().__init__(node, cmd_vel_publisher)

        node.declare_parameter("object_follow.left_threshold", 0.40)
        node.declare_parameter("object_follow.right_threshold", 0.60)
        node.declare_parameter("object_follow.forward_linear_x", 0.5)
        node.declare_parameter("object_follow.turn_angular_z", 0.5)
        # The detector publishes once per inference (~0.5 s apart); 1.2 s
        # tolerates one inference that misses the person.
        node.declare_parameter("object_follow.watchdog_timeout_sec", 1.2)
        node.declare_parameter("object_follow.watchdog_check_period_sec", 0.1)
        # Re-publish the current command at this rate between measurements.
        node.declare_parameter("object_follow.command_rate_hz", 10.0)
        # > 0: turn rate proportional to the target's offset from center,
        # capped at turn_angular_z. 0 = fixed turn_angular_z.
        node.declare_parameter("object_follow.turn_gain", 0.0)
        # > 0: turn for at most this long per measurement, then stop
        # ("stop and look"). 0 = keep turning until the next measurement.
        node.declare_parameter("object_follow.turn_hold_sec", 0.0)
        # After a turn stops, ignore measurements for this long: they come
        # from frames captured mid-turn.
        node.declare_parameter("object_follow.turn_settle_sec", 0.0)
        # Arrival: box area / frame area at which the person counts as reached.
        node.declare_parameter("object_follow.arrive_area_fraction", 0.0)
        # Consecutive detections (one per inference, ~0.5 s apart).
        node.declare_parameter("object_follow.arrive_frames", 2)
        # std_srvs/Trigger called on arrival (e.g. a robot's sit); "" = stop only.
        node.declare_parameter("object_follow.arrival_service", "")
        # Resume following once the person has been out of frame this long.
        node.declare_parameter("object_follow.resume_after_sec", 0.0)
        # std_srvs/Trigger called on resume (e.g. a robot's stand); "" = none.
        node.declare_parameter("object_follow.resume_service", "")

        self.target_x_subscription = None
        self.target_area_subscription = None
        self.arrival_client = None
        self.resume_client = None
        self.watchdog_timer = None
        self.command_timer = None
        self._reset_state()

    def _reset_state(self):
        self.last_detection_time = None
        self.watchdog_tripped = False
        self.last_seen_time = None
        self.latest_area = None
        self.close_count = 0
        self.arrived = False
        self.arrival_pending = False
        # Command re-published by command_tick; None = publish nothing.
        self.current_twist = None
        self.command_time = None
        self.settle_until = None

    def activate(self):
        self._reset_state()

        self.target_x_subscription = self.node.create_subscription(
                Float32,
                "/detections/target_x",
                self.target_x_callback,
                10
                )
        self.target_area_subscription = self.node.create_subscription(
                Float32,
                "/detections/target_area",
                self.target_area_callback,
                10
                )

        arrival_service = self.node.get_parameter("object_follow.arrival_service").value
        if arrival_service:
            self.arrival_client = self.node.create_client(Trigger, arrival_service)

        resume_service = self.node.get_parameter("object_follow.resume_service").value
        if resume_service:
            self.resume_client = self.node.create_client(Trigger, resume_service)

        watchdog_check_period_sec = self.node.get_parameter(
                "object_follow.watchdog_check_period_sec"
                ).value
        self.watchdog_timer = self.node.create_timer(
                watchdog_check_period_sec,
                self.watchdog_check
                )

        command_rate_hz = self.node.get_parameter("object_follow.command_rate_hz").value
        self.command_timer = self.node.create_timer(1.0 / command_rate_hz, self.command_tick)

        self.node.get_logger().info("Object-follow behavior activated")

    def deactivate(self):
        if self.target_x_subscription is not None:
            self.node.destroy_subscription(self.target_x_subscription)
            self.target_x_subscription = None

        if self.target_area_subscription is not None:
            self.node.destroy_subscription(self.target_area_subscription)
            self.target_area_subscription = None

        if self.arrival_client is not None:
            self.node.destroy_client(self.arrival_client)
            self.arrival_client = None

        if self.resume_client is not None:
            self.node.destroy_client(self.resume_client)
            self.resume_client = None

        if self.watchdog_timer is not None:
            self.node.destroy_timer(self.watchdog_timer)
            self.watchdog_timer = None

        if self.command_timer is not None:
            self.node.destroy_timer(self.command_timer)
            self.command_timer = None

        self._reset_state()

        self.node.get_logger().info("Object-follow behavior deactivated")

    def target_area_callback(self, msg):
        self.latest_area = msg.data

    def target_x_callback(self, msg):
        now = self.node.get_clock().now()
        self.last_seen_time = now

        # Arrived: stay put until the person leaves the frame (see watchdog_check).
        if self.arrived:
            return

        self.last_detection_time = now
        self.watchdog_tripped = False

        arrive_area_fraction = self.node.get_parameter(
                "object_follow.arrive_area_fraction"
                ).value
        if is_close(self.latest_area, arrive_area_fraction):
            self.close_count += 1
        else:
            self.close_count = 0

        if self.close_count >= self.node.get_parameter("object_follow.arrive_frames").value:
            self._arrive()
            return

        # Still settling after a turn: this frame was likely taken mid-turn.
        if self.settle_until is not None and now < self.settle_until:
            self.node.get_logger().info(f"target_x={msg.data:.2f} ignored (settling)")
            return

        intent, twist = compute_follow_twist(
                msg.data,
                self.node.get_parameter("object_follow.left_threshold").value,
                self.node.get_parameter("object_follow.right_threshold").value,
                self.node.get_parameter("object_follow.forward_linear_x").value,
                self.node.get_parameter("object_follow.turn_angular_z").value,
                self.node.get_parameter("object_follow.turn_gain").value,
                )

        self.current_twist = twist
        self.command_time = now
        self.cmd_vel_publisher.publish(twist)

        self.node.get_logger().info(
                f"target_x={msg.data:.2f} -> {intent.value} "
                f"(linear.x={twist.linear.x:.2f}, angular.z={twist.angular.z:.2f})"
                )

    def command_tick(self):
        if self.arrived or self.watchdog_tripped or self.current_twist is None:
            return

        now = self.node.get_clock().now()
        turn_hold_sec = self.node.get_parameter("object_follow.turn_hold_sec").value
        held_sec = (now - self.command_time).nanoseconds / 1e9

        if turn_hold_sec > 0.0 and is_turn(self.current_twist) and held_sec > turn_hold_sec:
            # Stop and look: the next measurement comes from a still camera.
            self.current_twist = Twist()
            settle_sec = self.node.get_parameter("object_follow.turn_settle_sec").value
            self.settle_until = now + Duration(seconds=settle_sec)
            self.node.get_logger().info(f"Turn held {held_sec:.2f}s, stopping to look")

        self.cmd_vel_publisher.publish(self.current_twist)

    def _arrive(self):
        self.arrived = True
        self.current_twist = None
        self.node.get_logger().info(
                f"Arrived: target area {self.latest_area:.2f}, stopping"
                )

        if self.arrival_client is None:
            self.cmd_vel_publisher.publish(Twist())
            return

        # No zero Twist here: the arrival service stops the robot itself, and a
        # later stop could undo its pose (PuppyPi's stop returns to standing).
        if not self.arrival_client.service_is_ready():
            self.node.get_logger().error(
                    f"{self.arrival_client.srv_name} not available, publishing stop"
                    )
            self.cmd_vel_publisher.publish(Twist())
            return

        # Resume waits for this to finish: the robot may reject a second action.
        self.arrival_pending = True
        future = self.arrival_client.call_async(Trigger.Request())
        future.add_done_callback(self._arrival_done)

    def _arrival_done(self, future):
        self.arrival_pending = False
        self._log_action_result("Arrival", future)

    def _rearm(self, seen_elapsed_sec):
        self.arrived = False
        self.close_count = 0
        self.last_detection_time = None
        self.watchdog_tripped = False
        self.current_twist = None
        self.settle_until = None
        self.node.get_logger().info(
                f"Person out of frame for {seen_elapsed_sec:.1f}s, resuming follow"
                )

        # No Twist here: the next detection drives following as usual.
        if self.resume_client is None:
            return
        if not self.resume_client.service_is_ready():
            self.node.get_logger().error(f"{self.resume_client.srv_name} not available")
            return
        future = self.resume_client.call_async(Trigger.Request())
        future.add_done_callback(lambda f: self._log_action_result("Resume", f))

    def _log_action_result(self, label, future):
        response = future.result()
        if response is not None and response.success:
            self.node.get_logger().info(f"{label} action done: {response.message}")
        else:
            message = response.message if response is not None else future.exception()
            self.node.get_logger().error(f"{label} action failed: {message}")

    def watchdog_check(self):
        if self.arrived:
            # No stop while arrived: it could undo the arrival pose.
            resume_after_sec = self.node.get_parameter("object_follow.resume_after_sec").value
            seen_elapsed_sec = (
                    self.node.get_clock().now() - self.last_seen_time
                    ).nanoseconds / 1e9
            if should_resume(seen_elapsed_sec, resume_after_sec, self.arrival_pending):
                self._rearm(seen_elapsed_sec)
            return

        if self.last_detection_time is None or self.watchdog_tripped:
            return

        watchdog_timeout_sec = self.node.get_parameter(
                "object_follow.watchdog_timeout_sec"
                ).value
        elapsed = (self.node.get_clock().now() - self.last_detection_time).nanoseconds / 1e9

        if elapsed > watchdog_timeout_sec:
            self.watchdog_tripped = True
            self.current_twist = None

            self.cmd_vel_publisher.publish(Twist())

            self.node.get_logger().warning(
                    f"No detection for {elapsed:.2f}s, publishing stop"
                    )
