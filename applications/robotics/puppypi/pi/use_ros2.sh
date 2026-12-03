#!/usr/bin/env bash
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

# Switch the PuppyPi from Hiwonder's ROS 1 stack to the ROS 2 stack the Ventuno
# drives (through rosbridge on :9090). Runs ON THE PI. Undo with use_ros1.sh
# (a reboot also undoes it).
#
# Expects this directory's files in /home/pi/docker_ros2/tmp/ventuno/, which
# the puppypi_ros2 container sees as /home/ubuntu/share/tmp/ventuno/.
#
# Arguments are passed to ventuno_puppy.launch.py, e.g. `use_ros2.sh camera:=false`.
set -e

CONTAINER_DIR=/home/ubuntu/share/tmp/ventuno
HOST_DIR=/home/pi/docker_ros2/tmp/ventuno
LOG=$CONTAINER_DIR/ventuno_puppy.log
LAUNCH_ARGS="$*"

CAMERA=true
case " $LAUNCH_ARGS " in
    *" camera:=false "*) CAMERA=false ;;
esac

if [ ! -f "$HOST_DIR/ventuno_puppy.launch.py" ]; then
    echo "missing $HOST_DIR/ventuno_puppy.launch.py (copy puppypi/pi/ there)" >&2
    exit 1
fi

# The ROS 1 stack owns the board's serial port; stop it completely.
sudo systemctl stop start_node.service
docker stop puppypi >/dev/null

docker start puppypi_ros2 >/dev/null

if docker exec puppypi_ros2 pgrep -f ventuno_puppy.launch.py >/dev/null 2>&1; then
    echo "ventuno_puppy.launch.py already running"
    exit 0
fi

# As user ubuntu: pyserial and friends live in its ~/.local.
# third_party_ws holds web_video_server (the camera stream).
# DDS stays on the Pi (loopback, own domain): Jazzy participants on the
# network make these Humble nodes allocate GBs and get OOM-killed.
docker exec -d -u ubuntu -w /home/ubuntu \
    -e ROS_LOCALHOST_ONLY=1 -e ROS_DOMAIN_ID=42 puppypi_ros2 bash -c \
    "source /opt/ros/humble/setup.bash && \
     source /home/ubuntu/ros2_ws/install/local_setup.bash && \
     source /home/ubuntu/third_party_ros2/third_party_ws/install/local_setup.bash && \
     ros2 launch $CONTAINER_DIR/ventuno_puppy.launch.py $LAUNCH_ARGS > $LOG 2>&1"

port_up() {
    timeout 2 bash -c "</dev/tcp/127.0.0.1/$1" 2>/dev/null
}

for _ in $(seq 1 12); do
    if docker exec puppypi_ros2 pgrep -f "puppy_control --ros-args" >/dev/null 2>&1 && \
       port_up 9090 && { [ "$CAMERA" = false ] || port_up 8080; }; then
        echo "ROS 2 puppy_control + rosbridge :9090 up (log: $HOST_DIR/ventuno_puppy.log)"
        if [ "$CAMERA" = true ]; then
            echo "camera stream http://$(hostname -I | awk '{print $1}'):8080/stream?topic=/image_raw"
        fi
        exit 0
    fi
    sleep 5
done
echo "ROS 2 stack did not come up; log:" >&2
tail -30 "$HOST_DIR/ventuno_puppy.log" >&2
exit 1
