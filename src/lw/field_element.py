"""[lw] The element of the character on field, from the icon left of the level number.

User 2026-12-26: this icon (bottom of the screen, left of "80") always belongs to the character
on field, while a teammate's portrait may keep an on-field ring and the sky behind the team bar
may look like one. Checked on 45 saved shots with an icon (levels 1-100, the icon sits 30px
further left at level 100): all read right, scores 0.85+; 11 screens without it stayed below 0.69.
"""

from __future__ import annotations

import cv2
import numpy as np

from src.char.BaseChar import Element
from src.utils.game_templates import ESPER_ICON

# Search area on 2560x1440: x, y, width, height.
ICON_AREA = (908, 1312, 108, 76)
ICON_SCALE = 42 / 440  # on-screen size at 1440 against the source PNG
SOURCE_SCALE = 0.5  # ESPER_ICON hands the template over at this scale
MIN_SCORE = 0.77
MIN_LEAD = 0.08
ELEMENTS = tuple(element for element in Element if element is not Element.DEFAULT)


def _prepare(image: np.ndarray, _mask: np.ndarray | None, height_ratio: float):
    scale = ICON_SCALE / SOURCE_SCALE  # ``image`` already follows the screen height
    icon = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    opaque = (icon[:, :, 3] > 200).astype(np.float32)
    return icon[:, :, :3].astype(np.float32), opaque


def read_field_element(area: np.ndarray | None, screen_height: int) -> Element | None:
    """The element shown in ``area`` (the ``ICON_AREA`` crop), None when it is not clear."""

    if area is None or area.size == 0:
        return None
    image = area[:, :, :3].astype(np.float32)
    scores = []
    for element in ELEMENTS:
        template = ESPER_ICON.get_template(element.value, screen_height, prepare=_prepare)
        if template is None:
            return None
        icon, opaque = template
        pixels = float(opaque.sum()) * 3
        if pixels <= 0 or icon.shape[0] > image.shape[0] or icon.shape[1] > image.shape[1]:
            return None
        diff = cv2.matchTemplate(image, icon, cv2.TM_SQDIFF, mask=cv2.merge([opaque] * 3))
        scores.append((1 - float(np.sqrt(max(float(diff.min()), 0.0) / pixels)) / 128, element))
    scores.sort(key=lambda item: item[0], reverse=True)
    if scores[0][0] < MIN_SCORE or scores[0][0] - scores[1][0] < MIN_LEAD:
        return None
    return scores[0][1]
