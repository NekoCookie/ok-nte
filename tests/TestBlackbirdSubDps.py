import contextlib
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from src.char.BaseChar import BaseChar
from src.char.core.CharRegistry import char_registry
from src.char.Requiem import Requiem
from src.combat.BaseCombatTask import BaseCombatTask
from src.combat.planner import ActionSlot, CombatPlanner
from src.combat.planner.types import ActionIntent
from src.Labels import Labels
from src.lw import blackbird_coaxis
from src.lw.blackbird_sub_dps import (
    MODE,
    MODE_SAKIRI_OPENING,
    MODE_SAKIRI_OPENING_WITCH,
    MODE_ZANKOU_OPENING,
    MODE_ZANKOU_OPENING_WITCH,
    WITCH_FIELD_LIMIT,
    config_mode,
    DARK_STAR_HOLD,
    DEFAULTS,
    ROUND_SETUP,
    SAKIRI_BUFF_DURATION,
    ZANKOU_FLAME,
    BlackbirdSubDps,
    SetupStep,
    config_seconds,
    setup_relay,
    ult_setup_pending,
    opening_burst_held,
    perform_setup_relay,
    preferred_reaction_target,
    renamed_values,
    requiem_ultimate_held,
    setup_allows_switch_in,
)
from src.lw.combat_templates import SakiriBuffSupport
from src.lw.field_claim_ext import lw_preemptive_field_claim
from src.lw.game_clock import GameClock
from src.lw.requiem_zankou_axis import (
    perform_zankou_combat_axis,
    run_zankou_opening_gold_skill,
)
from src.lw.coaxis import (
    REQUIEM_IMPL_ID,
    ZANKOU_MAIN_DPS_IMPL_ID,
)
from src.lw.zankou_main_dps import ZankouMainDps
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask
from tests.TestCombatPlanner import FakeChar
from tests.lw_planner_context import bind_plan  # [lw] bind the context like a planner cycle
from tests.TestRequiemZankouAxis import (
    FakeCombatChar,
    FakeOpeningTask,
    make_combat_pair,
    make_config_task,
)

Element = BaseChar.ElementType


class _Clock:
    now = 0.0


class _Task:
    def __init__(self):
        self.freeze = 0.0
        self.chars = []
        self.combat_session = SimpleNamespace(use_ultimate=True, switch_enabled=True)

    def switch_other_char(self, _char):
        return None  # RU Blackbird leaves the field when combat ends

    # Skill/Q icons of characters a test does not stub read as not ready.
    def available(self, _box, check_color=True, check_cd=True):
        return False

    def ultimate_available(self, _index):
        return False

    def has_cd(self, _box, _index):
        return True

    def wait_until(self, *args, **kwargs):
        return False

    def find_one(self, feature):
        return False

    def next_frame(self):
        return None

    def time_elapsed_accounting_for_freeze(self, start):
        if start < 0:
            return 10000
        return _Clock.now - start - self.freeze

    lw_game_seconds_since = time_elapsed_accounting_for_freeze

    def lw_game_clock(self):
        return GameClock()


def _make_blackbird(task=None, ult_ready=True, second_ult_ready=True, skill_ready=True):
    char = object.__new__(BlackbirdSubDps)
    char.task = task or _Task()
    char.state_session = getattr(char.task, "combat_session", None)  # set by combat_plan in combat
    char.logger = mock.Mock()
    char.in_ult = False
    char.is_current_char = True
    char.is_dead = False
    char.has_intro = False
    char._reset_dark_star_state()
    char.lw_skills_disabled_for_test = lambda: False
    # These tests cover the Q1Q2E turn; witch-mode tests set their own mode.
    char._lw_config = lambda: {MODE: MODE_ZANKOU_OPENING}
    state = {"ult": ult_ready, "skill": skill_ready, "main_ult": True}
    casts = []

    def click_ultimate():
        if not state["ult"]:
            return False
        casts.append("Q2" if char.in_ult else "Q1")
        state["ult"] = second_ult_ready and not char.in_ult
        return True

    def click_skill():
        if not state["skill"]:
            return False
        casts.append("E")
        state["skill"] = False
        return True

    char._round_ultimates_ready = lambda: (state["main_ult"], state.get("requiem_ult", False))
    char.ultimate_available = lambda check_color=True: state["ult"]
    char.skill_available = lambda: state["skill"]
    char.click_ultimate = click_ultimate
    char.click_skill = lambda down_time=0.01: click_skill()
    char.normal_attack = lambda: None
    char.idle_attacks = []

    def fill_idle_attack(interval=None):
        char.idle_attacks.append(_Clock.now)
        return True

    char.fill_idle_attack = fill_idle_attack
    char.now = lambda: _Clock.now
    char._stamp = lambda: _Clock.now
    char.sleep = lambda duration: setattr(_Clock, "now", _Clock.now + duration)
    return char, casts, state


def _mate(cls, task, element):
    char = cls.__new__(cls)
    char.task = task
    char.logger = mock.Mock()
    char.element = element
    char.is_dead = False
    char.is_current_char = False
    char.last_ultimate_time = -1.0
    if issubclass(cls, Requiem):
        # RU's planner checks every declared action up front; __init__ normally sets it.
        char._pending_double_4a = None
    return char


def _team():
    """Blackbird off field with E and a main DPS ultimate ready; Sakiri currently on field."""

    task = _Task()
    blackbird, _, state = _make_blackbird(task)
    blackbird.is_current_char = False
    state["zankou_ult"] = True
    sakiri = _mate(SakiriBuffSupport, task, Element.RED)
    sakiri.is_current_char = True
    sakiri.last_ultimate_time = _Clock.now  # her buff just started
    sakiri.last_resource_use = 0.0  # __init__ is skipped
    sakiri.ultimate_available = lambda check_color=True: False  # just cast
    requiem = _mate(Requiem, task, Element.PURPLE)
    zankou = _mate(ZankouMainDps, task, Element.RED)
    zankou.lw_stored_flame = False
    zankou.ultimate_available = lambda check_color=True: state["zankou_ult"]
    task.chars = [sakiri, blackbird, requiem, zankou]
    team = SimpleNamespace(
        task=task, blackbird=blackbird, sakiri=sakiri, requiem=requiem, zankou=zankou,
        state=state,
    )

    def put_on_field(char):
        for member in task.chars:
            member.is_current_char = member is char

    team.put_on_field = put_on_field
    return team


def _run_entry(char):
    """Drive the entry generator like the planner: execute each allowed action."""

    # Outside a planner frame: no context, so the entry publishes no routes (as before RU
    # bound contexts); a context a real planner bound is restored afterwards.
    saved = getattr(char, "_combat_context", None)
    char._combat_context = None
    try:
        plan = char.combat_plan()
        flow = plan.entry()
        try:
            action = flow.send(None)
            while True:
                assert isinstance(action, ActionIntent)
                result = bool(action.is_allowed(None) and action.execute(None))
                action = flow.send(result)
        except StopIteration:
            pass
    finally:
        char._combat_context = saved
    return plan


class TestBlackbirdEntry(unittest.TestCase):
    def setUp(self):
        _Clock.now = 0.0

    def test_entry_casts_q1_then_q2_then_skill(self):
        char, casts, _ = _make_blackbird()

        _run_entry(char)

        self.assertEqual(casts, ["Q1", "Q2", "E"])
        self.assertFalse(char.in_ult)
        self.assertTrue(char.stint_opens_dark_star)

    def test_entry_without_ultimate_energy_only_casts_skill(self):
        char, casts, _ = _make_blackbird(ult_ready=False)

        _run_entry(char)

        self.assertEqual(casts, ["E"])

    def test_missing_second_ultimate_still_casts_skill_and_keeps_witch_state(self):
        char, casts, _ = _make_blackbird(second_ult_ready=False)

        _run_entry(char)

        self.assertEqual(casts, ["Q1", "E"])
        self.assertTrue(char.in_ult)
        self.assertLessEqual(_Clock.now, BlackbirdSubDps.SECOND_ULTIMATE_WAIT + 0.11)

    def test_leftover_witch_state_finishes_with_q2_then_skill(self):
        char, casts, _ = _make_blackbird()
        char.in_ult = True

        _run_entry(char)

        self.assertEqual(casts, ["Q2", "E"])

    def test_test_mode_casts_nothing_and_claims_nothing(self):
        char, casts, _ = _make_blackbird()
        char.lw_skills_disabled_for_test = lambda: True

        plan = _run_entry(char)

        self.assertEqual(casts, [])
        self.assertEqual(plan.claims, [])

    def test_entry_does_not_read_the_witch_form_from_screen(self):
        char, casts, _ = _make_blackbird()
        char.task.wait_until = mock.Mock()
        char.task.find_one = mock.Mock()

        _run_entry(char)

        char.task.wait_until.assert_not_called()
        char.task.find_one.assert_not_called()
        self.assertEqual(casts, ["Q1", "Q2", "E"])

    def test_ring_entry_skips_intro_attacks(self):
        char, _, _ = _make_blackbird()
        char.has_intro = True
        char.round_start = _Clock.now
        char.continues_normal_attack = mock.Mock()

        char.wait_intro()

        char.continues_normal_attack.assert_not_called()

    def test_template_is_registered(self):
        entry = char_registry.get("builtin:blackbird_sub_dps")

        self.assertIs(entry.char_cls, BlackbirdSubDps)
        self.assertEqual(entry.cn_name, "黑羽副C")


