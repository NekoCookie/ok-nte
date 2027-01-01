"""Attack overlap is independent of reaction routing and resource preemption."""

import itertools
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from ok import TaskDisabledException

from src.char.BaseChar import _AvailableActionResult
from src.combat.BaseCombatTask import BaseCombatTask
from src.combat.planner import (
    ActionSlot, ActionTag, CombatPlanner, ExpectedEntry, FieldClaimLevel, FieldPreference,
)
from src.lw import blackbird_coaxis
from src.lw.blackbird_sub_dps import (
    MODE,
    MODE_ZANKOU_OPENING,
    MODE_ZANKOU_OPENING_WITCH,
    OPENING_Q1_FIRST,
    SetupStep,
    setup_relay,
    perform_setup_relay,
    setup_allows_switch_in,
)
from src.lw.coaxis import (
    BLACKBIRD_SUB_DPS_IMPL_ID,
    REQUIEM_IMPL_ID,
    ZANKOU_MAIN_DPS_IMPL_ID,
    coaxis_handoff_pending,
    coordinated_axis_partners,
    finish_axis_turn,
    migrate_axis_config,
)
from src.lw.sound_ext import SoundDodgeOutcome
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask as Conf
from tests.TestBlackbirdSubDps import _Clock, _make_blackbird, _run_entry, _team
from tests.TestCombatPlanner import FakeChar, FakeTask
from tests.TestRequiemSkill import FakeClock, make_requiem
from tests.TestRequiemZankouAxis import FakeCombatChar, make_combat_pair, make_config_task
from tests.lw_planner_context import bind_plan  # [lw] bind the context like a planner cycle

UNLOCK_LIMIT = blackbird_coaxis.DEFAULTS[blackbird_coaxis.SKILL_UNLOCK_LIMIT]
KEYS = (Conf.CONF_COAXIS_REQUIEM_ENABLE, Conf.CONF_COAXIS_ZANKOU_ENABLE,
        Conf.CONF_COAXIS_BLACKBIRD_ENABLE)
IDS = (REQUIEM_IMPL_ID, ZANKOU_MAIN_DPS_IMPL_ID, BLACKBIRD_SUB_DPS_IMPL_ID)


def configured_team(enabled=(True, True, True)):
    config = dict(zip(KEYS, enabled))
    task = FakeTask()
    task.get_task_by_class = lambda _: SimpleNamespace(config=config)
    task.chars = [
        FakeChar(i, name, field_preference=FieldPreference.MAIN_DPS,
                 priority_ready=lambda: False)
        for i, name in enumerate(("requiem", "zankou", "blackbird"))
    ]
    for char, impl_id in zip(task.chars, IDS):
        char.task, char.impl_id = task, impl_id
    return task, config


def blackbird_team(enabled=True):
    team = _team()
    # The Q1Q2E turn; tests of the witch turn set the mode themselves.
    config = {**dict(zip(KEYS, (True, True, enabled))), MODE: MODE_ZANKOU_OPENING}
    team.task.get_task_by_class = lambda _: SimpleNamespace(config=config)
    team.blackbird._lw_config = lambda: config
    for i, char in enumerate((team.requiem, team.zankou, team.blackbird)):
        char.impl_id, char.index, char.last_perform = IDS[i], i, 0
    team.requiem.is_cycle_full = lambda: False
    return team


class TestCoaxisParticipants(unittest.TestCase):
    def requiem_outside_axis(self):
        task, config = configured_team((False, True, True))
        task.chars[2].witch_axis_stage = blackbird_coaxis.STAGE_FIRST  # Blackbird's Witch form
        requiem = make_requiem(FakeClock(), skill_available=False)
        requiem.task, requiem.impl_id = task, IDS[0]
        requiem.is_dead, requiem.is_current_char = False, False
        requiem.has_intro = False
        requiem.last_perform, requiem.last_switch_time = 0, -1
        task.chars[0] = requiem
        planner = CombatPlanner(task)
        planner.reset(task.chars)
        return requiem, task, config, planner

    def test_disabled_requiem_does_not_join_blackbird_zankou_idle_rotation(self):
        requiem, task, _config, planner = self.requiem_outside_axis()
        task.chars[2].last_perform = 5
        self.assertIs(planner.decide_switch(task.chars[1]).target, task.chars[2])
        self.assertEqual(requiem.describe_role().max_field_time, 0)

    def test_disabled_requiem_keeps_resource_and_reaction_entries(self):
        requiem, task, _config, planner = self.requiem_outside_axis()
        requiem.ultimate_available.return_value = True
        self.assertIs(planner.decide_switch(task.chars[1]).target, requiem)
        requiem.ultimate_available.return_value = False
        task.chars[1]._cycle_full = True
        task.reaction_target = requiem
        self.assertIs(planner.decide_switch(task.chars[1]).target, requiem)

    def test_disabled_requiem_does_not_fill_a_resource_visit_with_idle_attacks(self):
        requiem, _task, _config, planner = self.requiem_outside_axis()
        requiem.is_current_char = True
        requiem._coaxis_switch_pending = True
        planner.perform_current_char(requiem)
        requiem.idle_normal_attack.assert_not_called()
        requiem.continues_normal_attack.assert_not_called()
        requiem._maybe_trigger_g_skill.assert_called_once()
        self.assertFalse(requiem.should_stay_on_field())

    def test_disabled_requiem_finishes_free_skill_attacks_then_yields(self):
        requiem, _task, _config, _planner = self.requiem_outside_axis()
        requiem.combo_attack = mock.Mock()
        requiem.task.send_key_down = mock.Mock()
        requiem.click_skill.return_value = True
        requiem._execute_free_skill()
        requiem.normal_attack.assert_called()
        requiem.task.send_key_down.assert_not_called()
        self.assertTrue(requiem.should_force_off_field())
        requiem.combo_attack.assert_not_called()

    def test_normal_requiem_field_time_returns_if_the_other_axis_cannot_run(self):
        requiem, task, config, _planner = self.requiem_outside_axis()
        task.chars[2].is_dead = True
        self.assertGreater(requiem.describe_role().max_field_time, 0)
        task.chars[2].is_dead = False
        config[KEYS[0]] = True
        self.assertGreater(requiem.describe_role().max_field_time, 0)

    def test_all_eight_switch_combinations(self):
        for enabled in itertools.product((False, True), repeat=3):
            with self.subTest(enabled=enabled):
                task, _ = configured_team(enabled)
                task.chars[2].witch_axis_stage = blackbird_coaxis.STAGE_FIRST
                for i, char in enumerate(task.chars):
                    actual = {mate.index for mate in coordinated_axis_partners(char)}
                    expected = {j for j, value in enumerate(enabled) if value and j != i}
                    self.assertEqual(actual, expected if enabled[i] else set())

    def test_requiem_fills_in_for_zankou_while_blackbird_has_no_witch_form(self):
        # User rule: once Q2 ends her Witch form, Zankou overlaps with Requiem whatever
        # Requiem's own switch says; her next Witch form takes the slot back.
        task, _ = configured_team((False, True, True))
        requiem, zankou, blackbird = task.chars
        blackbird.witch_axis_stage, blackbird.in_ult = None, False
        self.assertIn(requiem, coordinated_axis_partners(zankou))
        blackbird.witch_axis_stage, blackbird.in_ult = blackbird_coaxis.STAGE_FIRST, True
        self.assertNotIn(requiem, coordinated_axis_partners(zankou))
        task, _ = configured_team((False, False, True))  # no Zankou overlap: nothing to fill
        self.assertFalse(coordinated_axis_partners(task.chars[2]))

    def test_requiem_fills_in_for_zankou_without_blackbird_in_the_team(self):
        task, _ = configured_team((False, True, True))
        requiem, zankou, blackbird = task.chars
        task.chars.remove(blackbird)  # Requiem + Zankou team, Requiem's switch off
        self.assertEqual(coordinated_axis_partners(zankou), (requiem,))
        self.assertEqual(coordinated_axis_partners(requiem), (zankou,))
        task.chars.append(blackbird)
        blackbird.is_dead = True  # a dead Blackbird has no Witch form either
        self.assertEqual(coordinated_axis_partners(zankou), (requiem,))
        blackbird.is_dead = False
        task, _ = configured_team((False, True, False))
        task.chars[2].witch_axis_stage = None  # her own switch off: switches stay as set
        self.assertFalse(coordinated_axis_partners(task.chars[1]))
        task, _ = configured_team((False, False, True))
        task.chars.pop()  # Zankou's switch off: nothing to fill without Blackbird either
        self.assertFalse(coordinated_axis_partners(task.chars[0]))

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
        blackbird = SimpleNamespace(
            impl_id=IDS[2], is_dead=False, last_perform=0,
            witch_axis_stage=blackbird_coaxis.STAGE_FIRST, in_ult=True,
        )
        zankou.task.chars.append(blackbird)
        names = {action.name for action in bind_plan(zankou, context).actions}
        self.assertIn("ZankouMainDps_coordinated_axis", names)
        self.assertNotIn("Requiem_coordinated_axis",
                         {action.name for action in bind_plan(requiem, context).actions})

    def test_three_participants_are_served_by_normal_planner_tie_breaking(self):
        # Blackbird's overlap is a Witch-form rotation; outside it the other two keep theirs.
        for stage, expected in (
            (blackbird_coaxis.STAGE_FIRST, [1, 2, 0, 1, 2, 0]),
            (None, [1, 0, 1, 0, 1, 0]),
        ):
            with self.subTest(witch_stage=stage):
                task, _ = configured_team()
                blackbird, _, state = _make_blackbird(task, ult_ready=False, skill_ready=False)
                blackbird.index, blackbird.impl_id = 2, IDS[2]
                blackbird.last_perform, blackbird.last_switch_time = 0, -1
                blackbird._lw_config = lambda: task.get_task_by_class(None).config
                blackbird.is_cycle_full = lambda: False
                blackbird.witch_axis_stage = stage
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
                self.assertEqual(visited, expected)

    def a3_window_team(self, left_ago=0.0):
        """Requiem on field, Blackbird left with A3 queued ``left_ago`` seconds ago."""

        task, _ = configured_team()
        blackbird, _, state = _make_blackbird(task, ult_ready=False, skill_ready=False)
        blackbird.index, blackbird.impl_id = 2, IDS[2]
        blackbird.last_perform, blackbird.last_switch_time = 0, -1
        blackbird._lw_config = lambda: task.get_task_by_class(None).config
        blackbird.is_cycle_full = lambda: False
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_A3_QUEUED
        blackbird.a3_left_at = blackbird._stamp() - left_ago
        state["main_ult"] = False
        task.chars[2] = blackbird
        requiem, zankou = task.chars[0], task.chars[1]
        zankou.last_perform, blackbird.last_perform, requiem.last_perform = 1, 2, 3
        for char in task.chars:
            char.is_current_char = char is requiem
        finish_axis_turn(requiem, reason="test overlap tail")
        planner = CombatPlanner(task)
        planner.reset(task.chars)
        return task, planner, requiem, zankou, blackbird

    def test_inside_the_a3_window_one_stand_in_hands_back_to_blackbird(self):
        # User 2026-11-07: with nobody holding resources her queued A3 is kept; Zankou
        # (longest off field) would win the plain tie-break.
        _, planner, requiem, _, blackbird = self.a3_window_team()
        self.assertIs(planner.decide_switch(requiem).target, blackbird)

    def test_after_the_a3_window_the_plain_tie_break_comes_back(self):
        window = blackbird_coaxis.A3_RETURN_WINDOW
        _, planner, requiem, zankou, _ = self.a3_window_team(left_ago=window + 0.1)
        self.assertIs(planner.decide_switch(requiem).target, zankou)

    def test_a_resource_still_outranks_the_a3_window(self):
        task, planner, requiem, zankou, _ = self.a3_window_team()
        task.chars[1] = FakeChar(1, "zankou", field_preference=FieldPreference.MAIN_DPS,
                                 tags={ActionTag.SKILL_ACTION, ActionTag.DAMAGE})
        task.chars[1].task, task.chars[1].impl_id = task, IDS[1]
        planner.reset(task.chars)
        self.assertIs(planner.decide_switch(requiem).target, task.chars[1])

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

    def test_back_from_zankou_to_a_queued_a4_attacks_through_the_switch(self):
        # User rule: Zankou's overlap done, normals go on every 0.1s while switching back
        # to Blackbird for A5; the pause there broke her attack string.
        team = blackbird_team()
        combat_task = BaseCombatTask.__new__(BaseCombatTask)
        blackbird, zankou, requiem = team.blackbird, team.zankou, team.requiem
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_SECOND
        self.assertEqual(combat_task.lw_switch_attack_interval(zankou, blackbird), 0.1)
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
        self.assertIsNone(combat_task.lw_switch_attack_interval(zankou, blackbird))
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_SECOND
        # Whoever stood in (user 2027-01-02): it queues their own last normal as well.
        self.assertEqual(combat_task.lw_switch_attack_interval(requiem, blackbird), 0.1)
        # Nothing queued, but she comes back from Nitsa's gap: Nitsa's third is queued by these.
        blackbird.witch_axis_stage, blackbird.gap_leaves_after = blackbird_coaxis.STAGE_FIRST, 1.25
        self.assertEqual(combat_task.lw_switch_attack_interval(requiem, blackbird), 0.1)
        blackbird.gap_leaves_after = None
        self.assertIsNone(combat_task.lw_switch_attack_interval(requiem, blackbird))
        # Her A3 string from the heavy is still going: the same normals through the switch.
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_A3_QUEUED
        blackbird.a3_left_at = _Clock.now
        _Clock.now += 1.0
        blackbird.lw_switch_in_started()
        self.assertEqual(combat_task.lw_switch_attack_interval(zankou, blackbird), 0.1)
        blackbird.a3_left_at = _Clock.now - 3.0
        self.assertIsNone(combat_task.lw_switch_attack_interval(zankou, blackbird))

    def test_a_detected_return_to_her_queued_string_attacks_at_once(self):
        # Logs 2026-10-18: she stood 0.23-0.41s without a normal after the detected switch.
        team = blackbird_team()
        combat_task = BaseCombatTask.__new__(BaseCombatTask)
        combat_task.click = mock.Mock()
        combat_task.sleep = mock.Mock()
        blackbird, zankou, requiem = team.blackbird, team.zankou, team.requiem
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_SECOND
        combat_task.lw_switch_landed(zankou, blackbird)
        self.assertEqual(
            combat_task.click.call_args_list, [mock.call(action_name="switch_landed_click")] * 2
        )
        self.assertAlmostEqual(combat_task.sleep.call_args.args[0], 0.1, delta=0.01)
        # Whoever stood in: after Requiem 14 of 15 strings broke without it (2027-01-02).
        combat_task.lw_switch_landed(requiem, blackbird)
        self.assertEqual(combat_task.click.call_count, 4)
        combat_task.click.reset_mock()
        combat_task.lw_switch_landed(zankou, blackbird, send_switch_attack=False)
        combat_task.lw_switch_landed(requiem, zankou)
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
        combat_task.lw_switch_landed(zankou, blackbird)
        combat_task.click.assert_not_called()

    def test_a_slow_opening_switch_to_zankou_attacks_instead_of_standing_idle(self):
        # Live 2026-12-26 00:39/00:42: 1.3-2.0s without any input before the switch showed.
        team = blackbird_team()
        combat_task = BaseCombatTask.__new__(BaseCombatTask)
        combat_task._lw_switch_in_progress = False
        blackbird, zankou = team.blackbird, team.zankou
        with mock.patch("src.lw.combat_ext.clock.now", return_value=10.0):
            combat_task._lw_opening_switch_attack_at = 10.5
            self.assertIsNone(combat_task.lw_switch_attack_interval(blackbird, zankou))
            combat_task._lw_opening_switch_attack_at = 10.0
            self.assertEqual(combat_task.lw_switch_attack_interval(blackbird, zankou), 0.3)
            combat_task._lw_switch_in_progress = True
            self.assertIsNone(combat_task.lw_switch_attack_interval(blackbird, zankou))
            combat_task._lw_switch_in_progress = False
            combat_task._lw_opening_switch_attack_at = None
            self.assertIsNone(combat_task.lw_switch_attack_interval(blackbird, zankou))

    def test_an_opening_without_zankou_on_field_leaves_evidence(self):
        team = blackbird_team()
        combat_task = mock.Mock(team_size=4)
        combat_task._detect_current_char_once.return_value.active_scores = [0.0, 0.0, 0.25, 0.0]
        BaseCombatTask.lw_record_opening_field_char(combat_task, team.blackbird)
        combat_task.screenshot.assert_called_once_with("opening_not_zankou")
        self.assertIn("[0.0, 0.0, 0.25, 0.0]", combat_task.log_info.call_args.args[0])
        combat_task._detect_current_char_once.side_effect = RuntimeError("no frame")
        BaseCombatTask.lw_record_opening_field_char(combat_task, team.blackbird)

    def test_out_of_the_q1_stint_normals_go_with_the_switch_key_until_it_shows(self):
        # User 2026-10-18: one normal did not always trigger A3; keep normals with the switch
        # key until the switch is under way, then stop so none lands on Zankou.
        team = blackbird_team()
        combat_task = BaseCombatTask.__new__(BaseCombatTask)
        blackbird, zankou = team.blackbird, team.zankou
        blackbird.q1_switch_out_pending = True
        combat_task._lw_switch_in_progress = False
        self.assertEqual(combat_task.lw_switch_attack_interval(blackbird, zankou), 0.1)
        combat_task._lw_switch_in_progress = True  # the health bar changed
        self.assertIsNone(combat_task.lw_switch_attack_interval(blackbird, zankou))
        blackbird.switch_out()
        combat_task._lw_switch_in_progress = False
        self.assertIsNone(combat_task.lw_switch_attack_interval(blackbird, zankou))


