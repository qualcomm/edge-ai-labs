# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

import os

import numpy as np
import pytest

from ventuno_inference.depth_anything import (
    OUTPUT_HW,
    center_depth_ratio,
    person_depth_ratio,
    resolve_depth_pte_path,
)

FRAME_W, FRAME_H = 640, 480


def test_uniform_map_is_ratio_one():
    depth = np.full(OUTPUT_HW, 2.0, dtype=np.float32)
    assert person_depth_ratio(depth, (100, 100, 300, 400), FRAME_W, FRAME_H) == pytest.approx(1.0)


def test_near_box_is_above_one():
    # Inverse depth: the person (bigger values) is nearer than the scene.
    depth = np.full(OUTPUT_HW, 1.0, dtype=np.float32)
    depth[:, :126] = 4.0  # left half of the map
    ratio = person_depth_ratio(depth, (0, 0, 320, 480), FRAME_W, FRAME_H)
    assert ratio > 1.0


def test_box_scales_per_axis_to_the_map():
    # Frame right half -> map columns 126..252 only.
    depth = np.full(OUTPUT_HW, 1.0, dtype=np.float32)
    depth[:, 126:] = 3.0
    ratio_right = person_depth_ratio(depth, (320, 0, 640, 480), FRAME_W, FRAME_H)
    ratio_left = person_depth_ratio(depth, (0, 0, 320, 480), FRAME_W, FRAME_H)
    assert ratio_right > 1.0
    assert ratio_left < ratio_right


def test_box_outside_frame_is_none():
    depth = np.ones(OUTPUT_HW, dtype=np.float32)
    assert person_depth_ratio(depth, (700, 500, 800, 600), FRAME_W, FRAME_H) is None


def test_resolves_repo_model():
    path = resolve_depth_pte_path()
    assert os.path.basename(path).startswith("depthanything_v2_")
    assert os.path.isfile(path)


def test_missing_model_dir_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        resolve_depth_pte_path(models_dir=str(tmp_path))


def test_center_depth_uniform_is_one():
    assert center_depth_ratio(np.full(OUTPUT_HW, 2.0, dtype=np.float32)) == pytest.approx(1.0)


def test_near_object_in_center_is_above_one():
    depth = np.full(OUTPUT_HW, 1.0, dtype=np.float32)
    depth[63:189, 84:168] = 4.0  # the center window
    assert center_depth_ratio(depth) == pytest.approx(4.0)


def test_near_object_at_the_side_is_below_one():
    depth = np.full(OUTPUT_HW, 1.0, dtype=np.float32)
    depth[:, :126] = 4.0  # left half nearer; center stays far
    assert center_depth_ratio(depth) < 1.0
