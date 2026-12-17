"""Off-screen enemy markers: the pink skull icons with a small arrow beside them.

The game shows one skull per enemy that is out of view while a fight goes on; they vanish
once every enemy is dead (user, 2026-12-17). A skull is an outer ring with a concentric
filled disc, both in one fixed pink. Its size shrinks with distance, so recognition uses
the color and the ring/disc proportion, never a fixed-size template.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

MARKER_BGR = (206, 198, 255)
COLOR_TOLERANCE = 40
# Inner disc diameter range in pixels at 1440p (ring ~37, disc ~25 up close); scaled with
# the frame height. Far skulls shrink, and their thin ring then breaks into pieces, so the
# filled disc is the anchor and the ring is only checked as pink pixels around it.
DISC_MIN_PX = 9
DISC_MAX_PX = 60
DISC_MIN_FILL = 0.45
SQUARE_ASPECT = (0.75, 1.33)
RING_BAND = (1.15, 1.75)
"""Band around the disc, in disc radii, where the outer ring lies (ring/disc ~1.47)."""
RING_MIN_COVER = 0.12
# Arrow blob: area relative to the disc, distance from the center in disc widths.
ARROW_AREA_RATIO = (0.08, 0.6)
ARROW_DISTANCE = (1.2, 3.2)


@dataclass(frozen=True)
class OffscreenMarker:
    x: float
    y: float
    size: float
    """Inner disc width in pixels; larger means a nearer enemy."""
    direction: float | None
    """Arrow direction in screen degrees: 0 right, 90 down, 180 left, 270 up."""


def _ring_cover(mask, cx: float, cy: float, radius: float) -> float:
    reach = int(math.ceil(radius * RING_BAND[1])) + 1
    x0, y0 = max(0, int(cx) - reach), max(0, int(cy) - reach)
    patch = mask[y0 : int(cy) + reach + 1, x0 : int(cx) + reach + 1]
    if patch.size == 0:
        return 0.0
    ys, xs = np.ogrid[: patch.shape[0], : patch.shape[1]]
    dist = np.hypot(xs + x0 - cx, ys + y0 - cy)
    band = (dist >= radius * RING_BAND[0]) & (dist <= radius * RING_BAND[1])
    total = int(band.sum())
    return float(patch[band].sum()) / total if total else 0.0


def find_offscreen_markers(frame) -> list[OffscreenMarker]:
    """Skull markers in the frame, largest (nearest enemy) first."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3:
        return []
    lower = np.array([max(0, c - COLOR_TOLERANCE) for c in MARKER_BGR], dtype=np.uint8)
    upper = np.array([min(255, c + COLOR_TOLERANCE) for c in MARKER_BGR], dtype=np.uint8)
    mask = (cv2.inRange(np.ascontiguousarray(frame[..., :3]), lower, upper) > 0).astype(np.uint8)
    count, _, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    scale = frame.shape[0] / 1440
    min_disc, max_disc = DISC_MIN_PX * scale, DISC_MAX_PX * scale

    blobs = [
        (label, *(int(v) for v in stats[label]), centroids[label]) for label in range(1, count)
    ]
    discs = []
    for label, x, y, w, h, area, _ in blobs:
        if not (
            min_disc <= w <= max_disc and SQUARE_ASPECT[0] <= w / max(h, 1) <= SQUARE_ASPECT[1]
        ):
            continue
        if area / max(w * h, 1) < DISC_MIN_FILL:
            continue
        cx, cy, radius = x + w / 2, y + h / 2, (w + h) / 4
        if _ring_cover(mask, cx, cy, radius) >= RING_MIN_COVER:
            discs.append((label, cx, cy, float(w), area))

    markers = []
    disc_labels = {d[0] for d in discs}
    used = set()
    for label, cx, cy, width, area in sorted(discs, key=lambda d: -d[3]):
        arrows = []
        for other, _, _, _, _, other_area, center in blobs:
            if other in disc_labels or other in used:
                continue
            distance = math.hypot(center[0] - cx, center[1] - cy)
            if (
                ARROW_AREA_RATIO[0] <= other_area / max(area, 1) <= ARROW_AREA_RATIO[1]
                and ARROW_DISTANCE[0] * width <= distance <= ARROW_DISTANCE[1] * width
            ):
                arrows.append((distance, other, center))
        direction = None
        if arrows:
            _, other, center = min(arrows, key=lambda item: item[0])
            used.add(other)
            direction = math.degrees(math.atan2(center[1] - cy, center[0] - cx)) % 360
        markers.append(OffscreenMarker(cx, cy, width, direction))
    return markers


def nearest_direction(markers: list[OffscreenMarker]) -> float | None:
    """Arrow direction of the largest marker that has one."""
    for marker in markers:
        if marker.direction is not None:
            return marker.direction
    return None