class TestUltimateSetupSteps(unittest.TestCase):
    def setUp(self):
        _Clock.now = 100.0
        self.team = _team()
        self.blackbird = self.team.blackbird

    def test_later_round_starts_only_with_a_main_dps_ultimate(self):
        self.blackbird.opening_turn_complete = True
        self.team.state["main_ult"] = False
        self.assertIs(self.blackbird.setup_step(), SetupStep.IDLE)
        _Clock.now += 60.0
        self.assertIs(self.blackbird.setup_step(), SetupStep.IDLE)

        self.team.state["main_ult"] = True
        self.assertIs(self.blackbird.setup_step(), SetupStep.FLAME)

    def test_steps_run_flame_then_open(self):
        self.assertIs(self.blackbird.setup_step(), SetupStep.FLAME)
        self.team.zankou.lw_stored_flame = True
        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)

    def test_a_later_dark_star_waits_for_sakiri_but_not_for_the_flame(self):
        # User 2026-12-19: Dark Star is not tied to Zankou's ultimate, and the flame holds
        # only his ultimate; Sakiri's buff still comes before it (user 2026-11-07).
        self.blackbird.opening_round_done = True
        self.blackbird.witch_axis_stage = 2
        self.team.requiem.index = 1
        self.assertIs(self.blackbird.setup_step(), SetupStep.FLAME)
        context = mock.Mock()
        self.assertTrue(self.blackbird.open_dark_star_with_requiem(context))
        context.request_route.assert_called_once()

        self.blackbird.stint_opens_dark_star = False
        context = mock.Mock()
        with mock.patch.object(self.blackbird, "setup_step", return_value=SetupStep.SAKIRI):
            self.assertFalse(self.blackbird.open_dark_star_with_requiem(context))
        context.request_route.assert_not_called()
        self.assertTrue(self.blackbird.dark_star_after_heavy)
        self.assertFalse(self.blackbird.stint_opens_dark_star)

    def test_the_opening_round_does_not_wait_for_a_dark_star_that_cannot_open(self):
        # User 2026-12-19: Dark Star never holds Zankou's ultimate, the opening round too;
        # it opens first only when it can open now.
        self.team.zankou.lw_stored_flame = True
        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)
        self.team.state["skill"] = False
        self.assertIs(self.blackbird.setup_step(), SetupStep.LATE)
        self.assertFalse(ult_setup_pending(self.team.zankou))

    def test_a_cooling_blackbird_skill_does_not_hold_the_ultimates(self):
        # User 2026-11-07: Dark Star is extra; it is not waited for when it cannot open now.
        self.blackbird.opening_round_done = True  # a later round
        self.team.zankou.lw_stored_flame = True
        self.team.state["skill"] = False

        self.assertIs(self.blackbird.setup_step(), SetupStep.LATE)
        self.assertFalse(ult_setup_pending(self.team.requiem))

    def test_witch_form_plain_e_does_not_hold_the_ultimates_for_dark_star(self):
        # Live 23:55: in the Witch form her entries play its stints, so a ready plain E
        # cannot open Dark Star; Zankou's ultimate waited 12s and Sakiri's buff ran out.
        self.blackbird.opening_round_done = True
        self.team.zankou.lw_stored_flame = True
        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)

        self.blackbird.witch_axis_stage = 0
        self.assertIs(self.blackbird.setup_step(), SetupStep.LATE)
        self.assertFalse(ult_setup_pending(self.team.zankou))
        self.blackbird.witch_axis_stage = None
        self.blackbird.in_ult = True
        self.assertIs(self.blackbird.setup_step(), SetupStep.LATE)

    def test_ultimates_go_inside_a_running_dark_star(self):
        self.team.zankou.lw_stored_flame = True
        self.blackbird.opening_turn_complete = True
        self.blackbird.left_field_time = _Clock.now - 2.0

        self.assertIs(self.blackbird.setup_step(), SetupStep.WINDOW)
        self.assertFalse(ult_setup_pending(self.team.requiem))

    def test_ultimates_ready_inside_the_window_go_once_it_ran_out(self):
        # Live 2026-11-04 23:45: Zankou's Q, ready since the window, came in 0.5s after
        # its 10s, was held for the next round and only went out 42s later.
        self.team.zankou.lw_stored_flame = True
        self.blackbird.opening_turn_complete = True
        self.blackbird.left_field_time = _Clock.now
        self.assertIs(self.blackbird.setup_step(), SetupStep.WINDOW)
        _Clock.now += DEFAULTS[DARK_STAR_HOLD] + 0.5
        self.assertIs(self.blackbird.setup_step(), SetupStep.LATE)
        self.assertFalse(ult_setup_pending(self.team.zankou))

    def test_ultimates_ready_only_after_the_window_still_wait_for_the_next(self):
        self.team.zankou.lw_stored_flame = True
        self.blackbird.opening_turn_complete = True
        self.blackbird.left_field_time = _Clock.now
        self.team.state["main_ult"] = False
        self.assertIs(self.blackbird.setup_step(), SetupStep.WINDOW)
        _Clock.now += DEFAULTS[DARK_STAR_HOLD] + 0.5
        self.team.state["main_ult"] = True
        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)
        self.assertTrue(ult_setup_pending(self.team.zankou))

    def test_one_misread_frame_does_not_restart_the_round(self):
        # Live 2026-11-04: a ready Q read 0.70 for one frame; the 12s cap restarted.
        self.team.zankou.lw_stored_flame = True
        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)
        started = self.blackbird.round_start
        _Clock.now += 5.0
        self.team.state["main_ult"] = False
        self.assertIs(self.blackbird.setup_step(), SetupStep.IDLE)  # routes nothing meanwhile
        self.team.state["main_ult"] = True
        _Clock.now += 0.1
        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)
        self.assertEqual(self.blackbird.round_start, started)
        _Clock.now += DEFAULTS[ROUND_SETUP] - 5.0
        self.assertIs(self.blackbird.setup_step(), SetupStep.LATE)

    def test_a_round_ends_once_its_ultimates_stay_gone(self):
        self.team.zankou.lw_stored_flame = True
        self.blackbird.opening_turn_complete = True
        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)
        self.team.state["main_ult"] = False
        self.blackbird.setup_step()
        self.assertGreaterEqual(self.blackbird.round_start, 0)
        _Clock.now += BlackbirdSubDps.MAIN_ULT_GONE_CONFIRM
        self.assertIs(self.blackbird.setup_step(), SetupStep.IDLE)
        self.assertLess(self.blackbird.round_start, 0)

    def test_expired_sakiri_buff_calls_sakiri_before_the_ultimates(self):
        # User 2026-11-07: the buff is there or not when read; no lead time is guessed.
        self.team.zankou.lw_stored_flame = True
        _Clock.now += SAKIRI_BUFF_DURATION - 0.1
        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)
        _Clock.now += 0.2

        self.assertIs(self.blackbird.setup_step(), SetupStep.SAKIRI)
        self.team.sakiri.last_ultimate_time = _Clock.now
        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)

    def test_buff_still_running_through_time_stops_needs_no_sakiri(self):
        self.team.zankou.lw_stored_flame = True
        self.team.task.freeze = 10.0
        _Clock.now += SAKIRI_BUFF_DURATION + 2.0

        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)

    def test_sakiri_charges_until_her_q_up_to_the_program_guard(self):
        self.team.zankou.lw_stored_flame = True
        _Clock.now += 30.0
        self.assertIs(self.blackbird.setup_step(), SetupStep.SAKIRI)
        _Clock.now += BlackbirdSubDps.SETUP_GUARD - 0.1
        self.assertIs(self.blackbird.setup_step(), SetupStep.SAKIRI)
        _Clock.now += 0.2
        self.assertIsNot(self.blackbird.setup_step(), SetupStep.SAKIRI)

    def test_dark_star_is_not_waited_for_when_it_cannot_open_now(self):
        # User 2026-11-07: flame > Sakiri's buff > Dark Star; without a way to open it right
        # away the ultimates go.
        self.blackbird.opening_round_done = True  # a later round
        self.team.zankou.lw_stored_flame = True
        self.team.sakiri.last_ultimate_time = _Clock.now
        self.blackbird.skill_available = lambda: False
        self.assertIs(self.blackbird.setup_step(), SetupStep.LATE)
        self.blackbird.dark_star_after_heavy = True  # her full ring waits for the heavy
        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN_WAIT)

    def test_a_full_requiem_ring_on_field_opens_dark_star_with_blackbird(self):
        self.blackbird.opening_round_done = True  # a later round
        self.team.zankou.lw_stored_flame = True
        self.team.sakiri.last_ultimate_time = _Clock.now
        self.blackbird.skill_available = lambda: False
        self.team.put_on_field(self.team.requiem)
        self.team.requiem.is_cycle_full = lambda: True
        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)
        self.assertIs(preferred_reaction_target(self.team.requiem), self.blackbird)
        self.assertTrue(self.blackbird.lw_can_switch_in())

    def test_requiem_alone_only_waits_for_sakiri(self):
        # User 2026-11-07: Zankou's ultimate (8x Requiem's) leads; Requiem's own needs
        # Sakiri's buff only, no flame, and Dark Star is whatever happens to be on.
        self.blackbird.opening_round_done = True  # a later round
        self.team.state["main_ult"] = False
        self.team.state["requiem_ult"] = True
        self.blackbird.dark_star_opened = True
        self.blackbird.opening_turn_complete = True
        self.team.sakiri.last_ultimate_time = _Clock.now
        self.assertIs(self.blackbird.setup_step(), SetupStep.IDLE)
        self.assertFalse(requiem_ultimate_held(self.team.requiem))
        _Clock.now += SAKIRI_BUFF_DURATION + 0.1
        self.assertIs(self.blackbird.setup_step(), SetupStep.SAKIRI)
        self.assertTrue(requiem_ultimate_held(self.team.requiem))

    def test_requiem_ultimate_does_not_wait_for_the_flame_or_dark_star(self):
        self.blackbird.opening_round_done = True  # a later round
        self.assertIs(self.blackbird.setup_step(), SetupStep.FLAME)
        self.assertTrue(ult_setup_pending(self.team.zankou))
        self.assertFalse(requiem_ultimate_held(self.team.requiem))

    def test_flame_comes_before_sakiri(self):
        _Clock.now += 30.0

        self.assertIs(self.blackbird.setup_step(), SetupStep.FLAME)

    def test_first_round_always_takes_flame(self):
        self.team.state["zankou_ult"] = False

        self.assertIs(self.blackbird.setup_step(), SetupStep.FLAME)

    def test_later_rounds_skip_flame_when_zankou_has_no_ultimate(self):
        self.team.state["zankou_ult"] = False
        self.blackbird.dark_star_opened = True

        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)

    def test_round_setup_cap_gives_up_dark_star_but_not_the_flame(self):
        # User 2026-11-07: flame > Sakiri's buff > Dark Star; the cap only drops Dark Star.
        self.assertIs(self.blackbird.setup_step(), SetupStep.FLAME)
        _Clock.now += DEFAULTS[ROUND_SETUP] + 0.1
        self.assertIs(self.blackbird.setup_step(), SetupStep.FLAME)
        self.assertTrue(ult_setup_pending(self.team.requiem))
        self.team.zankou.lw_stored_flame = True
        self.assertIs(self.blackbird.setup_step(), SetupStep.LATE)
        self.assertFalse(ult_setup_pending(self.team.requiem))

    def test_the_flame_wait_has_a_program_guard(self):
        _Clock.now += self.blackbird.SETUP_GUARD + 0.1
        self.blackbird.setup_step()  # the round starts at the first read
        _Clock.now += self.blackbird.SETUP_GUARD + 0.1
        self.assertIs(self.blackbird.setup_step(), SetupStep.LATE)

    def test_flame_step_can_be_disabled(self):
        self.blackbird._lw_config = lambda: {ZANKOU_FLAME: False}

        self.assertIs(self.blackbird.setup_step(), SetupStep.OPEN)

    def test_skill_swap_opens_the_dark_star_window(self):
        self.team.state["main_ult"] = False
        self.blackbird.opening_turn_complete = True
        self.blackbird.stint_opens_dark_star = True
        self.blackbird.switch_out()
        self.blackbird.lw_on_element_reaction(self.team.requiem)

        self.assertTrue(self.blackbird.dark_star_opened)
        self.assertIs(self.blackbird.setup_step(), SetupStep.WINDOW)
        self.team.task.freeze = 4.0
        _Clock.now += DEFAULTS[DARK_STAR_HOLD] + 1.0
        self.assertIs(self.blackbird.setup_step(), SetupStep.WINDOW)
        _Clock.now += 4.0
        self.assertIs(self.blackbird.setup_step(), SetupStep.IDLE)

    def test_skill_then_ordinary_switch_does_not_open_a_window(self):
        self.team.state["main_ult"] = False
        self.blackbird.stint_opens_dark_star = True
        self.blackbird.switch_out()

        self.assertFalse(self.blackbird.dark_star_opened)
        self.assertEqual(self.blackbird.left_field_time, -1.0)
        self.assertIs(self.blackbird.setup_step(), SetupStep.IDLE)

    def test_any_ring_reaction_with_requiem_settles_the_dark_star_owed_after_the_heavy(self):
        # Live 11-17 01:32: a dodge broke her A5 string, RU's element reaction spent her ring
        # on Requiem, and the Dark Star owed after the next heavy waited 3s for an empty ring.
        self.blackbird.dark_star_after_heavy = True
        self.blackbird.lw_on_element_reaction(self.team.requiem)

        self.assertFalse(self.blackbird.dark_star_after_heavy)
        self.assertTrue(self.blackbird.dark_star_opened)

    def test_a_ring_reaction_with_sakiri_keeps_the_dark_star_owed_after_the_heavy(self):
        self.blackbird.dark_star_after_heavy = True
        self.blackbird.lw_on_element_reaction(self.team.sakiri)

        self.assertTrue(self.blackbird.dark_star_after_heavy)

    def test_reaction_with_sakiri_does_not_open_dark_star(self):
        self.blackbird.lw_on_element_reaction(self.team.sakiri)

        self.assertFalse(self.blackbird.dark_star_opened)
        self.assertEqual(self.blackbird.left_field_time, -1.0)

    def test_requiem_ring_entry_opens_dark_star_without_blackbird_skill(self):
        task = BaseCombatTask.__new__(BaseCombatTask)
        task.element_reaction_counts = {}
        task._update_element_reaction_info = lambda: None

        self.assertTrue(task.record_element_reaction(self.team.requiem, self.blackbird))
        self.assertTrue(self.blackbird.dark_star_opened)
        self.assertEqual(self.blackbird.left_field_time, _Clock.now)

    def test_leaving_without_skill_does_not_open_a_window(self):
        self.team.state["main_ult"] = False
        self.blackbird.switch_out()

        self.assertFalse(self.blackbird.dark_star_opened)
        self.assertIs(self.blackbird.setup_step(), SetupStep.IDLE)

    def test_config_values_fall_back_to_defaults(self):
        self.assertEqual(config_seconds(None, ROUND_SETUP), DEFAULTS[ROUND_SETUP])
        self.assertEqual(config_seconds({ROUND_SETUP: 6}, ROUND_SETUP), 6.0)
        self.assertEqual(config_seconds({ROUND_SETUP: "x"}, ROUND_SETUP), DEFAULTS[ROUND_SETUP])
        self.assertEqual(config_seconds({ROUND_SETUP: -3}, ROUND_SETUP), 0.0)

    def test_dark_star_wait_keeps_the_value_saved_under_its_old_name(self):
        # User 2026-12-19: "黯星轮" was renamed, the saved seconds stay.
        self.assertEqual(renamed_values({"黯星轮准备最长(s)": 8.0}), {ROUND_SETUP: 8.0})
        self.assertEqual(
            renamed_values({"黯星轮准备最长(s)": 8.0, ROUND_SETUP: 5.0}), {}
        )
        self.assertEqual(renamed_values(None), {})


