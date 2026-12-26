"""[lw] The boss' bars: whether Zankou's gold E broke it, and when a fresh health bar starts.

User 2026-12-26: the first gold E on a health bar breaks the boss at once, later ones on the
same bar do not, so the overlap casts one per bar; one that missed is cast again. The break
empties the white bar, which stays there for about 6s and then refills at about 0.1/s; hits
only ever lower it. So a white bar that rises after a gold E proves the break, whatever
covered the moment itself (ultimates also flash white there, so the flash proves nothing).
A health bar that was drained and is full again (next phase or next boss) allows a new one.

The break also has a sound of its own, heard 0.4s later whatever covers the bars; the white bar
decides when the sound is off or missed.
"""

from collections import deque
from dataclasses import dataclass, field
from statistics import median

import cv2
import numpy as np
from ok import Logger

from src.lw.sound_cues import BOSS_BREAK, cue_heard_at
from src.utils import clock

logger = Logger.get_logger(__name__)

# Shares of the screen, measured on 2560x1440 (the bars are centered at the top).
RED_X = (845 / 2560, 1684 / 2560)
RED_Y = (84 / 1440, 90 / 1440)
GAP_Y = (97 / 1440, 103 / 1440)  # between the bars: red here is a red scene, not the bar
WHITE_X = (862 / 2560, 1621 / 2560)
WHITE_Y = (109 / 1440, 114 / 1440)

COLUMN_SHARE = 0.6  # of a column's pixels
MAX_GAP = 0.12  # damage numbers over the bar
BAR_START = 0.04  # this first part of the bar must show, or nothing is read
RED_SCENE = 0.3

# Battle reports (27 fights): the break comes 0.5-0.8s after the gold E's first hit.
EMPTY_WINDOW = (0.3, 5.0)
EMPTY_LIMIT = 0.15
EMPTY_DROP = 0.4  # normal hits take up to 0.15 in that time
RISE_WINDOW = 25.0  # cutscenes hide the bars and stretch the 6s before the refill
RISE_POINTS = 4
RISE_SPACING = 0.4
RISE_STEP = 0.01
RISE_TOTAL = 0.05
# A broken boss' bar is far from half full this soon: still standing means it missed.
STANDING_WINDOW = (3.0, 9.0)
STANDING_WHITE = 0.5
STANDING_FOR = 1.5

# Daffodill's Q marks the boss for 45s; a break inside that time takes an extra hit of hers
# (battle reports). The mark is on about 0.7s after the switch and her Q then takes 7% of the
# bar itself, so the last few percent are still worth it; from the high end down the boss can
# break during Zankou's flame and ultimate.
NEARLY_BROKEN = 0.30
WHITE_FALL = 0.05  # below its last top: hit down, not refilling
WHITE_REFILL = 0.04  # above its last low: the boss broke, a new bar fills
WHITE_FRESH = 5.0

BREAK_HEARD_FRESH = 5.0  # an older sound belongs to the fight before

FRESH_BAR = 0.9
FRESH_BAR_RISE = 0.3
FRESH_BAR_CONFIRM = 0.2
READ_INTERVAL = 0.1


@dataclass(frozen=True, slots=True)
class BossBars:
    red: float
    white: float  # 0 when it is covered: a broken boss' bar still shows a few percent


def _crop(frame, xs, ys):
    height, width = frame.shape[:2]
    top, bottom = round(ys[0] * height), round(ys[1] * height)
    return frame[top : max(bottom, top + 1), round(xs[0] * width) : round(xs[1] * width)]


def _red(crop):
    blue, _, red = cv2.split(crop.astype(np.int16))
    return (red > 120) & (red - blue > 45)


def _white(crop):
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    return (hsv[..., 2] > 190) & (hsv[..., 1] < 70)