class TestBlackbirdOverlap(unittest.TestCase):
    def setUp(self):
        _Clock.now = 100.0

    def test_window_allows_normals_without_replaying_qe_or_opening_another_window(self):
        team = blackbird_team()
        team.blackbird.opening_turn_complete = True
        team.blackbird.left_field_time = _Clock.now - 2
        team.state["main_ult"] = False
        self.assertIs(team.blackbird.setup_step(), SetupStep.WINDOW)
        self.assertFalse(team.blackbird.lw_can_switch_in())  # no Witch form: no idle stint
        team.blackbird.in_ult = True
        team.blackbird.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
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
        team.blackbird.opening_turn_complete = True
        team.blackbird.left_field_time = _Clock.now - 2
        team.state["main_ult"] = False
        self.assertFalse(team.blackbird.lw_can_switch_in())

    def test_burst_setup_still_controls_entry(self):
        team = blackbird_team()
        # User 2026-12-19: Zankou's stored flame holds only his ultimate, not her E.
        self.assertIs(team.blackbird.setup_step(), SetupStep.FLAME)
        self.assertTrue(team.blackbird.lw_can_switch_in())
        with mock.patch.object(team.blackbird, "setup_step", return_value=SetupStep.SAKIRI):
            self.assertFalse(team.blackbird.lw_can_switch_in())

    def test_ring_relay_waits_for_sakiri_q_then_blackbird_finishes_its_opening(self):
        for enabled, main_ult, mode in itertools.product(
            (False, True), (False, True), (MODE_ZANKOU_OPENING, MODE_ZANKOU_OPENING_WITCH)
        ):
            with self.subTest(coaxis=enabled, main_ult=main_ult, mode=mode):
                _Clock.now = 100.0
                team = blackbird_team(enabled=enabled)
                team.blackbird._lw_config().update({MODE: mode})
                team.state["main_ult"] = team.state["zankou_ult"] = main_ult
                team.zankou.lw_stored_flame = True
                team.sakiri.last_ultimate_time = -1
                team.put_on_field(team.requiem)
                self.assertIs(team.blackbird.setup_step(), SetupStep.SAKIRI)
                # Ring entry and G retries take longer than the configured charge budget.
                _Clock.now += 5.0
                team.blackbird.lw_on_element_reaction(team.requiem)
                self.assertIs(team.blackbird.setup_step(), SetupStep.SAKIRI)
                team.put_on_field(team.blackbird)
                casts = []
                team.blackbird.click_ultimate = lambda: casts.append("Q") or True
                team.blackbird.click_skill = lambda **_: casts.append("E") or True
                team.blackbird.is_cycle_full = lambda: False
                team.blackbird.perform_in_ult = lambda *_: casts.append("enhanced E")
                # Sakiri's Q is ready: it still goes first, also for an overlap Witch form.
                team.sakiri.ultimate_available = lambda: team.sakiri.last_ultimate_time < 0
                with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True):
                    _run_entry(team.blackbird)
                self.assertEqual(casts, [])
                sakiri = team.sakiri
                sakiri.index = 3
                sakiri.last_perform, sakiri.last_switch_time = 0, -1
                sakiri.team_has_main_dps = lambda: True
                sakiri.lw_skills_disabled_for_test = lambda: False
                sakiri.needs_resource_probe = lambda: False
                sakiri.recently_used_resource = lambda: False
                sakiri.skill_available = lambda: False
                sakiri.ultimate_available = lambda: sakiri.last_ultimate_time < 0
                sakiri.update_resource_after_perform = mock.Mock()

                def sakiri_q():
                    casts.append("Sakiri Q")
                    sakiri.last_ultimate_time = _Clock.now
                    return True

                sakiri.click_ultimate = sakiri_q
                planner = CombatPlanner(team.task)
                planner.reset(team.task.chars)
                self.assertIs(planner.decide_switch(team.blackbird).target, sakiri)
                team.put_on_field(sakiri)
                _run_entry(sakiri)
                self.assertTrue(team.blackbird.lw_can_switch_in())
                self.assertTrue(bind_plan(team.blackbird, None).claims)
                team.put_on_field(team.blackbird)
                with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True):
                    _run_entry(team.blackbird)
                if mode != MODE_ZANKOU_OPENING_WITCH:
                    expected = ["Sakiri Q", "Q", "Q", "E"]
                elif enabled:
                    # Overlap spends the Witch form in stints instead of standing on field.
                    expected = ["Sakiri Q", "E", "Q"]
                else:
                    expected = ["Sakiri Q", "E", "Q", "enhanced E"]
                self.assertEqual(casts, expected)
                self.assertEqual(
                    team.blackbird.witch_axis_stage is not None,
                    enabled and mode == MODE_ZANKOU_OPENING_WITCH,
                )
                self.assertTrue(team.blackbird.opening_turn_complete)

    def test_expected_blackbird_resources_cannot_bypass_sakiri_setup(self):
        for slot in (ActionSlot.ULTIMATE, ActionSlot.SKILL):
            with self.subTest(slot=slot):
                _Clock.now = 100.0
                team = blackbird_team()
                team.zankou.lw_stored_flame = True
                team.sakiri.last_ultimate_time = -1
                team.put_on_field(team.blackbird)
                casts = []
                team.blackbird.click_ultimate = lambda: casts.append("Q") or True
                team.blackbird.click_skill = lambda **_: casts.append("E") or True
                planner = CombatPlanner(team.task)
                planner.reset(team.task.chars)
                planner.state.set_pending_entry_expectation(team.blackbird, ExpectedEntry(slot=slot))
                planner.perform_entry_lead_action(team.blackbird)
                planner.perform_current_char(team.blackbird)
                self.assertEqual(casts, [])
                self.assertFalse(team.blackbird.opening_turn_complete)

    def test_delayed_ring_keeps_requiem_ultimate_blocked_before_sakiri_q(self):
        _Clock.now = 100.0
        team = blackbird_team()
        team.zankou.lw_stored_flame = True
        team.sakiri.last_ultimate_time = -1
        requiem = make_requiem(FakeClock(), skill_available=False)
        requiem.task, requiem.impl_id, requiem.index = team.task, IDS[0], 0
        requiem.is_dead, requiem.has_intro = False, False
        requiem.last_perform, requiem.last_switch_time = 0, -1
        requiem.ultimate_available.return_value = True
        team.task.chars[team.task.chars.index(team.requiem)] = requiem
        team.put_on_field(requiem)
        self.assertIs(team.blackbird.setup_step(), SetupStep.SAKIRI)
        _Clock.now += 5.0
        team.blackbird.lw_on_element_reaction(requiem)
        planner = CombatPlanner(team.task)
        planner.reset(team.task.chars)
        planner.state.set_pending_entry_expectation(requiem, ExpectedEntry(slot=ActionSlot.ULTIMATE))
        planner.perform_entry_lead_action(requiem)
        planner.perform_current_char(requiem)
        requiem.click_ultimate.assert_not_called()
        team.sakiri.last_ultimate_time = _Clock.now
        team.blackbird.opening_turn_complete = True
        planner.state.set_pending_entry_expectation(requiem, ExpectedEntry(slot=ActionSlot.ULTIMATE))
        planner.perform_entry_lead_action(requiem)
        requiem.click_ultimate.assert_called_once()

    def test_first_blackbird_setup_state_survives_team_reload_and_resets_after_combat(self):
        team = blackbird_team()
        team.blackbird.opening_turn_complete = True
        state = team.blackbird.lw_export_combat_state()
        team.blackbird.on_combat_end(team.task.chars)
        self.assertFalse(team.blackbird.opening_turn_complete)
        team.blackbird.lw_import_combat_state(state)
        self.assertTrue(team.blackbird.opening_turn_complete)
        team.blackbird.on_combat_end(team.task.chars)
        self.assertFalse(team.blackbird.opening_turn_complete)

    def test_blackbird_zankou_pair_does_not_wait_for_an_absent_requiem(self):
        team = blackbird_team()
        team.task.chars = [team.blackbird, team.zankou]
        team.state["ult"] = team.state["skill"] = False
        self.assertIs(team.blackbird.setup_step(), SetupStep.INACTIVE)
        self.assertTrue(team.blackbird.lw_can_switch_in())
        self.assertTrue(team.zankou.lw_can_switch_in())
        team.put_on_field(team.blackbird)
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True) as run:
            _run_entry(team.blackbird)
        run.assert_called_once()

    def test_reentry_does_not_extend_the_protected_window(self):
        team = blackbird_team()
        team.blackbird.opening_turn_complete = True
        team.blackbird.left_field_time = _Clock.now - 2
        team.state["main_ult"] = False
        team.put_on_field(team.blackbird)
        self.assertIs(team.blackbird.setup_step(), SetupStep.WINDOW)
        _Clock.now += 9
        self.assertIs(team.blackbird.setup_step(), SetupStep.IDLE)
        self.assertEqual(team.blackbird.left_field_time, 98)

    def attack_char(
        self, stage, dodge_times=(), unlock_taps=1, presses_needed=1, blink=0.0,
        cooldown=True,
    ):
        """The enhanced E icon lights 0.3s after the ``unlock_taps``-th normal (A5 landing)
        and goes out after ``presses_needed`` E inputs; an E input that does not cast still
        dims it for ``blink`` seconds (press feedback); with ``cooldown`` the cast shows a
        1s cooldown in the skill box."""

        config_task = make_config_task(**{
            KEYS[2]: True, blackbird_coaxis.A1_A4: 0.4,
        })
        char = FakeCombatChar(config_task, dodge_times=dodge_times)
        char.impl_id = IDS[2]
        char._lw_config = lambda: config_task.config
        char.lw_skills_disabled_for_test = lambda: False
        char.witch_axis_stage = stage
        char.task.chars = [char, SimpleNamespace(impl_id=IDS[1], is_dead=False)]
        icon = {"taps": [], "presses": 0, "pressed_at": None}

        def normal_attack():
            icon["taps"].append(char.clock)
            char.events.append(("tap", char.clock))

        def skill_icon_ratio():
            taps = icon["taps"]
            pressed_at = icon["pressed_at"]
            lit = (
                len(taps) >= unlock_taps
                and char.clock >= taps[unlock_taps - 1] + 0.3 - 1e-9
                and icon["presses"] < presses_needed
                and (pressed_at is None or char.clock >= pressed_at + blink - 1e-9)
            )
            return 0.178 if lit else 0.0

        def send_skill_key(**_kwargs):
            icon["presses"] += 1
            icon["pressed_at"] = char.clock
            if icon["presses"] == presses_needed:
                icon["cast_at"] = char.clock
            char.events.append(("gold_skill", char.clock))

        def skill_on_cd():
            cast_at = icon.get("cast_at")
            return cooldown and cast_at is not None and char.clock < cast_at + 1.0

        char.normal_attack = normal_attack
        char.lw_skill_icon_ratio = skill_icon_ratio
        char.lw_skill_on_cd = skill_on_cd
        char.send_skill_key = send_skill_key
        return char

    @staticmethod
    def inputs(char):
        return [e[0] for e in char.events if e[0] in ("tap", "gold_skill", "hold")]

    def assert_clicked_until_skill(self, char, tail):
        """Normals from the stint start every 0.1s with no idle gap, then ``tail``."""

        inputs = self.inputs(char)
        self.assertEqual(inputs[len(inputs) - len(tail):], tail)
        self.assertEqual(set(inputs[:len(inputs) - len(tail)]), {"tap"})
        taps = [e[1] for e in char.events if e[0] == "tap"][:len(inputs) - len(tail)]
        self.assertEqual(taps[0], 0.0)
        for earlier, later in zip(taps, taps[1:]):
            self.assertAlmostEqual(later - earlier, 0.1, delta=0.051)
        return taps

    def run_stint(self, stage, unlock_taps=1):
        char = self.attack_char(stage, unlock_taps=unlock_taps)
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assertTrue(coaxis_handoff_pending(char))
        self.assertIsNone(char._heavy_started_at)
        return char

    def run_q1_stint(self, since_q1, unlock_taps=99):
        char = self.attack_char(None, unlock_taps=unlock_taps)
        self.assertTrue(blackbird_coaxis.run_q1_stint(char, since_q1))
        return char

    def test_q1_attacks_through_a3_and_returns_for_a5(self):
        # Cutscene over 1.5s after the Q1 press: attack until the Q1-A4 time to queue A4.
        q1 = self.run_q1_stint(1.5)
        self.assertEqual(set(self.inputs(q1)), {"tap"})
        self.assertGreater(len(self.inputs(q1)), 1)
        self.assertAlmostEqual(q1.clock, blackbird_coaxis.DEFAULTS[blackbird_coaxis.Q1_A4] - 1.5)
        opened = self.run_stint(blackbird_coaxis.STAGE_OPENED)
        self.assertEqual(self.inputs(opened), [])
        self.assertEqual(opened.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)

        second = self.run_stint(blackbird_coaxis.STAGE_SECOND)
        self.assert_clicked_until_skill(second, ["gold_skill", "hold", "tap", "tap"])
        self.assertAlmostEqual([e[1] for e in second.events if e[0] == "gold_skill"][0], 0.3)
        self.assertEqual(second.witch_axis_stage, blackbird_coaxis.STAGE_A3_QUEUED)

        first = self.run_stint(blackbird_coaxis.STAGE_FIRST, unlock_taps=99)
        self.assertEqual(set(self.inputs(first)), {"tap"})
        self.assertAlmostEqual(first.clock, 0.4)
        self.assertEqual(first.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)

    def test_q1_ending_inside_the_cutscene_still_sends_one_normal(self):
        # Live 2026-10-18: Q1_A4 3.0s with the cutscene over at 3.27s sent no normal, so no
        # A3 came out and the game held the switch.
        q1 = self.run_q1_stint(blackbird_coaxis.DEFAULTS[blackbird_coaxis.Q1_A4] + 0.3)
        self.assertEqual(self.inputs(q1), ["tap"])
        self.assertTrue(q1.q1_switch_out_pending)

    def test_teammate_ultimates_are_reserved_while_a4_waits_for_a5(self):
        for stage, reserved in (
            (blackbird_coaxis.STAGE_OPENED, True),
            (blackbird_coaxis.STAGE_FIRST, True),
            (blackbird_coaxis.STAGE_SECOND, False),
        ):
            with self.subTest(stage=stage):
                char = self.attack_char(stage, unlock_taps=99)
                mate = char.task.chars[1]
                mate.index = 1
                context = mock.Mock()
                self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, context))
                if not reserved:
                    context.reserve_actions.assert_not_called()
                    continue
                self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)
                reservations = context.reserve_actions.call_args.args[0]
                self.assertEqual(len(reservations), 1)
                self.assertEqual(reservations[0].slots, {ActionSlot.ULTIMATE})
                self.assertEqual(reservations[0].target_indices, {1})
                until = context.reserve_actions.call_args.kwargs["until"]
                self.assertFalse(until())
                char.witch_axis_stage = blackbird_coaxis.STAGE_FIRST  # E -> heavy done
                self.assertTrue(until())

    def test_scheme_era_timing_values_carry_over(self):
        saved = {"黑羽b站版Q1到预输入A4(s)": 7.5, "黑羽b站版A1-A3并预输入A4时长(s)": 3.0}
        self.assertEqual(
            blackbird_coaxis.renamed_values(saved),
            {blackbird_coaxis.Q1_A4: 7.5, blackbird_coaxis.A1_A4: 3.0},
        )
        saved[blackbird_coaxis.Q1_A4] = 5.0  # a value under the new name wins
        self.assertNotIn(blackbird_coaxis.Q1_A4, blackbird_coaxis.renamed_values(saved))

    def test_overlap_q1_replaces_the_unfreeze_attacks_with_its_stint(self):
        team = blackbird_team()
        blackbird = team.blackbird
        blackbird.normal_attack = mock.Mock()
        blackbird.lw_skill_icon_ratio = lambda: 0.0
        team.task.add_freeze_duration = mock.Mock()
        blackbird.witch_q1_pending = True
        # Longer than the cutscene + 2.6s, so the freeze record is not cut short.
        blackbird._lw_config()[blackbird_coaxis.Q1_A4] = 4.65
        q1_pressed = _Clock.now
        _Clock.now += 1.5  # cutscene
        duration = blackbird._wait_ultimate_unfreeze(q1_pressed)
        self.assertAlmostEqual(_Clock.now - q1_pressed, 4.65)
        blackbird.normal_attack.assert_called()
        # The freeze record keeps RU's 2.6s after the cutscene.
        self.assertAlmostEqual(duration, 4.1)
        team.task.add_freeze_duration.assert_called_once_with(q1_pressed, duration)
        self.assertFalse(blackbird.witch_q1_pending)

    def test_normals_keep_clicking_until_the_enhanced_skill_lights(self):
        # The string broke: the icon only lights 0.3s after the sixth normal; E goes on the
        # first lit read.
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND, unlock_taps=6)
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        taps = self.assert_clicked_until_skill(char, ["gold_skill", "hold", "tap", "tap"])
        skill_at = [e[1] for e in char.events if e[0] == "gold_skill"][0]
        self.assertAlmostEqual(skill_at, taps[5] + 0.3, delta=0.051)
        # User 2026-10-19: two normals queue A3, as the heavy is released and 0.1s later.
        a3_taps = [e[1] for e in char.events if e[0] == "tap"][-2:]
        self.assertAlmostEqual(a3_taps[1] - a3_taps[0], 0.1, delta=0.011)

    def test_the_heavy_is_held_until_it_is_heard(self):
        # Live 2026-12-26 15:32:33: the set hold ended before the enhanced E did, no heavy came
        # and the A3 normals became A1. A parry or a break freezes the E for up to 0.5s.
        for heard_in, was_heard_at, frozen_at, held in (
            (0.7, 90.0, 0.0, 0.9),  # never shorter than set
            (1.15, 90.0, 0.0, 1.15),  # the usual heavy
            (1.5, 90.0, 0.0, 1.5),
            (9.0, 90.0, 0.0, 1.6),  # missed: no endless hold
            (2.0, 90.0, 100.5, 2.0),  # a freeze during the E
            (9.0, 90.0, 100.5, 2.1),
            (9.0, 90.0, 95.0, 1.6),  # an old one does not count
            (9.0, 0.0, 0.0, 0.9),  # the sound is off: the set hold
            (9.0, -200.0, 0.0, 0.9),
            (1.5, 0.0, 95.0, 1.5),  # the first heavy: another cue was heard before it
        ):
            with self.subTest(heard_in=heard_in, was=was_heard_at, frozen_at=frozen_at):
                char = self.attack_char(blackbird_coaxis.STAGE_SECOND)
                char.clock = 100.0

                def heard(name, char=char, was=was_heard_at, after=heard_in, frozen=frozen_at):
                    if name in (blackbird_coaxis.PARRY, blackbird_coaxis.BOSS_BREAK):
                        return frozen if char.clock >= frozen else 0.0
                    starts = [e[1] for e in char.events if e[0] == "hold_start"]
                    if not starts or char.clock < starts[0] + after:
                        return was
                    return starts[0] + after

                char.task.lw_sound_cue_heard_at = heard
                self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
                started = [e[1] for e in char.events if e[0] == "hold_start"][0]
                names = [e[0] for e in char.events]
                taps = [e[1] for e in char.events[names.index("hold") :] if e[0] == "tap"]
                self.assertAlmostEqual(taps[0] - started, held, delta=0.06)
                self.assertEqual(len(taps), 2)
                self.assertAlmostEqual(taps[1] - taps[0], 0.1, delta=0.011)
                self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_A3_QUEUED)

    def test_a_broken_string_leaves_on_its_new_a3(self):
        # Battle report 2026-12-27 01:13:24: back too late for A5 she went A1 -> A5 on field,
        # 3.4s until the enhanced E; the A3 on the way was heard 1.59s in.
        for heard_after, unlock_taps, leaves_at in (
            (1.6, 35, 1.6),
            (0.4, 35, None),  # the A3 before her return, heard late
            (9.0, 35, None),  # the sound is off: on until the enhanced E lights
            (1.6, 5, None),  # A5 went on, lit before
        ):
            with self.subTest(heard_after=heard_after, unlock_taps=unlock_taps):
                char = self.attack_char(blackbird_coaxis.STAGE_SECOND, unlock_taps=unlock_taps)
                char.clock = 100.0

                def heard(name, char=char, after=heard_after):
                    if name != blackbird_coaxis.BLACKBIRD_A3 or char.clock < 100.0 + after:
                        return 0.0
                    return 100.0 + after

                char.task.lw_sound_cue_heard_at = heard
                self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
                self.assertTrue(coaxis_handoff_pending(char))
                cast = "gold_skill" in self.inputs(char)
                self.assertEqual(cast, leaves_at is None)
                if leaves_at is None:
                    self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_A3_QUEUED)
                else:
                    self.assertAlmostEqual(char.clock - 100.0, leaves_at, delta=0.11)
                    self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)
                    self.assertEqual(getattr(char, "witch_heavy_rounds", 0), 0)
                self.assertEqual(char.a5_owed_before_q2, leaves_at is not None)

    def test_the_string_from_a1_leaves_once_a3_is_heard(self):
        # User 2026-12-26: her clear sounds are the anchors, not the seconds. A3 landed 1.5-2.3s
        # after her entry; leaving before it lost the queued A4.
        for heard_after, was_heard_at, seconds in (
            (1.5, 90.0, 1.5),  # out as soon as it is heard, also before the set time
            (2.0, 90.0, 2.0),
            (0.5, 90.0, 2.4),  # an earlier string's A3 does not count
            (9.0, 90.0, 2.4),  # missed: no endless wait
            (2.0, 0.0, 1.7),  # the sound is off: the set time
            (2.0, -200.0, 1.7),
        ):
            with self.subTest(heard_after=heard_after, was_heard_at=was_heard_at):
                char = self.attack_char(blackbird_coaxis.STAGE_FIRST, unlock_taps=99)
                char.clock = 100.0

                def heard(_name, char=char, before=was_heard_at, after=heard_after):
                    return 100.0 + after if char.clock >= 100.0 + after else before

                char.task.lw_sound_cue_heard_at = heard
                with mock.patch.object(blackbird_coaxis, "first_string_seconds", return_value=1.7):
                    self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
                self.assertAlmostEqual(char.clock - 100.0, seconds, delta=0.06)
                taps = [e[1] for e in char.events if e[0] == "tap"]
                for earlier, later in zip(taps, taps[1:]):
                    self.assertLessEqual(later - earlier, 0.111)
                self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)

    def test_an_enhanced_e_lost_to_a_parry_is_pressed_again(self):
        # Live 2026-12-26 23:53:53 and 2026-12-27 00:10:04: the counter came out instead of the
        # E, the heavy was held for nothing and counted as a round.
        for parry_after, needed, pressed, rounds in (
            (-0.2, 3, 3, 1),  # heard just before the press
            (0.15, 3, 3, 1),  # or just after it
            (0.15, 1, 1, 1),  # it did go out: no other press
            (-1.0, 3, 1, 1),  # an old parry does not count
            (0.15, 99, None, 0),  # never: no heavy, the string starts over
        ):
            with self.subTest(parry_after=parry_after, needed=needed):
                char = self.attack_char(
                    blackbird_coaxis.STAGE_SECOND, presses_needed=needed, blink=0.1
                )
                char.clock = 100.0

                def heard(name, char=char, after=parry_after):
                    presses = [e[1] for e in char.events if e[0] == "gold_skill"]
                    if name != blackbird_coaxis.PARRY or not presses:
                        return 0.0
                    parried_at = presses[0] + after
                    return parried_at if char.clock >= parried_at else 0.0

                char.task.lw_sound_cue_heard_at = heard
                self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
                names = [e[0] for e in char.events]
                if pressed is not None:
                    self.assertEqual(names.count("gold_skill"), pressed)
                self.assertEqual(names.count("hold"), rounds)
                self.assertEqual(getattr(char, "witch_heavy_rounds", 0), rounds)
                stage = blackbird_coaxis.STAGE_A3_QUEUED if rounds else blackbird_coaxis.STAGE_FIRST
                self.assertEqual(char.witch_axis_stage, stage)

    def test_the_q1_string_leaves_once_a3_is_heard(self):
        # Live 2026-12-26 21:04:24: A3 came 0.46s after the set time, she was gone and A4 only
        # played on her return.
        set_time = blackbird_coaxis.DEFAULTS[blackbird_coaxis.Q1_A4] - 3.2
        for heard_after, was_heard_at, seconds in (
            (set_time - 0.1, 90.0, set_time - 0.1),
            (set_time + 0.46, 90.0, set_time + 0.46),
            (0.5, 90.0, set_time + 0.7),  # too soon for the A3 of this string
            (9.0, 90.0, set_time + 0.7),  # missed: no endless wait
            (set_time + 0.46, 0.0, set_time),  # the sound is off: the set time
        ):
            with self.subTest(heard_after=heard_after, was_heard_at=was_heard_at):
                char = self.attack_char(blackbird_coaxis.STAGE_OPENED, unlock_taps=99)
                char.clock = 100.0

                def heard(_name, char=char, before=was_heard_at, after=heard_after):
                    return 100.0 + after if char.clock >= 100.0 + after else before

                char.task.lw_sound_cue_heard_at = heard
                self.assertTrue(blackbird_coaxis.run_q1_stint(char, 3.2))
                self.assertAlmostEqual(char.clock - 100.0, seconds, delta=0.06)

    def test_a_q2_right_after_the_heavy_waits_only_after_a_freeze(self):
        for frozen_at, held in ((0.0, 0.9), (100.5, 2.1)):
            with self.subTest(frozen_at=frozen_at):
                char = self.attack_char(blackbird_coaxis.STAGE_SECOND)
                char.clock = 100.0
                char.task.lw_sound_cue_heard_at = lambda name, frozen=frozen_at: (
                    90.0 if name == blackbird_coaxis.BLACKBIRD_HEAVY else frozen
                )
                char.witch_q2_goes_next = lambda: True
                self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
                started = [e[1] for e in char.events if e[0] == "hold_start"][0]
                a3_taps = [e[1] for e in char.events if e[0] == "tap"][-2:]
                self.assertAlmostEqual(a3_taps[0] - started, held, delta=0.06)
                self.assertAlmostEqual(char.clock, a3_taps[-1], delta=0.02)
                self.assertAlmostEqual(a3_taps[1] - a3_taps[0], 0.1, delta=0.011)

    def test_normals_keep_a_0_1s_beat_from_the_last_ones_start(self):
        # User 2026-10-19: the input and the icon read fit inside the 0.1s (they took 0.15-
        # 0.19s a normal when the 0.1s sleep came after them).
        for stage, unlock_taps in (
            (blackbird_coaxis.STAGE_SECOND, 6),  # waiting for the enhanced E
            (blackbird_coaxis.STAGE_FIRST, 99),  # the A1-A4 normals
        ):
            char = self.attack_char(stage, unlock_taps=unlock_taps)
            tap, read = char.normal_attack, char.lw_skill_icon_ratio

            def slow_tap(char=char, tap=tap):
                tap()
                char.clock += 0.03

            def slow_read(char=char, read=read):
                char.clock += 0.02
                return read()

            char.normal_attack, char.lw_skill_icon_ratio = slow_tap, slow_read
            self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
            taps = [e[1] for e in char.events if e[0] == "tap"][:4]  # the A1-A4 stint is 0.4s
            self.assertEqual(len(taps), 4)
            for earlier, later in zip(taps, taps[1:]):
                self.assertAlmostEqual(later - earlier, 0.1, delta=0.021)
            if stage == blackbird_coaxis.STAGE_SECOND:  # the two A3 normals after the heavy
                a3_taps = [e[1] for e in char.events if e[0] == "tap"][-2:]
                self.assertAlmostEqual(a3_taps[1] - a3_taps[0], 0.1, delta=0.011)

    def test_a_witch_stint_plays_out_without_combat_checks(self):
        # User 2026-10-19: a stint (normals, enhanced E, heavy, A3) is not broken by a check.
        # Live 02:02 (boss alive): RU's boss rule retargeted 2.69s inside one normal.
        from src.lw.coaxis import overlap_stint_active

        for stage in (blackbird_coaxis.STAGE_SECOND, blackbird_coaxis.STAGE_FIRST):
            char = self.attack_char(stage, unlock_taps=3)
            plain = char.normal_attack
            during = []

            def normal(char=char, plain=plain, during=during):
                during.append(overlap_stint_active(char.task))
                plain()

            char.normal_attack = normal
            self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
            self.assertTrue(during and all(during))
            self.assertFalse(overlap_stint_active(char.task))
        combat_task = BaseCombatTask.__new__(BaseCombatTask)
        combat_task.check_team_changed_during_combat = mock.Mock()
        combat_task._lw_overlap_stint_depth = 1
        combat_task._in_combat = False  # the restart dialog check is covered elsewhere
        combat_task.check_combat()
        combat_task.check_team_changed_during_combat.assert_not_called()

    def test_an_overlap_q1_plays_out_without_combat_checks(self):
        # User 2026-10-19: the Q1 opening (press, cutscene, Q1 stint) counts as a stint too.
        from src.char.Blackbird import Blackbird
        from src.lw.blackbird_sub_dps import BlackbirdSubDps
        from src.lw.coaxis import overlap_stint_active

        blackbird = BlackbirdSubDps.__new__(BlackbirdSubDps)
        blackbird.task = SimpleNamespace()
        seen = []
        with mock.patch.object(
            Blackbird, "click_ultimate", autospec=True,
            side_effect=lambda char, *a, **k: seen.append(overlap_stint_active(char.task)),
        ):
            blackbird.witch_q1_pending = True
            blackbird.click_ultimate()
            blackbird.witch_q1_pending = False  # Q2 or outside overlap: checks as usual
            blackbird.click_ultimate()
        self.assertEqual(seen, [True, False])

    def test_an_early_lit_enhanced_skill_is_cast_during_the_plain_normals(self):
        # The string went on from the last stint: A5 lands during the A1-A3 normals.
        char = self.attack_char(blackbird_coaxis.STAGE_FIRST)
        char._lw_config()[blackbird_coaxis.A1_A4] = 1.0
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assertTrue(coaxis_handoff_pending(char))
        taps = self.assert_clicked_until_skill(char, ["gold_skill", "hold", "tap", "tap"])
        skill_at = [e[1] for e in char.events if e[0] == "gold_skill"][0]
        self.assertAlmostEqual(skill_at, taps[0] + 0.3, delta=0.051)
        self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_A3_QUEUED)

    def test_a_lit_read_in_the_q1_stint_does_not_hold_her_from_the_overlap(self):
        # Live 2026-12-26 03:00:52: read lit within Q1's time stop, she stood 4s for an E
        # that needs A5 instead of leaving with A4 queued.
        char = self.run_q1_stint(1.5, unlock_taps=3)
        self.assertEqual(set(self.inputs(char)), {"tap"})
        self.assertAlmostEqual(
            char.clock, blackbird_coaxis.seconds(char, blackbird_coaxis.Q1_A4) - 1.5
        )
        self.assertTrue(char.q1_switch_out_pending)
        self.assertEqual(blackbird_coaxis.stage_after_q1(char), blackbird_coaxis.STAGE_SECOND)

    def test_the_a3_normal_goes_0_1s_after_the_heavy(self):
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND)
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        hold_start = [e[1] for e in char.events if e[0] == "hold_start"][0]
        hold_end = hold_start + [e[1] for e in char.events if e[0] == "hold"][0]
        last_tap = [e[1] for e in char.events if e[0] == "tap"][-1]
        self.assertAlmostEqual(last_tap - hold_end, 0.1, delta=0.011)

    def test_the_a3_normal_also_goes_before_a_due_q2(self):
        # User: 0.1s more for the A3 damage before Q2.
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND)
        char.witch_q2_due = lambda: True
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assert_clicked_until_skill(char, ["gold_skill", "hold", "tap", "tap"])

    def a3_return(self, stand_in, ring_entry=False):
        """She comes back to her A3 string after a stand-in of ``stand_in`` seconds."""

        char = self.attack_char(blackbird_coaxis.STAGE_A3_QUEUED, unlock_taps=1)
        char._lw_config()[blackbird_coaxis.A1_A4] = 0.4
        char.a3_left_at = 50.0
        char.switch_in_requested_at = 50.0 + stand_in
        char.is_current_char = True
        char.has_intro = ring_entry
        return char

    def test_back_within_zankous_overlap_time_the_a3_string_goes_on(self):
        # User 2026-10-18: back within Zankou's configured overlap (0.85 + 0.2s, planner
        # time on top) A3 was still going, so A4 -> A5 -> enhanced E follow.
        window = blackbird_coaxis.A3_RETURN_WINDOW
        char = self.a3_return(window - 0.05)
        self.assertTrue(blackbird_coaxis.a3_continues(char))
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assert_clicked_until_skill(char, ["gold_skill", "hold", "tap", "tap"])
        self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_A3_QUEUED)

    def test_she_dodges_again_once_the_enhanced_e_has_hit(self):
        # User 2027-01-01: the heavy deals little and took half of the health lost since A5.
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND)
        seen, sleep = [], char.sleep

        def watched(duration, *args, **kwargs):
            pressed = [at for name, at in char.events if name == "gold_skill"]
            if pressed:
                blocked = blackbird_coaxis.dodge_block_reason(char) is not None
                seen.append((char.clock - pressed[-1], blocked))
            return sleep(duration, *args, **kwargs)

        char.sleep, char.task.frame = watched, None
        with mock.patch.object(blackbird_coaxis, "low_health", return_value=False):
            self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assertTrue({blocked for _since, blocked in seen} == {True, False}, seen)
        for since, blocked in seen:
            self.assertEqual(blocked, since < blackbird_coaxis.ENHANCED_SKILL_HITS_FOR, since)
        self.assertIsNone(char.enhanced_skill_key_at)  # A5 of the next string is covered again

    def test_a_dodge_heard_late_in_the_enhanced_e_waits_for_its_last_hit(self):
        # Live 2027-01-01 21:18:56: warned at 0.92s and dropped, hit twice in the heavy at 1.28s.
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND)
        char.heavy_tail_running, char.task.frame = True, None
        ends = blackbird_coaxis.ENHANCED_SKILL_HITS_FOR
        for key_at, since, health_low, expected in (
            (None, 0.0, False, 0.0),  # still on the way to A5
            (100.0, 0.3, False, 0.0),  # that hit lands within the E: taken
            (100.0, 0.92, False, ends - 0.92),
            (100.0, 1.1, False, 0.0),  # over: at once
            (100.0, 0.92, True, 0.0),  # low health: at once
        ):
            with (
                self.subTest(key_at=key_at, since=since, health_low=health_low),
                mock.patch.object(blackbird_coaxis, "low_health", return_value=health_low),
            ):
                char.enhanced_skill_key_at, char.clock = key_at, 100.0 + since
                self.assertAlmostEqual(blackbird_coaxis.dodge_delay(char), expected)

    def test_she_takes_hits_only_from_the_queued_a4_to_the_enhanced_e(self):
        # User 2026-12-31: super armor there, a dodge loses the round; A1-A3 dodge as usual.
        stages = blackbird_coaxis
        for stage, stand_in, protected in (
            (stages.STAGE_SECOND, None, True),
            (stages.STAGE_FIRST, None, False),
            (stages.STAGE_A3_QUEUED, 0.5, True),  # back in time: A4 -> A5 -> E -> heavy
            (stages.STAGE_A3_QUEUED, 9.0, False),  # the string restarts at A1
        ):
            with self.subTest(stage=stage, stand_in=stand_in):
                char = self.attack_char(stage, unlock_taps=1 if protected else 99)
                if stand_in is not None:
                    char.a3_left_at, char.switch_in_requested_at = 50.0, 50.0 + stand_in
                seen, attack = [], char.normal_attack
                low = [False]

                def normal_attack(char=char, seen=seen, attack=attack):
                    if any(event[0] == "gold_skill" for event in char.events):
                        return attack()  # the normals behind the heavy: dodged as usual
                    seen.append(blackbird_coaxis.dodge_block_reason(char) is not None)
                    low[0] = True
                    self.assertIsNone(blackbird_coaxis.dodge_block_reason(char))
                    low[0] = False
                    return attack()

                char.normal_attack = normal_attack
                char.task.frame = None
                with mock.patch.object(blackbird_coaxis, "low_health", lambda _frame: low[0]):
                    self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
                    self.assertEqual(set(seen), {protected})
                    # After the heavy she dodges again; with A4 queued she does not.
                    self.assertEqual(
                        blackbird_coaxis.dodge_block_reason(char) is not None, not protected
                    )

    def test_nobody_dodges_once_the_key_back_for_a5_went_out(self):
        from src.lw.blackbird_sub_dps import BlackbirdSubDps

        blackbird = BlackbirdSubDps.__new__(BlackbirdSubDps)
        clock_now = [100.5]
        blackbird.now = lambda: clock_now[0]
        mate = SimpleNamespace(task=SimpleNamespace(chars=[blackbird], frame=None))
        for stage, key_at, now, health_low, blocked in (
            (blackbird_coaxis.STAGE_SECOND, 100.2, 100.5, False, True),
            (blackbird_coaxis.STAGE_SECOND, 100.2, 100.5, True, False),
            (blackbird_coaxis.STAGE_SECOND, 100.2, 101.5, False, False),  # it never came
            (blackbird_coaxis.STAGE_SECOND, 101.3, 101.5, False, False),  # 2.3s: A5 is lost
            (blackbird_coaxis.STAGE_SECOND, 98.0, 98.9, False, False),  # the key before she left
            (blackbird_coaxis.STAGE_FIRST, 100.2, 100.5, False, False),
            (None, 100.2, 100.5, False, False),
        ):
            with self.subTest(stage=stage, key_at=key_at, now=now, health_low=health_low):
                blackbird.witch_axis_stage = stage
                blackbird.switch_in_key_at, blackbird.witch_stint_end = key_at, 99.0
                clock_now[0] = now
                with mock.patch.object(blackbird_coaxis, "low_health", return_value=health_low):
                    reason = blackbird_coaxis.switch_back_block_reason(mate)
                    # The bar on screen is the mate's: her own was low as she left.
                    blackbird.left_with_low_health = True
                    self.assertIsNone(blackbird_coaxis.switch_back_block_reason(mate))
                    blackbird.left_with_low_health = False
                self.assertEqual(reason is not None, blocked)

    def test_back_too_late_for_a5_she_dodges_as_at_a1(self):
        # Live 2027-01-01 22:02:21: back 2.43s after she left, hit for 22% waiting for no A5.
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND)
        char.task.frame, char.witch_stint_end = None, 100.0
        with mock.patch.object(blackbird_coaxis, "low_health", return_value=False):
            for back_at, skill_at, blocked in (
                (101.25, None, True),
                (102.4, None, False),
                (102.4, char.clock, True),  # her enhanced E did go out
                (99.0, None, True),  # she has not been called back yet
            ):
                with self.subTest(back_at=back_at, skill_at=skill_at):
                    char.switch_in_key_at, char.enhanced_skill_key_at = back_at, skill_at
                    for in_tail in (False, True):  # set as soon as she waits for her E
                        char.heavy_tail_running = in_tail
                        reason = blackbird_coaxis.dodge_block_reason(char)
                        self.assertEqual(reason is not None, blocked)

    def test_a_stint_back_too_late_for_a5_dodges_all_along(self):
        for back_at, blocked in ((49.9, True), (52.4, False)):
            with self.subTest(back_at=back_at):
                char = self.attack_char(blackbird_coaxis.STAGE_SECOND, unlock_taps=99)
                char.task.frame, seen, attack = None, [], char.normal_attack
                char.witch_stint_end, char.switch_in_key_at = 49.0, back_at

                def normal_attack(char=char, seen=seen, attack=attack):
                    seen.append(blackbird_coaxis.dodge_block_reason(char) is not None)
                    return attack()

                char.normal_attack = normal_attack
                with mock.patch.object(blackbird_coaxis, "low_health", return_value=False):
                    self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
                self.assertEqual(set(seen), {blocked})

    def test_her_health_is_read_as_she_leaves(self):
        # Live 2027-01-01 21:19:02: back on 27%, the stand-in's full bar kept the dodge off.
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND)
        for health_low in (True, False):
            with mock.patch.object(blackbird_coaxis, "low_health", return_value=health_low):
                blackbird_coaxis.mark_stint_end(char)
            self.assertEqual(char.left_with_low_health, health_low)

    def test_a_missed_enhanced_e_restarts_the_string_at_a1(self):
        # Live 04:16: E stayed locked, no heavy or A3 normal followed, yet the stage stayed
        # A3_QUEUED and the next return wasted another 2s waiting for E.
        window = blackbird_coaxis.A3_RETURN_WINDOW
        char = self.a3_return(window - 0.05)
        char.lw_skill_icon_ratio = lambda: 0.0
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assertNotIn("gold_skill", self.inputs(char))
        self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)

    def test_a_longer_stand_in_or_a_ring_entry_restarts_the_string_at_a1(self):
        window = blackbird_coaxis.A3_RETURN_WINDOW
        for char in (self.a3_return(window + 0.05), self.a3_return(0.5, ring_entry=True)):
            with self.subTest(has_intro=char.has_intro):
                self.assertFalse(blackbird_coaxis.a3_continues(char))
                char.lw_skill_icon_ratio = lambda: 0.0  # A1-A3 does not reach A5
                self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
                self.assertEqual(set(self.inputs(char)), {"tap"})
                self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)

    def test_a_perfect_dodge_on_the_way_in_shortens_the_string_to_a3(self):
        # User 2026-12-26: after a perfect dodge the second normal is A3, usually the third.
        # Live 07:57:40: dodge 0.12s after the switch key. A3 is timed from the dodge key, so
        # a switch that shows later leaves less to press.
        perfect, ordinary = (SoundDodgeOutcome(value, "", 0.0) for value in (True, False))
        full, a3_queued = 1.7, 100.12 + blackbird_coaxis.EVADE_A3_QUEUED
        for dodge_at, result, shown_at, expected in (
            (100.12, perfect, 100.65, a3_queued - 100.65),
            (100.12, perfect, 100.9, a3_queued - 100.9),
            (100.12, perfect, 100.15, full),  # never longer than the plain string
            (100.12, ordinary, 100.65, full),  # A1 or A2 follows an ordinary dodge
            (99.0, perfect, 100.65, full),  # a dodge before the switch was not hers
            (0.0, None, 100.65, full),
        ):
            with self.subTest(dodge_at=dodge_at, result=result, shown_at=shown_at):
                char = self.attack_char(blackbird_coaxis.STAGE_FIRST, unlock_taps=99)
                char._lw_config()[blackbird_coaxis.A1_A4] = full
                char.clock = shown_at
                char.switch_in_requested_at = 100.0
                char.task.last_dodge_time = lambda: dodge_at
                char.task.last_sound_dodge_outcome = lambda: result
                self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
                self.assertAlmostEqual(char.clock - shown_at, expected, delta=0.02)
                self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)

    def test_the_a3_of_a_counter_is_heard_from_the_dodge_on(self):
        # Live 2027-01-01 20:20:38: heard 1.51s after the dodge key and taken for an old one.
        perfect = SoundDodgeOutcome(True, "", 0.0)
        for shown_at in (101.39, 101.7):  # the second: A3 came before she could act
            with self.subTest(shown_at=shown_at):
                char = self.attack_char(blackbird_coaxis.STAGE_FIRST, unlock_taps=99)
                char._lw_config()[blackbird_coaxis.A1_A4] = 1.7
                char.clock, char.switch_in_requested_at = shown_at, 99.7
                char.task.last_dodge_time = lambda: 100.0
                char.task.last_sound_dodge_outcome = lambda: perfect
                char.task.lw_sound_cue_heard_at = lambda _name, c=char: (
                    101.5 if c.clock >= 101.5 else 0.0
                )
                with mock.patch.object(blackbird_coaxis, "cues_work", return_value=True):
                    self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
                self.assertLess(char.clock, max(101.5, shown_at) + 0.15)
                self.assertTrue([e for e in char.events if e[0] == "tap"])

    def test_a_late_counter_sound_does_not_hide_the_a3_of_the_counter(self):
        # Live 2027-01-02 01:15:11: key at 10.12, its sound at 10.88, A3 at 11.93 "not heard".
        char = self.attack_char(blackbird_coaxis.STAGE_FIRST, unlock_taps=99)
        char._lw_config()[blackbird_coaxis.A1_A4] = 1.7
        char.clock, char.switch_in_requested_at = 111.31, 109.15
        char.task.last_dodge_time = lambda: 110.88
        char.task.lw_last_dodge_key_time = lambda: 110.12
        char.task.last_sound_dodge_outcome = lambda: SoundDodgeOutcome(True, "", 0.0)
        char.task.lw_sound_cue_heard_at = lambda _name: 111.93 if char.clock >= 111.93 else 0.0
        with mock.patch.object(blackbird_coaxis, "cues_work", return_value=True):
            self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assertLess(char.clock, 112.05)
        self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)

    def test_skill_test_mode_keeps_the_plain_normals_with_a_lit_icon(self):
        char = self.attack_char(blackbird_coaxis.STAGE_FIRST)
        char.lw_skills_disabled_for_test = lambda: True
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assertEqual(set(self.inputs(char)), {"tap"})
        self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)

    def test_a_locked_enhanced_skill_ends_the_stint_without_the_heavy(self):
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND, unlock_taps=99)
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assertTrue(coaxis_handoff_pending(char))
        self.assert_clicked_until_skill(char, [])  # no E or heavy
        self.assertAlmostEqual(char.clock, UNLOCK_LIMIT, delta=0.06)

    def test_a_stint_ends_once_the_witch_form_has_run_out(self):
        # Live 2027-01-02 00:38:28: she went on for 2.7s out of the form.
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND, unlock_taps=99)
        char.witch_form_ran_out = lambda: char.clock >= 1.0
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assert_clicked_until_skill(char, [])
        self.assertAlmostEqual(char.clock, 1.0, delta=0.15)

    def test_a_switch_in_flash_of_the_icon_is_not_pressed(self):
        # Logs: back from Zankou the icon flashes lit 0.09-0.36s after the switch while the
        # E cannot be cast; reads in the first 0.5s are ignored, a later one counts at once.
        for stage in (blackbird_coaxis.STAGE_FIRST, blackbird_coaxis.STAGE_SECOND):
            with self.subTest(stage=stage):
                char = self.attack_char(stage, unlock_taps=6)
                char._lw_config()[blackbird_coaxis.A1_A4] = 1.0
                char.lw_entry_started_at = 1000.0
                unlock = char.lw_skill_icon_ratio
                char.lw_skill_icon_ratio = lambda: (
                    0.178 if 0.1 <= char.clock < 0.3 else unlock()
                )
                with mock.patch("src.utils.clock.now", lambda: 1000.0 + char.clock):
                    self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
                taps = [e[1] for e in char.events if e[0] == "tap"]
                skill_at = [e[1] for e in char.events if e[0] == "gold_skill"]
                self.assertEqual(len(skill_at), 1)
                self.assertAlmostEqual(skill_at[0], taps[5] + 0.3, delta=0.051)
                self.assertTrue(any(
                    "switch-in flash window" in str(c.args[0])
                    for c in char.logger.info.call_args_list
                ))

    def test_the_heavy_follows_one_e_press_after_the_configured_gap(self):
        # All 81 live casts went out on the first press; waiting for the confirmation
        # added 0.21-0.54s between E and the heavy.
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND, presses_needed=2)
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assert_clicked_until_skill(char, ["gold_skill", "hold", "tap", "tap"])
        skill_at = [e[1] for e in char.events if e[0] == "gold_skill"][0]
        hold_at = [e[1] for e in char.events if e[0] == "hold_start"][0]
        gap = blackbird_coaxis.seconds(char, blackbird_coaxis.SKILL_HEAVY)
        self.assertAlmostEqual(hold_at - skill_at, gap, delta=0.011)

    def test_a_faint_icon_below_the_lit_ratio_is_not_pressed(self):
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND)
        char.lw_skill_icon_ratio = lambda: 0.01  # a few white pixels from a switch-in effect
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assert_clicked_until_skill(char, [])

    def test_outside_the_witch_form_overlap_yields_without_input(self):
        char = self.run_stint(None)
        self.assertEqual(self.inputs(char), [])
        self.assertIsNone(char.witch_axis_stage)

    def test_skill_test_mode_keeps_the_normals_but_not_the_enhanced_skill(self):
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND)
        char.lw_skills_disabled_for_test = lambda: True
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assert_clicked_until_skill(char, [])  # no enhanced E, so no heavy
        self.assertAlmostEqual(char.clock, UNLOCK_LIMIT, delta=0.06)

    def test_dodge_during_charge_releases_input_and_restarts_the_string(self):
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND, dodge_times=(1.3,)
        )
        self.assertFalse(blackbird_coaxis.perform_blackbird_axis(char, None))
        self.assertIsNone(char._heavy_started_at)
        self.assertFalse(coaxis_handoff_pending(char))
        self.assertEqual(self.inputs(char)[-1], "hold")  # no stale queued normal
        self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)

    def test_manual_stop_during_charge_releases_input(self):
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND)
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

    def witch_team(self, stage=blackbird_coaxis.STAGE_FIRST):
        """Blackbird on field with overlap on, in a Witch form or about to open one."""

        team = blackbird_team()
        team.blackbird._lw_config().update({
            MODE: MODE_ZANKOU_OPENING_WITCH,
        })
        # Q1 is off cooldown and charged: one enhanced E -> heavy round and Q2 is due.
        team.blackbird.q1_cooldown_left = lambda: 0.0
        team.blackbird._q1_has_energy = lambda: True
        team.zankou.lw_stored_flame = True
        team.blackbird.opening_turn_complete = True
        team.blackbird.dark_star_opened = True
        team.blackbird.is_cycle_full = lambda: False
        team.blackbird.in_ult = stage is not None
        team.blackbird.witch_axis_stage = stage
        team.blackbird.round_start = _Clock.now  # the round started while she was off field
        team.put_on_field(team.blackbird)
        casts = []
        blackbird = team.blackbird

        def click_ultimate():
            casts.append("Q2" if blackbird.in_ult else "Q1")
            team.state["ult"] = not blackbird.in_ult  # Q2 puts the ultimate on cooldown
            return True

        blackbird.click_ultimate = click_ultimate
        blackbird.click_skill = lambda **_: casts.append("E") or True
        blackbird.perform_in_ult = lambda *_: casts.append("enhanced E stand")
        return team, casts

    def opening_after_sakiri(self):
        """Live 2026-12-25 19:28: the opening's Dark Star and gold E are done, Blackbird's E
        cools down, Sakiri just cast her Q; both Q1 and Zankou's ultimate are ready."""

        _Clock.now = 100.0
        team, casts = self.witch_team(stage=None)
        blackbird, sakiri = team.blackbird, team.sakiri
        blackbird._lw_config()[OPENING_Q1_FIRST] = True
        blackbird.opening_turn_complete = False
        blackbird.dark_star_opened = False
        team.state["skill"] = False
        sakiri.last_ultimate_time = _Clock.now
        sakiri.index, team.task.cds = 3, {}
        team.task.find_element_reaction_target = lambda _char: None
        for char in team.task.chars:
            char.last_perform, char.last_switch_time = 0, -1
        for char in (sakiri, team.requiem):
            char.combat_plan = char.plan  # nothing of their own to do
            char.skill_available = lambda: False
            char.ultimate_available = lambda check_color=True: False
        sakiri.is_cycle_full = team.zankou.is_cycle_full = lambda: False
        team.zankou.skill_available = lambda: False
        team.zankou.lw_skills_disabled_for_test = lambda: False
        team.put_on_field(sakiri)
        planner = CombatPlanner(team.task)
        planner.reset(team.task.chars)
        return team, casts, planner

    def test_opening_goes_sakiri_q_then_blackbird_q1_then_zankou_ultimate(self):
        # User 2026-12-26. Her ring is not full; a ring reaction elsewhere must not cut in.
        team, casts, planner = self.opening_after_sakiri()
        blackbird = team.blackbird
        self.assertIs(blackbird.setup_step(), SetupStep.LATE)

        self.assertIs(planner.decide_switch(team.sakiri).target, blackbird)
        team.put_on_field(blackbird)
        planner.record_switch(blackbird)
        planner.perform_current_char(blackbird)

        self.assertEqual(casts, ["Q1"])
        # A4 is not kept waiting: his ultimate may go at once and she starts over at A1.
        self.assertEqual(blackbird.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)
        self.assertFalse(blackbird_coaxis.a5_stint_pending(blackbird))
        blackbird.is_cycle_full = lambda: True  # Q1 filled her ring: no Dark Star detour
        self.assertIs(blackbird.setup_step(), SetupStep.LATE)
        decision = planner.decide_switch(blackbird)
        self.assertIs(decision.target, team.zankou)
        self.assertIn("zankou ultimate due", decision.reason)

        team.zankou.last_ultimate_time = _Clock.now + 0.1
        _Clock.now += 1.0
        self.assertFalse(blackbird._zankou_follows_opening_q1())

    def test_zankou_ultimate_stays_first_outside_that_opening(self):
        def q1_cooling(team):
            team.state["ult"] = False

        def switched_off(team):
            team.blackbird._lw_config()[OPENING_Q1_FIRST] = False

        def not_configured(team):  # the default, user choice 2026-12-26
            del team.blackbird._lw_config()[OPENING_Q1_FIRST]

        for change in (q1_cooling, switched_off, not_configured):
            with self.subTest(change.__name__):
                team, _casts, planner = self.opening_after_sakiri()
                change(team)
                self.assertFalse(team.blackbird.opening_q1_goes_first())
                self.assertIs(planner.decide_switch(team.sakiri).target, team.zankou)

    def test_in_later_rounds_a_ready_q1_outside_the_witch_form_goes_first_too(self):
        # User 2026-12-26: it supports his ultimate and its time stop costs no game time.
        team, casts, planner = self.opening_after_sakiri()
        blackbird = team.blackbird
        blackbird.opening_turn_complete = True
        team.state["skill"] = True
        self.assertIs(planner.decide_switch(team.sakiri).target, blackbird)
        team.put_on_field(blackbird)
        planner.record_switch(blackbird)
        planner.perform_current_char(blackbird)
        self.assertEqual(casts, ["E", "Q1"])  # her ready E goes along
        blackbird.is_cycle_full = lambda: True  # the ring it filled does not go first
        self.assertIs(planner.decide_switch(blackbird).target, team.zankou)

    def test_q2_waits_while_zankous_ultimate_goes_next(self):
        # The Witch form supports it and Q2 would close the form.
        team, casts = self.heavy_turn("never", zankou_ready=True)
        self.assertEqual(casts, [])
        self.assertTrue(team.blackbird.in_ult)

    def test_opening_q1_supports_zankou_without_sakiri_too(self):
        # User 2026-12-26: the order is about her Q1 supporting him, not about Sakiri. He is
        # on field with his ultimate ready (say the gold E never lit): he leaves for her Q1.
        team, casts, planner = self.opening_after_sakiri()
        blackbird, zankou = team.blackbird, team.zankou
        team.sakiri.is_dead = True
        zankou.click_ultimate = mock.Mock(return_value=True)
        zankou.has_intro = False
        team.put_on_field(zankou)
        planner.record_switch(zankou)
        planner.perform_current_char(zankou)
        zankou.click_ultimate.assert_not_called()
        self.assertIs(planner.decide_switch(zankou).target, blackbird)

        team.put_on_field(blackbird)
        planner.record_switch(blackbird)
        planner.perform_current_char(blackbird)
        self.assertEqual(casts, ["Q1"])
        self.assertIs(planner.decide_switch(blackbird).target, zankou)

        team.put_on_field(zankou)
        self.assertFalse(zankou._opening_q1_goes_first())  # his ultimate goes now

    def test_opening_q1_without_effect_does_not_hold_zankou(self):
        team, _casts, planner = self.opening_after_sakiri()
        blackbird = team.blackbird
        blackbird.click_ultimate = lambda: False
        team.put_on_field(blackbird)
        planner.record_switch(blackbird)
        planner.perform_current_char(blackbird)

        self.assertIsNone(blackbird.witch_axis_stage)
        self.assertIs(planner.decide_switch(blackbird).target, team.zankou)

    def test_portrait_counts_as_redrawn_from_the_witch_q1_press(self):
        team, casts = self.witch_team(stage=None)
        team.state["zankou_ult"] = False
        blackbird = team.blackbird
        self.assertFalse(blackbird.lw_portrait_unreliable())
        seen = []
        cast = blackbird.click_ultimate

        def click_ultimate():
            seen.append(blackbird.lw_portrait_unreliable())  # before in_ult is set
            return cast()

        blackbird.click_ultimate = click_ultimate
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True):
            _run_entry(team.blackbird)
        self.assertEqual(casts, ["E", "Q1"])
        self.assertEqual(seen, [True])
        self.assertFalse(blackbird.witch_q1_casting)
        self.assertTrue(blackbird.lw_portrait_unreliable())  # in_ult from here on

    def test_witch_q1_starts_overlap_stints_instead_of_standing_on_field(self):
        team, casts = self.witch_team(stage=None)
        team.state["zankou_ult"] = False
        self.assertIs(team.blackbird.setup_step(), SetupStep.OPEN)
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True):
            _run_entry(team.blackbird)
        self.assertEqual(casts, ["E", "Q1"])
        self.assertTrue(team.blackbird.in_ult)
        self.assertEqual(team.blackbird.witch_axis_stage, blackbird_coaxis.STAGE_OPENED)

    def test_q2_wait_ends_once_the_icon_is_lit_or_cooling(self):
        # RU waited 2s + 4s for a cooldown while attacking; a refilled Q1 never shows one.
        for cooling, lit in ((False, True), (True, False)):
            with self.subTest(cooling=cooling, lit=lit):
                team, _ = self.witch_team()
                blackbird = team.blackbird
                blackbird.has_cd = lambda _box: cooling
                blackbird.ultimate_available = lambda check_color=True: lit
                blackbird._click_during_ultimate_unfreeze = mock.Mock()
                team.task.lw_add_freeze_duration = mock.Mock()
                team.task.wait_until = lambda cond, post_action=None, time_out=0: cond()
                with mock.patch("src.utils.clock.now", return_value=102.5):
                    duration = blackbird._wait_ultimate_unfreeze(100.0)
                self.assertAlmostEqual(duration, 2.5)
                team.task.lw_add_freeze_duration.assert_called_once_with(
                    100.0, 2.5, cause="ultimate"
                )

    def test_q2_for_time_opens_the_next_witch_form_when_q1_is_lit(self):
        for q1_lit, expected in ((True, ["Q2", "E", "Q1"]), (False, ["Q2"])):
            with self.subTest(q1_lit=q1_lit):
                team, casts = self.witch_team()
                team.state["zankou_ult"] = False
                blackbird = team.blackbird
                team.state["main_ult"] = False
                blackbird.witch_field_used = blackbird_coaxis.WITCH_Q2_AT
                blackbird.q1_cooldown_left = lambda: 9.0

                def click_ultimate(blackbird=blackbird, casts=casts, q1_lit=q1_lit):
                    casts.append("Q2" if blackbird.in_ult else "Q1")
                    team.state["ult"] = q1_lit and blackbird.in_ult  # refilled after Q2
                    return True

                blackbird.click_ultimate = click_ultimate
                with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True):
                    _run_entry(blackbird)
                self.assertEqual(casts, expected)

    def enter(self, blackbird, stint=None):
        stint = stint or (lambda _char, _context: True)
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", side_effect=stint):
            _run_entry(blackbird)

    def test_witch_stints_keep_q2_until_the_form_is_about_to_run_out(self):
        team, casts = self.witch_team()
        team.state["main_ult"] = False
        blackbird = team.blackbird
        blackbird.q1_cooldown_left = lambda: 9.0
        blackbird.witch_heavy_rounds = 4  # however many rounds are done
        for used in (0.0, blackbird_coaxis.WITCH_Q2_AT - 0.5):
            blackbird.witch_field_used = used
            self.enter(blackbird)
            self.assertEqual(casts, [])
            self.assertTrue(blackbird.in_ult)
        blackbird.witch_field_used = blackbird_coaxis.WITCH_Q2_AT
        self.enter(blackbird)
        self.assertEqual(casts[0], "Q2")
        self.assertFalse(blackbird.in_ult)
        self.assertIsNone(blackbird.witch_axis_stage)
        self.assertEqual(blackbird.witch_heavy_rounds, 0)

    def test_q2_goes_once_q1_can_follow_it(self):
        # User 2027-01-02: three quick rounds closed the form 1-3s before Q1 was ready.
        for rounds, left, due in (
            (3, 3.0, False),  # a fourth round instead
            (4, 2.0, True),  # Q2, then E covers the rest
            (1, 0.0, True),  # a slow round: no need for three
            (0, 0.0, False),
            (3, float("inf"), False),  # taken over: nobody saw Q1 go out
        ):
            with self.subTest(rounds=rounds, left=left):
                team, casts = self.witch_team()
                team.state["main_ult"] = False
                blackbird = team.blackbird
                blackbird.witch_field_used = 0.0
                blackbird.witch_heavy_rounds = rounds
                blackbird.q1_cooldown_left = lambda left=left: left
                self.assertEqual(blackbird.witch_q2_due(), due)
                self.enter(blackbird)
                self.assertEqual(casts[:1], ["Q2"] if due else [])

    def test_q2_waits_for_q1s_energy(self):
        # Live 2027-01-02 01:56:37: closed after 5.6s with Q1 off cooldown at 72% energy.
        team, _ = self.witch_team()
        blackbird = team.blackbird
        del blackbird._q1_has_energy
        blackbird.witch_heavy_rounds = 1
        for used, due in ((5.6, False), (blackbird_coaxis.Q1_ENERGY_AT, True)):
            blackbird.witch_field_used = used
            self.assertEqual(blackbird.witch_q2_due(), due)

    def test_a_due_q2_does_not_cut_off_what_she_left_queued(self):
        for stage in (blackbird_coaxis.STAGE_SECOND, blackbird_coaxis.STAGE_A3_QUEUED):
            with self.subTest(stage=stage):
                team, casts = self.witch_team(stage=stage)
                team.state["main_ult"] = team.state["zankou_ult"] = False
                blackbird = team.blackbird
                blackbird.witch_field_used = 0.0
                blackbird.witch_heavy_rounds = 1
                before_stint = []
                with mock.patch.object(blackbird_coaxis, "a3_continues", return_value=True):
                    self.enter(blackbird, lambda *_: before_stint.append(list(casts)) or True)
                self.assertEqual(before_stint[:1], [[]])

    def test_q1_cooldown_counts_from_the_form_without_time_stops(self):
        team, _ = self.witch_team()
        blackbird = team.blackbird
        del blackbird.q1_cooldown_left
        self.assertEqual(blackbird.q1_cooldown_left(), float("inf"))
        blackbird.start_witch_axis()
        team.task.time_elapsed_accounting_for_freeze = lambda start: _Clock.now - start - 4.0
        _Clock.now += 22.5
        self.assertAlmostEqual(blackbird.q1_cooldown_left(), 1.5)

    def test_e_bridges_the_last_of_q1s_cooldown(self):
        # Before, a Q1 not lit right after Q2 sent her off without even her E.
        for left, skill, followed in ((1.5, True, True), (4.0, True, False), (1.5, False, False)):
            with self.subTest(left=left, skill=skill):
                team, casts = self.witch_team()
                team.state["main_ult"] = False
                blackbird = team.blackbird
                blackbird.witch_field_used = blackbird_coaxis.WITCH_Q2_AT
                ready_at = _Clock.now + left
                blackbird.q1_cooldown_left = lambda ready_at=ready_at: ready_at - _Clock.now
                blackbird.skill_available = lambda *_a, skill=skill: skill

                def normals(seconds, *_a, **_k):
                    _Clock.now += seconds

                def ready(*_a, blackbird=blackbird, ready_at=ready_at):
                    return blackbird.in_ult or _Clock.now >= ready_at

                blackbird.continues_normal_attack = normals
                blackbird.ultimate_available = ready
                self.enter(blackbird)
                self.assertEqual(casts, ["Q2", "E", "Q1"] if followed else ["Q2"])

    def test_q2_goes_on_the_spot_once_the_due_heavy_is_done(self):
        # User: after the enhanced E -> heavy that makes it due, Q2 right away, no round trip.
        team, casts = self.witch_team(stage=blackbird_coaxis.STAGE_SECOND)
        team.state["zankou_ult"] = False
        team.state["main_ult"] = False
        blackbird = team.blackbird
        blackbird.witch_field_used = 0.0
        blackbird.witch_heavy_rounds = 0

        def heavy_stint(char, _context):
            char.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
            char.witch_heavy_rounds += 1
            return True

        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", heavy_stint):
            _run_entry(blackbird)
        self.assertEqual(casts[0], "Q2")

    def sakiri_ready_from(self, team, casts, after):
        """Sakiri's Q lights once ``after`` was cast (None: from the start)."""

        team.sakiri.ultimate_buff_pending = lambda: after is None or after in casts

    def heavy_turn(self, sakiri_after, zankou_ready=False):
        team, casts = self.witch_team(stage=blackbird_coaxis.STAGE_SECOND)
        team.state["main_ult"] = False
        team.state["zankou_ult"] = zankou_ready
        blackbird = team.blackbird
        blackbird.witch_field_used = 0.0
        blackbird.witch_heavy_rounds = 0

        def click_ultimate():
            casts.append("Q2" if blackbird.in_ult else "Q1")
            team.state["ult"] = blackbird.in_ult  # Q1 refilled while the form was on
            return True

        def heavy_stint(char, _context):
            char.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
            char.witch_heavy_rounds += 1
            return True

        blackbird.click_ultimate = click_ultimate
        if sakiri_after != "never":
            self.sakiri_ready_from(team, casts, sakiri_after)
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", heavy_stint):
            _run_entry(blackbird)
        return team, casts

    def test_a_witch_form_that_ran_out_is_not_closed_with_the_next_q1(self):
        # Live 2027-01-02 00:38:31: that Q opened a new form and it was taken for closed.
        for on_screen, expected in ((False, ["E", "Q1"]), (True, ["Q2", "E", "Q1"]), (None, ["Q2", "E", "Q1"])):
            with self.subTest(on_screen=on_screen):
                team, casts = self.witch_team()
                team.state["main_ult"] = team.state["zankou_ult"] = False
                blackbird = team.blackbird
                blackbird.witch_field_used = 15.5
                blackbird.sync_witch_form_with_screen = lambda _coaxis: None
                blackbird.witch_form_on_screen = lambda on_screen=on_screen, **_kw: on_screen

                def click_ultimate(blackbird=blackbird, casts=casts, team=team):
                    casts.append("Q2" if blackbird.in_ult else "Q1")
                    team.state["ult"] = blackbird.in_ult
                    return True

                blackbird.click_ultimate = click_ultimate
                team.state["ult"] = True
                with mock.patch.object(
                    blackbird_coaxis, "perform_blackbird_axis", return_value=True
                ):
                    _run_entry(blackbird)
                self.assertEqual(casts, expected)
                self.assertTrue(blackbird.in_ult)

    def test_beside_nitsa_the_new_witch_form_gets_its_own_stint_after_q1(self):
        # Live 2027-01-02 00:09:18: the planner skipped the second overlap of one entry, her full
        # ring took Requiem in while A4 was queued and A5 was lost.
        from src.lw import nitsa_blackbird_axis

        from src.combat.planner import ActionIntent

        for nitsa, stints in ((object(), 2), (None, 1)):
            with self.subTest(nitsa=bool(nitsa)):
                ran, yielded = [], set()

                def axis(char, _context, ran=ran):
                    ran.append(char.witch_axis_stage)
                    if len(ran) == 1:
                        char.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
                        char.witch_heavy_rounds += 1
                    return True

                def first_time(action, _context, yielded=yielded):  # as the planner does
                    new = action.identity_key() not in yielded
                    yielded.add(action.identity_key())
                    return new

                with (
                    mock.patch.object(nitsa_blackbird_axis, "gap_nitsa", return_value=nitsa),
                    mock.patch.object(nitsa_blackbird_axis, "perform_axis", side_effect=axis),
                    mock.patch.object(ActionIntent, "is_allowed", first_time),
                ):
                    _team, casts = self.heavy_turn("never")
                self.assertEqual(casts, ["Q2", "E", "Q1"])
                self.assertEqual(len(ran), stints)

    def test_a_ready_sakiri_q_ends_her_turn_between_heavy_q2_e_and_q1(self):
        # User 2026-12-26; live 05:29:27: heavy -> Q2 -> E -> Q1 kept her on field for 12s.
        for after, expected in (
            ("never", ["Q2", "E", "Q1"]), (None, []), ("Q2", ["Q2"]), ("E", ["Q2", "E"]),
        ):
            with self.subTest(sakiri_ready_after=after):
                _team, casts = self.heavy_turn(after)
                self.assertEqual(casts, expected)

    def test_sakiri_comes_in_for_that_q_and_the_due_q2_stays_due(self):
        team, casts = self.heavy_turn(None, zankou_ready=True)
        blackbird, sakiri = team.blackbird, team.sakiri
        sakiri.index, team.task.cds = 3, {}
        sakiri.resource_cache_confirmed, sakiri.last_resource_probe = False, 0.0
        team.task.find_element_reaction_target = lambda _char: None
        for char in team.task.chars:
            char.last_perform, char.last_switch_time = 0, -1
        planner = CombatPlanner(team.task)
        planner.reset(team.task.chars)
        # Zankou's ultimate is ready too: it waits for the buff, and goes first while it is on.
        self.assertTrue(team.zankou.ultimate_available())
        self.assertIs(planner.decide_switch(blackbird).target, team.zankou)
        sakiri.last_ultimate_time = _Clock.now - 30.0
        self.assertIs(planner.decide_switch(blackbird).target, sakiri)
        self.assertTrue(blackbird.witch_q2_wanted())
        self.assertEqual(casts, [])

    def test_a_due_q2_waits_for_the_a5_of_a_restarted_string(self):
        # Live 2026-12-27 01:21:14: back 12.9s into the form, Q2 cut A5 -> E -> heavy off.
        for used, owed, stage, wanted in (
            (12.9, True, blackbird_coaxis.STAGE_SECOND, False),
            (12.9, False, blackbird_coaxis.STAGE_SECOND, True),
            (12.9, True, blackbird_coaxis.STAGE_FIRST, True),  # a dodge broke it again
            (13.5, True, blackbird_coaxis.STAGE_SECOND, True),  # the form would run out
        ):
            with self.subTest(used=used, owed=owed, stage=stage):
                team, _casts = self.witch_team(stage=stage)
                blackbird = team.blackbird
                blackbird.witch_field_used, blackbird.witch_stint_start = used, -1.0
                blackbird.a5_owed_before_q2 = owed
                self.assertEqual(blackbird.witch_q2_wanted(), wanted)

    def test_a_queued_a4_is_not_dropped_for_sakiris_q(self):
        team, casts = self.witch_team(stage=blackbird_coaxis.STAGE_SECOND)
        self.sakiri_ready_from(team, casts, None)
        self.assertFalse(team.blackbird.sakiri_q_goes_now())

    def test_a_queued_a4_never_takes_the_on_the_spot_q2(self):
        team, casts = self.witch_team(stage=blackbird_coaxis.STAGE_FIRST)
        team.state["main_ult"] = False
        blackbird = team.blackbird
        blackbird.witch_field_used = 0.0

        def a4_stint(char, _context):
            char.witch_axis_stage = blackbird_coaxis.STAGE_SECOND
            return True

        blackbird.witch_heavy_rounds = 0  # not due on entry
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", a4_stint):
            _run_entry(blackbird)
        self.assertEqual(casts, [])

    def test_an_unheard_a3_waits_less_with_nitsa_in_the_gap(self):
        char = SimpleNamespace()
        gap = "src.lw.nitsa_blackbird_axis.gap_nitsa"
        for nitsa, later in ((None, 0.7), (object(), 0.1)):
            with mock.patch(gap, return_value=nitsa):
                self.assertEqual(blackbird_coaxis._a3_heard_later(char), later)

    def test_a_heavy_after_a_cast_enhanced_e_counts_one_round(self):
        self.assertEqual(self.run_stint(blackbird_coaxis.STAGE_SECOND).witch_heavy_rounds, 1)
        missed = self.attack_char(blackbird_coaxis.STAGE_SECOND, unlock_taps=99)
        blackbird_coaxis.perform_blackbird_axis(missed, None)
        self.assertEqual(getattr(missed, "witch_heavy_rounds", 0), 0)  # no E, no round

    def test_dark_star_q1_hands_off_to_zankou_and_opens_dark_star_after_the_heavy(self):
        # User-tested: Requiem's ring entry (Dark Star) breaks the queued A4, so the Q1 that
        # opens the round goes Zankou's overlap -> Blackbird E -> heavy -> Requiem's ring.
        team, casts = self.witch_team(stage=None)
        team.state["zankou_ult"] = False
        blackbird = team.blackbird
        for index, mate in enumerate(team.task.chars):
            mate.index = index
        context = mock.Mock()
        context.has_strict_route.return_value = False
        plan = bind_plan(blackbird, context)
        flow = plan.entry()
        try:
            action = flow.send(None)
            while True:
                action = flow.send(bool(action.is_allowed(context) and action.execute(context)))
        except StopIteration:
            pass
        self.assertEqual(casts, ["E", "Q1"])
        context.request_route.assert_not_called()
        self.assertTrue(blackbird.dark_star_after_heavy)
        self.assertEqual(blackbird.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)
        context.reserve_actions.assert_called_once()
        self.assertIs(blackbird.a4_partner(), team.zankou)

    def test_dark_star_waits_for_the_heavy_stint(self):
        for stage, opened in (
            (blackbird_coaxis.STAGE_FIRST, False),  # A1-A3 queues A4 again: not yet
            (blackbird_coaxis.STAGE_SECOND, True),  # A5 -> E -> heavy: now
        ):
            with self.subTest(stage=stage):
                # A1-A3 does not reach A5 here; the A5 stint does.
                char = self.attack_char(stage, unlock_taps=1 if opened else 99)
                char.task.chars[1].index = 1
                char._cycle_full = True
                char.dark_star_after_heavy = True
                char.open_dark_star_with_requiem = mock.Mock(return_value=True)
                context = mock.Mock()
                self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, context))
                self.assertEqual(char.open_dark_star_with_requiem.called, opened)
                self.assertEqual(char.dark_star_after_heavy, not opened)

    def test_a_ring_not_full_after_the_heavy_plays_on_instead_of_waiting(self):
        # User 2026-11-17: the Dark Star route stood her on field 3s for a ring not full
        # (live 11-13 23:43, 11-17 01:32).
        char = self.attack_char(blackbird_coaxis.STAGE_SECOND, unlock_taps=1)
        char.task.chars[1].index = 1
        char._cycle_full = False
        char.dark_star_after_heavy = True
        char.open_dark_star_with_requiem = mock.Mock(return_value=True)
        context = mock.Mock()
        self.assertTrue(blackbird_coaxis.perform_blackbird_axis(char, context))
        char.open_dark_star_with_requiem.assert_not_called()
        context.request_route.assert_not_called()
        self.assertFalse(char.dark_star_after_heavy)

    def test_only_zankou_may_take_over_while_a4_waits(self):
        team, _ = self.witch_team(stage=blackbird_coaxis.STAGE_SECOND)
        self.assertTrue(setup_allows_switch_in(team.zankou))
        self.assertFalse(setup_allows_switch_in(team.requiem))
        self.assertFalse(setup_allows_switch_in(team.sakiri))
        team.blackbird.witch_axis_stage = blackbird_coaxis.STAGE_FIRST  # after the heavy
        self.assertIsNone(team.blackbird.a4_partner())

    def test_zankous_full_ring_takes_the_flame_before_her_queued_a4(self):
        # User 2026-11-07: stored flame is the core. Live 14:06:27: Zankou's full ring was
        # taken back to her A4, whose A5 then never lit.
        team, _ = self.witch_team(stage=blackbird_coaxis.STAGE_SECOND)
        blackbird, zankou = team.blackbird, team.zankou
        blackbird.opening_round_done = True
        zankou.lw_stored_flame = False
        zankou.ultimate_available = lambda check_color=True: True
        team.put_on_field(zankou)
        zankou.is_cycle_full = lambda: False
        self.assertIs(blackbird.setup_step(), SetupStep.FLAME)
        self.assertIs(blackbird.a4_partner(), zankou)  # ring not full: A4 is still kept
        zankou.is_cycle_full = lambda: True
        self.assertIsNone(blackbird.a4_partner())
        self.assertTrue(setup_allows_switch_in(team.requiem))
        self.assertNotIn(
            FieldClaimLevel.STRICT, [claim.level for claim in bind_plan(blackbird, None).claims]
        )
        self.assertTrue(setup_relay(zankou))
        perform_setup_relay(zankou)
        self.assertEqual(blackbird.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)

    def test_a_ring_kept_for_zankou_opens_dark_star_on_entry(self):
        # User 2026-11-07: live 14:06:40 she played one more enhanced E -> heavy first.
        team, _ = self.witch_team(stage=blackbird_coaxis.STAGE_A3_QUEUED)
        blackbird = team.blackbird
        blackbird.opening_round_done = True
        blackbird.dark_star_after_heavy = True
        team.sakiri.last_ultimate_time = _Clock.now
        team.put_on_field(team.requiem)
        team.requiem.is_cycle_full = lambda: False
        self.assertIn(blackbird.setup_step(), (SetupStep.OPEN, SetupStep.OPEN_WAIT))
        self.assertTrue(blackbird.dark_star_ring_kept_for_zankou())
        reasons = [claim.reason for claim in bind_plan(blackbird, None).claims]
        self.assertIn("blackbird opens dark star for zankou", reasons)

    def test_only_zankou_may_take_over_right_after_the_q1_stint(self):
        # Live 10-19: Q2 -> E -> Q1 in one turn, then Sakiri's ultimate claim took the switch
        # before her hand-off moved the stage on; A4 was lost.
        team, _ = self.witch_team(stage=blackbird_coaxis.STAGE_OPENED)
        team.blackbird.witch_q1_tail_stage = None  # the Q1 stint queued A4
        self.assertTrue(setup_allows_switch_in(team.zankou))
        self.assertFalse(setup_allows_switch_in(team.requiem))
        self.assertFalse(setup_allows_switch_in(team.sakiri))
        # The opening Q1 before Zankou's ultimate: nothing is queued.
        team.blackbird.witch_q1_tail_stage = blackbird_coaxis.STAGE_FIRST
        self.assertIsNone(team.blackbird.a4_partner())

    def test_a_ready_sakiri_ultimate_waits_for_the_a4_after_the_q1_stint(self):
        team, _ = self.witch_team(stage=blackbird_coaxis.STAGE_OPENED)
        blackbird, sakiri = team.blackbird, team.sakiri
        blackbird.witch_q1_tail_stage = None
        sakiri.index, team.task.cds = 3, {}
        for char in team.task.chars:
            char.last_perform, char.last_switch_time = 0, -1
        sakiri.team_has_main_dps = lambda: True
        sakiri.lw_skills_disabled_for_test = lambda: False
        sakiri.needs_resource_probe = lambda: False
        sakiri.recently_used_resource = lambda: False
        sakiri.skill_available = lambda: False
        sakiri.ultimate_available = lambda: True
        sakiri.ultimate_ready_now = lambda: True
        sakiri._support_setting_enabled = lambda _key: True
        for char in (team.requiem, team.zankou):
            char.skill_available = lambda: False
            char.ultimate_available = lambda check_color=True: False
        blackbird.setup_step = lambda: SetupStep.IDLE  # live: no round step held Sakiri back
        planner = CombatPlanner(team.task)
        planner.reset(team.task.chars)
        self.assertIsNot(planner.decide_switch(blackbird).target, sakiri)
        blackbird.witch_q1_tail_stage = blackbird_coaxis.STAGE_FIRST  # nothing queued
        self.assertIs(planner.decide_switch(blackbird).target, sakiri)

    def test_queued_a4_claims_the_next_switch_after_one_partner(self):
        team, _ = self.witch_team(stage=blackbird_coaxis.STAGE_SECOND)
        blackbird = team.blackbird
        team.put_on_field(team.requiem)
        claims = bind_plan(blackbird, None).claims
        self.assertEqual([claim.level for claim in claims], [FieldClaimLevel.STRICT])
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_FIRST  # after E -> heavy
        self.assertNotIn(
            FieldClaimLevel.STRICT, [claim.level for claim in bind_plan(blackbird, None).claims]
        )
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_SECOND
        team.put_on_field(blackbird)  # on field she claims nothing
        self.assertNotIn(
            FieldClaimLevel.STRICT, [claim.level for claim in bind_plan(blackbird, None).claims]
        )

    def test_q1_goes_out_inside_dark_star_after_a_ready_e(self):
        # User rule: she is a main DPS (Zankou > Blackbird > Requiem); the old 10s Dark Star
        # hold must not keep her Q1 back, and a ready E still goes first.
        for step, skill_ready, expected in (
            (SetupStep.WINDOW, True, ["E", "Q1"]),
            (SetupStep.WINDOW, False, ["Q1"]),
            (SetupStep.FLAME, False, ["Q1"]),
            (SetupStep.OPEN_WAIT, True, ["E", "Q1"]),
        ):
            with self.subTest(step=step, skill_ready=skill_ready):
                team, casts = self.witch_team(stage=None)
                team.state["zankou_ult"] = False
                blackbird = team.blackbird
                team.state["ult"], team.state["skill"] = True, skill_ready
                blackbird.is_cycle_full = lambda: False
                team.put_on_field(team.zankou)
                with mock.patch.object(blackbird, "setup_step", return_value=step):
                    self.assertTrue(blackbird.lw_can_switch_in())
                    team.put_on_field(blackbird)
                    with mock.patch.object(
                        blackbird_coaxis, "perform_blackbird_axis", return_value=True
                    ):
                        _run_entry(blackbird)
                self.assertEqual(casts, expected)
                self.assertTrue(blackbird.in_ult)

    def test_dark_star_window_does_not_cut_q1_off_from_q2(self):
        # Live 2027-01-02 01:51:49: Q1 was lit as Q2 ended, she left and came back 3.8s later.
        for left in (-0.8, 1.5):
            with self.subTest(left=left):
                team, casts = self.witch_team()
                team.state["main_ult"] = team.state["zankou_ult"] = False
                blackbird = team.blackbird
                blackbird.witch_field_used = 0.0
                blackbird.witch_heavy_rounds = 2
                ready_at = _Clock.now + left
                blackbird.q1_cooldown_left = lambda ready_at=ready_at: ready_at - _Clock.now
                blackbird.skill_available = lambda *_a, casts=casts: "E" not in casts

                def normals(seconds, *_a, **_k):
                    _Clock.now += seconds

                def ready(*_a, blackbird=blackbird, ready_at=ready_at):
                    return blackbird.in_ult or _Clock.now >= ready_at

                blackbird.continues_normal_attack = normals
                blackbird.ultimate_available = ready
                with mock.patch.object(blackbird, "setup_step", return_value=SetupStep.WINDOW):
                    self.enter(blackbird)
                self.assertEqual(casts, ["Q2", "E", "Q1"])
                self.assertTrue(blackbird.in_ult)

    def test_witch_overlap_plays_through_the_sakiri_step(self):
        # Live loop: her Q1 went out in the Sakiri step, then Zankou and Blackbird both
        # relayed the round to each other while Sakiri could not come in for A4's sake.
        team, casts = self.witch_team(stage=blackbird_coaxis.STAGE_SECOND)
        blackbird = team.blackbird
        with mock.patch.object(type(blackbird), "setup_step", return_value=SetupStep.SAKIRI):
            team.put_on_field(team.zankou)
            self.assertFalse(setup_relay(team.zankou))
            team.put_on_field(blackbird)
            with mock.patch.object(
                blackbird_coaxis, "perform_blackbird_axis", return_value=True
            ) as stint:
                _run_entry(blackbird)
        stint.assert_called_once()
        self.assertEqual(casts, [])

    def test_a_full_cycle_does_not_hold_the_e_in_overlap(self):
        # User rule: overlap keeps the Witch form long, E is back long before Q2.
        team, casts = self.witch_team(stage=None)
        team.state["zankou_ult"] = False
        blackbird = team.blackbird
        team.state["ult"] = team.state["skill"] = True
        blackbird.is_cycle_full = lambda: True
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True):
            _run_entry(blackbird)
        self.assertEqual(casts, ["E", "Q1"])
        self.assertTrue(blackbird.stint_opens_dark_star)  # her E still opens the round

    def test_a_ready_q1_claims_her_next_entry(self):
        team, _ = self.witch_team(stage=None)
        team.state["zankou_ult"] = False
        blackbird = team.blackbird
        team.state["ult"] = True
        team.put_on_field(team.zankou)
        with mock.patch.object(blackbird, "setup_step", return_value=SetupStep.WINDOW):
            claims = bind_plan(blackbird, None).claims
        self.assertEqual([claim.level for claim in claims], [FieldClaimLevel.HIGH])
        with mock.patch.object(blackbird, "setup_step", return_value=SetupStep.SAKIRI):
            # User rule: she never waits for Sakiri's Q to charge, but a ready one goes first.
            team.sakiri.ultimate_available = lambda: False
            self.assertIn(
                FieldClaimLevel.HIGH, [c.level for c in bind_plan(blackbird, None).claims]
            )
            team.sakiri.ultimate_available = lambda: True
            self.assertNotIn(
                FieldClaimLevel.HIGH, [c.level for c in bind_plan(blackbird, None).claims]
            )

    def test_a_sakiri_q_seen_ready_stays_ready_until_she_casts_it(self):
        # Live 02:37/02:42: her ready icon read 0.73, then 0.65-0.68 (under 0.7) after
        # Blackbird's ring entry, and Blackbird opened her ultimate ahead of Sakiri's.
        team, _ = self.witch_team(stage=None)
        team.state["zankou_ult"] = False
        blackbird, sakiri = team.blackbird, team.sakiri
        team.state["ult"] = True
        team.put_on_field(team.zankou)
        sakiri.last_ultimate_time = -1.0

        def q1_claimed():
            return FieldClaimLevel.HIGH in [c.level for c in bind_plan(blackbird, None).claims]

        with mock.patch.object(blackbird, "setup_step", return_value=SetupStep.SAKIRI):
            sakiri.ultimate_available = lambda: True
            self.assertFalse(q1_claimed())
            sakiri.ultimate_available = lambda: False
            self.assertFalse(q1_claimed())  # the misread keeps the earlier ready read
            sakiri.last_ultimate_time = time.time() + 1  # she cast it since
            self.assertTrue(q1_claimed())
            sakiri.last_ultimate_time = -1.0
            team.task.combat_session = object()  # a new combat keeps nothing over
            self.assertTrue(q1_claimed())

    def test_without_q1_the_dark_star_window_still_keeps_her_out(self):
        team, _ = self.witch_team(stage=None)
        team.state["ult"] = False
        team.put_on_field(team.zankou)
        with mock.patch.object(team.blackbird, "setup_step", return_value=SetupStep.WINDOW):
            self.assertFalse(team.blackbird.lw_can_switch_in())

    def test_queued_a4_lets_her_back_in_whatever_the_round_step(self):
        # Live deadlock: the Flame step refused her while the route back to her held Requiem.
        team, _ = self.witch_team(stage=blackbird_coaxis.STAGE_SECOND)
        blackbird = team.blackbird
        team.put_on_field(team.requiem)
        for step in SetupStep:
            with self.subTest(step=step), mock.patch.object(
                blackbird, "setup_step", return_value=step
            ):
                self.assertTrue(blackbird.lw_can_switch_in())
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
        with mock.patch.object(blackbird, "setup_step", return_value=SetupStep.SAKIRI):
            self.assertFalse(blackbird.lw_can_switch_in())

    def first_dark_star_opening(
        self, ring_full, e_ready=True, q1_ready=True, dark_star_opened=False, zankou_ult=True
    ):
        """Requiem-field opening: Q1 ready, no Dark Star yet; run it through the planner."""

        team, casts = self.witch_team(stage=None)
        blackbird, requiem, sakiri = team.blackbird, team.requiem, team.sakiri
        if not zankou_ult:
            team.zankou.ultimate_available = lambda *_args, **_kwargs: False
        if not q1_ready:
            blackbird.ultimate_available = lambda check_color=True: False
        blackbird.dark_star_opened = dark_star_opened
        blackbird.opening_turn_complete = False
        ring = [ring_full]
        blackbird.is_cycle_full = lambda: ring[0]

        def skill():
            casts.append("E")
            ring[0] = True  # her E fills the ring unconditionally (user)
            return True

        blackbird.click_skill = lambda **_: skill()
        if not e_ready:
            blackbird.skill_available = lambda: False
            team.task.cds = {}  # Sakiri's resource claims are scored once Blackbird leaves
        sakiri.index, sakiri.last_perform, sakiri.last_switch_time = 3, 0, -1
        sakiri.team_has_main_dps = lambda: True
        sakiri.lw_skills_disabled_for_test = lambda: False
        sakiri.needs_resource_probe = lambda: False
        sakiri.recently_used_resource = lambda: False
        sakiri.skill_available = lambda: False
        sakiri.ultimate_available = lambda: False
        for char in (blackbird, requiem, team.zankou):
            char.last_perform, char.last_switch_time = 0, -1
        planner = CombatPlanner(team.task)
        planner.reset(team.task.chars)
        team.task.combat_planner = planner
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True):
            planner.perform_current_char(blackbird)
            entry_casts = list(casts)
            self.assertIs(planner.decide_switch(blackbird).target, requiem)
            team.put_on_field(requiem)
            requiem.has_intro = True
            planner.record_entry_reaction(blackbird, requiem)
            blackbird.lw_on_element_reaction(requiem)
            planner.record_switch(requiem)
            requiem_turn = planner.perform_current_char(requiem)
            self.assertIs(planner.decide_switch(requiem).target, blackbird)
            team.put_on_field(blackbird)
            planner.record_switch(blackbird)
            planner.perform_current_char(blackbird)
        return entry_casts, requiem_turn, casts, blackbird

    def test_first_dark_star_with_a_full_ring_switches_to_requiem_before_q1(self):
        # User 2026-10-18: Blackbird's full ring switched to Requiem is Dark Star; an opening
        # on Requiem's field had none, so the overlap cut the first Witch form short.
        entry_casts, requiem_turn, casts, blackbird = self.first_dark_star_opening(True)
        self.assertEqual(entry_casts, [])
        self.assertIsNone(requiem_turn)  # Requiem leaves before any action: her Q waits
        self.assertEqual(casts, ["E", "Q1"])
        self.assertTrue(blackbird.dark_star_opened)
        self.assertIsNotNone(blackbird.witch_axis_stage)

    def test_full_ring_without_q1_still_opens_the_first_dark_star_before_e(self):
        # User 2026-11-07: after Sakiri's Q a full ring goes to purple first, then E.
        entry_casts, requiem_turn, casts, blackbird = self.first_dark_star_opening(
            True, q1_ready=False
        )
        self.assertEqual(entry_casts, [])
        self.assertIsNone(requiem_turn)
        self.assertEqual(casts, ["E"])
        self.assertTrue(blackbird.dark_star_opened)

    def test_full_ring_at_the_first_q1_goes_to_purple_even_after_a_dark_star(self):
        # Live 22:42:47: a full purple ring opened Dark Star before Sakiri's Q; back after
        # her Q, Blackbird's full ring was overfilled by E before Q1.
        entry_casts, requiem_turn, casts, blackbird = self.first_dark_star_opening(
            True, dark_star_opened=True
        )
        self.assertEqual(entry_casts, [])
        self.assertIsNone(requiem_turn)
        self.assertEqual(casts, ["E", "Q1"])

    def test_only_a_full_ring_opens_dark_star_before_the_first_q1(self):
        team, _casts = self.witch_team(stage=None)
        blackbird = team.blackbird
        context = mock.Mock()
        context.has_strict_route.return_value = False
        for opened in (False, True):
            blackbird.dark_star_opened = opened
            with self.subTest(dark_star_opened=opened):
                blackbird.is_cycle_full = lambda: False
                self.assertTrue(blackbird.witch_q1_ready())
                self.assertFalse(blackbird.first_dark_star_before_q1(context))
                blackbird.is_cycle_full = lambda: True
                self.assertTrue(blackbird.first_dark_star_before_q1(context))
        blackbird.first_dark_star_tried = True
        self.assertFalse(blackbird.first_dark_star_before_q1(context))

    def test_ring_not_full_casts_e_then_q1_without_switching(self):
        # User 2026-11-07: E -> Q1 wastes no ring; overlap triggers Dark Star later anyway.
        team, casts = self.witch_team(stage=None)
        team.state["zankou_ult"] = False
        blackbird = team.blackbird
        blackbird.dark_star_opened = False
        blackbird.is_cycle_full = lambda: False
        context = mock.Mock()
        context.has_strict_route.return_value = False
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True):
            plan = bind_plan(blackbird, context)
            flow = plan.entry()
            action = flow.send(None)
            try:
                while True:
                    action = flow.send(bool(action.execute(context)))
            except StopIteration:
                pass
        self.assertEqual(casts[:2], ["E", "Q1"])
        context.request_route.assert_not_called()

    def test_back_from_the_first_dark_star_with_e_cooling_q1_goes_at_once(self):
        # Live 2026-11-04: back from Requiem her E was cooling; the refused E ended the
        # entry while the return request was still active and she left without Q1.
        # Zankou's ultimate not ready: with a cooling E Dark Star cannot open at once, so a
        # ready one would go first (user 2026-12-19).
        entry_casts, _requiem_turn, casts, blackbird = self.first_dark_star_opening(
            True, e_ready=False, zankou_ult=False
        )
        self.assertEqual(entry_casts, [])
        self.assertEqual(casts, ["Q1"])
        self.assertIsNotNone(blackbird.witch_axis_stage)

    def test_q1_without_effect_gives_up_after_five_presses_and_waits(self):
        # Live 2026-10-18 03:12: Q1 right after Q2 showed no effect and RU pressed it 2.3s.
        team, casts = self.witch_team(stage=None)
        blackbird = team.blackbird
        result = _AvailableActionResult(sent=True, action_time=100.0)
        self.assertFalse(blackbird.lw_action_gives_up("ultimate", result, 100.5))
        self.assertTrue(blackbird.witch_q1_ready())
        self.assertTrue(blackbird.lw_action_gives_up("ultimate", result, 100.6))
        self.assertFalse(blackbird.witch_q1_ready())
        skill = _AvailableActionResult(sent=True, action_time=100.0)
        self.assertFalse(blackbird.lw_action_gives_up("skill", skill, 101.0))
        # E is not held with Q1; Q1 comes back after the wait.
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True):
            _run_entry(blackbird)
        self.assertEqual(casts, ["E"])
        _Clock.now += blackbird.Q1_RETRY_AFTER_NO_EFFECT
        self.assertTrue(blackbird.witch_q1_ready())

    def test_a_q1_given_up_on_is_not_a_cast(self):
        # Live 2026-12-26 02:20: it ran the Q1 stint and 5.4s of normals for an enhanced E.
        team, _casts = self.witch_team(stage=None)
        blackbird = team.blackbird
        result = _AvailableActionResult(sent=True, action_time=100.0)
        self.assertFalse(blackbird.lw_action_gives_up("ultimate", result, 100.0))
        self.assertTrue(blackbird.lw_action_gives_up("ultimate", result, 100.7))
        with mock.patch.object(blackbird_coaxis, "run_q1_stint") as stint:
            self.assertFalse(blackbird._finish_ultimate_action(result, True))
        stint.assert_not_called()

    def test_no_witch_form_starts_after_a_q1_that_did_not_go_out(self):
        team, _casts = self.witch_team(stage=None)
        blackbird = team.blackbird
        blackbird.click_ultimate = mock.Mock(return_value=False)
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True):
            _run_entry(blackbird)
        blackbird.click_ultimate.assert_called()
        self.assertFalse(blackbird.in_ult)
        self.assertIsNone(blackbird.witch_axis_stage)

    def test_while_requiem_is_refused_zankou_and_plain_blackbird_overlap(self):
        # User 2026-10-18: the game refuses Requiem ~3.2s after her real skill; meanwhile
        # Zankou leads the overlap with plain Blackbird, then the Dark Star plan goes on.
        team, casts = self.witch_team(stage=None)
        blackbird, requiem, zankou, sakiri = (
            team.blackbird, team.requiem, team.zankou, team.sakiri
        )
        team.state["ult"] = False  # no Q1
        sakiri.index, team.task.cds = 3, {}
        for char in (blackbird, requiem, zankou, sakiri):
            char.last_perform, char.last_switch_time = 0, -1
            char.is_cycle_full = lambda: False
        team.task.is_cycle_full = lambda: False
        sakiri.team_has_main_dps = lambda: True
        sakiri.lw_skills_disabled_for_test = lambda: False
        sakiri.needs_resource_probe = lambda: False
        sakiri.recently_used_resource = lambda: False
        sakiri.skill_available = lambda: False
        sakiri.ultimate_available = lambda: False
        requiem.real_skill_return_lock_until = time.time() + 30
        self.assertFalse(requiem.lw_can_switch_in())
        planner = CombatPlanner(team.task)
        planner.reset(team.task.chars)
        team.put_on_field(zankou)
        visits = []
        with mock.patch.object(blackbird_coaxis, "_run_inputs", return_value=(True, None)):
            for _ in range(4):
                current = next(c for c in team.task.chars if c.is_current_char)
                target = planner.decide_switch(current).target
                visits.append(target)
                team.put_on_field(target)
                planner.record_switch(target)
                if target is blackbird:
                    planner.perform_current_char(blackbird)
            self.assertEqual(visits, [blackbird, zankou, blackbird, zankou])
            # Her E goes right away (user: it fills the ring, the cooldown starts earlier).
            self.assertEqual(casts[:1], ["E"])
            requiem.real_skill_return_lock_until = 0.0
            team.put_on_field(blackbird)
            planner.record_switch(blackbird)
            blackbird.is_cycle_full = lambda: True  # the ring her E filled
            planner.perform_current_char(blackbird)
        self.assertIs(planner.decide_switch(blackbird).target, requiem)

    def test_zankous_full_ring_is_no_ring_entry_into_blackbird(self):
        # User 2026-10-18: only adjacent elements react (red Zankou, blue Blackbird do not);
        # the A5 claim used to mark the switch a ring entry and Blackbird waited 1.3s silent.
        team, _ = self.witch_team(stage=blackbird_coaxis.STAGE_SECOND)
        blackbird, zankou, requiem, sakiri = (
            team.blackbird, team.zankou, team.requiem, team.sakiri
        )
        sakiri.index, team.task.cds = 3, {}
        for char in (blackbird, requiem, zankou, sakiri):
            char.last_perform, char.last_switch_time = 0, -1
        zankou.is_cycle_full = lambda: True
        team.task.find_element_reaction_target = lambda source: requiem  # red -> purple
        team.put_on_field(zankou)
        planner = CombatPlanner(team.task)
        planner.reset(team.task.chars)
        decision = planner.decide_switch(zankou)
        self.assertIs(decision.target, blackbird)
        self.assertFalse(decision.has_intro)

    def test_a_dark_star_round_waits_for_the_witch_form(self):
        # Live 2026-10-18: a Dark Star round still to open fired Q2 on the A5 return.
        team, casts = self.witch_team()
        with mock.patch.object(
            blackbird_coaxis, "perform_blackbird_axis", return_value=True
        ) as axis, mock.patch.object(
            team.blackbird, "setup_step", return_value=SetupStep.OPEN
        ):
            _run_entry(team.blackbird)
        axis.assert_called_once()
        self.assertEqual(casts, [])
        self.assertIsNotNone(team.blackbird.witch_axis_stage)

    def test_a_due_q2_is_followed_by_the_e_that_opens_dark_star(self):
        team, casts = self.witch_team()
        team.blackbird.witch_heavy_rounds = 2
        with mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", return_value=True):
            _run_entry(team.blackbird)
        self.assertEqual(casts, ["Q2", "E"])
        self.assertIsNone(team.blackbird.witch_axis_stage)
        self.assertTrue(team.blackbird.stint_opens_dark_star)

    def test_witch_time_only_counts_on_field_and_survives_reload(self):
        team, _ = self.witch_team(stage=None)
        blackbird = team.blackbird
        blackbird.in_ult = True
        blackbird.start_witch_axis()
        _Clock.now += 3.0
        blackbird.switch_out()
        self.assertAlmostEqual(blackbird.witch_field_used, 3.0)
        self.assertEqual(blackbird.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)
        _Clock.now += 20.0  # off field: the Witch form is paused
        self.assertFalse(blackbird.witch_q2_due())
        state = blackbird.lw_export_combat_state()
        blackbird.on_combat_end(team.task.chars)
        self.assertIsNone(blackbird.witch_axis_stage)
        blackbird.lw_import_combat_state(state)
        self.assertEqual(blackbird.witch_axis_stage, blackbird_coaxis.STAGE_SECOND)
        self.assertAlmostEqual(blackbird.witch_field_used, 3.0)

    def test_witch_state_does_not_carry_into_a_new_combat(self):
        # RU resets only the character on field at combat end; Zankou was on field.
        team, _ = self.witch_team()
        blackbird = team.blackbird
        old_session = SimpleNamespace()
        blackbird.task.combat_session = old_session
        blackbird.state_session = old_session
        blackbird.witch_field_used = 12.0
        state = blackbird.lw_export_combat_state()

        blackbird.task.combat_session = None  # the combat ended, the next one loads chars
        fresh = blackbird
        fresh.reset_state()
        fresh.lw_import_combat_state(state)
        self.assertFalse(fresh.in_ult)
        self.assertIsNone(fresh.witch_axis_stage)
        self.assertEqual(fresh.witch_field_used, 0.0)

        blackbird.task.combat_session = old_session  # a team reload inside that combat
        fresh.lw_import_combat_state(state)
        self.assertTrue(fresh.in_ult)
        self.assertEqual(fresh.witch_field_used, 12.0)

    def test_a_slow_hand_off_after_the_stint_is_not_witch_time(self):
        # Live: the switch to Zankou took 5.4s and pushed the count straight to Q2.
        team, _ = self.witch_team(stage=None)
        blackbird = team.blackbird
        blackbird.in_ult = True
        blackbird.start_witch_axis()
        _Clock.now += 2.5
        blackbird_coaxis.mark_stint_end(blackbird)
        _Clock.now += 5.4
        blackbird.switch_out()
        self.assertAlmostEqual(blackbird.witch_field_used, 2.5)

    def test_entry_wait_and_finished_handoff_do_not_inject_normals(self):
        team = blackbird_team()
        char = team.blackbird
        char.has_intro = True
        char.normal_attack = mock.Mock()
        start = _Clock.now
        self.assertAlmostEqual(char.intro_motion_freeze_duration(), 1.3)
        char.wait_intro()
        self.assertAlmostEqual(_Clock.now - start, 1.3)
        finish_axis_turn(char, reason="test tail")
        char.wait_switch_cd()
        char.normal_attack.assert_not_called()

    def test_a_real_ring_entry_back_for_a5_still_waits_silently(self):
        # User 2026-11-07: a ring entry (e.g. purple -> Blackbird) plays its entry silently
        # even on the A5 return; Zankou -> Blackbird is no ring entry in the first place.
        team = blackbird_team()
        char = team.blackbird
        char.has_intro = True
        char.witch_axis_stage = blackbird_coaxis.STAGE_SECOND
        char.normal_attack = mock.Mock()
        start = _Clock.now
        char.wait_intro()
        self.assertAlmostEqual(
            _Clock.now - start, blackbird_coaxis.seconds(char, blackbird_coaxis.INTRO_DURATION)
        )
        char.normal_attack.assert_not_called()


class TestHoldTeamUltimatesForBlackbirdTest(unittest.TestCase):
    def test_switch_holds_every_teammate_ultimate_but_blackbirds(self):
        team = blackbird_team()
        team.task.combat_session = SimpleNamespace(use_ultimate=True)
        team.task.ultimate_available = lambda _index: True
        config = team.task.get_task_by_class(None).config
        zankou, blackbird = team.zankou, team.blackbird
        zankou.index = 1
        self.assertTrue(zankou.available("ultimate"))

        config[blackbird_coaxis.HOLD_TEAM_ULTIMATES] = True
        self.assertFalse(zankou.available("ultimate"))
        self.assertFalse(blackbird_coaxis.team_ultimates_held(blackbird))

        team.task.chars.remove(blackbird)  # no Blackbird sub DPS: the switch does nothing
        self.assertTrue(zankou.available("ultimate"))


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
            # Blackbird was never under the old switch and keeps its default.
            self.assertEqual(task.config[KEYS[2]], Conf.DEFAULT_CONFIG[KEYS[2]])


if __name__ == "__main__":
    unittest.main()
