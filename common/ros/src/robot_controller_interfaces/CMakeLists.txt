# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

cmake_minimum_required(VERSION 3.8)
project(robot_controller_interfaces)

find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "srv/SwitchMode.srv"
  "srv/GetMode.srv"
  "srv/Turn.srv"
  "srv/Walk.srv"
  "srv/Describe.srv"
)

ament_package()