def _filled(mask) -> float:
    """The bar's length from its left end, 0-1."""

    columns = np.flatnonzero(mask.mean(axis=0) >= COLUMN_SHARE)
    width = mask.shape[1]
    if not len(columns) or columns[0] > BAR_START * width:
        return 0.0
    jumps = np.flatnonzero(np.diff(columns) > MAX_GAP * width)
    end = columns[jumps[0]] if len(jumps) else columns[-1]
    return float(end + 1) / width


def read_boss_bars(frame) -> BossBars | None:
    """None without a boss' health bar (cutscene, no boss)."""

    if frame is None or getattr(frame, "ndim", 0) != 3:
        return None
    red = _filled(_red(_crop(frame, RED_X, RED_Y)))
    if red <= BAR_START or _red(_crop(frame, RED_X, GAP_Y)).mean() > RED_SCENE:
        return None
    return BossBars(red, _filled(_white(_crop(frame, WHITE_X, WHITE_Y))))


@dataclass(slots=True)
class _GoldSkill:
    cast_at: float
    white_before: float | None
    refilling: bool  # the boss was broken already: the rise proves nothing
    standing_since: float | None = None


@dataclass
class BossBreakState:
    session: object = None
    spent: bool = False  # the gold E broke the boss on this health bar
    pending: _GoldSkill | None = None
    reads: deque = field(default_factory=lambda: deque(maxlen=3))
    lowest_red: float = 1.0
    fresh_since: float | None = None
    last_read_at: float = -1.0
    white: float | None = None
    points: deque = field(default_factory=lambda: deque(maxlen=RISE_POINTS))
    white_at: float = -1.0
    white_top: float = 0.0  # highest since the bar last refilled
    white_low: float = 1.0  # lowest since then
    break_heard_at: float = 0.0

    def note_gold_skill(self, now: float, bars: BossBars | None) -> None:
        if bars is not None and bars.white > 0:
            self.white = bars.white
        self.pending = _GoldSkill(now, self.white, self.white_rises())

    def update(self, now: float, bars: BossBars | None) -> None:
        if bars is not None:
            self._follow_health(now, bars.red)
            if bars.white > 0:
                self._follow_white(now, bars.white)
        self._judge_gold_skill(now, bars)

    def hear_break(self, now: float, heard_at: float) -> None:
        """The boss broke, by whoever: its white bar is empty and refills from here."""

        if heard_at <= self.break_heard_at or now - heard_at > BREAK_HEARD_FRESH:
            return
        self.break_heard_at = heard_at
        cast = self.pending
        self.white, self.white_at = 0.0, now
        self.white_top = self.white_low = 0.0
        self.points.clear()
        if cast is not None and EMPTY_WINDOW[0] <= heard_at - cast.cast_at <= EMPTY_WINDOW[1]:
            self._settle(True, f"heard {heard_at - cast.cast_at:.2f}s after it")

    def _follow_white(self, now: float, white: float) -> None:
        self.white, self.white_at = white, now
        self.white_low = min(self.white_low, white)
        if white - self.white_low >= WHITE_REFILL:
            self.white_top = self.white_low = white
        self.white_top = max(self.white_top, white)
        if not self.points or white < self.points[-1][1]:
            self.points.clear()
        elif now - self.points[-1][0] < RISE_SPACING or white - self.points[-1][1] < RISE_STEP:
            return  # also the same frame read again
        self.points.append((now, white))

    def white_known(self, now: float) -> bool:
        return self.white is not None and 0 <= now - self.white_at <= WHITE_FRESH

    def heads_for_break(self, now: float) -> bool:
        """The white bar is being hit down, not refilling."""

        return self.white_known(now) and self.white_top - self.white >= WHITE_FALL

    def nearly_broken(self, now: float) -> bool:
        return self.heads_for_break(now) and self.white <= NEARLY_BROKEN

    def mark_is_useful(self, now: float) -> bool:
        """Whether Daffodill's Q now is likely followed by a break within its 45s."""

        if not self.white_known(now) or self.heads_for_break(now):
            return True
        return not self.spent and self.white > STANDING_WHITE  # the gold E breaks it

    def white_rises(self) -> bool:
        return (
            len(self.points) == RISE_POINTS
            and self.points[-1][1] - self.points[0][1] >= RISE_TOTAL
        )

    def _follow_health(self, now: float, red: float) -> None:
        self.reads.append(red)
        red = median(self.reads)
        if red < FRESH_BAR or red - self.lowest_red < FRESH_BAR_RISE:
            self.fresh_since = None
            if len(self.reads) == self.reads.maxlen:
                self.lowest_red = min(self.lowest_red, red)
            return
        if self.fresh_since is None:
            self.fresh_since = now
        elif now - self.fresh_since >= FRESH_BAR_CONFIRM:
            logger.info(
                f"boss health bar is full again ({self.lowest_red:.2f} -> {red:.2f}); "
                "zankou gold skill allowed again"
            )
            self.lowest_red, self.fresh_since, self.spent = red, None, False
            self.pending = None

    def _judge_gold_skill(self, now: float, bars: BossBars | None) -> None:
        cast = self.pending
        if cast is None:
            return
        since = now - cast.cast_at
        if since > RISE_WINDOW:
            self._settle(False, "its white bar did not rise")
            return
        white = bars.white if bars is not None else 0.0
        if white <= 0:
            return
        before = cast.white_before
        if (
            before is not None
            and EMPTY_WINDOW[0] <= since <= EMPTY_WINDOW[1]
            and white < EMPTY_LIMIT
            and before - white >= EMPTY_DROP
        ):
            self._settle(True, f"white bar {before:.2f} -> {white:.2f} after {since:.2f}s")
        elif not cast.refilling and self.points[0][0] > cast.cast_at and self.white_rises():
            low = self.points[0][1]
            self._settle(True, f"white bar rises {low:.2f} -> {white:.2f} after {since:.1f}s")
        elif STANDING_WINDOW[0] <= since <= STANDING_WINDOW[1] and white > STANDING_WHITE:
            if cast.standing_since is None:
                cast.standing_since = now
            elif now - cast.standing_since >= STANDING_FOR and len(self.points) < 2:
                self._settle(False, f"white bar still {white:.2f} after {since:.1f}s")

    def _settle(self, broke: bool, why: str) -> None:
        self.pending = None
        if broke:
            self.spent = True
            self.white_top = self.white_low = self.white or 0.0
            logger.info(f"zankou gold skill broke the boss: {why}")
        else:
            logger.info(f"zankou gold skill did not break the boss: {why}; it is cast again")


