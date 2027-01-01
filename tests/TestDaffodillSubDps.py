import unittest
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np

from src.char.BaseChar import BaseChar
from src.char.core.CharRegistry import char_registry
from src.char.Daffodill import Daffodill
from src.char.Requiem import Requiem
from src.combat.planner import CombatPlanner
from src.lw import blackbird_coaxis
from src.lw.blackbird_sub_dps import (
    MODE,
    MODE_ZANKOU_OPENING_WITCH,
    BlackbirdSubDps,
    SetupStep,
    setup_relay,
    preferred_reaction_target,
    setup_allows_switch_in,
)
from src.lw.coaxis import BLACKBIRD_SUB_DPS_IMPL_ID, ZANKOU_MAIN_DPS_IMPL_ID
from src.lw.combat_templates import SakiriBuffSupport
from src.lw.daffodill_sub_dps import ARC_ACTIVE, ARC_LOCKED, ARC_READY, DaffodillSubDps
from src.lw.game_clock import GameClock
from src.lw.zankou_main_dps import ZankouMainDps
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask as Conf
from tests.TestBlackbirdSubDps import _Clock, _make_blackbird, _mate, _run_entry
from tests.lw_planner_context import bind_plan  # [lw] bind the context like a planner cycle

Element = BaseChar.ElementType


def _daffodill_team(purple_cls=DaffodillSubDps):
    """The Blackbird team with Daffodill in Requiem's slot; Sakiri on field, buff running."""

    task = SimpleNamespace(
        chars=[],
        freeze=0.0,
        time_elapsed_accounting_for_freeze=lambda start: (
            10000 if start < 0 else _Clock.now - start - task.freeze
        ),
        wait_until=lambda *args, **kwargs: False,
        find_one=lambda feature: False,
    )
    task.lw_game_seconds_since = task.time_elapsed_accounting_for_freeze
    task.lw_game_clock = GameClock
    blackbird, _, state = _make_blackbird(task)
    blackbird.is_current_char = False
    state["zankou_ult"] = True
    sakiri = _mate(SakiriBuffSupport, task, Element.RED)
    sakiri.is_current_char = True
    sakiri.last_ultimate_time = _Clock.now
    daffodill = _mate(purple_cls, task, Element.PURPLE)
    zankou = _mate(ZankouMainDps, task, Element.RED)
    zankou.lw_stored_flame = False
    zankou.ultimate_available = lambda check_color=True: state["zankou_ult"]
    task.chars = [sakiri, blackbird, daffodill, zankou]
    for index, char in enumerate(task.chars):
        char.index = index

    def put_on_field(char):
        for member in task.chars:
            member.is_current_char = member is char

    return SimpleNamespace(
        task=task, blackbird=blackbird, sakiri=sakiri, daffodill=daffodill, zankou=zankou,
        state=state, put_on_field=put_on_field,
    )


class TestDaffodillTemplate(unittest.TestCase):
    def test_template_is_registered(self):
        entry = char_registry.get("builtin:daffodill_sub_dps")

        self.assertIs(entry.char_cls, DaffodillSubDps)
        self.assertEqual(entry.cn_name, "达芙蒂尔副C")
        self.assertTrue(issubclass(DaffodillSubDps, Daffodill))

    def test_not_a_main_dps_and_owns_her_arc(self):
        char = DaffodillSubDps.__new__(DaffodillSubDps)
        with mock.patch.object(Daffodill, "__init__", lambda self, *a, **k: None):
            char.__init__()

        self.assertTrue(char.planner_handles_arc)
        self.assertEqual(char.describe_role().max_field_time, 0)


