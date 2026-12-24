"""The green door icon over the station attendant (轨外之境).

It appears once a stage is won and stays until the player leaves. Out of view it slides to
the screen edge with a small white triangle beside it; far away it is all there is to see,
since the attendant's name only fades in up close. The icon shrinks with distance, so it is
found by its fixed green and its two nested arches, not by a fixed-size template.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

DOOR_HSV_LOW = (70, 200, 170)
DOOR_HSV_HIGH = (86, 255, 255)
# Outer arch height in pixels at 1440p: 45 up close, 30 at 36 m.
ARCH_HEIGHT_PX = (22, 60)
ARCH_ASPECT = (0.62, 0.92)
INNER_RATIO = (0.55, 0.88)
# The minimap in the top left corner draws icons of its own.
MINIMAP = (0.16, 0.28)
WHITE_LEVEL = 225
# Triangle distance from the icon center, and its area, in icon heights.
TRIANGLE_DISTANCE = (0.6, 1.15)
TRIANGLE_AREA = (0.03, 0.16)
# The triangle points outward, so it lies on the ray from the screen center.
TRIANGLE_MAX_SKEW = 35


@dataclass(frozen=True)
class DoorMarker:
    x: int
    y: int
    width: int
    height: int
    direction: float | None = None
    """Where to turn, in screen degrees (0 right, 90 down); None while the door is in view."""
    name: str = "station_door"

    def center(self):
        return self.x + self.width / 2, self.y + self.height / 2


def _direction(frame, x, y, w, h) -> float | None:
    cx, cy = x + w / 2, y + h / 2
    reach = int(h * TRIANGLE_DISTANCE[1]) + 2
    x0, y0 = max(0, int(cx) - reach), max(0, int(cy) - reach)
    patch = frame[y0 : int(cy) + reach + 1, x0 : int(cx) + reach + 1, :3]
    white = (patch.min(axis=2) >= WHITE_LEVEL).astype(np.uint8)
    outward = math.degrees(math.atan2(cy - frame.shape[0] / 2, cx - frame.shape[1] / 2))
    count, _, stats, centroids = cv2.connectedComponentsWithStats(white, connectivity=8)
    for label in range(1, count):
        dx, dy = centroids[label][0] + x0 - cx, centroids[label][1] + y0 - cy
        area = stats[label, cv2.CC_STAT_AREA] / (h * h)
        if not TRIANGLE_AREA[0] <= area <= TRIANGLE_AREA[1]:
            continue
        if not TRIANGLE_DISTANCE[0] <= math.hypot(dx, dy) / h <= TRIANGLE_DISTANCE[1]:
            continue
        angle = math.degrees(math.atan2(dy, dx))
        if abs((angle - outward + 180) % 360 - 180) <= TRIANGLE_MAX_SKEW:
            return angle % 360
    return None


def find_door_marker(frame) -> DoorMarker | None:
    if not isinstance(frame, np.ndarray) or frame.ndim != 3:
        return None
    height, width = frame.shape[:2]
    hsv = cv2.cvtColor(np.ascontiguousarray(frame[..., :3]), cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, DOOR_HSV_LOW, DOOR_HSV_HIGH)
    mask[: int(height * MINIMAP[1]), : int(width * MINIMAP[0])] = 0
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    blobs = [tuple(int(v) for v in stats[label][:4]) for label in range(1, count)]
    low, high = (v * height / 1440 for v in ARCH_HEIGHT_PX)
    best = None
    for x, y, w, h in blobs:
        if not (low <= h <= high and ARCH_ASPECT[0] <= w / h <= ARCH_ASPECT[1]):
            continue
        nested = any(
            x < ix and y < iy and ix + iw < x + w and iy + ih < y + h
            and INNER_RATIO[0] <= ih / h <= INNER_RATIO[1]
            and abs(ix + iw / 2 - x - w / 2) <= w * 0.12
            for ix, iy, iw, ih in blobs
        )
        if nested and (best is None or h > best[3]):
            best = (x, y, w, h)
    return DoorMarker(*best, direction=_direction(frame, *best)) if best else None