class BossBreakMixin:
    _lw_boss_break: BossBreakState | None = None

    def _lw_boss_break_state(self) -> BossBreakState:
        session = getattr(self, "combat_session", None)
        state = self._lw_boss_break
        if state is None or state.session is not session:
            state = self._lw_boss_break = BossBreakState(session=session)
        return state

    def lw_boss_break_tick(self, frame) -> None:
        """Read the bars on a frame that is there anyway; never captures one."""

        if frame is None:
            return
        state = self._lw_boss_break_state()
        now = clock.now()
        if now - state.last_read_at < READ_INTERVAL:
            return
        state.last_read_at = now
        state.hear_break(now, cue_heard_at(self, BOSS_BREAK))
        state.update(now, read_boss_bars(frame))

    def lw_note_gold_skill(self, frame) -> None:
        """A confirmed gold E: watch whether it breaks the boss."""

        self._lw_boss_break_state().note_gold_skill(clock.now(), read_boss_bars(frame))

    def lw_boss_nearly_broken(self) -> bool:
        return self._lw_boss_break_state().nearly_broken(clock.now())

    def lw_boss_heads_for_break(self) -> bool:
        return self._lw_boss_break_state().heads_for_break(clock.now())

    def lw_break_mark_useful(self) -> bool:
        return self._lw_boss_break_state().mark_is_useful(clock.now())

    def lw_gold_skill_spent(self) -> bool:
        """The gold E already broke the boss on this health bar."""

        return self._lw_boss_break_state().spent