class TestZankouUltimateLeadsTheTeam(unittest.TestCase):
    """User 2026-12-26, live 05:55:21: Sakiri just cast her Q, Zankou's ultimate is ready and
    has no stored flame yet; Daffodill's Q and Blackbird's Witch E, Q2 are ready too."""

    def setUp(self):
        _Clock.now = 100.0
        self.team = team = _daffodill_team()
        blackbird, zankou, daffodill, sakiri = (
            team.blackbird, team.zankou, team.daffodill, team.sakiri
        )
        config = {
            Conf.CONF_COAXIS_ZANKOU_ENABLE: True,
            Conf.CONF_COAXIS_BLACKBIRD_ENABLE: True,
            MODE: MODE_ZANKOU_OPENING_WITCH,
        }
        team.task.get_task_by_class = lambda _: SimpleNamespace(config=config)
        blackbird._lw_config = lambda: config
        blackbird.impl_id, zankou.impl_id = BLACKBIRD_SUB_DPS_IMPL_ID, ZANKOU_MAIN_DPS_IMPL_ID
        blackbird.opening_turn_complete = blackbird.opening_round_done = True
        blackbird.dark_star_opened = True
        blackbird.in_ult = True
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
        blackbird.is_cycle_full = zankou.is_cycle_full = lambda: False
        team.state["ult"] = team.state["skill"] = True
        self.nearly_broken, self.mark_useful = False, True
        team.task.lw_boss_nearly_broken = lambda: self.nearly_broken
        team.task.lw_break_mark_useful = lambda: self.mark_useful
        self.heads_for_break = False
        team.task.lw_boss_heads_for_break = lambda: self.heads_for_break
        team.task.frame = None
        team.task.cds = {}
        team.task.find_element_reaction_target = lambda source: (
            daffodill if source is zankou and zankou.is_cycle_full() else None
        )
        sakiri.combat_plan = sakiri.plan
        sakiri.is_cycle_full = daffodill.is_cycle_full = lambda: False
        self.daffodill_q = True
        daffodill.ultimate_available = lambda check_color=True: self.daffodill_q
        daffodill.lw_skills_disabled_for_test = lambda: False
        daffodill.now = lambda: _Clock.now
        daffodill.has_intro = False
        zankou.lw_skills_disabled_for_test = lambda: False
        for char in (sakiri, daffodill, zankou):
            char.skill_available = lambda check_color=True: False
        for char in team.task.chars:
            char.last_perform, char.last_switch_time = 0, -1
        self.planner = CombatPlanner(team.task)
        self.planner.reset(team.task.chars)

    def target(self, source):
        self.team.put_on_field(source)
        return self.planner.decide_switch(source).target

    def test_his_way_to_the_flame_beats_daffodills_q_and_blackbird(self):
        team = self.team
        self.assertIs(team.blackbird.setup_step(), SetupStep.FLAME)
        self.assertIs(self.target(team.sakiri), team.zankou)
        self.assertIs(self.target(team.daffodill), team.zankou)

    def test_one_dim_icon_read_does_not_lose_his_ultimate(self):
        team = self.team
        self.assertIs(self.target(team.sakiri), team.zankou)
        team.state["zankou_ult"] = False
        self.assertIs(self.target(team.daffodill), team.zankou)
        team.zankou.last_ultimate_time = _Clock.now + 1.0  # he cast it
        self.assertFalse(team.blackbird.zankou_ultimate_ready())

    def test_on_field_his_own_icon_decides(self):
        team = self.team
        self.assertTrue(team.blackbird.zankou_ultimate_ready())
        team.state["zankou_ult"] = False
        team.put_on_field(team.zankou)
        self.assertFalse(team.blackbird.zankou_ultimate_ready())
        team.put_on_field(team.sakiri)
        self.assertFalse(team.blackbird.zankou_ultimate_ready())

    def test_ring_into_daffodill_then_straight_back_for_the_ultimate(self):
        team = self.team
        team.zankou.is_cycle_full = lambda: True
        team.put_on_field(team.zankou)
        self.assertTrue(setup_relay(team.zankou))
        self.assertIs(self.target(team.zankou), team.daffodill)

        team.zankou.is_cycle_full = lambda: False
        team.zankou.lw_stored_flame = True
        team.put_on_field(team.daffodill)
        team.daffodill.arc_finish = team.daffodill.arc_tick = mock.Mock()
        team.daffodill.click_ultimate = mock.Mock(return_value=True)
        self.mark_useful = False
        self.planner.perform_current_char(team.daffodill)
        team.daffodill.click_ultimate.assert_not_called()  # the white bar refills
        self.mark_useful = True
        self.planner.perform_current_char(team.daffodill)
        team.daffodill.click_ultimate.assert_called_once()  # on field anyway
        decision = self.planner.decide_switch(team.daffodill)
        self.assertIs(decision.target, team.zankou)
        self.assertIn("zankou ultimate due", decision.reason)

    def test_a_nearly_broken_boss_gets_daffodills_q_first(self):
        team = self.team
        self.nearly_broken = True
        self.assertIs(self.target(team.sakiri), team.daffodill)
        team.sakiri.last_ultimate_time = -1.0  # her buff is off and her Q ready as well
        team.sakiri.ultimate_buff_pending = lambda: True
        self.assertIs(self.target(team.blackbird), team.daffodill)
        team.sakiri.last_ultimate_time = _Clock.now
        team.sakiri.ultimate_buff_pending = lambda: False
        team.daffodill._break_paused_until = _Clock.now + 3.0  # her Q did not go out
        self.assertIs(self.target(team.sakiri), team.zankou)
        team.daffodill._break_paused_until = 0.0
        self.daffodill_q = False
        self.assertIs(self.target(team.sakiri), team.zankou)

    def test_the_break_rules_are_hers_in_any_team(self):
        """User 2027-01-02: a break pays out her own mark, whether Blackbird is there or not."""

        daffodill = self.team.daffodill
        daffodill.arc_finish = daffodill.arc_tick = mock.Mock()
        daffodill.click_ultimate = mock.Mock(return_value=True)
        with mock.patch("src.lw.daffodill_sub_dps.team_blackbird", return_value=None):
            self.assertFalse(daffodill.ultimate_breaks_boss())
            self.nearly_broken = True
            self.assertTrue(daffodill.ultimate_breaks_boss())
            claim = daffodill.lw_zankou_ultimate_claims()[0]
            self.assertIn("before the boss breaks", claim.reason)
            self.mark_useful = False
            self.assertFalse(daffodill.break_mark_useful())
            self.mark_useful = True
            self.team.put_on_field(daffodill)
            self.planner.perform_current_char(daffodill)
        daffodill.click_ultimate.assert_called_once()

    def test_without_his_ultimate_her_q_still_asks_for_the_field(self):
        self.team.state["zankou_ult"] = False
        self.assertEqual(len(self.team.daffodill.lw_zankou_ultimate_claims()), 1)
        self.mark_useful = False  # just broken: the mark would run out before the next one
        self.assertEqual(self.team.daffodill.lw_zankou_ultimate_claims(), [])
        self.mark_useful = True
        self.team.state["zankou_ult"] = True
        self.assertEqual(self.team.daffodill.lw_zankou_ultimate_claims(), [])

    def test_a_queued_a4_is_played_out_before(self):
        team = self.team
        team.blackbird.witch_axis_stage = blackbird_coaxis.STAGE_SECOND
        self.assertFalse(team.zankou.flame_is_for_ultimate())
        self.assertFalse(setup_allows_switch_in(team.daffodill))
        self.assertIs(self.target(team.zankou), team.blackbird)

    def test_ringing_for_the_flame_ends_the_queued_a4_string(self):
        """Live 06:53:03: his ring filled during the overlap, not on entry. Back from Daffodill
        Blackbird took his ready ultimate's turn for an A5 whose string was already broken."""

        team = self.team
        team.blackbird.witch_axis_stage = blackbird_coaxis.STAGE_SECOND
        team.zankou.is_cycle_full = lambda: True
        self.assertIs(self.target(team.zankou), team.daffodill)
        team.zankou.lw_on_element_reaction(team.daffodill)
        team.zankou.is_cycle_full = lambda: False
        team.put_on_field(team.daffodill)
        decision = self.planner.decide_switch(team.daffodill)
        self.assertIs(decision.target, team.zankou)
        self.assertIn("zankou ultimate due", decision.reason)
        self.assertEqual(team.blackbird.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)

    def test_a_nearly_broken_boss_beats_the_queued_a4(self):
        """User 2026-12-26 on live 06:40:52: her Q then ranks above everything."""

        team = self.team
        self.nearly_broken = True
        team.blackbird.witch_axis_stage = blackbird_coaxis.STAGE_SECOND
        context = mock.Mock()
        blackbird_coaxis.reserve_team_ultimates(team.blackbird, context)
        held = set().union(*(r.target_indices for r in context.reserve_actions.call_args.args[0]))
        self.assertEqual(held, {team.sakiri.index, team.zankou.index})  # hers may go
        self.assertIs(self.target(team.blackbird), team.daffodill)
        self.assertIs(self.target(team.zankou), team.daffodill)

        team.put_on_field(team.daffodill)
        team.daffodill.arc_finish = team.daffodill.arc_tick = mock.Mock()
        team.daffodill.click_ultimate = mock.Mock(return_value=True)
        self.planner.perform_current_char(team.daffodill)
        team.daffodill.click_ultimate.assert_called_once()
        self.assertEqual(team.blackbird.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)

    def _stay(self, energy, fills_after=0.75):
        """Her entry without a ready Q; returns (Q casts, seconds spent on normals)."""

        daffodill = self.team.daffodill
        self.team.put_on_field(daffodill)
        start = _Clock.now
        self.daffodill_q = False

        def attack(duration, **_):
            _Clock.now += duration
            self.daffodill_q = _Clock.now - start >= fills_after

        daffodill.arc_finish = daffodill.arc_tick = mock.Mock()
        daffodill.has_cd = lambda box: False
        daffodill.continues_normal_attack = attack
        daffodill.click_ultimate = mock.Mock(return_value=True)
        with mock.patch("src.lw.daffodill_sub_dps.ultimate_energy", return_value=energy):
            self.planner.perform_current_char(daffodill)
        return daffodill.click_ultimate.call_count, round(_Clock.now - start, 1)

    def test_a_nearly_full_q_is_charged_on_field_before_a_break(self):
        """Live 06:40:41: she left with 117 of 120 while the white bar stood at 33%."""

        self.team.state["zankou_ult"] = False
        self.assertEqual(self._stay(0.97), (0, 0.0))  # the boss does not head for a break
        self.heads_for_break = True
        self.assertEqual(self._stay(0.97), (1, 0.8))
        self.assertEqual(self._stay(0.80), (0, 0.0))
        self.assertEqual(self._stay(None), (0, 0.0))
        casts, stayed = self._stay(0.97, fills_after=9.0)
        self.assertEqual(casts, 0)
        self.assertLessEqual(stayed, 1.4)

    def test_zankous_ready_ultimate_waits_for_the_charge_only_near_a_break(self):
        self.heads_for_break = True
        self.assertEqual(self._stay(0.97), (0, 0.0))
        self.nearly_broken = True
        self.assertEqual(self._stay(0.97), (1, 0.8))


