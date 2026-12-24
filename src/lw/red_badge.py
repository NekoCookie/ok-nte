"""The game's "something to collect" badge: a red disc with a white exclamation mark."""

from __future__ import annotations

import cv2
import numpy as np

# Median of the disc on six badges over different backgrounds: BGR (27, 23, 219).
RED_BGR = (27, 23, 219)
RED_TOLERANCE = 45
# Disc diameter at 1440p is 29; pages may draw it a little smaller or larger.
DIAMETER_PX = (16, 44)
ASPECT = (0.8, 1.25)
RED_FILL = (0.40, 0.80)
WHITE_LEVEL = 200
WHITE_FILL = (0.04, 0.30)


def has_red_badge(frame, box) -> bool:
    """Whether a badge lies inside box (x0, y0, x1, y1), given as frame ratios."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3:
        return False
    height, width = frame.shape[:2]
    x0, x1 = (int(min(max(v, 0), 1) * width) for v in (box[0], box[2]))
    y0, y1 = (int(min(max(v, 0), 1) * height) for v in (box[1], box[3]))
    patch = np.ascontiguousarray(frame[y0:y1, x0:x1, :3])
    if patch.size == 0:
        return False
    lower = np.array([max(0, c - RED_TOLERANCE) for c in RED_BGR], dtype=np.uint8)
    upper = np.array([min(255, c + RED_TOLERANCE) for c in RED_BGR], dtype=np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(
        cv2.inRange(patch, lower, upper), connectivity=8
    )
    low, high = (v * height / 1440 for v in DIAMETER_PX)
    for x, y, w, h, area in stats[1:count]:
        if not (low <= w <= high and low <= h <= high and ASPECT[0] <= w / h <= ASPECT[1]):
            continue
        if not RED_FILL[0] <= area / (w * h) <= RED_FILL[1]:
            continue
        white = (patch[y : y + h, x : x + w].min(axis=2) >= WHITE_LEVEL).mean()
        if WHITE_FILL[0] <= white <= WHITE_FILL[1]:
            return True
    return False
