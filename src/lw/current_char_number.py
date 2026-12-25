"""[lw] Settle who is on field when more than one team slot shows the on-field ring.

The on-field check scores the pink/yellow ring under each portrait. Live 2026-12-26 (Trackless
Realm, after restarting the half): Blackbird's portrait kept such a ring while Zankou was on
field, the two scores were about equal and the reading flipped between them, so the opening
"switched" to a Zankou who already was on field. The slot number tells them apart: the game
dims it for the character on field and keeps it white for the others.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import cv2
import numpy as np

from src.utils import image_utils as iu

# On-field rings score about 0.14-0.45 on saved shots, other slots mostly below 0.09.
RIVAL_SCORE = 0.10
MATCH_THRESHOLD = 0.7  # the threshold the slot numbers are found with
# Saved shots: a real on-field number was darker by 30-130; gaps up to 18 were noise.
MIN_BRIGHTNESS_GAP = 25


def rival_slots(active_scores: Sequence[float], count: int) -> list[int]:
    """Slots whose ring looks on field; more than one means the ring alone cannot decide."""

    return [i for i, score in enumerate(active_scores[:count]) if score >= RIVAL_SCORE]


def number_brightness(search: np.ndarray, template: np.ndarray) -> float | None:
    """Brightness of the digit's white strokes in ``search``, None when it is not found."""

    height, width = template.shape[:2]
    if search is None or search.shape[0] < height or search.shape[1] < width:
        return None
    result = cv2.matchTemplate(
        search, template, cv2.TM_CCOEFF_NORMED, mask=iu.mask_outside_white_rect(template)
    )
    result = np.nan_to_num(result, nan=0.0, posinf=0.0, neginf=0.0)
    _, score, _, (x, y) = cv2.minMaxLoc(result)
    strokes = template.min(axis=2) > 200
    if score < MATCH_THRESHOLD or not np.any(strokes):
        return None
    return float(np.median(search[y : y + height, x : x + width].min(axis=2)[strokes]))


def dimmest_slot(slots: Sequence[int], brightness: Callable[[int], float | None]) -> int | None:
    """The slot among ``slots`` whose number is clearly the dimmest, None when unclear."""

    values = [(value, slot) for slot in slots if (value := brightness(slot)) is not None]
    if len(values) != len(slots) or len(values) < 2:
        return None
    values.sort()
    return values[0][1] if values[1][0] - values[0][0] >= MIN_BRIGHTNESS_GAP else None