class TestDaffodillTakesRequiemsRouting(unittest.TestCase):
    def setUp(self):
        _Clock.now = 100.0
        self.team = _daffodill_team()

    def test_round_runs_with_daffodill_as_the_purple_partner(self):
        team = self.team
        self.assertIs(team.blackbird.team_purple(), team.daffodill)
        self.assertIs(team.blackbird.setup_step(), SetupStep.FLAME)
        team.zankou.lw_stored_flame = True
        self.assertIs(team.blackbird.setup_step(), SetupStep.OPEN)

    def test_requiem_stays_the_partner_when_both_are_in(self):
        team = self.team
        requiem = _mate(Requiem, team.task, Element.PURPLE)
        team.task.chars.append(requiem)

        self.assertIs(team.blackbird.team_purple(), requiem)

    def test_ru_daffodill_does_not_start_the_round(self):
        team = _daffodill_team(purple_cls=Daffodill)

        self.assertIsNone(team.blackbird.team_purple())
        self.assertIs(team.blackbird.setup_step(), SetupStep.INACTIVE)

    def test_her_ultimate_does_not_lead_or_hold_a_round(self):
        team = self.team
        team.task.frame = object()
        team.zankou.ultimate_available = lambda check_color=True: False
        team.daffodill.ultimate_available = lambda check_color=True: True

        lead, requiem = BlackbirdSubDps._round_ultimates_ready(team.blackbird)

        self.assertEqual((lead, requiem), (False, False))

    def test_reaction_with_daffodill_opens_dark_star(self):
        team = self.team
        team.blackbird.lw_on_element_reaction(team.daffodill)

        self.assertTrue(team.blackbird.dark_star_opened)
        self.assertEqual(team.blackbird.left_field_time, _Clock.now)

    def test_open_step_routes_blackbird_into_daffodill(self):
        team = self.team
        team.zankou.lw_stored_flame = True
        self.assertFalse(team.daffodill.lw_can_switch_in())
        team.put_on_field(team.blackbird)
        team.blackbird.round_start = _Clock.now

        self.assertTrue(team.daffodill.lw_can_switch_in())
        self.assertFalse(setup_allows_switch_in(team.zankou))

    def test_full_daffodill_ring_banks_zankou_flame_after_the_first_dark_star(self):
        team = self.team
        team.blackbird.dark_star_opened = True
        team.state["main_ult"] = False

        self.assertIs(preferred_reaction_target(team.daffodill), team.zankou)

    def test_on_field_during_setup_she_relays(self):
        team = self.team
        team.zankou.lw_stored_flame = True
        team.put_on_field(team.daffodill)

        self.assertTrue(setup_relay(team.daffodill))


