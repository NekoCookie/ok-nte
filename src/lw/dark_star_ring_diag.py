"""[lw] Temporary diagnostic: Blackbird's ring read late after her E (user 2026-11-17).

Live 11-17 01:38:55: after an E (her Witch form had run out off field, the E needed its
input retry) the Dark Star route waited 1.81s for her full ring, against 0.18-0.39s the four
other times. E fills the ring at once (user), so either the E did not go out while its icon
read spent, or the ring was full and read not full. Once the wait passes ``START_AFTER``,
every ``INTERVAL`` the bottom HUD strip (ring icon, E and Q icons) is saved and the E and
ring readings are logged. Remove once the cause is found.
"""

from __future__ import annotations

import os
import time

import cv2
import numpy as np
from ok import Logger
from src.utils import clock

logger = Logger.get_logger(__name__)

DIAG_DIR = os.path.join("logs", "dark_star_ring_diag")
DIAG_MAX_FILES = 80
DIAG_KEEP_FILES = 200
START_AFTER = 0.5
INTERVAL = 0.2
STRIP_TOP = 1200 / 1440  # bottom HUD strip: ring icon, health bar, E and Q icons

_saved = 0


def save_strip(frame, label: str) -> str | None:
    """Write the frame's bottom HUD strip under ``DIAG_DIR`` (capped per run)."""

    global _saved
    if _saved >= DIAG_MAX_FILES or not isinstance(frame, np.ndarray):
        return None
    if _saved == 0:
        from src.lw.diag_retention import prune_files

        prune_files(DIAG_DIR, keep=DIAG_KEEP_FILES)  # [lw] 跨启动累加, 只留最新一批
    _saved += 1
    now = time.time()  # wall clock: file name timestamp
    stamp = time.strftime("%H-%M-%S", time.localtime(now)) + f".{int(now % 1 * 1000):03d}"
    name = f"{_saved:03d}_{stamp}_{label}.png"
    strip = frame[int(frame.shape[0] * STRIP_TOP):]
    try:
        os.makedirs(DIAG_DIR, exist_ok=True)
        ok, buffer = cv2.imencode(".png", strip)
        if not ok:
            return None
        buffer.tofile(os.path.join(DIAG_DIR, name))
    except OSError as error:
        logger.warning(f"dark star ring diag strip not saved: {error}")
        return None
    return name


class RingWaitDiag:
    """One Dark Star route wait: records once it has gone on for ``START_AFTER``."""

    def __init__(self, char):
        self.char = char
        self.start = clock.now()
        self.next_capture = self.start + START_AFTER

    def tick(self, ring_full: bool) -> None:
        now = clock.now()
        if now < self.next_capture:
            return
        self.next_capture = now + INTERVAL
        char = self.char
        task = char.task
        last_skill = getattr(char, "last_skill_time", 0) or 0
        since_e = f"{now - last_skill:.2f}s" if last_skill > 0 else "none"
        try:
            skill_ready = bool(char.skill_available())
        except (AttributeError, RuntimeError, TypeError) as error:
            skill_ready = f"unread ({error})"
        ocr = getattr(task, "skill_ocr_raw", None)
        try:
            skill_cd = ocr(char.index) if callable(ocr) else "na"
        except (AttributeError, RuntimeError, TypeError, KeyError) as error:
            skill_cd = f"unread ({error})"
        saved = save_strip(getattr(task, "frame", None), f"wait{now - self.start:.1f}s")
        char.logger.info(
            f"dark star ring diag: waited {now - self.start:.2f}s, ring full {ring_full}, "
            f"since E {since_e}, E ready {skill_ready}, E cd ocr {skill_cd}, "
            f"strip {saved or 'not saved'}"
        )
