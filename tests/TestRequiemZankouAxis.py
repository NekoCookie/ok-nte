"""Regression tests for the standalone Requiem and Zankou coordinated-axis test."""

import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

from ok import TaskDisabledException

from src.Labels import Labels
from src.char.Requiem import Requiem
from src.char.BaseChar import BaseChar, _AvailableActionResult, _AvailableActionStatus
from src.char.Zankou import Zankou
from src.combat.planner import ActionSlot
from src.lw.blackbird_sub_dps import SetupStep
from src.lw.early_heavy import HOLD_AFTER_KEY
from src.lw.requiem_zankou_axis import (
    COUNTER_PLAYS_FOR,
    RING_ENTRY_PLAYS_FOR,
    TAIL_PLAYS_FOR,
    TAIL_RECOVERED_AT,
    ULTIMATE_RECOVERY,
    axis_settings_from_config,
    RequiemZankouAxisTester,
    coordinated_axis_settings,
    gold_skill_due_after_sakiri,
    perform_requiem_combat_axis,
    perform_requiem_double_4a_coaxis,
    perform_requiem_free_skill_followup,
    note_ring_entry,
    note_ultimate_over,
    perform_zankou_combat_axis,
    run_zankou_opening_gold_skill,
)
from src.lw.combat_ext import CombatExtMixin
from src.lw.coaxis import (
    REQUIEM_IMPL_ID,
    ZANKOU_MAIN_DPS_IMPL_ID,
    clear_coaxis_handoff,
    coaxis_handoff_pending,
)
from src.lw.zankou_main_dps import ZankouMainDps
from src.tasks.trigger.AutoCombatTask import AutoCombatTask
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask
from tests.lw_planner_context import bind_plan  # [lw] bind the context like a planner cycle


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, duration):
        if duration < 0:
            raise AssertionError("axis tester must not sleep a negative duration")
        self.now += duration


class FakeAxisIO:
    def __init__(self):
        self.events = []
        self.task_enabled = True
        self.stop_after_attack_down = False
        self._attack_is_down = False

    def enabled(self):
        return self.task_enabled

    def trigger_pressed(self, _key):
        return self.stop_after_attack_down and self._attack_is_down

    def send_key(self, key):
        self.events.append(("key", key))
        return True

    def tap_attack(self):
        self.events.append(("tap",))

    def attack_down(self):
        self._attack_is_down = True
        self.events.append(("down",))

    def attack_up(self):
        self._attack_is_down = False
        self.events.append(("up",))

    def log(self, message):
        self.events.append(("log", message))


class FakeCombatChar:
    def __init__(
        self,
        config_task,
        dodge_times=(),
        dodge_results=(),
        gold_skill_times=(),
        gold_skill_consumed=True,
        gold_skill_consumed_after=1,
        cycle_full=False,
    ):
        self.task = SimpleNamespace(
            get_task_by_class=lambda _: config_task,
            last_dodge_time=lambda: self._last_dodge_time,
            last_sound_dodge_outcome=lambda: self._last_dodge_outcome,
            find_one=lambda feature: feature == Labels.zankou_skill_gold and self._gold_skill_ready,
            mouse_down=self._mouse_down,
            mouse_up=self._mouse_up,
        )
        self.clock = 0.0
        self.events = []
        self.last_switch_time = 0.0
        self._dodge_times = list(dodge_times)
        self._dodge_results = list(dodge_results)
        self._last_dodge_time = 0.0
        self._last_dodge_outcome = None
        self._gold_skill_times = list(gold_skill_times)
        self._gold_skill_ready = False
        self._gold_skill_consumed = gold_skill_consumed
        self._gold_skill_consumed_after = gold_skill_consumed_after
        self._gold_skill_inputs = 0
        self.has_intro = False
        self._cycle_full = cycle_full
        self.logger = mock.MagicMock()
        self._heavy_started_at = None

    def now(self):
        return self.clock

    def lw_skill_went_out(self):
        self.skill_went_out_at = self.clock

    def is_cycle_full(self):
        return self._cycle_full

    def add_intro_motion_freeze(self, _start):
        self.events.append(("intro_freeze", self.intro_motion_freeze_duration()))

    def intro_motion_freeze_duration(self):
        return coordinated_axis_settings(self).zankou_intro_wait_duration

    def wait_intro(self, time_out=-1, click=True):
        duration = self.intro_motion_freeze_duration() if time_out < 0 else time_out
        self.events.append(("intro_wait", duration, click))
        self._advance(duration)

    def normal_attack(self):
        self.events.append(("tap", self.clock))

    def sleep(self, duration):
        if duration < 0:
            raise AssertionError("axis tester must not sleep a negative duration")
        self.events.append(("sleep", duration))
        self._advance(duration)

    def heavy_attack(self, duration):
        self.events.append(("hold", duration))
        self._advance(duration)

    def _mouse_down(self):
        if self._heavy_started_at is not None:
            raise AssertionError("heavy attack input already held")
        self._heavy_started_at = self.clock
        self.events.append(("hold_start", self.clock))

    def _mouse_up(self):
        if self._heavy_started_at is None:
            return
        self.events.append(("hold", self.clock - self._heavy_started_at))
        self._heavy_started_at = None

    def send_skill_key(self, action_name=None, **_kwargs):
        self.events.append(("gold_skill", self.clock, action_name))
        self._gold_skill_inputs += 1
        if self._gold_skill_consumed and self._gold_skill_inputs >= self._gold_skill_consumed_after:
            self._gold_skill_ready = False
        return True

    def _advance(self, duration):
        end = self.clock + duration
        while self._dodge_times and self._dodge_times[0] <= end:
            dodge_at = self._dodge_times.pop(0)
            perfect_dodge = self._dodge_results.pop(0) if self._dodge_results else True
            self._last_dodge_time = dodge_at
            self._last_dodge_outcome = SimpleNamespace(
                perfect_dodge=perfect_dodge,
                result="自动完美" if perfect_dodge else "普通闪避",
                anchor_monotonic=dodge_at,
            )
        while self._gold_skill_times and self._gold_skill_times[0] <= end:
            self._gold_skill_ready = True
            self._gold_skill_times.pop(0)
        self.clock = end


class FakeOpeningTask:
    def __init__(
        self,
        config_task,
        current_char,
        zankou,
        opening_target,
        *,
        reaction_target=None,
        handoff_target=None,
    ):
        self._config_task = config_task
        self._current_char = current_char
        self.zankou = zankou
        self.chars = [current_char, zankou, opening_target]
        self.logger = mock.MagicMock()
        self.combat_planner = SimpleNamespace(
            decide_combat_start_char=mock.MagicMock(
                return_value=SimpleNamespace(target=opening_target, has_intro=True)
            ),
            decide_switch=mock.MagicMock(
                return_value=SimpleNamespace(target=handoff_target, has_intro=False)
            ),
            lw_switch_target_has_intro=mock.MagicMock(
                side_effect=lambda _current, target, available: (
                    available and target is reaction_target
                )
            ),
        )
        self.reaction_target = reaction_target
        self.is_boss = mock.MagicMock(return_value=True)
        self.switches = []
        self.switch_attack_options = []
        for char in self.chars:
            char.task = self
            char.is_current_char = char is current_char

    def get_task_by_class(self, _task_class):
        return self._config_task

    def get_current_char(self, raise_exception=False):
        return self._current_char

    def find_element_reaction_target(self, _source_char):
        return self.reaction_target

    def find_one(self, feature):
        return feature == Labels.zankou_skill_gold and self.zankou._gold_skill_ready

    def next_frame(self):
        return None

    def _switch_to_char(
        self,
        decision,
        current_char,
        log_prefix,
        send_switch_attack=True,
    ):
        switch_to, has_intro = decision.target, decision.has_intro
        self.switches.append((current_char, switch_to, has_intro, log_prefix))
        self.switch_attack_options.append(send_switch_attack)
        current_char.is_current_char = False
        switch_to.is_current_char = True
        switch_to.has_intro = has_intro
        self._current_char = switch_to


def make_config_task(combat_enabled=True, **overrides):
    config = {
        RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_ENABLE: combat_enabled,
        RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_ENABLE: combat_enabled,
        RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_REAL_SKILL_SWITCH_SLOT: "关闭",
        RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_DURATION: 0.45,
        RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_FREE_SKILL_ATTACK_DURATION: 2.0,
        RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_SWITCH_DELAY: 0.5,
        RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_INTRO_WAIT_DURATION: 1.25,
        RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: False,
        RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: False,
        RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL_NON_BOSS: True,
        RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_HOLD_DURATION: 1.8,
        RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_NORMAL_DURATION: 0.45,
        RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION: 0.5,
    }
    config.update(overrides)
    return SimpleNamespace(
        config=config,
        CONF_COAXIS_ZANKOU_ENABLE=RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_ENABLE,
        CONF_COAXIS_REQUIEM_REAL_SKILL_SWITCH_SLOT=(
            RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_REAL_SKILL_SWITCH_SLOT
        ),
        CONF_COAXIS_REQUIEM_DURATION=RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_DURATION,
        CONF_COAXIS_REQUIEM_FREE_SKILL_ATTACK_DURATION=(
            RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_FREE_SKILL_ATTACK_DURATION
        ),
        CONF_COAXIS_ZANKOU_SWITCH_DELAY=(
            RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_SWITCH_DELAY
        ),
        CONF_COAXIS_ZANKOU_INTRO_WAIT_DURATION=(
            RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_INTRO_WAIT_DURATION
        ),
        CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT=(
            RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT
        ),
        CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL=(
            RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL
        ),
        CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL_NON_BOSS=(
            RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL_NON_BOSS
        ),
        CONF_COAXIS_ZANKOU_HOLD_DURATION=(
            RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_HOLD_DURATION
        ),
        CONF_COAXIS_ZANKOU_NORMAL_DURATION=(
            RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_NORMAL_DURATION
        ),
        CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION=(
            RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION
        ),
    )


