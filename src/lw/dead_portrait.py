"""[lw] Dead teammates read from the team-bar portraits.

User 2026-11-05: a dead teammate's portrait turns grey, or into a lamb when Iroi is in the
team. Before, death was only found by switching to it: a revive (food) prompt where food is
allowed, otherwise 10s of switch-key presses per dead teammate. Measured on 2560x1440
screenshots inside each ``box_char_N``: the grey portrait has 0.01 of its pixels colourful
(saturation > 60) against 0.12 for the palest living one; the lamb template matches its own
portrait 1.00 and the others at most 0.41.
"""

from __future__ import annotations

import os
from functools import cache

import cv2
import numpy as np

LAMB_TEMPLATE = os.path.join("assets", "lw_dead_portrait", "lamb.png")
REF_WIDTH = 2560
COLOURFUL_SATURATION = 60
GREY_MAX_COLOURFUL = 0.05
LAMB_MIN_MATCH = 0.7
LAMB_SEARCH_PAD = 15  # reference pixels around the portrait box
CONFIRM_FRAMES = 3


@cache
def _lamb_template() -> np.ndarray | None:
    return cv2.imread(LAMB_TEMPLATE, cv2.IMREAD_COLOR)


def _crop(frame, box, pad=0):
    height, width = frame.shape[:2]
    x1, y1 = max(0, int(box.x) - pad), max(0, int(box.y) - pad)
    x2 = min(width, int(box.x + box.width) + pad)
    y2 = min(height, int(box.y + box.height) + pad)
    return frame[y1:y2, x1:x2]


def portrait_grey(frame, box) -> bool:
    patch = _crop(frame, box)
    if patch.size == 0:
        return False
    saturation = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[..., 1]
    return float((saturation > COLOURFUL_SATURATION).mean()) < GREY_MAX_COLOURFUL


def portrait_lamb(frame, box) -> bool:
    template = _lamb_template()
    if template is None:
        return False
    scale = frame.shape[1] / REF_WIDTH
    if abs(scale - 1) > 1e-3:
        template = cv2.resize(template, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    region = _crop(frame, box, pad=round(LAMB_SEARCH_PAD * scale))
    if region.shape[0] < template.shape[0] or region.shape[1] < template.shape[1]:
        return False
    return float(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED).max()) >= LAMB_MIN_MATCH


def portrait_dead(frame, box) -> bool:
    return portrait_grey(frame, box) or portrait_lamb(frame, box)