def _entry_daffodill(ult=True, skill=True, disabled=False, relay=False):
    char = DaffodillSubDps.__new__(DaffodillSubDps)
    char.task = SimpleNamespace(chars=[])
    char.index = 0
    char.logger = mock.Mock()
    char.is_current_char = True
    char._arc_entry_start()
    char.lw_skills_disabled_for_test = lambda: disabled
    char.ultimate_available = lambda check_color=True: ult
    char.skill_available = lambda check_color=True: skill
    calls = []
    char.arc_tick = lambda: calls.append("R")
    char.arc_finish = lambda: calls.append("R end")
    char.click_ultimate = lambda: calls.append("Q") or True
    char.click_skill = lambda down_time=0.01: calls.append("E") or True
    char.normal_attack = lambda: calls.append("attack")
    patch = mock.patch("src.lw.daffodill_sub_dps.setup_relay", return_value=relay)
    return char, calls, patch


class TestDaffodillEntry(unittest.TestCase):
    def test_q_then_e_at_once_with_r_checked_around_them(self):
        char, calls, patch = _entry_daffodill()
        with patch:
            _run_entry(char)

        self.assertEqual(calls, ["R", "Q", "R", "E", "R end"])

    def test_e_without_ultimate(self):
        char, calls, patch = _entry_daffodill(ult=False)
        with patch:
            _run_entry(char)

        self.assertEqual(calls, ["R", "E", "R end"])

    def test_test_switch_keeps_only_the_arc(self):
        char, calls, patch = _entry_daffodill(disabled=True)
        with patch:
            _run_entry(char)

        self.assertEqual(calls, ["R", "R end"])

    def test_opening_turn_casts_q_e_and_r(self):
        # User 2026-11-07: Zankou's gold E opening rings into her for Q, E and R.
        char, calls, _patch = _entry_daffodill()
        char.perform_opening_turn()

        self.assertEqual(calls, ["R", "Q", "R", "E", "R end"])

    def test_round_setup_relays_after_the_arc_without_q_or_e(self):
        char, calls, patch = _entry_daffodill(relay=True)
        with patch, mock.patch(
            "src.lw.daffodill_sub_dps.perform_setup_relay", return_value=True
        ) as relay:
            plan = bind_plan(char, None)
            first = next(plan.entry())
            self.assertEqual(first.name, "DaffodillSubDps_setup_relay")
            self.assertTrue(first.execute(None))

        relay.assert_called_once_with(char)
        self.assertEqual(calls, ["R end"])

    def test_relay_entry_skips_intro_attacks_and_switch_cooldown(self):
        char, _, patch = _entry_daffodill(relay=True)
        char.has_intro = True
        char.intro_motion_freeze_duration = lambda: 0.8
        char.sleep = mock.Mock()
        char.continues_normal_attack = mock.Mock()
        with patch:
            char.wait_intro()
            char.wait_switch_cd()

        char.sleep.assert_called_once_with(0.8)
        char.continues_normal_attack.assert_not_called()