def make_combat_pair(combat_enabled=True):
    config_task = make_config_task(combat_enabled=combat_enabled)
    task = SimpleNamespace(
        chars=[],
        get_task_by_class=lambda _: config_task,
        next_frame=mock.MagicMock(),
        combat_session=SimpleNamespace(use_ultimate=True, switch_enabled=True),
    )
    requiem = Requiem.__new__(Requiem)
    requiem.index = 0
    requiem.impl_id = REQUIEM_IMPL_ID
    requiem.is_dead = False
    requiem.task = task
    requiem._pending_double_4a = None
    zankou = ZankouMainDps.__new__(ZankouMainDps)
    zankou.index = 1
    zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
    zankou.is_dead = False
    zankou.task = task
    zankou.logger = mock.MagicMock()
    zankou.is_current_char = False
    task.chars = [requiem, zankou]
    context = SimpleNamespace(chars=task.chars)
    return requiem, zankou, context


class TestRequiemZankouAxis(unittest.TestCase):
    def assertAxisHandoff(self, char, partner, reason):
        """An axis turn ends by leaving to planner scoring, never by a switch request."""

        self.assertTrue(coaxis_handoff_pending(char))
        self.assertTrue(char._coaxis_switch_pending)

    def test_standard_intro_duration_uses_auto_combat_config_or_ru_default(self):
        char = BaseChar.__new__(BaseChar)
        char.task = SimpleNamespace(
            config={AutoCombatTask.CONF_INTRO_MOTION_DURATION: 2.25},
            CONF_INTRO_MOTION_DURATION=AutoCombatTask.CONF_INTRO_MOTION_DURATION,
        )
        self.assertEqual(char.intro_motion_freeze_duration(), 2.25)

        char.task.config = {}
        self.assertEqual(char.intro_motion_freeze_duration(), 1.5)

    def test_other_fights_share_auto_combats_intro_duration(self):
        # Live 2026-12-28: Anomaly Hunter waited 1.5s although the user had set 1.3s.
        key = AutoCombatTask.CONF_INTRO_MOTION_DURATION
        hunter = CombatExtMixin.__new__(CombatExtMixin)
        hunter.config = {}
        char = BaseChar.__new__(BaseChar)
        char.task = hunter
        for auto_combat, expected in ((SimpleNamespace(config={key: 1.3}), 1.3), (None, 1.5)):
            with self.subTest(expected=expected):
                hunter.get_task_by_class = lambda _cls, found=auto_combat: found
                self.assertEqual(char.intro_motion_freeze_duration(), expected)

    def test_zankou_main_dps_keeps_ru_skill_combo_implementation(self):
        self.assertIs(ZankouMainDps.perform_skill_combo, Zankou.perform_skill_combo)

    def test_combat_switch_off_keeps_original_requiem_and_zankou_plans(self):
        requiem, zankou, context = make_combat_pair(combat_enabled=False)

        requiem_names = {action.name for action in bind_plan(requiem, context).actions}
        self.assertIn("Requiem_double_4a", requiem_names)
        self.assertNotIn("Requiem_coordinated_axis", requiem_names)
        with mock.patch.object(Zankou, "combat_plan", return_value="ru-plan") as ru_plan:
            self.assertEqual(bind_plan(zankou, context), "ru-plan")
        ru_plan.assert_called_once_with()

    def test_combat_switch_on_replaces_requiem_fallback_and_removes_zankou_skill(self):
        requiem, zankou, context = make_combat_pair(combat_enabled=True)

        requiem_plan = bind_plan(requiem, context)
        requiem_names = {action.name for action in requiem_plan.actions}
        self.assertIn("Requiem_coordinated_axis", requiem_names)
        self.assertNotIn("Requiem_double_4a", requiem_names)
        self.assertEqual(
            sum(action.slot == ActionSlot.SKILL for action in requiem_plan.actions),
            2,
        )
        requiem._maybe_trigger_g_skill = mock.MagicMock(return_value=False)
        requiem._skills_disabled_for_test = mock.MagicMock(return_value=True)
        self.assertEqual(next(requiem_plan.entry()).name, "Requiem_coordinated_axis")
        requiem._maybe_trigger_g_skill.assert_called_once_with()

        # RU's ultimate action binds click_ultimate when the plan is built.
        zankou.click_ultimate = mock.MagicMock(return_value=True)
        zankou._wait_for_awakened_second_ultimate = mock.MagicMock(return_value=False)
        zankou_plan = bind_plan(zankou, context)
        zankou_names = {action.name for action in zankou_plan.actions}
        self.assertEqual(
            zankou_names,
            {"ZankouMainDps_ultimate", "ZankouMainDps_coordinated_axis"},
        )
        self.assertFalse(any(action.slot == ActionSlot.SKILL for action in zankou_plan.actions))
        ultimate = next(
            action for action in zankou_plan.actions if action.name == "ZankouMainDps_ultimate"
        )
        ultimate_result = ultimate.run(context)
        zankou_entry = zankou_plan.entry()
        self.assertEqual(next(zankou_entry).name, "ZankouMainDps_ultimate")
        self.assertEqual(
            zankou_entry.send(ultimate_result).name,
            "ZankouMainDps_coordinated_axis",
        )
        zankou._wait_for_awakened_second_ultimate.assert_called_once_with()

    def test_awakened_zankou_repeats_standard_ultimate_before_axis(self):
        _requiem, zankou, context = make_combat_pair(combat_enabled=True)
        zankou.logger = mock.MagicMock()
        events = []
        zankou.click_ultimate = mock.MagicMock(
            side_effect=lambda: events.append("ultimate") or True
        )
        zankou._wait_for_awakened_second_ultimate = mock.MagicMock(return_value=True)

        plan = bind_plan(zankou, context)
        scheduled_ultimate = next(
            action for action in plan.actions if action.name == "ZankouMainDps_ultimate"
        )
        first_result = scheduled_ultimate.run(context)
        self.assertEqual(events, ["ultimate"])
        entry = plan.entry()
        first_ultimate = next(entry)
        second_ultimate = entry.send(first_result)
        coaxis = entry.send(True)

        self.assertEqual(first_ultimate.name, "ZankouMainDps_ultimate")
        self.assertEqual(second_ultimate.name, "ZankouMainDps_ultimate")
        self.assertIs(first_ultimate.execute, second_ultimate.execute)
        self.assertNotEqual(first_ultimate.identity_key(), second_ultimate.identity_key())
        self.assertEqual(coaxis.name, "ZankouMainDps_coordinated_axis")
        zankou._wait_for_awakened_second_ultimate.assert_called_once_with()
        zankou.click_ultimate.assert_called_once_with()

    def test_awakened_zankou_checks_second_q_across_plan_snapshots(self):
        _requiem, zankou, context = make_combat_pair(combat_enabled=True)
        zankou.find_ult_purple = mock.MagicMock(return_value=False)
        zankou.click_ultimate = mock.MagicMock(return_value=True)
        zankou._wait_for_awakened_second_ultimate = mock.MagicMock(return_value=True)

        expected_action_plan = bind_plan(zankou, context)
        expected_ultimate = next(
            action
            for action in expected_action_plan.actions
            if action.name == "ZankouMainDps_ultimate"
        )
        first_result = expected_ultimate.run(context)

        entry_plan = bind_plan(zankou, context)
        entry = entry_plan.entry()
        self.assertEqual(next(entry).name, "ZankouMainDps_ultimate")
        self.assertEqual(entry.send(first_result).name, "ZankouMainDps_ultimate")
        self.assertEqual(entry.send(True).name, "ZankouMainDps_coordinated_axis")

        zankou._wait_for_awakened_second_ultimate.assert_called_once_with()
        zankou.find_ult_purple.assert_not_called()

    def test_awakened_zankou_continues_axis_when_second_ultimate_does_not_appear(self):
        _requiem, zankou, context = make_combat_pair(combat_enabled=True)
        zankou.logger = mock.MagicMock()
        zankou.click_ultimate = mock.MagicMock(return_value=True)
        zankou._wait_for_awakened_second_ultimate = mock.MagicMock(return_value=False)

        plan = bind_plan(zankou, context)
        scheduled_ultimate = next(
            action for action in plan.actions if action.name == "ZankouMainDps_ultimate"
        )
        first_result = scheduled_ultimate.run(context)
        entry = plan.entry()
        self.assertEqual(next(entry).name, "ZankouMainDps_ultimate")
        self.assertEqual(entry.send(first_result).name, "ZankouMainDps_coordinated_axis")

    def test_zankou_does_not_wait_for_second_ultimate_after_failed_first_stage(self):
        _requiem, zankou, context = make_combat_pair(combat_enabled=True)
        zankou.click_ultimate = mock.MagicMock(return_value=False)
        zankou._wait_for_awakened_second_ultimate = mock.MagicMock()

        plan = bind_plan(zankou, context)
        scheduled_ultimate = next(
            action for action in plan.actions if action.name == "ZankouMainDps_ultimate"
        )
        first_result = scheduled_ultimate.run(context)
        entry = plan.entry()
        self.assertEqual(next(entry).name, "ZankouMainDps_ultimate")
        self.assertEqual(entry.send(first_result).name, "ZankouMainDps_coordinated_axis")
        zankou._wait_for_awakened_second_ultimate.assert_not_called()

    def test_zankou_consumed_ultimate_without_observed_animation_finishes_as_cast(self):
        _requiem, zankou, _context = make_combat_pair(combat_enabled=True)
        released = _AvailableActionResult(
            sent=True, action_time=12.5, status=_AvailableActionStatus.RELEASED
        )

        with mock.patch.object(
            Zankou, "_finish_ultimate_action", return_value=True
        ) as finish, mock.patch("src.lw.zankou_main_dps.clock.now", return_value=15.3):
            self.assertTrue(zankou._finish_ultimate_action(released, True))

        finished = finish.call_args.args[0]
        self.assertIs(finished.status, _AvailableActionStatus.ANIMATION)
        self.assertEqual(finished.animation_start, 12.5)
        self.assertTrue(finished.sent)
        self.assertIs(released.status, _AvailableActionStatus.RELEASED)

    def test_zankou_ultimate_back_on_cooldown_at_once_was_not_cast(self):
        for in_team, cast in ((lambda: True, False), (iter([True, False]).__next__, True)):
            with self.subTest(cast=cast):
                _requiem, zankou, _context = make_combat_pair(combat_enabled=True)
                now = [12.7]
                zankou.task.is_in_team = in_team
                zankou.sleep = lambda sec, checks=None: now.__setitem__(0, now[0] + sec)
                released = _AvailableActionResult(
                    sent=True, action_time=12.5, status=_AvailableActionStatus.RELEASED
                )
                with mock.patch.object(
                    Zankou, "_finish_ultimate_action", return_value=True
                ) as finish, mock.patch("src.utils.clock.now", lambda: now[0]):
                    self.assertIs(zankou._finish_ultimate_action(released, True), cast)
                self.assertEqual(finish.called, cast)

    def test_zankou_unsent_or_animated_ultimate_results_are_unchanged(self):
        _requiem, zankou, _context = make_combat_pair(combat_enabled=True)
        results = [
            _AvailableActionResult(status=_AvailableActionStatus.UNAVAILABLE),
            _AvailableActionResult(status=_AvailableActionStatus.RELEASED),
            _AvailableActionResult(
                sent=True, action_time=3.0, animation_start=3.0,
                status=_AvailableActionStatus.ANIMATION,
            ),
        ]

        for result in results:
            with mock.patch.object(
                Zankou, "_finish_ultimate_action", return_value=False
            ) as finish:
                zankou._finish_ultimate_action(result, True)
            self.assertIs(finish.call_args.args[0], result)

    def test_zankou_second_ultimate_wait_is_ru_zankous_own(self):
        # RU Zankou waits up to 3s with normal attacks; LW reuses it instead of its own copy.
        _requiem, zankou, _context = make_combat_pair(combat_enabled=True)
        zankou.logger = mock.MagicMock()
        zankou.task.wait_until = mock.MagicMock(return_value=True)

        self.assertTrue(zankou._wait_for_awakened_second_ultimate())

        kwargs = zankou.task.wait_until.call_args.kwargs
        self.assertEqual(zankou.task.wait_until.call_args.args[0], zankou.ultimate_available)
        self.assertEqual(kwargs["post_action"], zankou.click_with_interval)
        self.assertEqual(kwargs["time_out"], 3)

        zankou.task.wait_until.return_value = None
        self.assertFalse(zankou._wait_for_awakened_second_ultimate())

    def test_test_switch_skips_ultimate_actions_in_axis_plan(self):
        _requiem, zankou, context = make_combat_pair(combat_enabled=True)
        config_task = zankou.task.get_task_by_class(None)
        config_task.config[RequiemCombatConfigTask.CONF_DISABLE_SKILLS] = True
        entry = bind_plan(zankou, context).entry()

        self.assertEqual(next(entry).name, "ZankouMainDps_coordinated_axis")

    def test_combat_switch_requires_both_exact_main_dps_templates(self):
        requiem, zankou, context = make_combat_pair(combat_enabled=True)
        zankou.impl_id = "builtin:zankou"

        requiem_names = {action.name for action in bind_plan(requiem, context).actions}
        self.assertIn("Requiem_double_4a", requiem_names)
        with mock.patch.object(Zankou, "combat_plan", return_value="ru-plan") as ru_plan:
            self.assertEqual(bind_plan(zankou, context), "ru-plan")
        ru_plan.assert_called_once_with()

    def test_opening_gold_skill_returns_to_the_original_opening_target_without_ultimate(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        requiem = FakeCombatChar(config_task)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.0,))
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        support = FakeCombatChar(config_task)
        task = FakeOpeningTask(config_task, requiem, zankou, support)

        self.assertTrue(run_zankou_opening_gold_skill(task))

        task.combat_planner.decide_combat_start_char.assert_called_once_with(requiem)
        self.assertEqual(
            task.switches,
            [
                (requiem, zankou, False, "lw opening zankou gold skill"),
                (zankou, support, False, "lw opening zankou gold skill return"),
            ],
        )
        self.assertEqual(
            [event for event in zankou.events if event[0] == "gold_skill"],
            [("gold_skill", 1.8, "zankou_opening_gold_skill")],
        )
        self.assertEqual([event for event in zankou.events if event[0] == "hold"], [("hold", 1.8)])
        self.assertEqual(task.switch_attack_options, [True, False])
        self.assertIsNone(task._lw_opening_switch_attack_at)

    def _dodging_opening(self, gold_skill_times, **config):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True, **config}
        )
        requiem = FakeCombatChar(config_task)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(
            config_task, dodge_times=(0.4,), gold_skill_times=gold_skill_times
        )
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        support = FakeCombatChar(config_task)
        task = FakeOpeningTask(config_task, requiem, zankou, support)
        # The opening task stands in for the character's own task: route its inputs.
        task.last_dodge_time = lambda: zankou._last_dodge_time
        task.last_sound_dodge_outcome = lambda: zankou._last_dodge_outcome
        task.mouse_down = zankou._mouse_down
        task.mouse_up = zankou._mouse_up
        self.assertTrue(run_zankou_opening_gold_skill(task))
        return zankou, [event[2] for event in zankou.events if event[0] == "gold_skill"]

    def test_dodge_in_the_opening_heavy_casts_the_counter_gold_skill(self):
        # Live 23:47: a perfect dodge in the opening heavy left without its counter gold E.
        zankou, casts = self._dodging_opening(gold_skill_times=(0.8,))

        self.assertEqual(casts, ["zankou_opening_counter_gold_skill"])
        self.assertEqual(
            [(event[0], round(event[1], 2)) for event in zankou.events if event[0] == "hold"],
            [("hold", 0.4)],  # released at the dodge
        )
        self.assertEqual(len([event for event in zankou.events if event[0] == "tap"]), 2)

    def test_heavy_opening_keeps_the_first_gold_skill_for_dark_star_after_a_dodge(self):
        heavy = {
            RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_STYLE: (
                RequiemCombatConfigTask.OPENING_ZANKOU_HEAVY
            )
        }
        with mock.patch(
            "src.lw.requiem_zankou_axis._gold_skill_held_for_dark_star", return_value=True
        ):
            _zankou, casts = self._dodging_opening(gold_skill_times=(0.8,), **heavy)
        self.assertEqual(casts, [])
        with mock.patch(
            "src.lw.requiem_zankou_axis._gold_skill_held_for_dark_star", return_value=False
        ):
            _zankou, casts = self._dodging_opening(gold_skill_times=(0.8,), **heavy)
        self.assertEqual(casts, ["zankou_opening_counter_gold_skill"])

    def test_opening_gold_skill_waits_for_zankou_ring_entry_before_heavy_attack(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        requiem = FakeCombatChar(config_task, cycle_full=True)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task, gold_skill_times=(2.5,))
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        support = FakeCombatChar(config_task)
        task = FakeOpeningTask(
            config_task,
            requiem,
            zankou,
            support,
            reaction_target=zankou,
        )

        self.assertTrue(run_zankou_opening_gold_skill(task))

        self.assertEqual(
            task.switches,
            [
                (requiem, zankou, True, "lw opening zankou gold skill"),
                (zankou, support, False, "lw opening zankou gold skill return"),
            ],
        )
        self.assertEqual(
            [
                event
                for event in zankou.events
                if event[0] in {"intro_freeze", "sleep", "hold"}
            ],
            [
                ("intro_freeze", 1.25),
                ("sleep", 1.0),  # the heavy is held in the entry, as early as a Q or an E
                ("hold", 1.8),
            ],
        )
        self.assertFalse(zankou.has_intro)

    def test_opening_gold_skill_waits_through_dark_star_relay_entry(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        requiem = FakeCombatChar(config_task, cycle_full=True)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task, gold_skill_times=(2.5,))
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        support = FakeCombatChar(config_task)
        task = FakeOpeningTask(
            config_task, requiem, zankou, support, reaction_target=zankou
        )
        # Exercise the real role's early-return policy instead of the fake intro wait.
        zankou.wait_intro = ZankouMainDps.wait_intro.__get__(zankou)

        with (
            mock.patch("src.lw.zankou_main_dps.setup_relay", return_value=True),
            mock.patch("src.lw.blackbird_sub_dps.team_setup_step", return_value=SetupStep.OPEN),
        ):
            self.assertTrue(run_zankou_opening_gold_skill(task))

        self.assertEqual(
            [event for event in zankou.events if event[0] == "gold_skill"],
            [("gold_skill", 2.8, "zankou_opening_gold_skill")],
        )
        self.assertFalse(zankou.has_intro)
        self.assertIs(task.get_current_char(), zankou)
        self.assertEqual(len(task.switches), 1)
        self.assertFalse(any(event[0] == "tap" for event in zankou.events))

    def test_opening_gold_skill_does_not_wait_when_ring_targets_another_character(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        requiem = FakeCombatChar(config_task, cycle_full=True)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.0,))
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        support = FakeCombatChar(config_task)
        task = FakeOpeningTask(
            config_task,
            requiem,
            zankou,
            support,
            reaction_target=support,
        )

        self.assertTrue(run_zankou_opening_gold_skill(task))

        self.assertFalse(task.switches[0][2])
        self.assertFalse(any(event[0] in {"intro_freeze", "sleep"} for event in zankou.events))
        self.assertEqual([event for event in zankou.events if event[0] == "hold"], [("hold", 1.8)])

    def test_stopping_during_opening_intro_does_not_charge_or_continue_switching(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        requiem = FakeCombatChar(config_task, cycle_full=True)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task)
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        support = FakeCombatChar(config_task)
        task = FakeOpeningTask(
            config_task, requiem, zankou, support, reaction_target=zankou
        )
        stop = TaskDisabledException("manual stop during intro")
        zankou.sleep = mock.Mock(side_effect=stop)

        with self.assertRaises(TaskDisabledException) as raised:
            run_zankou_opening_gold_skill(task)

        self.assertIs(raised.exception, stop)
        self.assertFalse(any(event[0] in {"hold", "gold_skill"} for event in zankou.events))
        self.assertEqual(len(task.switches), 1)
        self.assertTrue(zankou.has_intro)

    def test_opening_gold_skill_current_zankou_falls_back_to_partner_before_ultimate(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.0,))
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        requiem = FakeCombatChar(config_task)
        requiem.impl_id = REQUIEM_IMPL_ID
        task = FakeOpeningTask(
            config_task,
            zankou,
            zankou,
            zankou,
            handoff_target=zankou,
        )
        task.chars = [zankou, requiem]

        self.assertTrue(run_zankou_opening_gold_skill(task))

        task.combat_planner.decide_switch.assert_called_once_with(zankou)
        self.assertEqual(
            task.switches,
            [(zankou, requiem, False, "lw opening zankou gold skill return")],
        )
        self.assertEqual([event for event in zankou.events if event[0] == "hold"], [("hold", 1.8)])

    def test_opening_gold_skill_switches_to_ring_target_before_opening_target(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        requiem = FakeCombatChar(config_task)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.0,), cycle_full=True)
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        support = FakeCombatChar(config_task)
        ring_char = FakeCombatChar(config_task)
        task = FakeOpeningTask(
            config_task,
            requiem,
            zankou,
            support,
            reaction_target=ring_char,
        )
        task.chars.append(ring_char)
        ring_char.task = task

        self.assertTrue(run_zankou_opening_gold_skill(task))

        self.assertEqual(
            task.switches,
            [
                (requiem, zankou, False, "lw opening zankou gold skill"),
                (zankou, ring_char, True, "lw opening zankou gold skill ring"),
                (ring_char, support, False, "lw opening zankou gold skill return"),
            ],
        )
        self.assertEqual(
            [event for event in ring_char.events if event[0] in {"intro_freeze", "sleep"}],
            [("intro_freeze", 1.25), ("sleep", 1.25)],
        )
        self.assertFalse(ring_char.has_intro)
        self.assertEqual(task.switch_attack_options, [True, False, False])

    def test_opening_ring_switch_runs_even_when_gold_skill_never_appears(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        requiem = FakeCombatChar(config_task)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task, cycle_full=True)
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        support = FakeCombatChar(config_task)
        ring_char = FakeCombatChar(config_task)
        task = FakeOpeningTask(
            config_task,
            requiem,
            zankou,
            support,
            reaction_target=ring_char,
        )
        task.chars.append(ring_char)
        ring_char.task = task

        self.assertTrue(run_zankou_opening_gold_skill(task))

        self.assertFalse(any(event[0] == "gold_skill" for event in zankou.events))
        self.assertEqual(
            [switch[1:] for switch in task.switches[1:]],
            [
                (ring_char, True, "lw opening zankou gold skill ring"),
                (support, False, "lw opening zankou gold skill return"),
            ],
        )

    def test_opening_gold_skill_switches_once_when_ring_target_is_opening_target(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        requiem = FakeCombatChar(config_task)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.0,), cycle_full=True)
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        support = FakeCombatChar(config_task)
        task = FakeOpeningTask(
            config_task,
            requiem,
            zankou,
            support,
            reaction_target=support,
        )

        self.assertTrue(run_zankou_opening_gold_skill(task))

        self.assertEqual(
            task.switches,
            [
                (requiem, zankou, False, "lw opening zankou gold skill"),
                (zankou, support, True, "lw opening zankou gold skill return"),
            ],
        )
        # The opening target keeps its intro for its own first perform.
        self.assertFalse(any(event[0] == "intro_wait" for event in support.events))
        self.assertTrue(support.has_intro)

    def test_opening_gold_skill_current_zankou_ring_switch_replaces_partner_fallback(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.0,), cycle_full=True)
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        requiem = FakeCombatChar(config_task)
        requiem.impl_id = REQUIEM_IMPL_ID
        ring_char = FakeCombatChar(config_task)
        task = FakeOpeningTask(
            config_task,
            zankou,
            zankou,
            zankou,
            reaction_target=ring_char,
            handoff_target=zankou,
        )
        task.chars = [zankou, requiem, ring_char]
        ring_char.task = task

        self.assertTrue(run_zankou_opening_gold_skill(task))

        self.assertEqual(
            task.switches,
            [(zankou, ring_char, True, "lw opening zankou gold skill ring")],
        )

    def test_opening_gold_skill_can_skip_non_boss_battles(self):
        config_task = make_config_task(
            **{
                RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True,
                RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL_NON_BOSS: False,
            }
        )
        requiem = FakeCombatChar(config_task)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.0,))
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        support = FakeCombatChar(config_task)
        task = FakeOpeningTask(config_task, requiem, zankou, support)
        task.is_boss.return_value = False

        self.assertFalse(run_zankou_opening_gold_skill(task))

        task.is_boss.assert_called_once_with()
        task.combat_planner.decide_combat_start_char.assert_not_called()
        self.assertEqual(task.switches, [])
        self.assertEqual([event for event in zankou.events if event[0] == "hold"], [])

    def test_requiem_free_skill_uses_axis_followup_instead_of_old_break_sequence(self):
        requiem, zankou, context = make_combat_pair(combat_enabled=True)
        requiem.logger = mock.MagicMock()
        requiem.click_skill = mock.MagicMock(return_value=True)
        requiem._free_skill_break_a5 = mock.MagicMock()
        requiem.free_skill_followup_attack = mock.MagicMock()

        with mock.patch(
            "src.char.Requiem.perform_requiem_free_skill_followup", return_value=True
        ) as axis_followup:
            self.assertTrue(requiem._execute_free_skill(context))

        axis_followup.assert_called_once_with(requiem, context, zankou)
        requiem._free_skill_break_a5.assert_not_called()
        requiem.free_skill_followup_attack.assert_not_called()

    def test_test_switch_disables_zankou_e_q_outside_the_axis(self):
        _requiem, zankou, context = make_combat_pair(combat_enabled=False)
        config_task = zankou.task.get_task_by_class(None)
        config_task.config[RequiemCombatConfigTask.CONF_DISABLE_SKILLS] = True

        plan = bind_plan(zankou, context)

        self.assertEqual(
            [action.name for action in plan.actions],
            ["ZankouMainDps_test_normal_attacks"],
        )
        self.assertEqual(next(plan.entry()).name, "ZankouMainDps_test_normal_attacks")

    def test_requiem_pending_axis_switch_forces_departure_from_field_time(self):
        requiem, _zankou, _context = make_combat_pair(combat_enabled=True)
        requiem.skill_off_field_until = 0.0
        requiem._coaxis_switch_pending = True

        self.assertTrue(requiem.should_force_off_field())

        requiem._coaxis_switch_pending = False
        self.assertFalse(requiem.should_force_off_field())

    def test_real_skill_axis_routes_zankou_through_its_normal_ultimate_then_axis(self):
        requiem, zankou, _context = make_combat_pair(combat_enabled=True)
        config_task = requiem.task.get_task_by_class(None)
        config_task.config[RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_REAL_SKILL_SWITCH_SLOT] = "2"
        requiem.skill_off_field_until = time.time() + 3.0
        requiem.logger = mock.MagicMock()
        context = mock.MagicMock(chars=[requiem, zankou])

        requiem._request_real_skill_configured_handoff(context)

        steps = context.request_route.call_args.args[0]
        self.assertEqual([step.slot for step in steps], [ActionSlot.ULTIMATE, ActionSlot.LEGACY_COMBO])
        self.assertTrue(steps[0].optional)
        self.assertFalse(requiem.lw_can_switch_in())

    def test_real_skill_handoff_can_strictly_switch_to_a_configured_non_zankou_slot(self):
        requiem, zankou, _context = make_combat_pair(combat_enabled=True)
        support = SimpleNamespace(index=2, is_dead=False)
        requiem.task.chars.append(support)
        config_task = requiem.task.get_task_by_class(None)
        config_task.config[RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_REAL_SKILL_SWITCH_SLOT] = "3"
        requiem.skill_off_field_until = time.time() + 3.0
        requiem.logger = mock.MagicMock()
        context = mock.MagicMock(chars=[requiem, zankou, support])

        requiem._request_real_skill_configured_handoff(context)

        steps = context.request_route.call_args.args[0]
        self.assertEqual(len(steps), 1)
        self.assertTrue(steps[0].switch_step)
        self.assertFalse(steps[0].wait_for_turn)
        self.assertEqual(steps[0].target_indices, {2})
        self.assertFalse(requiem.lw_can_switch_in())

    def test_real_skill_handoff_ignores_the_current_requiem_slot(self):
        requiem, zankou, _context = make_combat_pair(combat_enabled=True)
        config_task = requiem.task.get_task_by_class(None)
        config_task.config[RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_REAL_SKILL_SWITCH_SLOT] = "1"
        requiem.skill_off_field_until = time.time() + 3.0
        requiem.logger = mock.MagicMock()
        context = mock.MagicMock(chars=[requiem, zankou])

        requiem._request_real_skill_configured_handoff(context)

        context.request_route.assert_not_called()
        self.assertTrue(requiem.lw_can_switch_in())

    def test_zankou_axis_fills_normal_attacks_until_real_skill_handoff_ends(self):
        config_task = make_config_task()
        zankou = FakeCombatChar(config_task)
        partner = SimpleNamespace(
            lw_can_switch_in=lambda: zankou.now() >= 2.4,
            _coaxis_real_skill_handoff_until=2.4,
        )
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, partner))

        self.assertGreaterEqual(zankou.clock, 2.4)
        self.assertEqual(
            [event for event in zankou.events if event[0] == "hold"],
            [("hold", 1.8)],
        )
        tap_times = [event[1] for event in zankou.events if event[0] == "tap"]
        self.assertGreaterEqual(len(tap_times), 7)
        self.assertGreaterEqual(tap_times[-1], 2.35)
        self.assertAxisHandoff(zankou, partner, "zankou coordinated axis complete")

    def test_zankou_axis_leaves_at_once_when_the_partner_is_blocked_otherwise(self):
        # User 2026-12-19: no lone normal attacks after the axis; the planner picks another.
        config_task = make_config_task()
        zankou = FakeCombatChar(config_task)
        partner = SimpleNamespace(lw_can_switch_in=lambda: False)
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, partner))

        taps = [event[1] for event in zankou.events if event[0] == "tap"]
        # Only the turn itself (heavy 1.8s + its normals): no waiting after it.
        self.assertLess(zankou.clock, 2.4)
        self.assertLess(taps[-1], 2.3)
        self.assertFalse(coaxis_handoff_pending(zankou))

    def test_zankou_axis_yields_to_planner_when_support_resource_appears_during_handoff(self):
        config_task = make_config_task()
        zankou = FakeCombatChar(config_task)
        zankou.should_yield_to_support = lambda: True
        partner = SimpleNamespace(lw_can_switch_in=lambda: False)
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, partner))

        self.assertFalse(coaxis_handoff_pending(zankou))
        self.assertFalse(getattr(zankou, "_coaxis_switch_pending", False))

    def test_one_round_uses_configured_keys_and_attack_sequence(self):
        clock = FakeClock()
        io = FakeAxisIO()
        settings = replace(
            axis_settings_from_config(None),
            requiem_switch_key="3",
            zankou_switch_key="1",
            requiem_attack_duration=0.45,
            zankou_switch_delay=0.4,
            zankou_hold_duration=1.8,
            zankou_normal_attack_duration=0.45,
        )
        tester = RequiemZankouAxisTester(io, settings)
        tester._trigger_was_down = False

        with mock.patch("src.lw.requiem_zankou_axis.time", clock):
            self.assertTrue(tester.run_round())

        self.assertEqual(
            io.events,
            [
                ("tap",),
                ("tap",),
                ("tap",),
                ("tap",),
                ("tap",),
                ("key", "1"),
                ("down",),
                ("up",),
                ("tap",),
                ("tap",),
                ("tap",),
                ("tap",),
                ("tap",),
                ("key", "3"),
            ],
        )
        self.assertAlmostEqual(clock.now, 3.25)

    def test_second_trigger_press_stops_and_releases_held_attack(self):
        clock = FakeClock()
        io = FakeAxisIO()
        io.stop_after_attack_down = True
        settings = replace(
            axis_settings_from_config(None),
            requiem_attack_duration=0,
            zankou_hold_duration=2.0,
        )
        tester = RequiemZankouAxisTester(io, settings)
        tester._trigger_was_down = False

        with mock.patch("src.lw.requiem_zankou_axis.time", clock):
            self.assertFalse(tester.run_round())

        self.assertEqual(io.events, [("key", "2"), ("down",), ("up",)])

    def test_initial_trigger_release_must_be_stable_before_stop_edge_is_armed(self):
        clock = FakeClock()
        io = FakeAxisIO()
        states = iter([True, False, True, *([False] * 8)])
        io.trigger_pressed = lambda _key: next(states, False)
        tester = RequiemZankouAxisTester(io, axis_settings_from_config(None))

        with mock.patch("src.lw.requiem_zankou_axis.time", clock):
            self.assertTrue(tester._wait_for_initial_release())

        self.assertFalse(tester._trigger_was_down)
        self.assertGreaterEqual(clock.now, 0.16)

    def test_combat_actions_use_configured_timings_and_request_each_partner(self):
        config_task = make_config_task()
        requiem = FakeCombatChar(config_task)
        zankou = FakeCombatChar(config_task)
        requiem_context = SimpleNamespace()
        zankou_context = SimpleNamespace()

        self.assertTrue(perform_requiem_combat_axis(requiem, requiem_context, zankou))
        self.assertEqual(
            [(name, round(at, 1)) for name, at in requiem.events if name == "tap"],
            [("tap", 0.0), ("tap", 0.1), ("tap", 0.2), ("tap", 0.3), ("tap", 0.4)],
        )
        self.assertAxisHandoff(requiem, zankou, "requiem coordinated axis complete")
        clear_coaxis_handoff(requiem)
        self.assertFalse(coaxis_handoff_pending(requiem))

        self.assertTrue(perform_zankou_combat_axis(zankou, zankou_context, requiem))
        self.assertEqual(
            [(name, round(duration, 1)) for name, duration in zankou.events if name == "hold"],
            [("hold", 1.8)],
        )
        self.assertEqual(
            [(name, round(at, 1)) for name, at in zankou.events if name == "tap"],
            [("tap", 1.8), ("tap", 1.9), ("tap", 2.0), ("tap", 2.1), ("tap", 2.2)],
        )
        self.assertAxisHandoff(zankou, requiem, "zankou coordinated axis complete")

    def test_requiem_axis_finishes_pending_double_4a_before_handoff(self):
        config_task = make_config_task()
        requiem = FakeCombatChar(config_task)
        zankou = FakeCombatChar(config_task)
        context = SimpleNamespace()
        requiem._pending_double_4a = None

        original_sleep = requiem.sleep

        def trigger_double_4a(duration):
            original_sleep(duration)
            requiem._pending_double_4a = object()

        requiem.sleep = trigger_double_4a
        requiem._run_double_4a_outside = mock.MagicMock(
            side_effect=lambda: setattr(requiem, "_pending_double_4a", None)
        )
        requiem.logger = mock.MagicMock()

        self.assertTrue(perform_requiem_combat_axis(requiem, context, zankou))

        self.assertEqual(
            [(name, round(at, 1)) for name, at in requiem.events if name == "tap"],
            [("tap", 0.0)],
        )
        requiem._run_double_4a_outside.assert_called_once_with()
        self.assertAxisHandoff(requiem, zankou, "requiem perfect-dodge double-4a complete")
        self.assertTrue(requiem._coaxis_switch_pending)

    def test_requiem_leaves_in_time_for_blackbirds_a5(self):
        # Live 2027-01-01 20:33:35: 1.1s from the shown switch were 1.63s from the key.
        from src.lw.blackbird_coaxis import STAND_IN_LEAVES

        for waits, shown_after, expected in (
            (True, 0.4, STAND_IN_LEAVES - 0.4),
            (True, 1.5, 0.0),
            (False, 0.4, 1.1),
        ):
            with self.subTest(waits=waits, shown_after=shown_after):
                config_task = make_config_task()
                config_task.config[config_task.CONF_COAXIS_REQUIEM_DURATION] = 1.1
                requiem = FakeCombatChar(config_task)
                requiem._pending_double_4a = None
                requiem._coaxis_ordinary_dodge_restart_pending = False
                requiem.clock = 100.0 + shown_after
                requiem.switch_in_key_at = 100.0
                with mock.patch("src.lw.blackbird_coaxis.a5_waits_for", return_value=waits):
                    perform_requiem_combat_axis(
                        requiem, SimpleNamespace(), FakeCombatChar(config_task)
                    )
                self.assertAlmostEqual(requiem.clock - 100 - shown_after, expected, delta=0.02)

    def test_requiem_ordinary_dodge_restarts_full_axis_duration(self):
        config_task = make_config_task()
        requiem = FakeCombatChar(config_task)
        zankou = FakeCombatChar(config_task)
        context = SimpleNamespace()
        requiem._pending_double_4a = None
        requiem._coaxis_ordinary_dodge_restart_pending = False
        requiem.logger = mock.MagicMock()
        original_sleep = requiem.sleep
        triggered = False

        def trigger_ordinary_dodge(duration):
            nonlocal triggered
            original_sleep(duration)
            if not triggered:
                triggered = True
                requiem._coaxis_ordinary_dodge_restart_pending = True

        requiem.sleep = trigger_ordinary_dodge

        self.assertTrue(perform_requiem_combat_axis(requiem, context, zankou))

        tap_times = [round(at, 2) for name, at in requiem.events if name == "tap"]
        self.assertEqual(tap_times, [0.0, 0.1, 0.2, 0.3, 0.4, 0.5])
        self.assertAlmostEqual(requiem.clock, 0.55)
        self.assertAxisHandoff(requiem, zankou, "requiem ordinary-dodge coordinated axis complete")
        self.assertFalse(requiem._coaxis_ordinary_dodge_restart_pending)

    def test_requiem_pending_double_4a_action_uses_axis_handoff(self):
        requiem, zankou, context = make_combat_pair(combat_enabled=True)
        requiem._pending_double_4a = object()
        plan = bind_plan(requiem, context)
        continuation = next(
            action for action in plan.actions if action.name == "Requiem_double_4a_continue"
        )

        with mock.patch(
            "src.char.Requiem.perform_requiem_double_4a_coaxis",
            return_value=True,
        ) as finish_double_4a:
            self.assertTrue(continuation.execute(context))

        finish_double_4a.assert_called_once_with(requiem, context, zankou)

    def test_requiem_double_4a_axis_handoff_returns_success(self):
        config_task = make_config_task()
        requiem = FakeCombatChar(config_task)
        zankou = FakeCombatChar(config_task)
        context = SimpleNamespace()
        requiem._pending_double_4a = object()
        continuations = iter((object(), None))
        requiem._run_double_4a_outside = mock.MagicMock(
            side_effect=lambda: setattr(requiem, "_pending_double_4a", next(continuations))
        )
        requiem.logger = mock.MagicMock()

        self.assertTrue(perform_requiem_double_4a_coaxis(requiem, context, zankou))

        self.assertEqual(requiem._run_double_4a_outside.call_count, 2)
        self.assertAxisHandoff(requiem, zankou, "requiem perfect-dodge double-4a complete")

    def test_requiem_double_4a_interrupted_by_ordinary_dodge_restarts_plain_axis(self):
        config_task = make_config_task()
        requiem = FakeCombatChar(config_task)
        zankou = FakeCombatChar(config_task)
        context = SimpleNamespace()
        requiem._pending_double_4a = object()
        requiem._coaxis_ordinary_dodge_restart_pending = False

        def ordinary_interrupt():
            requiem._pending_double_4a = None
            requiem._coaxis_ordinary_dodge_restart_pending = True

        requiem._run_double_4a_outside = mock.MagicMock(side_effect=ordinary_interrupt)
        requiem.logger = mock.MagicMock()

        self.assertTrue(perform_requiem_double_4a_coaxis(requiem, context, zankou))

        self.assertEqual(
            [round(at, 2) for name, at in requiem.events if name == "tap"],
            [0.0, 0.1, 0.2, 0.3, 0.4],
        )
        self.assertAxisHandoff(requiem, zankou, "requiem ordinary-dodge coordinated axis complete")
        self.assertFalse(
            any(
                "perfect-dodge double-4a complete" in call.args[0]
                for call in requiem.logger.info.call_args_list
            )
        )

    def test_requiem_free_skill_axis_attacks_then_requests_zankou_without_support_ultimate(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_FREE_SKILL_ATTACK_DURATION: 0.25}
        )
        requiem = FakeCombatChar(config_task)
        zankou = FakeCombatChar(config_task)
        context = SimpleNamespace()

        self.assertTrue(perform_requiem_free_skill_followup(requiem, context, zankou))

        self.assertEqual(
            [(name, round(at, 2)) for name, at in requiem.events if name == "tap"],
            [("tap", 0.0), ("tap", 0.1), ("tap", 0.2)],
        )
        self.assertAxisHandoff(requiem, zankou, "requiem free skill followup complete")
        self.assertTrue(requiem._coaxis_switch_pending)

    def test_requiem_free_skill_axis_finishes_pending_double_4a_before_handoff(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_FREE_SKILL_ATTACK_DURATION: 0.45}
        )
        requiem = FakeCombatChar(config_task)
        zankou = FakeCombatChar(config_task)
        context = SimpleNamespace()
        requiem._pending_double_4a = None

        original_sleep = requiem.sleep

        def trigger_double_4a(duration):
            original_sleep(duration)
            requiem._pending_double_4a = object()

        requiem.sleep = trigger_double_4a
        requiem._run_double_4a_outside = mock.MagicMock(
            side_effect=lambda: setattr(requiem, "_pending_double_4a", None)
        )
        requiem.logger = mock.MagicMock()

        self.assertTrue(perform_requiem_free_skill_followup(requiem, context, zankou))

        self.assertEqual(
            [(name, round(at, 1)) for name, at in requiem.events if name == "tap"],
            [("tap", 0.0)],
        )
        requiem._run_double_4a_outside.assert_called_once_with()
        self.assertAxisHandoff(requiem, zankou, "requiem perfect-dodge double-4a complete")

    def test_requiem_free_skill_ordinary_dodge_uses_standard_full_axis_duration(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_FREE_SKILL_ATTACK_DURATION: 0.2}
        )
        requiem = FakeCombatChar(config_task)
        zankou = FakeCombatChar(config_task)
        context = SimpleNamespace()
        requiem._pending_double_4a = None
        requiem._coaxis_ordinary_dodge_restart_pending = False
        requiem.logger = mock.MagicMock()
        original_sleep = requiem.sleep
        triggered = False

        def trigger_ordinary_dodge(duration):
            nonlocal triggered
            original_sleep(duration)
            if not triggered:
                triggered = True
                requiem._coaxis_ordinary_dodge_restart_pending = True

        requiem.sleep = trigger_ordinary_dodge

        self.assertTrue(perform_requiem_free_skill_followup(requiem, context, zankou))

        self.assertAlmostEqual(requiem.clock, 0.55)
        self.assertAxisHandoff(requiem, zankou, "requiem ordinary-dodge coordinated axis complete")

    def test_requiem_free_skill_axis_hands_off_without_support_whitelist(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_REQUIEM_FREE_SKILL_ATTACK_DURATION: 0.2}
        )
        requiem = FakeCombatChar(config_task)
        zankou = FakeCombatChar(config_task)
        support = SimpleNamespace(is_dead=False, ultimate_buff_pending=lambda: True)
        requiem.task.chars = [requiem, zankou, support]
        context = SimpleNamespace()

        self.assertTrue(perform_requiem_free_skill_followup(requiem, context, zankou))

        self.assertEqual(
            [(name, round(at, 2)) for name, at in requiem.events if name == "tap"],
            [("tap", 0.0), ("tap", 0.1)],
        )
        # A pending support ultimate wins through its own planner claim, not a whitelist.
        self.assertAxisHandoff(requiem, zankou, "requiem free skill followup complete")

    def test_zankou_sound_dodge_recovers_then_restarts_axis(self):
        config_task = make_config_task(
            **{
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION: 0.45,
            }
        )
        zankou = FakeCombatChar(config_task, dodge_times=(0.4,))
        requiem = FakeCombatChar(config_task)
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, requiem))

        self.assertEqual(
            [(name, round(duration, 2)) for name, duration in zankou.events if name == "hold"],
            [("hold", 0.4), ("hold", 2.1)],
        )
        self.assertEqual(
            [(name, round(at, 2)) for name, at in zankou.events if name == "hold_start"],
            [("hold_start", 0.0), ("hold_start", 0.85)],
        )
        self.assertEqual(
            [(name, round(at, 2)) for name, at in zankou.events if name == "tap"],
            [
                ("tap", 0.4),
                ("tap", 0.5),
                ("tap", 2.96),
                ("tap", 3.06),
                ("tap", 3.16),
                ("tap", 3.26),
                ("tap", 3.36),
            ],
        )
        self.assertAxisHandoff(zankou, requiem, "zankou coordinated axis complete")

    def test_zankou_normals_keep_a_0_1s_beat_from_the_last_ones_start(self):
        # User 2026-10-19: with 0.3s of normals and 0.04s inputs he lands 3, not 2.
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_NORMAL_DURATION: 0.3}
        )
        zankou = FakeCombatChar(config_task)
        tap = zankou.normal_attack

        def slow_tap():
            tap()
            zankou.clock += 0.04

        zankou.normal_attack = slow_tap
        with mock.patch("src.lw.requiem_zankou_axis._finish_zankou_axis"):
            perform_zankou_combat_axis(zankou, SimpleNamespace(), FakeCombatChar(config_task))
        taps = [at for name, at in zankou.events if name == "tap"]
        self.assertEqual(len(taps), 3)
        for earlier, later in zip(taps, taps[1:]):
            self.assertAlmostEqual(later - earlier, 0.1, delta=0.011)

    def test_zankou_begins_the_next_heavy_after_his_tail(self):
        # Live 2026-12-26 23:54:26: the second stint covers the tail of the first; the third began
        # its hold in that tail, and only normals came out.
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_HOLD_DURATION: 0.55}
        )
        zankou = FakeCombatChar(config_task)
        zankou.clock = 100.0

        def stint(at):
            """Begun at this clock: when the button went down and came up."""
            zankou.clock = at
            zankou.events.clear()
            with mock.patch("src.lw.requiem_zankou_axis._finish_zankou_axis"):
                perform_zankou_combat_axis(zankou, SimpleNamespace(), FakeCombatChar(config_task))
            down = next(e[1] for e in zankou.events if e[0] == "hold_start")
            return down, down + next(e[1] for e in zankou.events if e[0] == "hold")

        def check(actual, down, up):
            self.assertAlmostEqual(actual[0], down, delta=0.03)
            self.assertAlmostEqual(actual[1], up, delta=0.03)

        check(stint(100.0), 100.0, 100.55)
        check(stint(100.8), 100.8, 101.35)  # covers the tail
        over, recovered = 100.0 + TAIL_PLAYS_FOR, 100.0 + TAIL_RECOVERED_AT
        check(stint(102.0), over, recovered + 0.55)
        # Live 2027-01-01 18:55:28: back from Iroi while it still played, the same happened. A
        # mate's dodge meanwhile does not end it.
        zankou.lw_entry_started_at, zankou._last_dodge_time = recovered + 2.0, recovered + 1.0
        check(
            stint(recovered + 2.0),
            recovered + TAIL_PLAYS_FOR,
            recovered + TAIL_RECOVERED_AT + 0.55,
        )
        zankou.lw_entry_started_at = 120.0  # long over
        check(stint(120.0), 120.0, 120.55)

    def test_zankou_and_requiem_stints_play_out_without_combat_checks(self):
        # User 2026-10-19: a check never breaks an overlap stint.
        from src.lw.coaxis import overlap_stint_active

        config_task = make_config_task()
        zankou, requiem = FakeCombatChar(config_task), FakeCombatChar(config_task)
        during = []
        for char in (zankou, requiem):
            char.normal_attack = lambda char=char: during.append(overlap_stint_active(char.task))
        with mock.patch("src.lw.requiem_zankou_axis._finish_zankou_axis"), mock.patch(
            "src.lw.requiem_zankou_axis.finish_axis_turn"
        ):
            perform_zankou_combat_axis(zankou, SimpleNamespace(), requiem)
            perform_requiem_combat_axis(requiem, SimpleNamespace(), zankou)
        self.assertTrue(during and all(during))
        self.assertFalse(overlap_stint_active(zankou.task))

    def waiting_blackbird_pair(self, dodge_times):
        from src.lw import blackbird_coaxis
        from src.lw.blackbird_sub_dps import BlackbirdSubDps

        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION: 0.45}
        )
        zankou = FakeCombatChar(config_task, dodge_times=dodge_times)
        blackbird = BlackbirdSubDps.__new__(BlackbirdSubDps)
        blackbird.is_dead = False
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_SECOND  # A4 queued, back for A5
        blackbird.dark_star_opened = blackbird.opening_turn_complete = True
        zankou.task.chars = [zankou, blackbird]
        return zankou, blackbird, FakeCombatChar(config_task)

    def test_zankou_dodge_hands_back_to_a_waiting_blackbird(self):
        # User 2026-10-18: restarting the heavy after a dodge broke Blackbird's string.
        zankou, blackbird, requiem = self.waiting_blackbird_pair((0.4,))
        with mock.patch(
            "src.lw.requiem_zankou_axis._finish_zankou_axis"
        ) as finish:
            self.assertTrue(perform_zankou_combat_axis(zankou, SimpleNamespace(), requiem))
        self.assertEqual(
            [round(duration, 2) for name, duration in zankou.events if name == "hold"], [0.4]
        )
        self.assertIs(finish.call_args.args[1], blackbird)

    def entry_dodge(self, zankou, perfect=True, key_at=99.5):
        """He is confirmed on field at 100.0 after a dodge at 99.7, heard perfect at 99.9."""
        zankou.clock = 100.0
        zankou.switch_in_key_at = key_at
        zankou._last_dodge_time = 99.7
        zankou._last_dodge_outcome = SimpleNamespace(
            perfect_dodge=perfect, result="x", anchor_monotonic=99.9
        )

    def test_the_hold_counts_from_his_entry_however_early_it_was_pressed(self):
        # Battle reports 2027-01-01: a slow switch left 0.25s of a 0.5s hold on field, no heavy.
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_HOLD_DURATION: 0.55}
        )
        for case, entered, key_at, released in (
            ("switch confirmed after the press", 100.2, None, 100.75),
            ("long on field", 90.0, None, 100.55),
            ("held in the ring entry", 99.0, 99.0, 99.0 + RING_ENTRY_PLAYS_FOR + 0.55),
            ("ring entry over", 90.0, 90.0, 100.55),
            ("right after his ultimate", 90.0, "ultimate", 100.55 + ULTIMATE_RECOVERY),
        ):
            with self.subTest(case=case):
                zankou = FakeCombatChar(config_task)
                zankou.clock, zankou.lw_entry_started_at = 100.0, entered
                if key_at == "ultimate":
                    note_ultimate_over(zankou)
                elif key_at is not None:
                    zankou.switch_in_key_at = key_at
                    note_ring_entry(zankou)
                with mock.patch("src.lw.requiem_zankou_axis._finish_zankou_axis"):
                    perform_zankou_combat_axis(
                        zankou, SimpleNamespace(), FakeCombatChar(config_task)
                    )
                held = next(e[1] for e in zankou.events if e[0] == "hold")
                self.assertAlmostEqual(100.0 + held, released, delta=0.02)

    def test_mates_fight_on_until_his_tail_is_over(self):
        # User 2027-01-01: better than Zankou on field unable to press his heavy.
        zankou = ZankouMainDps.__new__(ZankouMainDps)
        now = [101.0]
        zankou.now = lambda: now[0]
        zankou.task = SimpleNamespace(chars=[], last_dodge_time=lambda: 0.0)
        zankou.lw_axis_played, zankou.lw_entry_started_at = (100.0, 0.0), 99.0
        zankou.ultimate_available = lambda: False
        mate = SimpleNamespace(_coaxis_switch_pending=False)
        guard = zankou.switch_in_guard(mate, False)
        self.assertTrue(guard.should_delay())
        now[0] = 100.0 + TAIL_PLAYS_FOR - HOLD_AFTER_KEY + 0.01  # the press comes after the key
        self.assertFalse(guard.should_delay())

        now[0] = 101.0
        queued = SimpleNamespace(_coaxis_switch_pending=True)
        self.assertFalse(zankou.switch_in_guard(queued, False).should_delay())
        self.assertFalse(zankou.switch_in_guard(mate, True).should_delay())
        zankou.ultimate_available = lambda: True
        self.assertFalse(zankou.switch_in_guard(mate, False).should_delay())

    def test_his_perfect_dodge_on_entry_counters_before_the_heavy(self):
        # Battle reports 2026-12-27/28: the counter came with the heavy's press and ate it.
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_HOLD_DURATION: 0.8}
        )
        for case, perfect, key_at, countered in (
            ("his own", True, 99.5, True),
            ("the mate who left dodged", True, 99.8, False),
            ("ordinary dodge", False, 99.5, False),
        ):
            with self.subTest(case=case):
                zankou = FakeCombatChar(config_task)
                self.entry_dodge(zankou, perfect, key_at)
                with mock.patch("src.lw.requiem_zankou_axis._finish_zankou_axis"):
                    perform_zankou_combat_axis(
                        zankou, SimpleNamespace(), FakeCombatChar(config_task)
                    )
                inputs = [e for e in zankou.events if e[0] in {"tap", "hold_start", "hold"}]
                if not countered:
                    self.assertEqual(inputs[0], ("hold_start", 100.0))
                    self.assertAlmostEqual(inputs[1][1], 0.8, delta=0.02)
                    continue
                self.assertEqual([name for name, *_ in inputs[:4]], ["tap", "tap", "hold_start", "hold"])
                released = inputs[2][1] + inputs[3][1]
                self.assertAlmostEqual(released, 100.0 + COUNTER_PLAYS_FOR + 0.8, delta=0.02)

    def test_a_counter_on_entry_hands_back_to_a_waiting_blackbird(self):
        zankou, blackbird, requiem = self.waiting_blackbird_pair(())
        self.entry_dodge(zankou)
        with mock.patch("src.lw.requiem_zankou_axis._finish_zankou_axis") as finish:
            perform_zankou_combat_axis(zankou, SimpleNamespace(), requiem)
        self.assertEqual([name for name, *_ in zankou.events if name in {"tap", "hold"}], ["tap"] * 2)
        self.assertIs(finish.call_args.args[1], blackbird)

    def test_he_leaves_right_after_the_counter_taps_without_a_gold_e_to_wait_for(self):
        # Tested 2026-12-28: the counter lands although the switch key comes 0.26s before it.
        left_after = {}
        for held in (True, False):
            zankou, _blackbird, requiem = self.waiting_blackbird_pair((0.4,))
            with mock.patch("src.lw.requiem_zankou_axis._finish_zankou_axis"), mock.patch(
                "src.lw.requiem_zankou_axis._gold_skill_held_for_dark_star", return_value=held
            ):
                perform_zankou_combat_axis(zankou, SimpleNamespace(), requiem)
            left_after[held] = zankou.clock - 0.4
        self.assertAlmostEqual(left_after[True], 0.2, delta=0.03)
        self.assertAlmostEqual(left_after[False], 0.45, delta=0.03)

    def test_a_second_zankou_dodge_plays_his_stint_out(self):
        zankou, _blackbird, requiem = self.waiting_blackbird_pair((0.4, 0.95))
        with mock.patch(
            "src.lw.requiem_zankou_axis._hand_back_to_waiting_blackbird",
            side_effect=lambda char, dodges: False,
        ) as hand_back:
            perform_zankou_combat_axis(zankou, SimpleNamespace(), requiem)
        self.assertGreaterEqual(hand_back.call_count, 1)
        from src.lw.requiem_zankou_axis import _hand_back_to_waiting_blackbird

        self.assertFalse(_hand_back_to_waiting_blackbird(zankou, 2))

    def test_zankou_perfect_dodge_keeps_minimum_gap_before_restarted_heavy(self):
        config_task = make_config_task(
            **{
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION: 0.05,
            }
        )
        zankou = FakeCombatChar(config_task, dodge_times=(0.4,))
        requiem = FakeCombatChar(config_task)
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, requiem))

        recovery_taps = [at for name, at in zankou.events if name == "tap"][:2]
        heavy_starts = [at for name, at in zankou.events if name == "hold_start"]
        self.assertEqual([round(at, 2) for at in recovery_taps], [0.4, 0.5])
        self.assertEqual(round(heavy_starts[1] - recovery_taps[1], 2), 0.1)

    def test_zankou_post_dodge_gold_skill_succeeds_before_heavy_restart(self):
        config_task = make_config_task(
            **{
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: True,
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION: 0.45,
            }
        )
        zankou = FakeCombatChar(
            config_task,
            dodge_times=(0.4,),
            gold_skill_times=(0.6,),
        )
        requiem = FakeCombatChar(config_task)
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, requiem))

        self.assertEqual(
            [(event[0], round(event[1], 2)) for event in zankou.events if event[0] == "hold"],
            [("hold", 0.4)],
        )
        self.assertEqual(
            [event[2] for event in zankou.events if event[0] == "gold_skill"],
            ["zankou_post_dodge_gold_skill"],
        )
        self.assertAxisHandoff(zankou, requiem, "zankou gold skill complete")

    def test_zankou_post_dodge_gold_skill_ignores_the_overlap_interrupt_switch(self):
        # User 2026-10-18: switching the overlap gold E off keeps the post-dodge one.
        config_task = make_config_task(
            **{
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: False,
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION: 0.45,
            }
        )
        zankou = FakeCombatChar(config_task, dodge_times=(0.4,), gold_skill_times=(0.6,))
        requiem = FakeCombatChar(config_task)

        self.assertTrue(perform_zankou_combat_axis(zankou, SimpleNamespace(), requiem))

        self.assertEqual(
            [event[2] for event in zankou.events if event[0] == "gold_skill"],
            ["zankou_post_dodge_gold_skill"],
        )

    def test_zankou_failed_post_dodge_gold_skill_restarts_original_heavy(self):
        config_task = make_config_task(
            **{
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: True,
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION: 0.45,
            }
        )
        zankou = FakeCombatChar(
            config_task,
            dodge_times=(0.4,),
            gold_skill_times=(0.6,),
        )
        requiem = FakeCombatChar(config_task)
        context = SimpleNamespace()

        def reject_gold_skill(action_name=None, **_kwargs):
            zankou.events.append(("gold_skill", zankou.clock, action_name))
            zankou._gold_skill_ready = False
            return False

        zankou.send_skill_key = reject_gold_skill

        self.assertTrue(perform_zankou_combat_axis(zankou, context, requiem))

        self.assertEqual(
            [(event[0], round(event[1], 2)) for event in zankou.events if event[0] == "hold"],
            [("hold", 0.4), ("hold", 2.1)],  # the charge begins after the counter
        )
        self.assertAxisHandoff(zankou, requiem, "zankou coordinated axis complete")

    def test_zankou_post_dodge_gold_skill_gives_up_after_0_2s(self):
        # Live 2026-12-26 01:57:40: 0.41s of retries while Blackbird's string ran out.
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION: 0.45}
        )
        zankou = FakeCombatChar(
            config_task,
            dodge_times=(0.4,),
            gold_skill_times=(0.6,),
            gold_skill_consumed=False,
        )
        requiem = FakeCombatChar(config_task)

        self.assertTrue(perform_zankou_combat_axis(zankou, SimpleNamespace(), requiem))

        presses = [event[1] for event in zankou.events if event[0] == "gold_skill"]
        self.assertTrue(presses)
        self.assertLess(presses[-1] - presses[0], 0.25)

    def test_zankou_releases_held_coaxis_attack_for_sound_dodge(self):
        zankou = ZankouMainDps.__new__(ZankouMainDps)
        zankou._coaxis_heavy_held = True
        zankou.task = SimpleNamespace(mouse_up=mock.Mock())

        zankou.prepare_for_sound_dodge()

        zankou.task.mouse_up.assert_called_once_with()
        self.assertFalse(zankou._coaxis_heavy_held)

    def test_zankou_main_dps_ultimate_unfreeze_never_fills_normal_attacks(self):
        zankou = ZankouMainDps.__new__(ZankouMainDps)
        zankou._has_coordinated_axis_partner = mock.MagicMock(return_value=True)
        with mock.patch.object(Zankou, "_wait_ultimate_unfreeze", return_value=4.2) as wait:
            self.assertEqual(zankou._wait_ultimate_unfreeze(10.0), 4.2)

        wait.assert_called_once_with(start=10.0, click=False)

    def test_zankou_main_dps_keeps_ru_ultimate_fill_without_axis_partner(self):
        zankou = ZankouMainDps.__new__(ZankouMainDps)
        zankou._has_coordinated_axis_partner = mock.MagicMock(return_value=False)
        with mock.patch.object(Zankou, "_wait_ultimate_unfreeze", return_value=4.2) as wait:
            self.assertEqual(zankou._wait_ultimate_unfreeze(10.0), 4.2)

        wait.assert_called_once_with(start=10.0, click=True)

    def test_zankou_combat_axis_does_not_reuse_test_switch_delay(self):
        config_task = make_config_task()
        zankou = FakeCombatChar(config_task)
        zankou.has_intro = True
        requiem = FakeCombatChar(config_task)
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, requiem))

        self.assertEqual(
            [(name, round(duration, 1)) for name, duration in zankou.events if name == "hold"],
            [("hold", 1.8)],
        )

    def test_zankou_gold_skill_interrupts_axis_and_requests_partner_switch(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: True}
        )
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.85,))
        requiem = FakeCombatChar(config_task)
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, requiem))

        self.assertEqual([event for event in zankou.events if event[0] == "hold"], [("hold", 1.8)])
        self.assertEqual(
            [(event[0], round(event[1], 1)) for event in zankou.events if event[0] == "tap"],
            [("tap", 1.8)],
        )
        self.assertEqual(
            [(event[0], round(event[1], 1)) for event in zankou.events if event[0] == "gold_skill"],
            [("gold_skill", 1.9)],
        )
        self.assertAxisHandoff(zankou, requiem, "zankou gold skill complete")

    def test_zankou_gold_skill_failure_keeps_the_axis_on_its_original_deadline(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: True}
        )
        zankou = FakeCombatChar(
            config_task,
            gold_skill_times=(1.85,),
            gold_skill_consumed=False,
        )
        requiem = FakeCombatChar(config_task)
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, requiem))

        self.assertEqual(
            [
                (event[0], round(event[1], 2), event[2])
                for event in zankou.events
                if event[0] == "gold_skill"
            ],
            [
                ("gold_skill", 1.91, "zankou_gold_skill"),
                ("gold_skill", 2.01, "zankou_gold_skill_retry_2"),
                ("gold_skill", 2.11, "zankou_gold_skill_retry_3"),
                ("gold_skill", 2.21, "zankou_gold_skill_retry_4"),
            ],
        )
        self.assertEqual(round(zankou.clock, 2), 2.26)
        self.assertEqual(
            [(event[0], round(event[1], 2)) for event in zankou.events if event[0] == "tap"],
            [
                ("tap", 1.81),
                ("tap", 1.91),
                ("tap", 2.01),
                ("tap", 2.11),
                ("tap", 2.21),
            ],
        )
        self.assertAxisHandoff(zankou, requiem, "zankou coordinated axis complete")

    def test_zankou_gold_skill_retries_until_confirmed_within_axis_deadline(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: True}
        )
        zankou = FakeCombatChar(
            config_task,
            gold_skill_times=(1.85,),
            gold_skill_consumed_after=4,
        )
        requiem = FakeCombatChar(config_task)
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, requiem))

        self.assertEqual(
            [
                (event[0], round(event[1], 2), event[2])
                for event in zankou.events
                if event[0] == "gold_skill"
            ],
            [
                ("gold_skill", 1.91, "zankou_gold_skill"),
                ("gold_skill", 2.01, "zankou_gold_skill_retry_2"),
                ("gold_skill", 2.11, "zankou_gold_skill_retry_3"),
                ("gold_skill", 2.21, "zankou_gold_skill_retry_4"),
            ],
        )
        self.assertAxisHandoff(zankou, requiem, "zankou gold skill complete")

    def test_zankou_coaxis_intro_wait_is_silent_and_uses_its_own_duration(self):
        config_task = make_config_task()
        task = SimpleNamespace(chars=[], get_task_by_class=lambda _: config_task)
        requiem = Requiem.__new__(Requiem)
        requiem.impl_id = REQUIEM_IMPL_ID
        requiem.is_dead = False
        requiem.task = task
        zankou = ZankouMainDps.__new__(ZankouMainDps)
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        zankou.is_dead = False
        zankou.has_intro = True
        zankou.task = task
        zankou.logger = mock.MagicMock()
        zankou.sleep = mock.MagicMock()
        task.chars = [requiem, zankou]

        self.assertEqual(zankou.intro_motion_freeze_duration(), 1.25)
        zankou.switch_in_key_at = 50.0
        zankou.wait_intro()

        zankou.sleep.assert_called_once_with(1.25)
        self.assertAlmostEqual(zankou.lw_charges_from, 50.0 + RING_ENTRY_PLAYS_FOR)

        # The cooldowns stand still for the whole entry, not only until he attacks.
        task.lw_add_freeze_duration = mock.Mock()
        zankou.add_intro_motion_freeze(50.0)
        self.assertEqual(
            task.lw_add_freeze_duration.call_args.args,
            (50.0, BaseChar.intro_motion_freeze_duration(zankou)),
        )

    def test_zankou_without_coaxis_keeps_standard_intro_behavior(self):
        zankou = ZankouMainDps.__new__(ZankouMainDps)
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        zankou.is_dead = False
        zankou.has_intro = True
        zankou.task = SimpleNamespace(
            chars=[zankou],
            config={AutoCombatTask.CONF_INTRO_MOTION_DURATION: 2.25},
            CONF_INTRO_MOTION_DURATION=AutoCombatTask.CONF_INTRO_MOTION_DURATION,
            get_task_by_class=lambda _: make_config_task(combat_enabled=False),
        )
        zankou.logger = mock.MagicMock()
        zankou.continues_normal_attack = mock.MagicMock()

        zankou.wait_intro()

        zankou.continues_normal_attack.assert_called_once_with(2.25)

    def test_zankou_normal_phase_sound_dodge_recovers_then_restarts_axis(self):
        config_task = make_config_task(
            **{
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION: 0.45,
            }
        )
        zankou = FakeCombatChar(config_task, dodge_times=(1.9,))
        requiem = FakeCombatChar(config_task)
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, requiem))

        self.assertEqual(
            [(name, round(duration, 2)) for name, duration in zankou.events if name == "hold"],
            [("hold", 1.8), ("hold", 2.11)],
        )
        self.assertEqual(
            [(name, round(at, 2)) for name, at in zankou.events if name == "tap"],
            [
                ("tap", 1.81),
                ("tap", 1.91),
                ("tap", 2.01),
                ("tap", 4.47),
                ("tap", 4.57),
                ("tap", 4.67),
                ("tap", 4.77),
                ("tap", 4.87),
            ],
        )
        self.assertAxisHandoff(zankou, requiem, "zankou coordinated axis complete")

    def test_zankou_ordinary_dodge_restarts_heavy_without_recovery_normals(self):
        config_task = make_config_task(
            **{
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION: 0.45,
            }
        )
        zankou = FakeCombatChar(
            config_task,
            dodge_times=(1.9,),
            dodge_results=(False,),
        )
        requiem = FakeCombatChar(config_task)
        context = SimpleNamespace()

        self.assertTrue(perform_zankou_combat_axis(zankou, context, requiem))

        self.assertEqual(
            [(name, round(at, 2)) for name, at in zankou.events if name == "tap"],
            [
                ("tap", 1.81),
                ("tap", 3.72),
                ("tap", 3.82),
                ("tap", 3.92),
                ("tap", 4.02),
                ("tap", 4.12),
            ],
        )
        self.assertAxisHandoff(zankou, requiem, "zankou coordinated axis complete")


