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

HOLD_AFTER_KEY = 0.35  # seconds from the first switch key to the hold
# One switch loop round (frame, key press, reads) can take this long; within it wait for the
# point instead of running past it.
HOLD_LOOKAHEAD = 0.08
# Not confirmed by now: the game is slow to switch and the hold is on Blackbird.
CONFIRM_LIMIT = 0.65


@dataclass(slots=True)
class _EarlyHeavy:
    char: "BaseChar"
    held_at: float | None = None  # char.now() clock


def early_heavy_wanted(current_char, switch_to) -> bool:
    """Blackbird leaves with her string queued and Zankou's next action is his heavy."""

    from src.lw import blackbird_coaxis
    from src.lw.blackbird_sub_dps import BlackbirdSubDps
    from src.lw.requiem_zankou_axis import coordinated_axis_partner
    from src.lw.zankou_main_dps import ZankouMainDps

    if not isinstance(current_char, BlackbirdSubDps) or not isinstance(switch_to, ZankouMainDps):
        return False
    if switch_to.has_intro or switch_to.leaves_to_opening_q1():
        return False
    if coordinated_axis_partner(switch_to, None) is None:
        return False
    if blackbird_coaxis.a5_stint_pending(current_char):
        return True  # his ultimate is reserved
    return (
        current_char.witch_axis_stage == blackbird_coaxis.STAGE_A3_QUEUED
        and not switch_to.ultimate_available()
    )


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
        wait = HOLD_AFTER_KEY - since_key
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
