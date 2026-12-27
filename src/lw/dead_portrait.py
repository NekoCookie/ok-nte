"""[lw] Dead teammates read from the team-bar portraits.

User 2026-11-05: a dead teammate's portrait turns grey, or into a lamb when Iroi is in the
team. Before, death was only found by switching to it: a revive (food) prompt where food is
allowed, otherwise 10s of switch-key presses per dead teammate. Measured on 2560x1440
screenshots inside each ``box_char_N``: the grey portrait has 0.01 of its pixels colourful
(saturation > 60) against 0.12 for the palest living one; the lamb template matches its own
portrait 1.00 and the others at most 0.41.

User 2026-11-17: the grey test alone also took a translucent portrait for a dead one. Team
portraits turn see-through at times (often right after an ultimate or entry animation), and
the white-haired ones (Zankou, Sakiri) over a bright scene fell to 0.020-0.049 colourful.
The dead portrait is grey but opaque: Zankou dead (11-05 shot) read 0.001 colourful with
0.025 of its pixels dark (outlines, eyes), while the three translucent ones had no dark
pixel at all and the living ones 0.012-0.57. Grey now needs both: under 0.01 colourful and
dark pixels present. One dead sample (JPEG) so far: re-check on the next real death.
"""

from __future__ import annotations

import os
import time
from functools import cache

import cv2
import numpy as np
from ok import Logger

logger = Logger.get_logger(__name__)

LAMB_TEMPLATE = os.path.join("assets", "lw_dead_portrait", "lamb.png")
REF_WIDTH = 2560
COLOURFUL_SATURATION = 60
GREY_MAX_COLOURFUL = 0.01
DARK_VALUE = 70  # HSV value below this counts as a dark (outline) pixel
GREY_MIN_DARK = 0.005
# Alive again only with clear colour or a lit health arc. A dead portrait turned see-through
# over a sunset read 0.047 (live 2026-12-27 18:23:27), a pale living one over a dark wall 0.049;
# the arc left of the portrait is dark on the first and white on the second.
ALIVE_MIN_COLOURFUL = 0.08
ARC_LEFT, ARC_RIGHT, ARC_TOP, ARC_BOTTOM = -34, -14, 54, 92  # reference pixels from the box corner
ARC_MIN_VALUE = 205  # the arc is the white part of its surroundings
ARC_MIN_SHARE = 0.10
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


def colourful_ratio(frame, box) -> float | None:
    """Share of the portrait's pixels with saturation above ``COLOURFUL_SATURATION``."""

    patch = _crop(frame, box)
    if patch.size == 0:
        return None
    saturation = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[..., 1]
    return float((saturation > COLOURFUL_SATURATION).mean())


def dark_ratio(frame, box) -> float | None:
    """Share of the portrait's pixels darker than ``DARK_VALUE`` (outlines, eyes)."""

    patch = _crop(frame, box)
    if patch.size == 0:
        return None
    value = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[..., 2]
    return float((value < DARK_VALUE).mean())


def lamb_score(frame, box) -> float | None:
    """Best lamb template match around the portrait; None when it cannot be read."""

    template = _lamb_template()
    if template is None:
        return None
    scale = frame.shape[1] / REF_WIDTH
    if abs(scale - 1) > 1e-3:
        template = cv2.resize(template, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    region = _crop(frame, box, pad=round(LAMB_SEARCH_PAD * scale))
    if region.shape[0] < template.shape[0] or region.shape[1] < template.shape[1]:
        return None
    return float(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED).max())


def portrait_grey(frame, box) -> bool:
    """Grey and opaque: no colour left, but its dark outlines still show."""

    ratio = colourful_ratio(frame, box)
    if ratio is None or ratio >= GREY_MAX_COLOURFUL:
        return False
    dark = dark_ratio(frame, box)
    return dark is not None and dark >= GREY_MIN_DARK


def portrait_lamb(frame, box) -> bool:
    score = lamb_score(frame, box)
    return score is not None and score >= LAMB_MIN_MATCH


def portrait_dead(frame, box) -> bool:
    return portrait_grey(frame, box) or portrait_lamb(frame, box)


def health_arc_lit(frame, box) -> bool:
    """White pixels where the health arc runs, left of the portrait."""

    scale = frame.shape[1] / REF_WIDTH
    x, y = int(box.x), int(box.y)
    patch = frame[
        y + round(ARC_TOP * scale) : y + round(ARC_BOTTOM * scale),
        max(0, x + round(ARC_LEFT * scale)) : max(0, x + round(ARC_RIGHT * scale)),
        :3,
    ]
    return patch.size > 0 and float((patch.min(axis=2) >= ARC_MIN_VALUE).mean()) >= ARC_MIN_SHARE


def portrait_alive(frame, box) -> bool:
    """Clearly in colour, or pale with health left."""

    ratio = colourful_ratio(frame, box)
    if ratio is None or portrait_lamb(frame, box):
        return False
    return ratio >= ALIVE_MIN_COLOURFUL or health_arc_lit(frame, box)


# ---------- Temporary diagnostic (user 2026-11-17) ----------
# Live: Zankou was marked dead around nearly every Blackbird Q1 and came back once her Witch
# turn ended, so the overlap lost its partner. The log alone cannot tell what greyed the
# portrait: each mark and unmark saves the confirming frame and logs every slot's reading.
# Cause found (translucent portraits, see the module notes); kept until a real death has
# confirmed the opaque-grey thresholds, then remove.

DIAG_DIR = os.path.join("logs", "dead_portrait_diag")
DIAG_MAX_FILES = 60
DIAG_KEEP_FILES = 200
_diag_saved = 0


def describe_slots(frame, boxes) -> str:
    """Every slot's colourful share, dark share and lamb match, e.g. ``1=0.31/0.05/0.12``."""

    def fmt(value):
        return "na" if value is None else f"{value:.3f}"

    return " ".join(
        f"{slot}={fmt(colourful_ratio(frame, box))}/{fmt(dark_ratio(frame, box))}"
        f"/{fmt(lamb_score(frame, box))}"
        for slot, box in boxes
    )


def save_diag_frame(frame, label: str) -> str | None:
    """Write the frame under ``DIAG_DIR`` (capped per run); return the file name."""

    global _diag_saved
    if _diag_saved >= DIAG_MAX_FILES or not isinstance(frame, np.ndarray):
        return None
    if _diag_saved == 0:
        from src.lw.diag_retention import prune_files

        prune_files(DIAG_DIR, keep=DIAG_KEEP_FILES)  # [lw] 跨启动累加, 只留最新一批
    _diag_saved += 1
    now = time.time()  # wall clock: file name timestamp
    stamp = time.strftime("%H-%M-%S", time.localtime(now)) + f".{int(now % 1 * 1000):03d}"
    name = f"{_diag_saved:03d}_{stamp}_{label}.png"
    try:
        os.makedirs(DIAG_DIR, exist_ok=True)
        ok, buffer = cv2.imencode(".png", frame)
        if not ok:
            return None
        buffer.tofile(os.path.join(DIAG_DIR, name))
    except OSError as error:
        logger.warning(f"dead portrait diag frame not saved: {error}")
        return None
    return name
