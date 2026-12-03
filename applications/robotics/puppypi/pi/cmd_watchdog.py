#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""Link-loss failsafe for the PuppyPi. Runs ON THE PI, inside the
`puppypi_ros2` (ROS 2 Humble) container; ventuno_puppy.launch.py starts it.

puppy_control keeps walking on the last Velocity it received. The Ventuno-side
driver refreshes motion commands at ~10 Hz; if that stream stops while the dog
is moving (Wi-Fi drop, Ventuno crash), this publishes one zero Velocity.

    python3 cmd_watchdog.py --ros-args -p timeout:=0.5
"""
import rclpy
from rclpy.node import Node
from puppy_control_msgs.msg import Velocity

TOPIC = "/puppy_control/velocity"


def is_stop(msg):
    return msg.x == 0 and msg.y == 0 and msg.yaw_rate == 0


class CmdWatchdog(Node):

    def __init__(self):
        super().__init__("cmd_watchdog")
        self.timeout = self.declare_parameter("timeout", 0.5).value
        self.last_time = None
        self.moving = False

        self.publisher = self.create_publisher(Velocity, TOPIC, 1)
        self.create_subscription(Velocity, TOPIC, self.velocity_callback, 10)
        self.create_timer(0.05, self.check)

        self.get_logger().info(
                f"stopping the dog after {self.timeout:.2f}s without a command")

    def now(self):
        return self.get_clock().now().nanoseconds / 1e9

    def velocity_callback(self, msg):
        self.last_time = self.now()
        self.moving = not is_stop(msg)

    def check(self):
        if not self.moving or self.last_time is None:
            return
        elapsed = self.now() - self.last_time
        if elapsed > self.timeout:
            self.moving = False
            self.publisher.publish(Velocity(x=0.0, y=0.0, yaw_rate=0.0))
            self.get_logger().warning(f"no command for {elapsed:.2f}s, sent stop")


def main():
    rclpy.init()
    node = CmdWatchdog()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