class _Box:
    def __init__(self, box):
        self.box = box

    def crop_frame(self, frame):
        height, width = frame.shape[:2]
        x1, y1, x2, y2 = self.box
        return frame[int(y1 * height):int(y2 * height), int(x1 * width):int(x2 * width)]


def _frame_with_icon(state, height=1080):
    width = height * 16 // 9
    frame = np.full((height, width, 3), 20, dtype=np.uint8)
    template = cv2.imread(DaffodillSubDps.ARC_TEMPLATE_PATHS[state])
    scale = height / DaffodillSubDps.ARC_TEMPLATE_HEIGHT
    if scale != 1:
        template = cv2.resize(template, None, fx=scale, fy=scale)
    x, y = int(0.789 * width), int(0.8702 * height)
    frame[y:y + template.shape[0], x:x + template.shape[1]] = template
    return frame


def _arc_daffodill(frames):
    """A Daffodill on field whose task shows ``frames`` in turn (the last one repeats)."""

    char = DaffodillSubDps.__new__(DaffodillSubDps)
    char.logger = mock.Mock()
    char.is_current_char = True
    char.is_dead = False
    char._arc_entry_start()
    queue = list(frames)
    task = SimpleNamespace(in_animation=False, frame=None)
    task.is_in_team = lambda: True
    task.box_of_screen = lambda *box: _Box(box)

    def next_frame():
        task.frame = queue.pop(0) if len(queue) > 1 else queue[0]

    task.next_frame = next_frame
    char.task = task
    clock = [0.0]
    char.now = lambda: clock[0]
    char.sleep = lambda duration: clock.__setitem__(0, clock[0] + duration)
    char.send_arc_key = mock.Mock()
    char.clock = clock
    return char


