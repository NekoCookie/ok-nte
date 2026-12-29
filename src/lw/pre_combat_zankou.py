"""[lw] Put Zankou on field before a fight the task starts itself.

User 2026-12-19: Zankou on field when a fight begins gets his combat-entry full ring, which
the gold E opening rings into Daffodill. A fight the task starts (a dungeon, a station, a
boss it walks to) is prepared while still out of combat:

- when the task starts, if the team is on screen;
- right before it walks to an anomaly entrance (first entry and every re-entry);
- right after each fight ends, before the reward is claimed, so "再次挑战" and the next
  wave or station start with Zankou.

Not while walking up to the enemies inside the dungeon: a switch made just before combat
leaves the game's short switch-back block on the character just left, which the opening
needs. Fights the player starts (auto combat) are left alone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ok import Logger, TaskDisabledException

if TYPE_CHECKING:
    from src.char.BaseChar import BaseChar

logger = Logger.get_logger(__name__)


# Tasks whose fights the task starts itself. Other one-time tasks on the combat base (the
# cake guard minigame, heists, debug tools) keep the character they have.
FIGHT_TASKS = frozenset({
    "AnomalyTask",  # 异象
    "AnomalyPilgrimage",  # 异象巡礼
    "AnomalyHunter",  # 异象追猎
    "CultivationTask",  # 养成
    "FurnitureTask",  # 异象家具
    "DSDFarmTask",  # 九百九十九夜
    "TracklessRealmTask",  # 轨外之境
    "AbyssTask",
})


class PreCombatZankouMixin:
    PRE_COMBAT_SWITCH_ATTEMPTS = 2
    PRE_COMBAT_SWITCH_CONFIRM = 1.5  # seconds per key press for the marker to move

    def lw_switch_to_zankou_at_task_start(self) -> bool:
        if type(self).__name__ not in FIGHT_TASKS:
            return False
        return self.lw_switch_to_zankou_before_combat("task start", reload_team=True)

    def lw_switch_to_zankou_before_combat(self, when: str, reload_team: bool = False) -> bool:
        """Switch to Zankou out of combat; True when he is on field afterwards.

        ``reload_team`` reads the team bar first (the task start, where the team may differ
        from the last fight); otherwise the team of the last fight is used. Never raises
        except to stop the task.
        """

        try:
            return self._lw_switch_to_zankou_before_combat(when, reload_team)
        except TaskDisabledException:
            raise
        except Exception as error:  # a preparation step must not fail the task
            logger.info(f"{when}: switch to zankou before the fight failed: {error}")
            return False

    def _lw_switch_to_zankou_before_combat(self, when: str, reload_team: bool) -> bool:
        if getattr(self, "_in_combat", False) or not self.is_in_team():
            return False
        if (reload_team or not any(getattr(self, "chars", None) or ())) and not self.load_chars():
            return False
        zankou = self._lw_team_zankou()
        if zankou is None:
            return False
        in_team, current, _count = self.in_team()
        if not in_team:
            return False
        if current == zankou.index:
            self._lw_mark_current_char(zankou)
            return True
        self.log_info(f"{when}: switch to {zankou} (slot {zankou.index + 1}) before the fight")
        for _attempt in range(self.PRE_COMBAT_SWITCH_ATTEMPTS):
            self.send_key(zankou.index + 1, down_time=0.05)
            if self.wait_until(
                lambda: self.in_team()[1] == zankou.index,
                time_out=self.PRE_COMBAT_SWITCH_CONFIRM,
                raise_if_not_found=False,
            ):
                self._lw_mark_current_char(zankou)
                self.log_info(f"{when}: {zankou} on field")
                return True
        self.log_info(f"{when}: {zankou} not confirmed on field, the fight starts as it is")
        return False

    def _lw_team_zankou(self) -> "BaseChar | None":
        from src.char.Zankou import Zankou

        for char in getattr(self, "chars", None) or ():
            if isinstance(char, Zankou) and not getattr(char, "is_dead", False):
                return char
        return None

    def _lw_mark_current_char(self, current: "BaseChar") -> None:
        for char in getattr(self, "chars", None) or ():
            if char is not None:
                char.is_current_char = char is current
