"""PuppyPi person-follow: object_detector -> robot_controller -> puppypi_driver.

robot_controller publishes the standard /cmd_vel; puppypi_driver is the only
path to the robot. Per-robot settings (including the Pi's address) come from
config/puppypi.yaml.
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    default_params_file = os.path.join(
        get_package_share_directory("puppypi_driver"), "config", "puppypi.yaml")

    params_file = LaunchConfiguration("params_file")
    velocity_topic = LaunchConfiguration("velocity_topic")
    debug_stream_port = LaunchConfiguration("debug_stream_port")

    return LaunchDescription([
        DeclareLaunchArgument("params_file", default_value=default_params_file,
                              description="PuppyPi params (Pi address, mapping, follow tuning)"),
        DeclareLaunchArgument("velocity_topic", default_value="/puppy_control/velocity",
                              description="Set to a scratch topic for a no-motion dry run"),
        DeclareLaunchArgument("debug_stream_port", default_value="0",
                              description="> 0: detector serves boxes + depth as MJPEG on "
                                          "http://<ventuno>:<port>/"),

        Node(
            package="object_detector",
            executable="object_detector",
            output="screen",
            parameters=[params_file, {
                "debug_stream_port": ParameterValue(debug_stream_port, value_type=int)}],
        ),
        Node(
            package="robot_controller",
            executable="robot_controller",
            output="screen",
            parameters=[params_file],
        ),
        Node(
            package="puppypi_driver",
            executable="puppypi_driver",
            output="screen",
            parameters=[params_file, {"velocity_topic": velocity_topic}],
        ),
    ])
