"""Attack overlap is independent of reaction routing and resource preemption."""

import itertools
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from ok import TaskDisabledException

from src.combat.BaseCombatTask import BaseCombatTask
from src.combat.planner import ActionTag, CombatPlanner, FieldPreference
from src.lw import blackbird_coaxis
from src.lw.blackbird_sub_dps import Step
from src.lw.coaxis import (
    BLACKBIRD_SUB_DPS_IMPL_ID,
    REQUIEM_IMPL_ID,
    ZANKOU_MAIN_DPS_IMPL_ID,
    coaxis_handoff_pending,
    coordinated_axis_partners,
    finish_axis_turn,
    migrate_axis_config,
)
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask as Conf
from tests.TestBlackbirdSubDps import _Clock, _make_blackbird, _run_entry, _team
from tests.TestCombatPlanner import FakeChar, FakeTask
from tests.TestRequiemZankouAxis import FakeCombatChar, make_combat_pair, make_config_task

KEYS = (Conf.CONF_COAXIS_REQUIEM_ENABLE, Conf.CONF_COAXIS_ZANKOU_ENABLE,
        Conf.CONF_COAXIS_BLACKBIRD_ENABLE)
IDS = (REQUIEM_IMPL_ID, ZANKOU_MAIN_DPS_IMPL_ID, BLACKBIRD_SUB_DPS_IMPL_ID)


def configured_team(enabled=(True, True, True)):
    config = dict(zip(KEYS, enabled))
    task = FakeTask()
    task.get_task_by_class = lambda _: SimpleNamespace(config=config)
    task.chars = [
        FakeChar(i, name, field_preference=FieldPreference.MAIN_DPS,
                 priority_ready=lambda _: False)
        for i, name in enumerate(("requiem", "zankou", "blackbird"))
    ]
    for char, impl_id in zip(task.chars, IDS):
        char.task, char.impl_id = task, impl_id
    return task, config


def blackbird_team(enabled=True):
    team = _team()
    config = dict(zip(KEYS, (True, True, enabled)))
    team.task.get_task_by_class = lambda _: SimpleNamespace(config=config)
    team.blackbird._lw_config = lambda: config
    for i, char in enumerate((team.requiem, team.zankou, team.blackbird)):
        char.impl_id, char.index, char.last_perform = IDS[i], i, 0
    team.requiem.is_cycle_full = lambda: False
    return team


