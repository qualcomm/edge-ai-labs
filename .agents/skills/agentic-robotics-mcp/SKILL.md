---
name: agentic-robotics-mcp
description: Coordinate VENTUNO Q environment setup, shared ROS and PuppyPi startup, and detector-only verification for the MCP solution. Use for fresh setup, startup instructions, or readiness checks through the detector checkpoint.
---
<!--
Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
SPDX-License-Identifier: BSD-3-Clause
Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the conditions in LICENSE.txt are met
-->

# Agentic Robotics MCP startup

Work from this repository's root. Keep legacy checkouts read-only. Limit
exploration to `solutions/agentic_robotics_mcp/` and the component skills and
resources explicitly linked below. For an instructions-only request, assemble
the existing commands in order without executing them.

## Choose the necessary path

Use the three component skills in this order:

1. [VENTUNO Q](../ventuno-q/SKILL.md): confirm prerequisites, then follow its
   fresh setup or existing environment activation.
2. [Shared ROS](../common-ros/SKILL.md): run its underlay build for fresh
   setup only.
3. [PuppyPi](../puppypi/SKILL.md): build the overlay for fresh setup, then
   source it. For an existing installation, source it after platform activation
   in each fresh terminal.

Activation does not create an environment or build ROS packages. Do not
reinstall or rebuild a verified installation merely to activate it, reuse
another checkout's environment, or delete an existing environment for a
fresh test. Report missing prerequisites.

## Verify and stop

After sourcing the PuppyPi overlay, perform the VENTUNO Q environment checks,
the shared ROS package checks, and the PuppyPi package check, in that order.
Check model and runner paths through the platform skill before loading models.

If detector-only hardware validation is requested, follow the PuppyPi
detector-only procedure and stop at its user confirmation checkpoint. Report
verified steps, remaining prerequisites, and the next checkpoint briefly.

For failed checks only, use the relevant component troubleshooting reference
or the [combined environment and overlay checks](references/troubleshooting.md).
