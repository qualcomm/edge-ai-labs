#!/usr/bin/env bash
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

# Switch the PuppyPi back to Hiwonder's ROS 1 stack (phone app, ROS 1 demos,
# rosbridge on :9090). Runs ON THE PI.
set -e

# Stopping the container ends ventuno_puppy.launch.py with it.
docker stop puppypi_ros2 >/dev/null
docker start puppypi >/dev/null
sudo systemctl restart start_node.service

for _ in $(seq 1 24); do
    if timeout 2 bash -c "</dev/tcp/127.0.0.1/9090" 2>/dev/null; then
        echo "ROS 1 stack up (rosbridge :9090)"
        exit 0
    fi
    sleep 5
done
echo "rosbridge not up after 2 min; check: systemctl status start_node.service" >&2
exit 1