class TestUltimateSetupRouting(unittest.TestCase):
    def setUp(self):
        _Clock.now = 100.0
        self.team = _team()

    def allowed(self):
        team = self.team
        return {
            name: (
                team.blackbird.lw_can_switch_in()
                if char is team.blackbird
                else setup_allows_switch_in(char)
            )
            for name, char in (
                ("sakiri", team.sakiri),
                ("blackbird", team.blackbird),
                ("requiem", team.requiem),
                ("zankou", team.zankou),
            )
            if not char.is_current_char
        }

    def test_blackbird_casts_skill_whenever_ready_between_rounds(self):
        self.team.state["main_ult"] = False

        self.assertEqual(
            self.allowed(), {"blackbird": True, "requiem": True, "zankou": True}
        )
        self.team.state["skill"] = False
        self.assertFalse(self.team.blackbird.lw_can_switch_in())

    def test_blackbird_stays_out_of_the_dark_star_windows(self):
        self.team.blackbird.opening_turn_complete = True
        self.team.state["main_ult"] = False
        self.team.blackbird.left_field_time = _Clock.now - 2.0

        self.assertFalse(self.team.blackbird.lw_can_switch_in())

    def test_flame_step_holds_only_sakiri(self):
        # User 2026-12-19: the stored flame holds only Zankou's ultimate; the others come in
        # for their skills, ultimates and overlap. Sakiri's Q still waits for after it.
        self.assertEqual(
            self.allowed(), {"blackbird": True, "requiem": True, "zankou": True}
        )
        self.team.put_on_field(self.team.zankou)
        self.assertEqual(
            self.allowed(), {"sakiri": False, "blackbird": True, "requiem": True}
        )
        self.team.put_on_field(self.team.requiem)
        self.assertEqual(
            self.allowed(), {"sakiri": False, "blackbird": True, "zankou": True}
        )

    def test_sakiri_step_only_lets_sakiri_in(self):
        self.team.zankou.lw_stored_flame = True
        self.team.put_on_field(self.team.requiem)
        self.team.requiem.is_cycle_full = lambda: False
        _Clock.now += 30.0

        self.assertEqual(
            self.allowed(), {"sakiri": True, "blackbird": False, "zankou": False}
        )

    def test_full_requiem_swaps_into_blackbird_before_sakiri_q(self):
        self.team.zankou.lw_stored_flame = True
        self.team.put_on_field(self.team.requiem)
        self.team.requiem.is_cycle_full = lambda: True
        _Clock.now += 30.0

        self.assertEqual(
            self.allowed(), {"sakiri": False, "blackbird": True, "zankou": False}
        )
        self.assertIs(preferred_reaction_target(self.team.requiem), self.team.blackbird)

    def test_blackbird_entered_before_sakiri_q_passes_on_without_casting(self):
        self.team.zankou.lw_stored_flame = True
        _Clock.now += 30.0
        self.team.put_on_field(self.team.blackbird)
        self.team.blackbird.round_start = _Clock.now

        first = next(bind_plan(self.team.blackbird, None).entry())

        self.assertEqual(first.name, "BlackbirdSubDps_setup_relay")
        self.team.sakiri.last_ultimate_time = _Clock.now
        first = next(bind_plan(self.team.blackbird, None).entry())
        self.assertEqual(first.name, "BlackbirdSubDps_ultimate")

    def test_open_step_sends_blackbird_then_blackbird_into_requiem(self):
        self.team.zankou.lw_stored_flame = True

        self.assertEqual(
            self.allowed(), {"blackbird": True, "requiem": False, "zankou": False}
        )
        self.team.put_on_field(self.team.blackbird)
        self.team.blackbird.round_start = _Clock.now
        self.assertEqual(
            self.allowed(), {"sakiri": False, "requiem": True, "zankou": False}
        )

    def test_waiting_for_blackbird_skill_keeps_the_normal_axis(self):
        self.team.zankou.lw_stored_flame = True
        self.team.state["skill"] = False
        self.team.put_on_field(self.team.requiem)
        self.team.requiem.is_cycle_full = lambda: False

        self.assertEqual(
            self.allowed(), {"sakiri": True, "blackbird": False, "zankou": True}
        )

    def test_reaction_target_skips_teammates_the_round_keeps_out(self):
        task = BaseCombatTask.__new__(BaseCombatTask)
        task.chars = self.team.task.chars
        task.element_reaction_counts = {}
        self.team.zankou.lw_stored_flame = True
        self.team.put_on_field(self.team.blackbird)
        self.team.blackbird.round_start = _Clock.now
        for index, char in enumerate(task.chars):
            char.index = index
            char.last_switch_time = float(index)

        self.assertIs(
            task.find_element_reaction_target(self.team.requiem), self.team.blackbird
        )

    def test_scorch_with_requiem_stores_zankou_flame(self):
        task = BaseCombatTask.__new__(BaseCombatTask)
        task.element_reaction_counts = {}
        task._update_element_reaction_info = lambda: None

        self.assertTrue(task.record_element_reaction(self.team.sakiri, self.team.requiem))
        self.assertFalse(self.team.zankou.lw_stored_flame)
        self.assertTrue(task.record_element_reaction(self.team.zankou, self.team.requiem))
        self.assertTrue(self.team.zankou.lw_stored_flame)


