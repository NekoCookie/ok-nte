"""[lw] Nitsa's resource display above her health bar, read from the screen.

It shows only while she is on field: the thought bar (0..100), three flames above it (one per
layer of condensed emotion), burning ends once the bar is full or she is in Hyperempathy, and
the heart on the right that lights with the first layer of renewed resolve. Checked against
battle reports on 2026-12-27: her E fills 87 px of the bar for its 30 points.
"""

from dataclasses import dataclass

import numpy as np

# Pixels at 2560x1440.
WIDTH, HEIGHT = 2560, 1440
BAR_ROWS = (1282, 1287)
BAR_ZERO, BAR_POINT = 1122, 2.9  # the wings cover the first 13 and the last 4 points
BAR_SPAN = (1160, 1400)
FLAMES = ((1227, 1243), (1272, 1288), (1317, 1333))
FLAME_ROWS = (1244, 1260)
WING = (1125, 1143, 1284, 1294)
HEART = (1490, 1515, 1269, 1294)
LIT = 90  # darkest channel, averaged: 130+ when lit, below 60 otherwise
BAR_LIT = 150
BAR_DARK = 60


@dataclass(frozen=True)
class NitsaGauge:
    points: float  # 0..100, not better than 13 at the low end
    full: bool  # the next E enters Hyperempathy
    hyper: bool  # in Hyperempathy: E plays its three stages
    flames: int  # layers of condensed emotion
    heart: bool  # renewed resolve present: Checkmate has started


def read_nitsa_gauge(frame) -> NitsaGauge | None:
    """The display in this frame, or None when it is covered or not shown."""

    if frame is None or getattr(frame, "ndim", 0) != 3:
        return None
    height, width = frame.shape[:2]
    sx, sy = width / WIDTH, height / HEIGHT

    def patch(x1, x2, y1, y2):
        rows = slice(round(y1 * sy), max(round(y2 * sy), round(y1 * sy) + 1))
        return frame[rows, round(x1 * sx):round(x2 * sx), :3].min(axis=2)

    bar = patch(*BAR_SPAN, *BAR_ROWS).mean(axis=0)
    if not bar.size:
        return None
    lit = bar > BAR_LIT
    end = len(lit) if lit.all() else int(np.argmin(lit))
    rest = bar[end + max(1, round(8 * sx)):]
    if rest.size and (rest < BAR_DARK).mean() < 0.9:
        return None  # not a bar: neither filled nor empty behind its end
    burning = bool(patch(*WING).mean() > LIT)
    flames = 0
    for x1, x2 in FLAMES:
        if patch(x1, x2, *FLAME_ROWS).mean() <= LIT:
            break
        flames += 1
    share = BAR_SPAN[0] + end / sx
    points = 0.0 if end == 0 else min(100.0, (share - BAR_ZERO) / BAR_POINT)
    full = burning and end == len(lit)
    return NitsaGauge(
        points=100.0 if full else points,
        full=full,
        hyper=burning and end == 0,
        flames=flames,
        heart=bool(patch(*HEART).mean() > LIT),
    )