class TestDaffodillArc(unittest.TestCase):
    def test_icon_states_are_told_apart_at_1080p_and_1440p(self):
        for height in (1080, 1440):
            for state in (ARC_LOCKED, ARC_READY, ARC_ACTIVE):
                with self.subTest(height=height, state=state):
                    char = _arc_daffodill([_frame_with_icon(state, height)])
                    char.task.next_frame()
                    self.assertEqual(char.arc_state(), state)

    def test_missing_icon_is_not_read(self):
        char = _arc_daffodill([np.full((1080, 1920, 3), 20, dtype=np.uint8)])
        char.task.next_frame()

        self.assertIsNone(char.arc_state())

    def test_tick_presses_a_ready_arc_without_waiting(self):
        char = _arc_daffodill([_frame_with_icon(ARC_READY)])

        self.assertEqual(char.arc_tick(), ARC_READY)
        char.send_arc_key.assert_called_once_with()
        self.assertEqual(char.clock[0], 0.0)
        char.arc_tick()  # within the retry interval: no second press
        char.send_arc_key.assert_called_once_with()
        char.clock[0] += DaffodillSubDps.ARC_RETRY_INTERVAL
        char.arc_tick()
        self.assertEqual(char.send_arc_key.call_count, 2)

    def test_locked_or_active_arc_is_not_pressed(self):
        for state in (ARC_LOCKED, ARC_ACTIVE):
            with self.subTest(state=state):
                char = _arc_daffodill([_frame_with_icon(state)])
                char.arc_tick()
                char.arc_finish()
                char.send_arc_key.assert_not_called()
                self.assertEqual(char.clock[0], 0.0)

    def test_finish_keeps_pressing_a_ready_arc_until_it_turns_active(self):
        ready, active = _frame_with_icon(ARC_READY), _frame_with_icon(ARC_ACTIVE)
        char = _arc_daffodill([ready] * 7 + [active])

        char.arc_finish()

        self.assertEqual(char.send_arc_key.call_count, 2)
        char.logger.info.assert_any_call("daffodill arc cast (press 2, icon active)")

    def test_finish_is_bounded_and_logs_the_scores(self):
        char = _arc_daffodill([_frame_with_icon(ARC_READY)])

        char.arc_finish()

        self.assertLessEqual(char.send_arc_key.call_count, DaffodillSubDps.ARC_MAX_INPUTS)
        self.assertLessEqual(
            char.clock[0], DaffodillSubDps.ARC_FINISH_LIMIT + DaffodillSubDps.ARC_POLL_INTERVAL
        )
        message = char.logger.info.call_args[0][0]
        self.assertIn("still ready after", message)
        self.assertRegex(message, r"locked \d\.\d\d, ready \d\.\d\d, active \d\.\d\d")

    def test_no_input_off_field_or_in_animation(self):
        char = _arc_daffodill([_frame_with_icon(ARC_READY)])
        char.task.in_animation = True
        self.assertIsNone(char.arc_tick())
        char.task.in_animation = False
        char.is_current_char = False
        self.assertIsNone(char.arc_tick())
        char.send_arc_key.assert_not_called()


if __name__ == "__main__":
    unittest.main()