class TestBlackbirdReactionHandoff(unittest.TestCase):
    def setUp(self):
        _Clock.now = 100.0
        self.team = _team()
        self.team.put_on_field(self.team.blackbird)
        self.team.state["main_ult"] = False
        self.team.state["ult"] = False
        self.cycle_full = False
        self.team.blackbird.is_cycle_full = lambda: self.cycle_full
        self.team.task.find_element_reaction_target = preferred_reaction_target
        for index, char in enumerate(self.team.task.chars):
            char.index = index
            char.last_perform = 0
            char.last_switch_time = -1
        self.team.requiem.combat_plan = lambda: self.team.requiem.plan()
        self.support = FakeChar(0, "support", claims=[lw_preemptive_field_claim()])
        self.team.task.chars[0] = self.support
        self.team.task.chars.remove(self.team.zankou)
        self.planner = CombatPlanner(self.team.task)
        self.planner.reset(self.team.task.chars)

    def test_skill_waits_for_cycle_then_switches_to_requiem_before_support(self):
        self.planner.perform_current_char(self.team.blackbird)

        waiting = self.planner.decide_switch(self.team.blackbird)
        self.assertIs(waiting.target, self.team.blackbird)
        self.assertFalse(waiting.has_intro)
        self.assertFalse(self.team.blackbird.dark_star_opened)

        # While the route waits she attacks every 0.1s; the ring fills after the third.
        blackbird = self.team.blackbird

        def fill_idle_attack(interval=None):
            blackbird.idle_attacks.append(_Clock.now)
            self.cycle_full = len(blackbird.idle_attacks) >= 3
            return True

        blackbird.fill_idle_attack = fill_idle_attack
        self.planner.perform_current_char(blackbird)
        self.assertEqual(len(blackbird.idle_attacks), 3)
        self.assertTrue(blackbird.stint_opens_dark_star)
        decision = self.planner.decide_switch(self.team.blackbird)
        self.assertIs(decision.target, self.team.requiem)
        self.assertTrue(decision.has_intro)

        self.team.blackbird.switch_out()
        task = BaseCombatTask.__new__(BaseCombatTask)
        task.element_reaction_counts = {}
        task._update_element_reaction_info = lambda: None
        self.assertTrue(task.record_element_reaction(self.team.blackbird, self.team.requiem))
        self.planner.record_entry_reaction(self.team.blackbird, self.team.requiem)
        self.planner.record_switch(self.team.requiem)

        self.assertTrue(self.team.blackbird.dark_star_opened)
        self.assertEqual(self.team.blackbird.left_field_time, _Clock.now)
        self.assertFalse(self.planner.has_strict_route(self.team.requiem))

    def test_the_ring_wait_attacks_every_tenth_until_the_route_expires(self):
        # User 2026-11-17: one normal per combat loop (about 0.55s) used to be all she did.
        self.planner.perform_current_char(self.team.blackbird)
        start = _Clock.now
        self.planner.perform_current_char(self.team.blackbird)
        attacks = self.team.blackbird.idle_attacks
        self.assertGreaterEqual(len(attacks), 25)
        gaps = [later - earlier for earlier, later in zip(attacks, attacks[1:])]
        self.assertLessEqual(max(gaps), 0.1 + 1e-9)
        self.assertLessEqual(_Clock.now - start, self.team.blackbird.DARK_STAR_REACTION_WAIT + 0.2)
        self.assertFalse(self.planner.has_strict_route(self.team.blackbird))

    def test_dead_requiem_releases_support_without_opening_dark_star(self):
        self.planner.perform_current_char(self.team.blackbird)
        self.team.requiem.is_dead = True

        decision = self.planner.decide_switch(self.team.blackbird)

        self.assertIs(decision.target, self.support)
        self.assertFalse(self.team.blackbird.dark_star_opened)
        self.assertFalse(self.team.blackbird.stint_opens_dark_star)

    def test_missing_cycle_times_out_and_releases_support(self):
        self.planner.perform_current_char(self.team.blackbird)
        _Clock.now += self.team.blackbird.DARK_STAR_REACTION_WAIT + 0.1

        decision = self.planner.decide_switch(self.team.blackbird)

        self.assertIs(decision.target, self.support)
        self.assertFalse(decision.has_intro)
        self.assertFalse(self.team.blackbird.dark_star_opened)
        self.assertFalse(self.team.blackbird.stint_opens_dark_star)

    def test_failed_skill_does_not_hold_support(self):
        self.team.state["skill"] = False
        self.team.blackbird.continues_normal_attack = mock.Mock()
        self.planner.perform_current_char(self.team.blackbird)

        decision = self.planner.decide_switch(self.team.blackbird)

        self.assertIs(decision.target, self.support)
        self.assertFalse(self.team.blackbird.dark_star_opened)

    def test_pending_skill_reaction_allows_requiem_during_sakiri_setup(self):
        self.team.blackbird.stint_opens_dark_star = True
        self.team.blackbird.setup_step = lambda: SetupStep.SAKIRI

        self.assertTrue(setup_allows_switch_in(self.team.requiem))
        self.assertIs(preferred_reaction_target(self.team.blackbird), self.team.requiem)


class TestUltimateSetupHolds(unittest.TestCase):
    def setUp(self):
        _Clock.now = 100.0
        self.team = _team()

    def test_main_dps_ultimates_wait_for_every_round(self):
        self.assertTrue(ult_setup_pending(self.team.requiem))
        self.team.blackbird.dark_star_opened = True
        self.assertTrue(ult_setup_pending(self.team.requiem))

    def test_requiem_skills_and_gold_skill_wait_only_for_the_first_dark_star(self):
        self.assertTrue(opening_burst_held(self.team.zankou))
        self.team.blackbird.dark_star_opened = True
        self.assertTrue(opening_burst_held(self.team.zankou))
        self.team.blackbird.opening_turn_complete = True
        self.assertFalse(opening_burst_held(self.team.zankou))

    def test_no_holds_without_blackbird_template(self):
        mate = mock.Mock()
        mate.task = mock.Mock(chars=[mate])

        self.assertFalse(ult_setup_pending(mate))
        self.assertFalse(opening_burst_held(mate))
        self.assertTrue(setup_allows_switch_in(mate))


class TestSakiriChargesForTheUltimates(unittest.TestCase):
    def _sakiri(self, step, on_field=True, ult_ready=True):
        c = SakiriBuffSupport.__new__(SakiriBuffSupport)
        c.index = 1
        c.logger = mock.Mock()
        c.is_current_char = on_field
        c.team_has_main_dps = lambda: True
        c.recently_used_resource = lambda: False
        c.has_skill_resource = lambda: False
        c.needs_resource_probe = lambda: False
        c.skill_available = lambda: False
        c.ultimate_available = lambda: ult_ready
        c.ultimate_ready_now = lambda: ult_ready
        c.lw_skills_disabled_for_test = lambda: False
        patcher = mock.patch("src.lw.blackbird_sub_dps.team_setup_step", return_value=step)
        patcher.start()
        self.addCleanup(patcher.stop)
        return c

    def test_on_field_sakiri_charges_when_her_q_is_not_ready(self):
        c = self._sakiri(SetupStep.SAKIRI, ult_ready=False)

        flow = bind_plan(c, None).entry()
        names = []
        try:
            action = next(flow)
            while True:
                names.append(action.name)
                action = flow.send(False)
        except StopIteration:
            pass

        self.assertEqual(names[-1], f"{c}_charge_ultimate")

    def test_off_field_sakiri_is_called_in(self):
        c = self._sakiri(SetupStep.SAKIRI, on_field=False, ult_ready=False)

        plan = bind_plan(c, None)

        self.assertEqual(
            [claim.reason for claim in plan.claims], ["ultimate setup sakiri ultimate"]
        )

    def test_ready_ultimate_is_never_held(self):
        for step in (SetupStep.IDLE, SetupStep.WINDOW, SetupStep.OPEN_WAIT):
            with self.subTest(step=step):
                c = self._sakiri(step)
                plan = bind_plan(c, None)
                ultimate = next(a for a in plan.actions if a.slot == ActionSlot.ULTIMATE)
                self.assertTrue(ultimate.is_allowed(None))


class TestMainDpsHoldWiring(unittest.TestCase):
    def test_zankou_first_ultimate_waits_but_awakened_second_does_not(self):
        _requiem, zankou, context = make_combat_pair(combat_enabled=True)
        zankou.lw_skills_disabled_for_test = lambda: False
        zankou.ultimate_available = lambda check_color=True: True
        zankou.lw_stored_flame = True

        with mock.patch("src.lw.zankou_main_dps.ult_setup_pending", return_value=True):
            entry = bind_plan(zankou, context).entry()
            first = next(entry)
            self.assertFalse(first.is_allowed(context))
            zankou._wait_for_awakened_second_ultimate = mock.MagicMock(return_value=True)
            second = entry.send(True)
            self.assertTrue(second.is_allowed(context))
        self.assertFalse(zankou.lw_stored_flame)

    def test_zankou_is_called_in_for_stored_flame(self):
        _requiem, zankou, context = make_combat_pair(combat_enabled=True)
        zankou.is_current_char = False

        with mock.patch("src.lw.zankou_main_dps.team_setup_step", return_value=SetupStep.FLAME):
            plan = bind_plan(zankou, context)

        self.assertEqual(
            [claim.reason for claim in plan.claims], ["ultimate setup stored flame"]
        )

    def zankou_due_case(self):
        _requiem, zankou, context = make_combat_pair(combat_enabled=True)
        zankou.is_current_char = False
        zankou.lw_skills_disabled_for_test = lambda: False
        zankou.ultimate_available = lambda check_color=True: True
        blackbird = mock.Mock(witch_axis_stage=None)
        blackbird.opening_q1_goes_first.return_value = False
        blackbird.goes_before_zankou.return_value = False
        blackbird.zankou_ultimate_ready.return_value = False
        patches = [
            mock.patch("src.lw.blackbird_sub_dps.team_blackbird", return_value=blackbird),
            mock.patch("src.lw.zankou_main_dps.team_setup_step", return_value=SetupStep.LATE),
            mock.patch("src.lw.zankou_main_dps.ult_setup_pending", return_value=False),
        ]
        return zankou, context, blackbird, patches

    def test_ready_zankou_ultimate_the_round_lets_go_is_the_next_switch(self):
        # Live 23:55:52: inside a running Dark Star a ring switch to Daffodill (999500)
        # took the slot of Zankou's ultimate (320).
        zankou, context, _blackbird, patches = self.zankou_due_case()
        with patches[0], patches[1], patches[2]:
            plan = bind_plan(zankou, context)
        self.assertEqual([claim.reason for claim in plan.claims], ["zankou ultimate due"])
        self.assertEqual(plan.claims[0].level.name, "STRICT")

    def test_zankou_ultimate_claim_waits_for_round_setup_a4_and_a_failed_entry(self):
        zankou, _context, blackbird, patches = self.zankou_due_case()
        with patches[0], patches[1], patches[2] as setup:
            self.assertTrue(zankou.ultimate_due_in_round())
            setup.return_value = True  # flame, Sakiri or Dark Star still being prepared
            self.assertFalse(zankou.ultimate_due_in_round())
            setup.return_value = False
            blackbird.witch_axis_stage = blackbird_coaxis.STAGE_SECOND  # her A4 queued
            self.assertFalse(zankou.ultimate_due_in_round())
            blackbird.witch_axis_stage = blackbird_coaxis.STAGE_A3_QUEUED
            self.assertTrue(zankou.ultimate_due_in_round())
            # An entry the round allowed but where the ultimate did not go out rests it.
            zankou.is_current_char = True
            zankou.ultimate_available = lambda check_color=True: False
            entry = bind_plan(zankou, _context).entry()
            self.assertFalse(next(entry).is_allowed(_context))
            entry.send(False)
            zankou.ultimate_available = lambda check_color=True: True
            self.assertFalse(zankou.ultimate_due_in_round())
            zankou._ultimate_claim_paused_until = 0.0
            self.assertTrue(zankou.ultimate_due_in_round())

    def test_zankou_ultimate_claim_only_in_a_blackbird_team(self):
        zankou, _context, _blackbird, patches = self.zankou_due_case()
        with mock.patch("src.lw.blackbird_sub_dps.team_blackbird", return_value=None):
            self.assertFalse(zankou.ultimate_due_in_round())

    def test_sakiri_skill_claim_is_low_other_supports_stay_high(self):
        from src.lw.combat_templates import BuffSupport

        for cls, level in ((SakiriBuffSupport, "LOW"), (BuffSupport, "HIGH")):
            support = cls.__new__(cls)
            support.index = 3
            support.ultimate_buff_pending = lambda: False
            support.has_skill_resource = lambda: True
            support.should_switch_for_ready_skill = lambda: True
            support._support_setting_enabled = lambda _key: False
            support.is_current_char = True  # keeps Sakiri's Dark Star claim out of it
            with self.subTest(cls=cls.__name__):
                claims = support.resource_field_claims(needs_probe=False)
                self.assertEqual([claim.level.name for claim in claims], [level])

    def test_requiem_ultimate_waits_for_sakiri_but_skills_only_at_opening(self):
        requiem, _zankou, context = make_combat_pair(combat_enabled=True)
        requiem._skills_disabled_for_test = lambda *args: False
        requiem.ultimate_available = lambda check_color=True: True
        requiem.skill_available = lambda: True

        def actions(real_skill_now):
            requiem.is_real_skill_now = lambda: real_skill_now
            return {a.name: a for a in bind_plan(requiem, context).actions}

        pending = mock.patch("src.char.Requiem.requiem_ultimate_held", return_value=True)
        with pending, mock.patch("src.char.Requiem.opening_burst_held", return_value=False):
            self.assertFalse(actions(True)["Requiem_ultimate"].is_allowed(context))
            self.assertTrue(actions(True)["Requiem_real_skill"].is_allowed(context))
            self.assertTrue(actions(False)["Requiem_free_skill"].is_allowed(context))
        pending = mock.patch("src.char.Requiem.requiem_ultimate_held", return_value=True)
        with pending, mock.patch("src.char.Requiem.opening_burst_held", return_value=True):
            self.assertFalse(actions(True)["Requiem_real_skill"].is_allowed(context))
            self.assertFalse(actions(False)["Requiem_free_skill"].is_allowed(context))
            self.assertFalse(requiem._skill_or_ult_ready())


