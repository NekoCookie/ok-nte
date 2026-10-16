import unittest
from types import SimpleNamespace
from unittest import mock

from src.char.Requiem import Requiem
from src.combat.planner import ActionTag, CombatPlanner, FieldPreference
from src.lw.coaxis import REQUIEM_IMPL_ID, ZANKOU_MAIN_DPS_IMPL_ID, coaxis_handoff_pending
from src.lw.combat_templates import MainDps
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask as Conf
from tests.TestCombatPlanner import FakeChar, FakeTask

RECENT_SWITCH = 100.0


def _no_resource(index, name, field_preference):
    # Only the planner's built-in field time makes this character a candidate.
    return FakeChar(
        index,
        name,
        field_preference=field_preference,
        priority_ready=lambda _: False,
    )


class TestCoaxisHandoff(unittest.TestCase):
    """A finished axis turn leaves the choice of the next character to planner scoring."""

    def setUp(self):
        self.zankou = _no_resource(0, "zankou", FieldPreference.MAIN_DPS)
        self.requiem = _no_resource(1, "requiem", FieldPreference.MAIN_DPS)
        self.sub_dps = _no_resource(2, "sub_dps", FieldPreference.SUB_DPS)
        # Requiem left the field moments ago, inside the planner's 0.9s re-entry cooldown.
        self.requiem.last_switch_time = RECENT_SWITCH

    def _planner(self, chars):
        task = FakeTask()
        task.chars = chars
        task.get_task_by_class = lambda _: SimpleNamespace(config={
            Conf.CONF_COAXIS_REQUIEM_ENABLE: True, Conf.CONF_COAXIS_ZANKOU_ENABLE: True,
        })
        for char in chars:
            char.task = task
        self.requiem.impl_id = REQUIEM_IMPL_ID
        self.zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        task.time_elapsed_accounting_for_freeze = lambda start, intro_motion_freeze=False: (
            0.3 if start == RECENT_SWITCH else 999
        )
        planner = CombatPlanner(task)
        planner.reset(chars)
        return planner

    def _hand_off(self, char, partner):
        char._coaxis_switch_pending = True

    def test_idle_team_returns_to_axis_partner_despite_reentry_cooldown(self):
        planner = self._planner([self.zankou, self.requiem, self.sub_dps])
        self._hand_off(self.zankou, self.requiem)

        decision = planner.decide_switch(self.zankou)

        self.assertIs(decision.target, self.requiem)

    def test_reentry_cooldown_still_applies_without_an_axis_handoff(self):
        planner = self._planner([self.zankou, self.requiem, self.sub_dps])

        decision = planner.decide_switch(self.zankou)

        self.assertIs(decision.target, self.sub_dps)

    def test_ready_sub_dps_ultimate_outranks_axis_partner(self):
        blackbird = FakeChar(
            2,
            "blackbird",
            field_preference=FieldPreference.SUB_DPS,
            tags={ActionTag.ULTIMATE_ACTION},
        )
        planner = self._planner([self.zankou, self.requiem, blackbird])
        self._hand_off(self.zankou, self.requiem)

        decision = planner.decide_switch(self.zankou)

        self.assertIs(decision.target, blackbird)

    def test_cooldown_exemption_only_covers_the_recorded_partner(self):
        planner = self._planner([self.zankou, self.requiem, self.sub_dps])
        self._hand_off(self.zankou, self.requiem)

        self.assertTrue(planner.lw_ignores_switch_cooldown(self.zankou, self.requiem))
        self.assertFalse(planner.lw_ignores_switch_cooldown(self.zankou, self.sub_dps))
        self.zankou._coaxis_switch_pending = False
        self.assertFalse(planner.lw_ignores_switch_cooldown(self.zankou, self.requiem))


class TestRequiemHandoffLifecycle(unittest.TestCase):
    def test_resource_handoff_skips_the_idle_switch_cooldown(self):
        requiem = Requiem.__new__(Requiem)
        requiem._free_skill_switch_pending = True
        with mock.patch.object(MainDps, "wait_switch_cd") as wait:
            requiem.wait_switch_cd()
        wait.assert_not_called()

    def _requiem(self):
        requiem = Requiem.__new__(Requiem)
        requiem._coaxis_switch_pending = True
        return requiem

    def test_leaving_the_field_clears_the_handoff(self):
        requiem = self._requiem()
        requiem._free_skill_switch_pending = True
        with mock.patch.object(MainDps, "switch_out"):
            requiem.switch_out()

        self.assertFalse(coaxis_handoff_pending(requiem))
        self.assertFalse(requiem._free_skill_switch_pending)
        self.assertFalse(requiem.should_force_off_field())

    def test_staying_current_after_switch_attempt_resumes_own_entry_flow(self):
        requiem = self._requiem()
        requiem._free_skill_switch_pending = True
        requiem.is_current_char = True
        with mock.patch.object(MainDps, "switch_next_char"):
            requiem.switch_next_char()

        self.assertFalse(coaxis_handoff_pending(requiem))
        self.assertFalse(requiem._coaxis_switch_pending)
        self.assertFalse(requiem._free_skill_switch_pending)


if __name__ == "__main__":
    unittest.main()
