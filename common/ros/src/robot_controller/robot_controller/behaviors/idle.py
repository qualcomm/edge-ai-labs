# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

from ..behavior import Behavior


class IdleBehavior(Behavior):
    """Does nothing: no subscriptions, no /cmd_vel. The robot waits for a mode
    switch (e.g. from an MCP tool call). Switching into idle stops the robot via
    ModeManager's one neutral Twist on deactivating the previous mode."""

    name = "idle"

    def activate(self):
        self.node.get_logger().info("Idle behavior activated")

    def deactivate(self):
        self.node.get_logger().info("Idle behavior deactivated")