class TestZankouGoldSkillWaitsForFirstDarkStar(unittest.TestCase):
    HELD = "src.lw.blackbird_sub_dps.opening_burst_held"

    def test_opening_gold_skill_then_ring_into_requiem_hands_over_to_the_round(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        requiem = FakeCombatChar(config_task)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.0,), cycle_full=True)
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        sakiri = FakeCombatChar(config_task)
        task = FakeOpeningTask(config_task, sakiri, zankou, requiem, reaction_target=requiem)

        with mock.patch("src.lw.blackbird_sub_dps.team_setup_step", return_value=SetupStep.FLAME):
            self.assertTrue(run_zankou_opening_gold_skill(task))

        self.assertEqual(
            task.switches,
            [
                (sakiri, zankou, False, "lw opening zankou gold skill"),
                (zankou, requiem, True, "lw opening zankou gold skill ring"),
            ],
        )
        self.assertEqual(
            [event[2] for event in zankou.events if event[0] == "gold_skill"],
            ["zankou_opening_gold_skill"],
        )

    def test_heavy_opening_skips_the_gold_skill_and_rings_into_purple(self):
        config_task = make_config_task(
            **{
                RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True,
                RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_STYLE: (
                    RequiemCombatConfigTask.OPENING_ZANKOU_HEAVY
                ),
            }
        )
        requiem = FakeCombatChar(config_task)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.0,), cycle_full=True)
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        sakiri = FakeCombatChar(config_task)
        task = FakeOpeningTask(config_task, sakiri, zankou, requiem, reaction_target=requiem)

        with mock.patch("src.lw.blackbird_sub_dps.team_setup_step", return_value=SetupStep.FLAME):
            self.assertTrue(run_zankou_opening_gold_skill(task))

        self.assertEqual(
            task.switches,
            [
                (sakiri, zankou, False, "lw opening zankou gold skill"),
                (zankou, requiem, True, "lw opening zankou gold skill ring"),
            ],
        )
        kinds = [event[0] for event in zankou.events if event[0] in {"hold", "tap"}]
        # The overlap turn: the hold, then normals every 0.1s for the normal duration (0.45s).
        self.assertEqual(kinds[0], "hold")
        self.assertEqual(kinds[1:], ["tap"] * 5)
        self.assertEqual([event for event in zankou.events if event[0] == "hold"], [("hold", 1.8)])
        self.assertFalse(any(event[0] == "gold_skill" for event in zankou.events))

    def daffodill_opening(
        self,
        zankou_ring_full=True,
        gold_at=1.0,
        zankou_starts=False,
        daffodill_full=True,
        blackbird_full=False,
        with_blackbird=True,
        step=SetupStep.LATE,
        ultimate_ready=True,
        dodges=(),
        q1_first=False,
        witch_form=False,
        q2_goes_out=True,
        icon_missed_at_first=False,
        skill_fills_ring=True,
        first_overlap=True,
    ):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        daffodill = FakeCombatChar(config_task, cycle_full=daffodill_full)
        daffodill.perform_opening_turn = mock.Mock(
            side_effect=lambda: daffodill.events.append(("daffodill_turn", daffodill.clock))
        )
        blackbird = FakeCombatChar(config_task, cycle_full=blackbird_full)
        blackbird.opening_q1_goes_first = lambda: q1_first

        def blackbird_skill():
            blackbird.events.append(("skill", blackbird.clock))
            # Her normal E fills her ring; it does not go out in the Witch form.
            blackbird._cycle_full = skill_fills_ring and not form["on"]
            return True

        form = {"on": witch_form, "missed": icon_missed_at_first}

        def form_on_screen():
            missed, form["missed"] = form["missed"], False
            return form["on"] and not missed

        def close_form():
            blackbird.events.append(("q2", blackbird.clock))
            form["on"] = not q2_goes_out
            return q2_goes_out

        blackbird.click_skill = mock.Mock(side_effect=blackbird_skill)
        blackbird.witch_form_on_screen = mock.Mock(side_effect=form_on_screen)
        blackbird.close_leftover_witch_form = mock.Mock(side_effect=close_form)
        zankou = FakeCombatChar(
            config_task,
            gold_skill_times=() if gold_at is None else (gold_at,),
            cycle_full=zankou_ring_full,
            dodge_times=[at for at, _perfect in dodges],
            dodge_results=[perfect for _at, perfect in dodges],
        )
        zankou.ultimate_available = lambda: ultimate_ready
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        sakiri = FakeCombatChar(config_task)
        current = zankou if zankou_starts else sakiri
        task = FakeOpeningTask(config_task, current, zankou, daffodill, reaction_target=daffodill)
        task.chars = [sakiri, zankou, daffodill, blackbird]
        blackbird.task = task
        blackbird.is_current_char = False
        if dodges:
            task.last_dodge_time = lambda: zankou._last_dodge_time
            task.last_sound_dodge_outcome = lambda: zankou._last_dodge_outcome
            task.mouse_down = zankou._mouse_down
            task.mouse_up = zankou._mouse_up
        # Ring order red-purple-blue: Zankou-Daffodill and Daffodill-Blackbird only.
        adjacent = {(zankou, daffodill), (daffodill, zankou), (daffodill, blackbird),
                    (blackbird, daffodill)}
        task.combat_planner.lw_switch_target_has_intro = mock.Mock(
            side_effect=lambda current, target, full: bool(full) and (current, target) in adjacent
        )
        patches = (
            mock.patch("src.lw.blackbird_sub_dps.team_setup_step", return_value=step),
            mock.patch("src.lw.requiem_zankou_axis._team_daffodill", return_value=daffodill),
            mock.patch("src.lw.requiem_zankou_axis.coordinated_axis_partner", return_value=sakiri),
            mock.patch(
                "src.lw.requiem_zankou_axis._team_blackbird",
                return_value=blackbird if with_blackbird else None,
            ),
        )
        with contextlib.ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            if not first_overlap:  # the clocked dodges are meant for the gold E's heavy
                stack.enter_context(
                    mock.patch("src.lw.requiem_zankou_axis._run_opening_heavy_axis")
                )
            self.assertTrue(run_zankou_opening_gold_skill(task))
        return task, sakiri, zankou, daffodill, blackbird

    @staticmethod
    def gold_e_cover(zankou, blackbird):
        """User 2026-12-25: his ultimate right after the gold E cuts it off, so he leaves."""
        return [
            (zankou, blackbird, False, "lw opening zankou gold skill cover"),
            (blackbird, zankou, False, "lw opening back to zankou for his ultimate"),
        ]

    @staticmethod
    def switch_path(task):
        return [(switch[0], switch[1], switch[2], switch[3]) for switch in task.switches]

    def test_gold_opening_with_daffodill_casts_gold_e_after_her_q_e_r(self):
        # User 2026-11-07: ring into Daffodill (Q, E, R) after one overlap turn;
        # her full ring opens a Dark Star on Blackbird, who leaves after the silent entry;
        # then Zankou's usual heavy -> gold E. User 2026-11-09: just switched in, Zankou
        # plays one overlap turn (hold + normals) first, which also covers the 1s switch gap.
        task, sakiri, zankou, daffodill, blackbird = self.daffodill_opening()

        self.assertEqual(
            self.switch_path(task),
            [
                (sakiri, zankou, False, "lw opening zankou gold skill"),
                (zankou, daffodill, True, "lw opening zankou ring to daffodill"),
                (daffodill, blackbird, True, "lw opening daffodill to blackbird"),
                (blackbird, zankou, False, "lw opening blackbird back to zankou"),
                *self.gold_e_cover(zankou, blackbird),
            ],
        )
        daffodill.perform_opening_turn.assert_called_once_with()
        blackbird.click_skill.assert_not_called()
        self.assertIn("intro_freeze", [event[0] for event in blackbird.events])
        kinds = [event[0] for event in zankou.events if event[0] in {"hold", "tap", "gold_skill"}]
        taps = kinds.count("tap")  # the overlap's normals, then any left of the 1s gap
        self.assertGreaterEqual(taps, 5)
        self.assertEqual(kinds, ["hold"] + ["tap"] * taps + ["hold", "gold_skill"])
        self.assertIs(task.get_current_char(), zankou)

    def test_a_dodge_during_the_ring_switch_does_not_restart_the_entry_wait(self):
        # User 2026-12-28: Zankou dodged during the switch, Daffodill's entry played on time,
        # yet the full 1.3s started only after the dodge result and she stood idle.
        from src.lw.requiem_zankou_axis import _consume_opening_intro

        for confirmed, dodge, left in (
            (0.35, None, 1.3),
            (0.8, None, 1.3),  # a slow switch without a dodge: the entry is late as well
            (0.8, -5.0, 1.3),  # an older dodge
            (0.8, 0.1, 0.85),
            (3.0, 0.1, 0.0),
        ):
            with self.subTest(confirmed=confirmed, dodge=dodge):
                char = mock.Mock(has_intro=True, switch_in_key_at=100.0)
                char.now = lambda confirmed=confirmed: 100.0 + confirmed
                char.intro_motion_freeze_duration.return_value = 1.3
                char.task.last_dodge_time.return_value = 0.0 if dodge is None else 100.0 + dodge
                _consume_opening_intro(char)
                self.assertAlmostEqual(char.sleep.call_args.args[0], left)
                self.assertFalse(char.has_intro)

    def test_daffodill_tries_her_q_in_the_opening_as_early_as_in_any_ring_entry(self):
        # User 2027-01-01: she stood idle for the 1.3s meant for Zankou's heavy.
        from src.lw.char_ext import CharExtMixin
        from src.lw.requiem_zankou_axis import _consume_opening_intro

        delay = CharExtMixin.INTRO_ENTRY_ABILITY_DELAY
        self.assertLess(delay, 1.3)
        for ability_next, left in ((True, delay), (False, 1.3)):
            with self.subTest(ability_next=ability_next):
                char = mock.Mock(has_intro=True, switch_in_key_at=None)
                char.intro_motion_freeze_duration.return_value = 1.3
                _consume_opening_intro(char, ability_next=ability_next)
                char.sleep.assert_called_once_with(left)
                self.assertFalse(char.has_intro)

    def test_daffodill_without_a_full_ring_gets_the_dark_star_back_from_blackbird(self):
        # User 2026-11-07: no ring into Blackbird, so her entry is not silent; her normal E
        # fills her ring at once and she rings straight back into Daffodill for the Dark Star
        # (after the game's 1s switch gap, attacking), then Zankou's gold E.
        task, sakiri, zankou, daffodill, blackbird = self.daffodill_opening(daffodill_full=False)

        self.assertEqual(
            self.switch_path(task),
            [
                (sakiri, zankou, False, "lw opening zankou gold skill"),
                (zankou, daffodill, True, "lw opening zankou ring to daffodill"),
                (daffodill, blackbird, False, "lw opening daffodill to blackbird"),
                (blackbird, daffodill, True, "lw opening blackbird back to daffodill"),
                (daffodill, zankou, False, "lw opening daffodill back to zankou"),
                *self.gold_e_cover(zankou, blackbird),
            ],
        )
        blackbird.click_skill.assert_called_once_with()
        self.assertNotIn("intro_freeze", [event[0] for event in blackbird.events])
        blackbird_taps = [event for event in blackbird.events if event[0] == "tap"]
        self.assertTrue(blackbird_taps)
        self.assertGreaterEqual(blackbird.clock, 1.0 - 1e-9)
        self.assertEqual([event[0] for event in daffodill.events].count("intro_freeze"), 2)
        # The Dark Star entry plays inside the switch gap: no wait of its own for it.
        entry = [i for i, event in enumerate(daffodill.events) if event[0] == "intro_freeze"][1]
        waits = [event[1] for event in daffodill.events[entry:] if event[0] == "sleep"]
        self.assertLessEqual(sum(waits), 1.0 + 1e-6)
        # The switched-in overlap's hold, then the heavy that brings the gold E.
        self.assertEqual(
            [event[0] for event in zankou.events if event[0] in {"hold", "gold_skill"}],
            ["hold", "hold", "gold_skill"],
        )

    def test_blackbird_with_a_full_ring_rings_back_without_her_e(self):
        task, _sakiri, _zankou, daffodill, blackbird = self.daffodill_opening(
            daffodill_full=False, blackbird_full=True
        )

        blackbird.click_skill.assert_not_called()
        self.assertEqual(
            self.switch_path(task)[3],
            (blackbird, daffodill, True, "lw opening blackbird back to daffodill"),
        )

    def test_no_blackbird_switches_daffodill_straight_back_to_zankou(self):
        task, _sakiri, zankou, daffodill, _blackbird = self.daffodill_opening(
            with_blackbird=False
        )

        self.assertEqual(
            self.switch_path(task)[2],
            (daffodill, zankou, True, "lw opening daffodill back to zankou"),
        )

    def test_ring_is_read_over_a_few_frames_after_a_cast(self):
        from src.lw.requiem_zankou_axis import _ring_full_in_a_few_frames

        reads = [False, False, True]
        char = SimpleNamespace(
            task=SimpleNamespace(next_frame=mock.Mock()),
            sleep=mock.Mock(),
            is_cycle_full=lambda: reads.pop(0) if reads else False,
        )
        self.assertTrue(_ring_full_in_a_few_frames(char))
        self.assertEqual(char.task.next_frame.call_count, 3)
        self.assertFalse(_ring_full_in_a_few_frames(char))

    def test_zankou_on_field_at_the_start_overlaps_once_before_the_ring(self):
        # User 2026-12-28: a world boss has to be hit before a ring switch works.
        task, _sakiri, zankou, daffodill, _blackbird = self.daffodill_opening(zankou_starts=True)

        self.assertEqual(task.switches[0][:2], (zankou, daffodill))
        kinds = [event[0] for event in zankou.events if event[0] in {"hold", "tap", "gold_skill"}]
        taps = kinds.count("tap")
        self.assertGreaterEqual(taps, 1)
        self.assertEqual(kinds, ["hold"] + ["tap"] * taps + ["hold", "gold_skill"])

    def test_q2_closes_the_last_fights_witch_form_and_the_opening_goes_on(self):
        # Live 2026-12-28 21:36: her normal E did not go out in the Witch form, she stood idle
        # for 2s and the overlap that took over brought the breaking gold E 12s late.
        usual = self.daffodill_opening(daffodill_full=False, zankou_starts=True)
        for missed, inputs in ((False, ["q2", "skill"]), (True, ["skill", "q2", "skill"])):
            with self.subTest(icon_missed_at_first=missed):
                task, *_rest, blackbird = self.daffodill_opening(
                    daffodill_full=False,
                    zankou_starts=True,
                    witch_form=True,
                    icon_missed_at_first=missed,
                )
                self.assertEqual(
                    [event[0] for event in blackbird.events if event[0] in {"q2", "skill"}],
                    inputs,
                )
                self.assertEqual(
                    [switch[3] for switch in self.switch_path(task)],
                    [switch[3] for switch in self.switch_path(usual[0])],
                )

    def test_witch_form_that_q2_does_not_close_is_left_to_the_overlap(self):
        task, _sakiri, _zankou, daffodill, blackbird = self.daffodill_opening(
            daffodill_full=False, zankou_starts=True, witch_form=True, q2_goes_out=False
        )
        blackbird.click_skill.assert_not_called()
        self.assertEqual(self.switch_path(task)[-1][:2], (daffodill, blackbird))
        self.assertIs(task.get_current_char(), blackbird)

    def test_the_witch_form_icon_is_looked_at_once_and_only_before_her_e(self):
        *_rest, blackbird = self.daffodill_opening(daffodill_full=False)
        blackbird.witch_form_on_screen.assert_called_once_with()
        for rings in ({"daffodill_full": True}, {"daffodill_full": False, "blackbird_full": True}):
            with self.subTest(**rings):
                *_rest, blackbird = self.daffodill_opening(witch_form=True, **rings)
                blackbird.witch_form_on_screen.assert_not_called()
                blackbird.close_leftover_witch_form.assert_not_called()

    def test_blackbird_without_a_ring_goes_straight_back_to_zankou(self):
        task, _sakiri, zankou, daffodill, blackbird = self.daffodill_opening(
            daffodill_full=False, zankou_starts=True, skill_fills_ring=False
        )
        self.assertEqual(
            self.switch_path(task),
            [
                (zankou, daffodill, True, "lw opening zankou ring to daffodill"),
                (daffodill, blackbird, False, "lw opening daffodill to blackbird"),
                (blackbird, zankou, False, "lw opening blackbird back to zankou"),
                *self.gold_e_cover(zankou, blackbird),
            ],
        )

    def test_breaking_gold_e_gets_a_second_heavy_when_the_first_brought_none(self):
        # Live 00:57:24: an entry the program missed ate the heavy and no gold E came.
        _task, _sakiri, zankou, _daffodill, _blackbird = self.daffodill_opening(gold_at=5.0)

        kinds = [event[0] for event in zankou.events if event[0] in {"hold", "tap", "gold_skill"}]
        taps = kinds.count("tap")  # the switched-in overlap turn
        self.assertGreaterEqual(taps, 5)
        self.assertEqual(kinds, ["hold"] + ["tap"] * taps + ["hold", "hold", "gold_skill"])

    def test_gold_opening_without_zankou_ring_still_prepares_the_gold_e(self):
        # User 2026-12-19: the opening prepares the gold E; without Zankou's ring the switch
        # to Daffodill is an ordinary one, her Q, E and R and the Dark Star still come first.
        task, sakiri, zankou, daffodill, blackbird = self.daffodill_opening(
            zankou_ring_full=False
        )

        self.assertEqual(
            self.switch_path(task),
            [
                (sakiri, zankou, False, "lw opening zankou gold skill"),
                (zankou, daffodill, False, "lw opening zankou switch to daffodill"),
                (daffodill, blackbird, True, "lw opening daffodill to blackbird"),
                (blackbird, zankou, False, "lw opening blackbird back to zankou"),
                *self.gold_e_cover(zankou, blackbird),
            ],
        )
        daffodill.perform_opening_turn.assert_called_once_with()
        self.assertNotIn("intro_freeze", [event[0] for event in daffodill.events])
        kinds = [event[0] for event in zankou.events if event[0] in {"hold", "tap", "gold_skill"}]
        self.assertEqual(kinds[-2:], ["hold", "gold_skill"])
        self.assertIs(task.get_current_char(), zankou)

    def test_zankou_leaves_right_after_the_first_overlap_ring_or_not(self):
        # User 2026-12-28: the switch follows the overlap at once, as in the fight itself.
        # Only Blackbird's ring right after her E is looked at more than once.
        left_at = []
        for full in (True, False):
            with mock.patch(
                "src.lw.requiem_zankou_axis._ring_full_in_a_few_frames", return_value=False
            ) as reads:
                _task, _sakiri, zankou, _daffodill, blackbird = self.daffodill_opening(
                    zankou_starts=True, zankou_ring_full=full, daffodill_full=False
                )
            self.assertEqual(reads.call_args_list, [mock.call(blackbird)])
            left_at.append([event for event in zankou.events if event[0] == "tap"][-1])
        self.assertEqual(left_at[0], left_at[1])

    def test_gold_e_plays_out_off_field_before_the_ultimate(self):
        task, _sakiri, zankou, _daffodill, blackbird = self.daffodill_opening()

        self.assertEqual(self.switch_path(task)[-2:], self.gold_e_cover(zankou, blackbird))
        taps = [event[1] for event in blackbird.events if event[0] == "tap"]
        self.assertGreaterEqual(blackbird.clock - taps[0], 1.0 - 1e-9)
        blackbird.click_skill.assert_not_called()  # she only attacks

    def test_ready_blackbird_q1_takes_over_right_after_the_gold_e(self):
        # User 2026-12-26: her Q1 supports his ultimate, so she stays for it; no second wait.
        task, _sakiri, zankou, _daffodill, blackbird = self.daffodill_opening(q1_first=True)

        self.assertEqual(self.switch_path(task)[-1], self.gold_e_cover(zankou, blackbird)[0])
        self.assertIs(task.get_current_char(), blackbird)
        *_, waiting_blackbird = self.daffodill_opening()  # Q1 not ready: she attacks for 1s
        self.assertAlmostEqual(waiting_blackbird.clock - blackbird.clock, 1.0)

    def test_no_gold_e_goes_on_without_leaving(self):
        task, _sakiri, _zankou, _daffodill, _blackbird = self.daffodill_opening(gold_at=None)

        self.assertEqual(self.switch_path(task)[-1][3], "lw opening blackbird back to zankou")

    def test_sakiri_round_is_left_to_the_planner(self):
        # Without her buff he passes on at once: Sakiri's Q covers the gold E by itself.
        task, *_ = self.daffodill_opening(step=SetupStep.SAKIRI)

        self.assertEqual(self.switch_path(task)[-1][3], "lw opening blackbird back to zankou")

    def test_zankou_stays_off_field_when_his_ultimate_is_not_ready(self):
        task, _sakiri, _zankou, _daffodill, blackbird = self.daffodill_opening(
            ultimate_ready=False
        )

        self.assertEqual(self.switch_path(task)[-1][3], "lw opening zankou gold skill cover")
        self.assertIs(task.get_current_char(), blackbird)

    def test_ordinary_dodge_replays_the_heavy_until_the_gold_e(self):
        # Live 2026-12-25 06:22, 18:31, 18:32: a dodge broke the heavy, no gold E came and
        # Zankou cast his ultimate.
        task, _sakiri, zankou, _daffodill, blackbird = self.daffodill_opening(
            zankou_starts=True, gold_at=1.2, dodges=[(0.3, False)], first_overlap=False
        )

        kinds = [event[0] for event in zankou.events if event[0] in {"hold", "tap", "gold_skill"}]
        self.assertEqual(kinds, ["hold", "hold", "gold_skill"])
        self.assertEqual(self.switch_path(task)[-2:], self.gold_e_cover(zankou, blackbird))

    def test_a_dodge_in_the_first_overlap_replays_its_heavy_before_the_ring(self):
        task, _sakiri, zankou, daffodill, _blackbird = self.daffodill_opening(
            zankou_starts=True, gold_at=1.2, dodges=[(0.3, False)]
        )

        kinds = [event[0] for event in zankou.events if event[0] in {"hold", "tap", "gold_skill"}]
        taps = kinds.count("tap")
        self.assertEqual(kinds, ["hold", "hold"] + ["tap"] * taps + ["hold", "gold_skill"])
        self.assertEqual(self.switch_path(task)[0][:3], (zankou, daffodill, True))

    def test_a_counter_in_the_first_overlap_rings_into_daffodill_at_once(self):
        # Live 2026-12-28, last station: the heavy after the counter never came out, 6 of 6;
        # simulated, leaving at once beats one more overlap here.
        with mock.patch(
            "src.lw.requiem_zankou_axis._gold_skill_held_for_dark_star", return_value=True
        ):
            task, _sakiri, zankou, daffodill, _blackbird = self.daffodill_opening(
                zankou_starts=True, gold_at=5.0, dodges=[(0.3, True)]
            )

        kinds = [event[0] for event in zankou.events if event[0] in {"hold", "tap", "gold_skill"}]
        self.assertEqual(kinds[:4], ["hold", "tap", "tap", "hold"])  # broken, counter, gold E
        self.assertEqual(self.switch_path(task)[0][:3], (zankou, daffodill, True))

    def test_perfect_dodge_counter_is_covered_too(self):
        task, _sakiri, zankou, _daffodill, blackbird = self.daffodill_opening(
            zankou_starts=True, gold_at=0.7, dodges=[(0.3, True)], first_overlap=False
        )

        casts = [event[2] for event in zankou.events if event[0] == "gold_skill"]
        self.assertEqual(casts, ["zankou_opening_counter_gold_skill"])
        self.assertEqual(self.switch_path(task)[-2:], self.gold_e_cover(zankou, blackbird))

    def test_dodges_in_a_row_give_up_after_two_more_heavies(self):
        task, _sakiri, zankou, _daffodill, _blackbird = self.daffodill_opening(
            zankou_starts=True,
            gold_at=None,
            dodges=[(0.3, False), (0.6, False), (0.9, False), (1.2, False)],
            first_overlap=False,
        )

        self.assertEqual([event[0] for event in zankou.events].count("hold"), 3)
        self.assertEqual(self.switch_path(task)[-1][3], "lw opening blackbird back to zankou")

    def test_axis_keeps_the_first_gold_skill(self):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: True}
        )
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.85,))
        partner = FakeCombatChar(config_task)

        with mock.patch(self.HELD, return_value=True):
            self.assertTrue(perform_zankou_combat_axis(zankou, object(), partner))

        self.assertEqual([event for event in zankou.events if event[0] == "gold_skill"], [])

    def test_post_dodge_gold_skill_also_waits(self):
        config_task = make_config_task(
            **{
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: True,
                RequiemCombatConfigTask.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION: 0.45,
            }
        )
        zankou = FakeCombatChar(config_task, dodge_times=(0.4,), gold_skill_times=(0.6,))
        partner = FakeCombatChar(config_task)

        with mock.patch(self.HELD, return_value=True):
            self.assertTrue(perform_zankou_combat_axis(zankou, object(), partner))

        self.assertEqual([event for event in zankou.events if event[0] == "gold_skill"], [])


