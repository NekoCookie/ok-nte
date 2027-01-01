"""[lw] Settle who is on field when more than one team slot shows the on-field ring.

The on-field check scores the pink/yellow ring under each portrait. Live 2026-12-26 (Trackless
Realm, after restarting the half): Blackbird's portrait kept such a ring while Zankou was on
field, the two scores were about equal and the reading flipped between them, so the opening
"switched" to a Zankou who already was on field. The slot number tells them apart: the game
fades it with its dark plate for the character on field and keeps both for the others.

How bright the number is depends on what shows through: live 2027-01-02 00:48:49, in front of a
bright sky and with a red float behind a teammate, it was only 17 darker and the wrong ring won.
Against its plate it always stands out least: 19 of 19 saved shots, by 30 and more.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import cv2
import numpy as np

from src.utils import image_utils as iu

# On-field rings score about 0.14-0.45 on saved shots, other slots mostly below 0.09.
RIVAL_SCORE = 0.10
# Saved shots: on field 12-80, the next one 30-180 above it.
MIN_CONTRAST_GAP = 25


def rival_slots(active_scores: Sequence[float], count: int) -> list[int]:
    """Slots whose ring looks on field; more than one means the ring alone cannot decide."""

    return [i for i, score in enumerate(active_scores[:count]) if score >= RIVAL_SCORE]


def number_contrast(search: np.ndarray, template: np.ndarray) -> float | None:
    """How far the digit's strokes in ``search`` stand out from the plate around them."""

    height, width = template.shape[:2]
    if search is None or search.shape[0] < height or search.shape[1] < width:
        return None
    result = cv2.matchTemplate(
        search, template, cv2.TM_CCOEFF_NORMED, mask=iu.mask_outside_white_rect(template)
    )
    # A faded number can match badly; its best place still shows that nothing stands out there.
    _, _, _, (x, y) = cv2.minMaxLoc(np.nan_to_num(result, nan=0.0, posinf=0.0, neginf=0.0))
    strokes = template.min(axis=2) > 200
    plate = cv2.dilate(strokes.astype(np.uint8), np.ones((3, 3), np.uint8)) == 0
    if not np.any(strokes) or not np.any(plate):
        return None
    digit = search[y : y + height, x : x + width].min(axis=2)
    return float(np.median(digit[strokes])) - float(np.median(digit[plate]))


def faded_slot(slots: Sequence[int], contrast: Callable[[int], float | None]) -> int | None:
    """The slot among ``slots`` whose number clearly stands out least, None when unclear."""

    values = [(value, slot) for slot in slots if (value := contrast(slot)) is not None]
    if len(values) != len(slots) or len(values) < 2:
        return None
    values.sort()
    return values[0][1] if values[1][0] - values[0][0] >= MIN_CONTRAST_GAP else None