def _sakiri_with_ultimates(*times):
    from src.lw.combat_templates import SakiriBuffSupport

    sakiri = SakiriBuffSupport.__new__(SakiriBuffSupport)
    sakiri.task = SimpleNamespace(combat_session=object())
    sakiri.lw_ultimate_times().extend(times)
    return sakiri


class TestZankouGoldSkillAfterSakiriSecondUltimate(unittest.TestCase):
    """User 2026-11-07: Zankou's first axis after Sakiri's second ultimate casts gold E."""

    def axis(self, *sakiri_times, cast_at=-1.0):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: False}
        )
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.0,))
        zankou.task.chars = [_sakiri_with_ultimates(*sakiri_times), zankou]
        zankou.lw_gold_skill_cast_at = cast_at
        requiem = FakeCombatChar(config_task)
        self.assertTrue(perform_zankou_combat_axis(zankou, SimpleNamespace(), requiem))
        return zankou, [event[2] for event in zankou.events if event[0] == "gold_skill"]

    def test_second_sakiri_ultimate_makes_the_next_axis_cast_gold_e(self):
        zankou, casts = self.axis(1.0, 2.0)

        self.assertEqual(casts, ["zankou_gold_skill"])
        self.assertFalse(gold_skill_due_after_sakiri(zankou))
        self.assertGreater(zankou.lw_gold_skill_cast_at, 2.0)

    def test_first_sakiri_ultimate_keeps_the_overlap_without_gold_e(self):
        _zankou, casts = self.axis(1.0)

        self.assertEqual(casts, [])

    def test_once_cast_later_axes_and_ultimates_keep_it_off(self):
        _zankou, casts = self.axis(1.0, 2.0, 3.0, cast_at=2.5)

        self.assertEqual(casts, [])

    def test_sakiri_counts_her_ultimates_per_combat(self):
        sakiri = _sakiri_with_ultimates()
        sakiri.logger = mock.Mock()
        sakiri.last_ultimate_time = 5.0
        with mock.patch.object(BaseChar, "click_ultimate", side_effect=[True, False, True]):
            sakiri.click_ultimate()
            sakiri.click_ultimate()
            sakiri.click_ultimate()
        self.assertEqual(sakiri.lw_ultimate_times(), [5.0, 5.0])
        sakiri.task.combat_session = object()
        self.assertEqual(sakiri.lw_ultimate_times(), [])


class TestScriptedRingReaction(unittest.TestCase):
    def test_a_full_ring_reacts_whoever_the_planner_prefers(self):
        # Live 2027-01-01 05:37: the setup step only let Sakiri in, the Dark Star went unnoticed.
        from src.lw.requiem_zankou_axis import _switch_target_has_intro

        planner = SimpleNamespace(lw_switch_target_has_intro=lambda *_a: False)
        for reacts, full, intro in ((True, True, True), (True, False, False), (False, True, False)):
            with self.subTest(reacts=reacts, full=full):
                task = SimpleNamespace(can_element_react=lambda _a, _b, reacts=reacts: reacts)
                current = SimpleNamespace(task=task)
                self.assertEqual(
                    _switch_target_has_intro(planner, current, object(), full), intro
                )


if __name__ == "__main__":
    unittest.main()