class TestMainDpsRelayTheRoundSetup(unittest.TestCase):
    def test_relay_leaves_without_attacking(self):
        char = mock.Mock()

        self.assertTrue(perform_setup_relay(char))

        char.continues_normal_attack.assert_not_called()

    def test_relay_entry_skips_intro_attacks_and_switch_cooldown(self):
        requiem, zankou, _context = make_combat_pair(combat_enabled=True)
        for char, target in ((requiem, "src.char.Requiem.setup_relay"),
                             (zankou, "src.lw.zankou_main_dps.setup_relay")):
            char.has_intro = True
            char.logger = mock.Mock()
            char.continues_normal_attack = mock.Mock()
            char.sleep = mock.Mock()
            char.task.time_elapsed_accounting_for_freeze = mock.Mock(return_value=0.2)
            char.last_perform = 0.0
            with self.subTest(char=char), mock.patch(target, return_value=True),                     mock.patch("src.lw.zankou_main_dps.team_setup_step", return_value=SetupStep.OPEN):
                char.wait_intro()
                char.wait_switch_cd()
                char.continues_normal_attack.assert_not_called()
                if char is requiem:
                    char.sleep.assert_called_once_with(char.intro_motion_freeze_duration())
                else:
                    char.sleep.assert_not_called()

    def test_requiem_skips_its_axis_and_leaves_during_round_setup(self):
        requiem, _zankou, context = make_combat_pair(combat_enabled=True)
        requiem.is_current_char = True
        requiem.skill_off_field_until = 0.0

        with mock.patch("src.char.Requiem.setup_relay", return_value=True):
            first = next(bind_plan(requiem, context).entry())
            self.assertEqual(first.name, "Requiem_setup_relay")
            self.assertTrue(requiem.should_force_off_field())

    def test_flame_step_relays_only_with_a_full_cycle(self):
        _Clock.now = 100.0
        team = _team()
        team.put_on_field(team.zankou)
        team.zankou.is_cycle_full = lambda: False
        self.assertFalse(setup_relay(team.zankou))
        team.zankou.is_cycle_full = lambda: True
        self.assertTrue(setup_relay(team.zankou))
        # User 2026-12-19: Requiem keeps her turn while Zankou gathers the flame.
        team.put_on_field(team.requiem)
        team.requiem.is_cycle_full = lambda: True
        self.assertFalse(setup_relay(team.requiem))
        team.zankou.lw_stored_flame = True
        team.put_on_field(team.requiem)
        team.requiem.is_cycle_full = lambda: False
        self.assertTrue(setup_relay(team.requiem))
        team.state["skill"] = False
        self.assertFalse(setup_relay(team.requiem))


