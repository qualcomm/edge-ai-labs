---
name: ventuno-q
description: Identify and prepare a VENTUNO Q, set up or activate its Python and ROS Jazzy environment, and verify the interpreter and inference runtime.
---
<!--
Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
SPDX-License-Identifier: BSD-3-Clause
Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the conditions in LICENSE.txt are met
-->

# VENTUNO Q environment

Work from the repository root. Limit exploration to `platforms/ventuno_q/`
and this checkout's `.venv`. Follow the instructions in this skill directly.
Do not read the [platform README](../../../platforms/ventuno_q/README.md)
unless additional information is required to complete the requested task or
troubleshoot a failure.

Confirm board access, VENTUNO Q, Python 3.12, and ROS Jazzy availability when
not already known. On the board, `arduino,monza` in
`/sys/firmware/devicetree/base/compatible` identifies VENTUNO Q. Report missing
prerequisites. This workflow does not install ROS or flash firmware.

## Fresh setup

Install dependencies using `platforms/ventuno_q/requirements.txt`. Do not
inspect individual dependency definitions unless troubleshooting a
dependency-related issue.

```bash
source /opt/ros/jazzy/setup.bash
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -r platforms/ventuno_q/requirements.txt
```

## Existing installation

In each fresh terminal:

```bash
source /opt/ros/jazzy/setup.bash
source .venv/bin/activate
```

Do not reinstall to activate a verified environment, silently reuse another
checkout's environment, or delete an existing environment for a fresh test.

## Verification

Check that `sys.executable` and `ventuno_inference.__file__` refer to this
checkout. When called by a composing skill, run these checks at the point it
specifies. Before loading models, check model and runner paths. Use
[troubleshooting](references/troubleshooting.md) only for failed checks.
