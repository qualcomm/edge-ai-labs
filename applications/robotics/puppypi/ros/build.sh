#!/usr/bin/env bash
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

# Build the PuppyPi (overlay) ROS workspace on top of the common/ros underlay.
# Sourcing the underlay here bakes the chain into install/setup.bash, so at
# runtime sourcing this overlay alone also brings in the underlay.
set -e
cd "$(dirname "$0")"
source /opt/ros/jazzy/setup.bash
source ../../../../.venv/bin/activate
source ../../../../common/ros/install/setup.bash
python /usr/bin/colcon build --symlink-install