class TestRequiemBanksZankouFlame(unittest.TestCase):
    def setUp(self):
        _Clock.now = 100.0
        self.team = _team()
        self.team.blackbird.dark_star_opened = True

    def test_first_round_keeps_requiem_cycle_for_blackbird(self):
        team = self.team
        team.blackbird.dark_star_opened = False
        team.state["main_ult"] = False

        self.assertIsNone(preferred_reaction_target(team.requiem))

    def test_full_requiem_cycle_goes_to_zankou_without_flame_outside_opening(self):
        team = self.team
        team.state["main_ult"] = False  # between rounds
        self.assertIs(preferred_reaction_target(team.requiem), team.zankou)

        team.zankou.lw_stored_flame = True
        self.assertIsNone(preferred_reaction_target(team.requiem))

    def test_opening_step_sends_a_full_requiem_ring_to_blackbird(self):
        team = self.team
        team.zankou.lw_stored_flame = True
        self.assertIs(team.blackbird.setup_step(), SetupStep.OPEN)
        self.assertIs(preferred_reaction_target(team.requiem), team.blackbird)

    def test_flame_config_off_and_other_sources_have_no_preference(self):
        team = self.team
        team.state["main_ult"] = False
        self.assertIsNone(preferred_reaction_target(team.zankou))
        team.blackbird._lw_config = lambda: {ZANKOU_FLAME: False}
        self.assertIsNone(preferred_reaction_target(team.requiem))

    def test_reaction_target_follows_the_preference(self):
        team = self.team
        team.state["main_ult"] = False
        task = BaseCombatTask.__new__(BaseCombatTask)
        task.chars = team.task.chars
        task.element_reaction_counts = {}
        for index, char in enumerate(task.chars):
            char.index = index
            char.last_switch_time = float(index)

        self.assertIs(task.find_element_reaction_target(team.requiem), team.zankou)


