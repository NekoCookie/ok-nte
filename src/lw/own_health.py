"""[lw] Whether the character on field is low on health, read from the bar at the bottom."""

import numpy as np

# On a 2560x1440 frame the bar runs from x 1087 to 1474 at y 1354; the numbers on it start at
# 1213, so the filled part is read left of them, at 30% of the bar.
LOW_HEALTH_PATCH = (1196, 1352, 1206, 1357)
FILLED_MIN_VALUE = 200


def low_health(frame) -> bool:
    """True below about 30%, and when the bar cannot be seen."""

    if frame is None:
        return True
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = LOW_HEALTH_PATCH
    patch = frame[
        round(y1 * height / 1440) : round(y2 * height / 1440),
        round(x1 * width / 2560) : round(x2 * width / 2560),
        :3,
    ]
    return patch.size == 0 or float(np.median(patch.min(axis=2))) < FILLED_MIN_VALUE
