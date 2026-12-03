# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""PuppyPi ROS 2 stack for the Ventuno. Runs ON THE PI, inside the
`puppypi_ros2` (ROS 2 Humble) container; started by use_ros2.sh.

    ros2 launch /home/ubuntu/share/tmp/ventuno/ventuno_puppy.launch.py

The Ventuno's puppypi_driver reaches this graph only through
rosbridge_websocket on :9090. use_ros2.sh keeps DDS on the Pi (loopback,
domain 42): Humble nodes on a shared graph with Jazzy get OOM-killed (see
puppypi/README.md, "Future: Zenoh").

Differences from Hiwonder's puppy_control.launch.py:
- rosbridge_websocket runs here (ROS 1's rosbridge is stopped with its stack).
- Hiwonder's /cmd_vel and /cmd_vel_nav handlers are remapped out of the way,
  so no /cmd_vel from any client can bypass puppypi_driver's scaling.
- Stand x_shift matches the ROS 1 stack (-0.5); the ROS 2 node hardcodes
  with_arm = 1, which shifts it to 0.4.
- ros_robot_controller runs too (IMU for set_self_balancing), and so does the
  link-loss watchdog.
- The head camera is streamed to the Ventuno for inference: usb_cam publishes
  /image_raw and web_video_server serves it as MJPEG over HTTP on :8080
  (plain TCP, like rosbridge, so DDS stays on the Pi). camera:=false skips it.
"""
import os

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.actions import Node

HERE = os.path.dirname(os.path.abspath(__file__))


def generate_launch_description():
    watchdog_timeout = LaunchConfiguration("watchdog_timeout")
    camera = LaunchConfiguration("camera")
    camera_fps = LaunchConfiguration("camera_fps")

    return LaunchDescription([
        DeclareLaunchArgument("watchdog_timeout", default_value="0.5",
                              description="Stop the dog after this many seconds without a command"),
        DeclareLaunchArgument("camera", default_value="true",
                              description="Stream the head camera on http://<pi>:8080"),
        # Inference on the Ventuno runs at a few Hz; 15 fps halves the Wi-Fi
        # load and JPEG encoding of 30 fps for little added latency.
        DeclareLaunchArgument("camera_fps", default_value="15.0",
                              description="Camera frame rate (the sensor offers 5-30)"),

        Node(
            package="rosbridge_server",
            executable="rosbridge_websocket",
            output="screen",
            parameters=[{"port": 9090}],
        ),
        Node(
            package="ros_robot_controller",
            executable="ros_robot_controller",
            output="screen",
            parameters=[{"imu_frame": "imu_link"}],
        ),
        Node(
            package="puppy_control",
            executable="puppy_control",
            name="puppy",
            output="screen",
            parameters=[
                {"joint_state_pub_topic": "true"},
                {"joint_state_controller_pub_topic": "true"},
                {"PuppyPose_Stand_x_shift": -0.5},
            ],
            remappings=[
                ("/cmd_vel", "/puppy_control/hiwonder_cmd_vel"),
                ("/cmd_vel_nav", "/puppy_control/hiwonder_cmd_vel_nav"),
            ],
        ),
        # icspring USB camera: YUYV only, 640x480.
        Node(
            package="usb_cam",
            executable="usb_cam_node_exe",
            name="usb_cam",
            output="screen",
            condition=IfCondition(camera),
            parameters=[{
                "video_device": "/dev/video0",
                "pixel_format": "yuyv",
                "image_width": 640,
                "image_height": 480,
                "framerate": ParameterValue(camera_fps, value_type=float),
                "io_method": "mmap",
                "frame_id": "camera",
                "camera_name": "usb_cam",
            }],
        ),
        # Built in Hiwonder's third_party_ws (use_ros2.sh sources it).
        Node(
            package="web_video_server",
            executable="web_video_server",
            output="screen",
            condition=IfCondition(camera),
            parameters=[{
                "port": 8080,
                "address": "0.0.0.0",
                "default_stream_type": "mjpeg",
            }],
        ),
        ExecuteProcess(
            cmd=["python3", os.path.join(HERE, "cmd_watchdog.py"),
                 "--ros-args", "-p", ["timeout:=", watchdog_timeout]],
            output="screen",
        ),
    ])
