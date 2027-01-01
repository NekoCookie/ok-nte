"""[lw] Zankou, Daffodill, Sakiri and Iroi: the team without Blackbird that brings a healer.

User 2026-12-29, for bosses with tens of millions of HP. Without Blackbird Zankou had nobody
to overlap with and fell back to standing on field. Here his heavy overlaps with whoever has
something to do, and his ring has one use: the flame for the next double ultimate.

- Opening: heavy, ring into Daffodill (Scorch and flame) for her Q, E and R, gold E, Sakiri Q,
  Iroi E, double ultimate. The gold E breaks the boss off field, inside Sakiri's cutscene.
  Scorch then keeps itself up: Zankou renews it with every hit.
- Later a full ring without the flame goes into Iroi at once, not when the ultimate is ready.
- The ultimate goes as soon as it is back, right after Sakiri's: its cooldown of 20s, not the
  energy, sets when the second one comes, so Daffodill's Q waits for it.

Live at station 11, seconds to 5M damage without cutscenes: 27.5 to 29.8 in five fights.
Before: 31.4 and 32.5. Iroi's E before the gold E 30.4, Sakiri's Q before it 28.9, the ultimate
before the break 30.1 and 31.8, no heavy at the start 27.6 to 31.3.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from src.combat.planner import FieldClaim

if TYPE_CHECKING:
    from src.char.BaseChar import BaseChar

SWITCH_TAKES = 0.3
SWITCH_COOLDOWN = 0.9  # the planner's, for whoever just left
PORTRAIT_LIGHTS_UP = 0.3


def _alive(char) -> bool:
    return not getattr(char, "is_dead", False)


@dataclass(frozen=True)
class IroiTeam:
    zankou: "BaseChar"
    daffodill: "BaseChar"
    sakiri: "BaseChar"
    iroi: "BaseChar"

    def members(self) -> tuple["BaseChar", ...]:
        return self.zankou, self.daffodill, self.sakiri, self.iroi

    def all_alive(self) -> bool:
        return all(_alive(char) for char in self.members())

    def needs_flame(self) -> bool:
        """His ring is full and Iroi can still turn it into the flame."""

        return not self.zankou.lw_stored_flame and bool(self.zankou.is_cycle_full())

    def ultimate_next(self) -> bool:
        """His ultimate has the flame and is ready, and Sakiri's went already."""

        return (
            self.zankou.lw_stored_flame
            and self.zankou.ultimate_available()
            and not (_alive(self.sakiri) and self.sakiri.ultimate_available())
        )

    def ultimate_ready_on_arrival(self) -> bool:
        """Lit, or off cooldown by the time the switch is through, and he can be switched to.

        Until 2027-01-02 Daffodill came first 12 times after Sakiri's second ultimate, and 10
        times his was ready when she entered. Still cooling then, her Q fills that time.
        """

        zankou, task = self.zankou, self.zankou.task
        if zankou.ultimate_available():
            return True
        current = task.get_current_char(raise_exception=False)
        if not zankou.lw_stored_flame or current is None or current is zankou:
            return False
        if task.time_elapsed_accounting_for_freeze(zankou.last_switch_time) < SWITCH_COOLDOWN:
            return False
        # Long off cooldown and not lit: it lacks energy.
        left = task.get_cd("ultimate", zankou.index)
        return -PORTRAIT_LIGHTS_UP <= left <= SWITCH_TAKES


def iroi_team(char) -> IroiTeam | None:
    """The team of ``char`` when it is this one and Zankou and Iroi are alive."""

    from src.lw.combat_templates import SakiriBuffSupport
    from src.lw.daffodill_sub_dps import DaffodillSubDps
    from src.lw.iroi_support import IroiSupport
    from src.lw.zankou_main_dps import ZankouMainDps

    mates = getattr(getattr(char, "task", None), "chars", None) or ()
    found = [
        next((mate for mate in mates if isinstance(mate, cls)), None)
        for cls in (ZankouMainDps, DaffodillSubDps, SakiriBuffSupport, IroiSupport)
    ]
    if any(mate is None for mate in found):
        return None
    team = IroiTeam(*found)
    return team if _alive(team.zankou) and _alive(team.iroi) else None


def zankou_waits_for_flame(zankou) -> bool:
    team = iroi_team(zankou)
    if team is None or not team.needs_flame():
        return False
    zankou.logger.info("zankou ultimate waits: his full ring stores the flame with Iroi first")
    return True


def zankou_claims(zankou) -> list:
    """Back for his ultimate, otherwise for the next heavy."""

    team = iroi_team(zankou)
    if team is None or getattr(zankou, "is_current_char", False):
        return []
    if team.ultimate_next():
        return [FieldClaim.strict(source=zankou, reason="zankou ultimate due")]
    return [FieldClaim.high(source=zankou, reason="zankou overlaps in the Iroi team")]


def iroi_claims(iroi) -> list:
    team = iroi_team(iroi)
    if (
        team is None
        or not getattr(team.zankou, "is_current_char", False)
        or not team.needs_flame()
    ):
        return []
    return [FieldClaim.strict(source=iroi, reason="zankou rings into Iroi for the flame")]


def play_opening(team: IroiTeam, enter, heavy, gold_skill) -> bool:
    """The opening from Zankou on field; ``enter(char, ring)`` switches and tells if it did.

    A failed switch leaves the rest to the planner. The gold E is not waited for: its last hit
    lands 0.5s after the first, off field and in cutscenes too (user; 8 times out of 8 live).
    """

    zankou = team.zankou
    heavy()
    if not enter(team.daffodill, ring=True):
        return False
    team.daffodill.perform_opening_turn()
    if not enter(zankou):
        return True
    gold_skill()
    if enter(team.sakiri) and team.sakiri.ultimate_available():
        team.sakiri.click_ultimate()
    if enter(team.iroi):
        team.iroi.perform_opening_skill()
    enter(zankou)
    return True
