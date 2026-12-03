# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the conditions in LICENSE.txt are met

"""Person-target geometry, kept free of ROS/torch imports so it tests cheaply."""


def boxes_touch(a, b, gap):
    """True if boxes (x0, y0, x1, y1) overlap or are within `gap` pixels."""
    return (b[0] <= a[2] + gap and b[2] >= a[0] - gap
            and b[1] <= a[3] + gap and b[3] >= a[1] - gap)


def merge_touching_boxes(seed, others, gap):
    """Union `seed` with every box in `others` that touches it, directly or
    through another merged box. Up close, a low camera often sees each leg
    as its own "person"; merging gives one stable box per person. Boxes
    farther than `gap` away (another person) stay out. gap < 0 disables."""
    merged = tuple(seed)
    if gap < 0:
        return merged

    remaining = [tuple(box) for box in others]
    changed = True
    while changed:
        changed = False
        for box in list(remaining):
            if boxes_touch(merged, box, gap):
                merged = (min(merged[0], box[0]), min(merged[1], box[1]),
                          max(merged[2], box[2]), max(merged[3], box[3]))
                remaining.remove(box)
                changed = True
    return merged


def target_from_box(box, image_width, image_height):
    """(target_x, area_fraction) for a box in pixels."""
    x0, y0, x1, y1 = box
    target_x = (x0 + x1) / 2.0 / image_width
    area_fraction = (x1 - x0) * (y1 - y0) / (image_width * image_height)
    return target_x, area_fraction


def obstacle_area(boxes, image_width, image_height, center_band):
    """Largest area fraction among boxes (any class) that overlap the
    horizontal center band, i.e. what is in front of the camera. center_band
    is the band's width as a fraction of the frame. 0.0 when none do."""
    left = (1.0 - center_band) / 2.0 * image_width
    right = (1.0 + center_band) / 2.0 * image_width
    largest = 0.0
    for x0, y0, x1, y1 in boxes:
        if x1 > left and x0 < right:
            largest = max(largest, (x1 - x0) * (y1 - y0) / (image_width * image_height))
    return largest
