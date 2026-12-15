---
name: common-ros
description: Build or check the shared ROS 2 Jazzy underlay in common/ros from a prepared repository Python environment.
---
<!--
Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
SPDX-License-Identifier: BSD-3-Clause
Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the conditions in LICENSE.txt are met
-->

# Shared ROS workspace

Work from the repository root with ROS Jazzy and the repository `.venv`
prepared by the caller. Limit exploration to `common/ros/` and the checkout
environment the [build script](../../../common/ros/build.sh) uses.

## Fresh setup

```bash
./common/ros/build.sh
```

For an existing installation, skip the build. When using the underlay alone,
source its generated `install/setup.bash`. A consuming overlay can source the
underlay through its existing setup chain.

## Verification

With the workspace sourced, use `ros2 pkg prefix` for `object_detector` and
`robot_controller`. Both must resolve inside this checkout. When called by a
composing skill, run these checks at the point it specifies.
