# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

from abc import ABC, abstractmethod


class Behavior(ABC):

    name = None

    def __init__(self, node, cmd_vel_publisher):
        self.node = node
        self.cmd_vel_publisher = cmd_vel_publisher

    @abstractmethod
    def activate(self):
        ...

    @abstractmethod
    def deactivate(self):
        ...