class TestCoaxisParticipants(unittest.TestCase):
    def test_all_eight_switch_combinations(self):
        for enabled in itertools.product((False, True), repeat=3):
            with self.subTest(enabled=enabled):
                task, _ = configured_team(enabled)
                for i, char in enumerate(task.chars):
                    actual = {mate.index for mate in coordinated_axis_partners(char)}
                    expected = {j for j, value in enumerate(enabled) if value and j != i}
                    self.assertEqual(actual, expected if enabled[i] else set())

    def test_dead_external_and_switch_disabled_roles_cannot_join(self):
        task, _ = configured_team()
        source, other, external = task.chars
        other.is_dead = True
        external.impl_id = "external:workshop/blackbird"
        self.assertFalse(coordinated_axis_partners(source))
        other.is_dead = False
        task._combat_session = SimpleNamespace(switch_enabled=False)
        self.assertFalse(coordinated_axis_partners(source))

    def test_blackbird_can_replace_requiem_in_zankou_plan(self):
        requiem, zankou, context = make_combat_pair()
        config = zankou.task.get_task_by_class(None).config
        config[KEYS[0]], config[KEYS[2]] = False, True
        blackbird = SimpleNamespace(impl_id=IDS[2], is_dead=False, last_perform=0)
        zankou.task.chars.append(blackbird)
        names = {action.name for action in zankou.combat_plan(context).actions}
        self.assertIn("ZankouMainDps_coordinated_axis", names)
        self.assertNotIn("Requiem_coordinated_axis",
                         {action.name for action in requiem.combat_plan(context).actions})

    def test_three_participants_are_served_by_normal_planner_tie_breaking(self):
        task, _ = configured_team()
        blackbird, _, state = _make_blackbird(task, ult_ready=False, skill_ready=False)
        blackbird.index, blackbird.impl_id = 2, IDS[2]
        blackbird.last_perform, blackbird.last_switch_time = 0, -1
        blackbird._lw_config = lambda: task.get_task_by_class(None).config
        blackbird.is_cycle_full = lambda: False
        state["main_ult"] = False
        task.chars[2] = blackbird
        planner = CombatPlanner(task)
        planner.reset(task.chars)
        current = task.chars[0]
        visited = []
        for turn in range(1, 7):
            for char in task.chars:
                char.is_current_char = char is current
            current.last_perform = turn
            finish_axis_turn(current, reason="test overlap tail")
            current = planner.decide_switch(current).target
            visited.append(current.index)
        self.assertEqual(visited, [1, 2, 0, 1, 2, 0])

    def test_resource_and_reaction_choices_still_outrank_overlap(self):
        task, _ = configured_team()
        source = task.chars[0]
        support = FakeChar(3, "support", field_preference=FieldPreference.SUPPORT,
                           tags={ActionTag.ULTIMATE_ACTION, ActionTag.TEAM_BUFF})
        task.chars.append(support)
        planner = CombatPlanner(task)
        planner.reset(task.chars)
        finish_axis_turn(source, reason="test overlap tail")
        self.assertIs(planner.decide_switch(source).target, support)
        source._cycle_full = True
        task.reaction_target = task.chars[2]
        self.assertIs(planner.decide_switch(source).target, task.chars[2])

    def test_disabling_a_participant_removes_its_cooldown_exemption_immediately(self):
        task, config = configured_team()
        source, zankou, blackbird = task.chars
        planner = CombatPlanner(task)
        planner.reset(task.chars)
        finish_axis_turn(source, reason="test overlap tail")
        self.assertTrue(planner.lw_ignores_switch_cooldown(source, zankou))
        self.assertTrue(planner.lw_ignores_switch_cooldown(source, blackbird))
        config[KEYS[2]] = False
        self.assertFalse(planner.lw_ignores_switch_cooldown(source, blackbird))

    def test_switching_to_an_overlap_role_does_not_add_an_attack(self):
        task, config = configured_team()
        combat_task = BaseCombatTask.__new__(BaseCombatTask)
        self.assertFalse(combat_task.lw_switch_attack_allowed(task.chars[2]))
        config[KEYS[2]] = False
        self.assertTrue(combat_task.lw_switch_attack_allowed(task.chars[2]))


