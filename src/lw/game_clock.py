"""Game time: cooldowns and buffs stand still while an ultimate's cutscene stops the fight.

RU measures each stop while it waits for the ultimate (``freeze_durations``) and everything that
paces input, such as the switch cooldown, stays on that. It saw the end of several stops early or
not at all. Against the number on screen (2026-12-26 to 2027-01-02) teammates' cooldowns came out
1.7s short per Blackbird Q2, 0.4s per Zankou Q and 2.1s per Checkmate of Nitsa.

Every stop has a fixed length, so it is known rather than measured. Battle reports 300-485,
``battle_time_stop_interval``: the same within 0.05s each time.
"""

from collections import deque

from src.utils import clock

HANIEL_STOP = 4.23
SAKIRI_STOP = 3.52
IROI_STOP = 3.97
REQUIEM_STOP = 4.21
NITSA_STOP = 5.86
CHECKMATE_STOP = 2.21  # Nitsa's Checkmate ends in one of its own
DAFFODILL_STOP = 5.09
BLACKBIRD_Q1_STOP = 5.67
BLACKBIRD_Q2_STOP = 4.21
ZANKOU_STOP = 5.69
ZANKOU_SECOND_STOP = 5.18  # the awakened second Q
ZANKOU_LAST_STOP = 5.97  # the Q that gives no second one: its end shows after 4.5s already
ZANKOU_LAST_SEEN_BY = 4.7
STOP_SHORTEST = 2.0  # measured; Blackbird's Q2, the shortest to see, takes 2.3s and more
STOP_SEEN_LATE = 0.1  # a measured end is the number changing, read one look later

_KEPT = 40


class GameClock:
    def __init__(self):
        self._stops: deque[tuple[float, float]] = deque(maxlen=_KEPT)

    def add_stop(self, start: float, seconds: float) -> None:
        if start <= 0 or seconds <= 0:
            return
        end = start + seconds
        if self._stops:  # one fight, one stop at a time
            start = max(start, self._stops[-1][1])
        if end > start:
            self._stops.append((start, end))

    def since(self, start: float) -> float:
        """Game seconds since ``start``, which may lie inside a stop, as may the present."""

        if not start or start < 0:
            return 10000
        now = clock.now()
        stopped = sum(
            max(0.0, min(now, end) - max(start, begin)) for begin, end in self._stops
        )
        return now - start - stopped
