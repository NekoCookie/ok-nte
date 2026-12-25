"""[lw] The current character's ultimate energy, read from the ring of the Q icon.

While the ultimate charges, the ring around its icon fills from the bottom like a liquid: its
height is the energy share (battle reports next to screenshots: 18.6, 46.2 and 57.1 of 120).
It is drawn in one flat color per element and shows only for the character on field.
"""

import numpy as np

RING_CENTER = (2416.5 / 2560, 1295 / 1440)
RING_RADII = (59 / 1440, 60 / 1440, 61 / 1440)  # of the screen height
RING_STEPS = 90  # samples per side, bottom to top
RING_GAP = 3  # unlit samples in a row that end the arc
COLOR_TOLERANCE = 60  # per channel; effects shine through a little
SIDES_DIFFER = 0.06  # both sides end at the same height, otherwise an effect covers one

PURPLE_RING = (255, 154, 159)  # BGR
RED_RING = (108, 72, 240)


def ultimate_energy(frame, color) -> float | None:
    """Energy share 0..1 of the character on field, or None when the ring cannot be told."""

    if frame is None or getattr(frame, "ndim", 0) != 3:
        return None
    height, width = frame.shape[:2]
    angles = (np.arange(RING_STEPS) + 0.5) * np.pi / RING_STEPS  # from the bottom up
    radii = np.array(RING_RADII)[:, None] * height
    ys = np.rint(RING_CENTER[1] * height + radii * np.cos(angles)).astype(int)
    if ys.max() >= height:
        return None
    levels = []
    for side in (-1, 1):
        xs = np.rint(RING_CENTER[0] * width + side * radii * np.sin(angles)).astype(int)
        if xs.min() < 0 or xs.max() >= width:
            return None
        pixels = frame[ys, xs, :3].astype(int)
        lit = (np.abs(pixels - np.array(color)).max(axis=2) <= COLOR_TOLERANCE).any(axis=0)
        levels.append(_arc_height(lit))
    if abs(levels[0] - levels[1]) > SIDES_DIFFER:
        return None
    return sum(levels) / 2


def _arc_height(lit) -> float:
    """Height share of the arc that starts at the bottom and has no real gap."""

    end = gap = 0
    for index, on in enumerate(lit):
        if on:
            end, gap = index + 1, 0
        else:
            gap += 1
            if gap >= RING_GAP:
                break
    return float((1 - np.cos(end * np.pi / RING_STEPS)) / 2)