class TestCombatStateSurvivesRosterReload(unittest.TestCase):
    def _task(self, chars, in_combat):
        task = BaseCombatTask.__new__(BaseCombatTask)
        task.chars = chars
        task._in_combat = in_combat
        return task

    def _reload(self, task, new_chars):
        pool = task._lw_export_combat_state(task.chars)
        task.chars = new_chars
        for char in new_chars:
            char.reset_state = lambda c=char: (
                c._reset_dark_star_state() if isinstance(c, BlackbirdSubDps) else None
            )
            char.reset_state()
            task._lw_import_combat_state(char, pool)

    def test_teammate_dropped_and_readded_mid_combat_keeps_its_records(self):
        _Clock.now = 100.0
        team = _team()
        team.zankou.lw_stored_flame = True
        team.blackbird.dark_star_opened = True
        team.blackbird.left_field_time = 90.0
        team.sakiri.last_ultimate_time = 95.0
        task = self._task(list(team.task.chars), in_combat=True)

        without_zankou = [team.sakiri, team.blackbird, team.requiem]
        self._reload(task, without_zankou)
        new_zankou = _mate(ZankouMainDps, team.task, Element.RED)
        new_zankou.lw_stored_flame = False
        self._reload(task, without_zankou + [new_zankou])

        self.assertTrue(new_zankou.lw_stored_flame)
        self.assertTrue(team.blackbird.dark_star_opened)
        self.assertEqual(team.blackbird.left_field_time, 90.0)
        self.assertEqual(team.sakiri.last_ultimate_time, 95.0)

    def test_new_combat_starts_from_clean_records(self):
        team = _team()
        team.zankou.lw_stored_flame = True
        team.blackbird.dark_star_opened = True
        task = self._task(list(team.task.chars), in_combat=True)
        task._lw_export_combat_state(task.chars)
        # The next combat reloads while the previous roster is still in task.chars.
        task._in_combat = False

        new_zankou = _mate(ZankouMainDps, team.task, Element.RED)
        new_zankou.lw_stored_flame = False
        self._reload(task, [new_zankou])

        self.assertFalse(new_zankou.lw_stored_flame)


class TestBlackbirdModes(unittest.TestCase):
    def setUp(self):
        _Clock.now = 100.0
        self.team = _team()

    def test_mode_defaults_to_zankou_opening_witch_turn(self):
        self.assertEqual(config_mode(None), MODE_ZANKOU_OPENING_WITCH)
        self.assertEqual(config_mode({MODE: "bogus"}), MODE_ZANKOU_OPENING_WITCH)
        self.assertEqual(
            config_mode({MODE: MODE_SAKIRI_OPENING_WITCH}), MODE_SAKIRI_OPENING_WITCH
        )

    def test_every_mode_keeps_the_round_routing(self):
        for mode in MODES_UNDER_TEST:
            with self.subTest(mode=mode):
                self.team.blackbird._lw_config = lambda m=mode: {MODE: m}
                self.assertIs(self.team.blackbird.setup_step(), SetupStep.FLAME)

    def _witch_blackbird(self, cycle_full=False, in_ult=False):
        char, casts, state = _make_blackbird()
        char._lw_config = lambda: {MODE: MODE_ZANKOU_OPENING_WITCH}
        char.is_cycle_full = lambda: cycle_full
        char.in_ult = in_ult
        char.perform_in_ult = lambda context, skill: casts.append("witch")
        return char, casts

    def test_witch_turn_opens_with_normal_skill_for_a_free_full_cycle(self):
        char, casts = self._witch_blackbird()

        _run_entry(char)

        self.assertEqual(casts, ["E", "Q1", "witch"])
        self.assertTrue(char.in_ult)
        self.assertTrue(char.stint_opens_dark_star)

    def test_witch_turn_skips_normal_skill_when_the_cycle_is_already_full(self):
        char, casts = self._witch_blackbird(cycle_full=True)

        _run_entry(char)

        self.assertEqual(casts, ["Q1", "witch"])
        self.assertTrue(char.stint_opens_dark_star)

    def test_kept_witch_form_is_closed_with_q2_first(self):
        char, casts = self._witch_blackbird(in_ult=True)

        _run_entry(char)

        self.assertEqual(casts[:2], ["Q2", "E"])

    def test_witch_turn_casts_enhanced_skill_even_with_a_full_cycle(self):
        char, casts, state = _make_blackbird()
        context = mock.Mock()
        context.is_action_allowed = lambda c, action: action.is_allowed(context)
        state["skill"] = False
        clock_start = _Clock.now

        def unlock_skill(duration):
            _Clock.now += duration
            if _Clock.now - clock_start >= 1.5:
                state["skill"] = True

        char.sleep = unlock_skill
        ru_gate = mock.Mock(is_allowed=lambda _: False)  # RU: full cycle refuses E

        char.perform_in_ult(context, ru_gate)

        self.assertEqual(casts, ["E"])
        self.assertLess(_Clock.now - clock_start, 2.0)

    def test_witch_turn_is_capped_when_enhanced_skill_never_comes(self):
        char, casts, state = _make_blackbird(skill_ready=False)
        context = mock.Mock()
        context.is_action_allowed = lambda c, action: action.is_allowed(context)
        start = _Clock.now

        char.perform_in_ult(context, mock.Mock())

        self.assertEqual(casts, [])
        self.assertAlmostEqual(_Clock.now - start, DEFAULTS[WITCH_FIELD_LIMIT], delta=0.11)


MODES_UNDER_TEST = (
    MODE_SAKIRI_OPENING,
    MODE_ZANKOU_OPENING,
    MODE_SAKIRI_OPENING_WITCH,
    MODE_ZANKOU_OPENING_WITCH,
)


class TestOpeningFollowsTheMode(unittest.TestCase):
    def _run(self, mode):
        config_task = make_config_task(
            **{RequiemCombatConfigTask.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL: True}
        )
        requiem = FakeCombatChar(config_task)
        requiem.impl_id = REQUIEM_IMPL_ID
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.0,), cycle_full=True)
        zankou.impl_id = ZANKOU_MAIN_DPS_IMPL_ID
        sakiri = FakeCombatChar(config_task)
        task = FakeOpeningTask(config_task, sakiri, zankou, requiem, reaction_target=requiem)
        with mock.patch("src.lw.blackbird_sub_dps.team_mode", return_value=mode), \
                mock.patch("src.lw.blackbird_sub_dps.team_setup_step", return_value=SetupStep.FLAME):
            result = run_zankou_opening_gold_skill(task)
        return result, task, sakiri, zankou, requiem

    def test_sakiri_openings_skip_the_gold_skill_script(self):
        for mode in (MODE_SAKIRI_OPENING, MODE_SAKIRI_OPENING_WITCH):
            with self.subTest(mode=mode):
                result, task, *_ = self._run(mode)
                self.assertFalse(result)
                self.assertEqual(task.switches, [])

    def test_zankou_openings_ring_into_requiem_and_hand_over(self):
        for mode in (MODE_ZANKOU_OPENING, MODE_ZANKOU_OPENING_WITCH):
            with self.subTest(mode=mode):
                result, task, sakiri, zankou, requiem = self._run(mode)
                self.assertTrue(result)
                self.assertEqual(task.switches, [
                    (sakiri, zankou, False, "lw opening zankou gold skill"),
                    (zankou, requiem, True, "lw opening zankou gold skill ring"),
                ])


class TestWitchFormFromTheQIcon(unittest.TestCase):
    """Live 2026-11-04 (abyss floor change): the remembered Witch form went wrong."""

    def setUp(self):
        _Clock.now = 0.0

    def blackbird(self, icon_shows):
        char, casts, _state = _make_blackbird()
        icon = [icon_shows]
        waits = []

        def wait_until(condition, post_action=None, time_out=0):
            waits.append(time_out)
            return condition()

        char.task.frame = np.zeros((4, 4, 3), np.uint8)
        char.task.find_one = lambda feature: (
            object() if icon[0] and feature == Labels.blackbird_ult_2 else None
        )
        char.task.wait_until = wait_until
        char.click_with_interval = lambda *_, **__: None
        return char, casts, waits

    def test_a_remembered_form_missing_on_screen_is_dropped_after_a_second_look(self):
        char, _casts, waits = self.blackbird(icon_shows=False)
        char.in_ult, char.witch_axis_stage = True, blackbird_coaxis.STAGE_FIRST
        char.sync_witch_form_with_screen(coaxis_enabled=True)
        self.assertFalse(char.in_ult)
        self.assertIsNone(char.witch_axis_stage)
        self.assertEqual(waits, [BlackbirdSubDps.WITCH_FORM_CONFIRM_WAIT])

    def test_a_form_on_screen_is_taken_over(self):
        char, _casts, waits = self.blackbird(icon_shows=True)
        char.sync_witch_form_with_screen(coaxis_enabled=True)
        self.assertTrue(char.in_ult)
        self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)
        char, _casts, _waits = self.blackbird(icon_shows=True)
        char.sync_witch_form_with_screen(coaxis_enabled=False)
        self.assertTrue(char.in_ult)
        self.assertIsNone(char.witch_axis_stage)
        self.assertEqual(waits, [])

    def test_an_agreeing_icon_costs_one_frame(self):
        for shows in (True, False):
            with self.subTest(shows=shows):
                char, _casts, waits = self.blackbird(icon_shows=shows)
                char.in_ult = shows
                char.sync_witch_form_with_screen(coaxis_enabled=False)
                self.assertEqual(char.in_ult, shows)
                self.assertEqual(waits, [])

    def test_without_a_frame_the_memory_stands(self):
        char, _casts, _waits = self.blackbird(icon_shows=False)
        char.task.frame = None
        char.in_ult = True
        char.sync_witch_form_with_screen(coaxis_enabled=False)
        self.assertTrue(char.in_ult)

    def test_a_form_left_by_someone_else_is_closed_instead_of_reopened(self):
        # The Q a misread teammate cast was her Q1: her Q now closes the form.
        char, casts, _waits = self.blackbird(icon_shows=True)
        _run_entry(char)
        self.assertEqual(casts, ["Q2", "E"])

    def test_the_opening_closes_a_form_the_last_fight_left(self):
        char, casts, _waits = self.blackbird(icon_shows=True)
        char.in_ult = None  # a new combat forgets the form
        self.assertTrue(char.close_leftover_witch_form())
        self.assertEqual(casts, ["Q2"])  # taken for a Q1, it would wait for Q1's unfreeze
        self.assertFalse(char.in_ult)

    def test_a_q2_that_does_not_go_out_leaves_the_form_to_her_next_entry(self):
        char, _casts, _waits = self.blackbird(icon_shows=True)
        char.in_ult = None
        char.click_ultimate = lambda: False
        self.assertFalse(char.close_leftover_witch_form())
        char.sync_witch_form_with_screen(coaxis_enabled=True)
        self.assertEqual(char.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)


if __name__ == "__main__":
    unittest.main()
