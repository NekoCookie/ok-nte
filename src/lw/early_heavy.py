"""[lw] Zankou's overlap heavy goes down while the switch to him is still being confirmed.

Battle reports 2026-12-25/26, 133 switches from Blackbird without a dodge: held within about
0.4s of the switch key, his heavy lands at 0.8-1.1s; held later it follows one more normal and
lands at 1.4s. Reading the switch takes 0.40-0.47s, so waiting for it always missed that point.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ok import Logger

if TYPE_CHECKING:
    from src.char.BaseChar import BaseChar

logger = Logger.get_logger(__name__)

# Battle reports 2026-12-26, 382 holds: at 0.38s after the switch key or sooner none of 324
# went wrong (54 of them at 0.30-0.34s); at 0.39s or later 7 of 53 became normals A1-A4 or one
# normal more, and the heavy and its tail were lost.
HOLD_AFTER_KEY = 0.32  # seconds from the first switch key to the hold
# One switch loop round (frame, key press, reads) takes up to 0.16s; within this wait for the
# point instead of running past it.
HOLD_LOOKAHEAD = 0.12
# Not confirmed by now: let go. Reports of 9 releases at 0.65s: he was on field in 7 with the
# heavy already playing, only the switch showed late (0.69-1.12s); none held Blackbird.
CONFIRM_LIMIT = 1.1


@dataclass(slots=True)
class _EarlyHeavy:
    char: "BaseChar"
    held_at: float | None = None  # char.now() clock


def early_heavy_wanted(current_char, switch_to) -> bool:
    """Zankou's next action is his heavy, whoever leaves.

    Battle reports 2026-12-26, 40 fights: he lost his tail 22 times to one normal more before
    the heavy, 21 of them where this only covered a queued string (after a dodge or outside the
    Witch form). Logs 2026-12-25/26: 434 of 485 such entries began with his overlap heavy; the
    others let go of it in his ultimate or as he leaves.

    Live 2027-01-01 19:06:30, from Iroi: the switch showed after 0.69s, its clicks had become
    A1 A2 and the heavy was lost. Any mate's switch holds as well now, except in a scripted
    opening, where his gold E may come first."""

    from src.lw import blackbird_coaxis
    from src.lw.blackbird_sub_dps import BlackbirdSubDps
    from src.lw.requiem_zankou_axis import coordinated_axis_partner
    from src.lw.zankou_iroi_team import iroi_team
    from src.lw.zankou_main_dps import ZankouMainDps

    if current_char is switch_to or not isinstance(switch_to, ZankouMainDps):
        return False
    if switch_to.has_intro or switch_to.leaves_to_opening_q1():
        return False
    if coordinated_axis_partner(switch_to, None) is None and iroi_team(switch_to) is None:
        return False
    if isinstance(current_char, BlackbirdSubDps):
        if blackbird_coaxis.a5_stint_pending(current_char):
            return True  # his ultimate is reserved
    elif getattr(switch_to.task, "_lw_scripted_opening_switch", False):
        return False
    return not switch_to.ultimate_available()


def release_early_heavy(char, reason: str) -> None:
    release = getattr(getattr(char, "task", None), "lw_release_early_heavy", None)
    if callable(release):
        release(reason)


def take_early_heavy(char) -> float | None:
    """When the hold already on ``char`` began, or None; the caller releases it from now on."""

    take = getattr(getattr(char, "task", None), "lw_take_early_heavy", None)
    held_at = take(char) if callable(take) else None
    return held_at if isinstance(held_at, float) else None


class EarlyHeavyMixin:
    _lw_early_heavy: _EarlyHeavy | None = None

    def lw_early_heavy_arm(self, current_char, switch_to) -> None:
        self.lw_release_early_heavy("new switch")
        if early_heavy_wanted(current_char, switch_to):
            self._lw_early_heavy = _EarlyHeavy(switch_to)

    def lw_early_heavy_settle(self, current_char) -> None:
        """A turn begins: only Zankou himself may still have the button down."""

        state = self._lw_early_heavy
        if state is not None and state.char is not current_char:
            self.lw_release_early_heavy("switch did not land")

    def lw_early_heavy_tick(self, switch_to, key_sent_at, frame) -> None:
        """One switch loop round, before the switch is read."""

        self.lw_boss_break_tick(frame)
        from src.lw.requiem_zankou_axis import heavy_tail_left

        state = self._lw_early_heavy
        if state is None or not key_sent_at:
            return
        if switch_to is not state.char or switch_to.has_intro:
            self.lw_release_early_heavy("switch target changed")
            return
        since_key = self.clock.now() - key_sent_at
        if since_key >= CONFIRM_LIMIT:
            self.lw_release_early_heavy(f"switch not shown {since_key:.2f}s after the key")
            return
        wait = max(HOLD_AFTER_KEY - since_key, heavy_tail_left(switch_to))
        if state.held_at is not None or wait > HOLD_LOOKAHEAD or not self.is_in_team(frame=frame):
            return
        if wait > 0:
            self.sleep(wait)
            if self._lw_early_heavy is not state:  # a sound dodge came in the wait
                return
        self.mouse_down()
        state.held_at = float(state.char.now())
        logger.info(
            f"zankou early heavy held {self.clock.now() - key_sent_at:.2f}s after the switch key"
        )

    def lw_early_heavy_held(self) -> bool:
        state = self._lw_early_heavy
        return state is not None and state.held_at is not None

    def lw_take_early_heavy(self, char) -> float | None:
        state = self._lw_early_heavy
        if state is None or state.char is not char or state.held_at is None:
            return None
        self._lw_early_heavy = None
        return state.held_at

    def lw_release_early_heavy(self, reason: str) -> None:
        state = self._lw_early_heavy
        self._lw_early_heavy = None
        if state is None or state.held_at is None:
            return
        self.mouse_up()
        logger.info(f"zankou early heavy released: {reason}")