class TestBlackbirdOverlap(unittest.TestCase):
    def setUp(self):
        _Clock.now = 100.0

    def test_window_allows_normals_without_replaying_qe_or_opening_another_window(self):
        team = blackbird_team()
        team.blackbird.left_field_time = _Clock.now - 2
        team.state["main_ult"] = False
        self.assertIs(team.blackbird.dark_star_step(), Step.WINDOW)
        self.assertTrue(team.blackbird.lw_can_switch_in())
        team.put_on_field(team.blackbird)
        team.blackbird.ultimate_available = mock.Mock(return_value=True)
        team.blackbird.click_ultimate = mock.Mock()
        team.blackbird.click_skill = mock.Mock()
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True) as run:
            _run_entry(team.blackbird)
        run.assert_called_once()
        team.blackbird.click_ultimate.assert_not_called()
        team.blackbird.click_skill.assert_not_called()
        self.assertEqual(team.blackbird.left_field_time, 98.0)

    def test_disabling_blackbird_retains_the_existing_window_reentry_guard(self):
        team = blackbird_team(enabled=False)
        team.blackbird.left_field_time = _Clock.now - 2
        team.state["main_ult"] = False
        self.assertFalse(team.blackbird.lw_can_switch_in())

    def test_burst_setup_still_controls_entry(self):
        team = blackbird_team()
        self.assertIs(team.blackbird.dark_star_step(), Step.FLAME)
        self.assertFalse(team.blackbird.lw_can_switch_in())

    def test_blackbird_zankou_pair_does_not_wait_for_an_absent_requiem(self):
        team = blackbird_team()
        team.task.chars = [team.blackbird, team.zankou]
        team.state["ult"] = team.state["skill"] = False
        self.assertIs(team.blackbird.dark_star_step(), Step.INACTIVE)
        self.assertTrue(team.blackbird.lw_can_switch_in())
        self.assertTrue(team.zankou.lw_can_switch_in())
        team.put_on_field(team.blackbird)
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True) as run:
            _run_entry(team.blackbird)
        run.assert_called_once()

    def test_reentry_does_not_extend_the_protected_window(self):
        team = blackbird_team()
        team.blackbird.left_field_time = _Clock.now - 2
        team.state["main_ult"] = False
        team.put_on_field(team.blackbird)
        self.assertIs(team.blackbird.dark_star_step(), Step.WINDOW)
        _Clock.now += 9
        self.assertIs(team.blackbird.dark_star_step(), Step.IDLE)
        self.assertEqual(team.blackbird.left_field_time, 98)

    def attack_char(self, dodge_times=()):
        config_task = make_config_task(**{
            blackbird_coaxis.NORMAL_DURATION: 0.3, blackbird_coaxis.HEAVY_DURATION: 0.8,
            blackbird_coaxis.FOLLOWUP_DELAY: 0.2, KEYS[2]: True,
        })
        char = FakeCombatChar(config_task, dodge_times=dodge_times)
        char.impl_id = IDS[2]
        char._lw_config = lambda: config_task.config
        char.task.chars = [char, SimpleNamespace(impl_id=IDS[1], is_dead=False)]
        return char

    def test_queues_the_followup_attack_and_yields_without_a_fixed_switch(self):
        char = self.attack_char()
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assertTrue(coaxis_handoff_pending(char))
        self.assertEqual(char.events[-1][0], "tap")
        self.assertAlmostEqual(char.events[-1][1], 1.31)
        self.assertAlmostEqual([e[1] for e in char.events if e[0] == "hold"][0], 0.8)
        self.assertIsNone(char._heavy_started_at)

    def test_dodge_during_charge_releases_input_and_does_not_queue_stale_tail(self):
        char = self.attack_char(dodge_times=(0.5,))
        self.assertFalse(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assertIsNone(char._heavy_started_at)
        self.assertFalse(coaxis_handoff_pending(char))
        self.assertLess(char.clock, 1.0)

    def test_manual_stop_during_charge_releases_input(self):
        char = self.attack_char()
        original_sleep = char.sleep

        def stop_in_charge(duration):
            if char._heavy_started_at is not None:
                raise TaskDisabledException("manual stop")
            original_sleep(duration)

        char.sleep = stop_in_charge
        with self.assertRaises(TaskDisabledException):
            blackbird_coaxis.perform_blackbird_axis(char, None)
        self.assertIsNone(char._heavy_started_at)
        self.assertFalse(coaxis_handoff_pending(char))

    def test_entry_wait_and_finished_handoff_do_not_inject_normals(self):
        team = blackbird_team()
        char = team.blackbird
        char.has_intro = True
        char.normal_attack = mock.Mock()
        start = _Clock.now
        self.assertAlmostEqual(char.intro_motion_freeze_duration(), 0.2)
        char.wait_intro()
        self.assertAlmostEqual(_Clock.now - start, 0.2)
        finish_axis_turn(char, reason="test tail")
        char.wait_switch_cd()
        char.normal_attack.assert_not_called()


class TestCoaxisConfigMigration(unittest.TestCase):
    def test_old_switch_migrates_without_overwriting_independent_choices(self):
        for old in (False, True):
            values = migrate_axis_config({"实战启用合轴": old, KEYS[0]: not old})
            self.assertEqual(values[KEYS[0]], not old)
            self.assertEqual(values[KEYS[1]], old)
            self.assertNotIn("实战启用合轴", values)
            self.assertNotIn(KEYS[2], values)

    def test_saved_old_config_is_read_before_framework_default_merge(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "RequiemCombatConfigTask.json"
            path.write_text(json.dumps({"实战启用合轴": False}), encoding="utf-8")
            task = Conf.__new__(Conf)
            task.logger = mock.Mock()
            task.config = dict(Conf.DEFAULT_CONFIG)
            with (
                mock.patch("src.tasks.trigger.RequiemCombatConfigTask.Config.config_folder", directory),
                mock.patch.object(BaseNTETask, "load_config"),
                mock.patch("src.lw.nanally_super_jump.legacy_values", return_value={}),
            ):
                task.load_config()
            self.assertFalse(task.config[KEYS[0]])
            self.assertFalse(task.config[KEYS[1]])
            self.assertFalse(task.config[KEYS[2]])


if __name__ == "__main__":
    unittest.main()
