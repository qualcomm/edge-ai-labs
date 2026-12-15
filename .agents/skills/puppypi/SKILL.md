---
name: puppypi
description: Configure PuppyPi connectivity, build or activate its ROS 2 overlay, and verify detector-only startup without starting the driver.
---
<!--
Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
SPDX-License-Identifier: BSD-3-Clause
Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the conditions in LICENSE.txt are met
-->

# PuppyPi ROS 2 startup

Work from the repository root. Limit exploration to
`applications/robotics/puppypi/` and the explicitly linked dependencies.
Use the [VENTUNO Q environment](../ventuno-q/SKILL.md) and
[shared ROS underlay](../common-ros/SKILL.md) as prerequisites.

For connectivity issues, check `rosbridge_host` and `camera_source` in
[`puppypi.yaml`](../../../applications/robotics/puppypi/ros/src/puppypi_driver/config/puppypi.yaml).
Do not provision the Pi as part of this workflow. Pi deployment and ROS stack
switching require a separate user checkpoint.

## Fresh setup

After the shared underlay build, use the
[PuppyPi build script](../../../applications/robotics/puppypi/ros/build.sh):

```bash
./applications/robotics/puppypi/ros/build.sh
```

## Activate the overlay

After building, or for an existing installation after activating the platform
environment in each fresh terminal:

```bash
source applications/robotics/puppypi/ros/install/setup.bash
```

Do not rebuild a verified installation merely to activate it.

## Verify and stop

Use `ros2 pkg prefix` for `puppypi_driver`. It must resolve inside this
checkout. When called by a composing skill, run this check at the point it
specifies.

When detector-only hardware validation is requested, with the driver stopped
and model and runner paths checked through the platform skill:

```bash
ros2 run object_detector object_detector --ros-args \
  --params-file applications/robotics/puppypi/ros/src/puppypi_driver/config/puppypi.yaml \
  -p debug_stream_port:=8090
```

Ask the user to confirm the camera/depth view at `http://<ventuno-ip>:8090/`,
freshness, and inference timing. Stop at this checkpoint. Do not start the
controller, driver, follow launch, or any pose/motion service. The live driver's
startup `go_home` moves the robot.

Use [troubleshooting](references/troubleshooting.md) only for failed checks.
