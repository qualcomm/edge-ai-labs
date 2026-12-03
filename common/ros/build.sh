#!/usr/bin/env bash
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

# Build the platform (underlay) ROS workspace with the project venv interpreter,
# so console-script shebangs point at the venv Python. See README.md.
set -e
cd "$(dirname "$0")"
source /opt/ros/jazzy/setup.bash
source ../../.venv/bin/activate
python /usr/bin/colcon build --symlink-install
