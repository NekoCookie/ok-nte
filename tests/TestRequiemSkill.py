"""纯逻辑单测:验证 Requiem CombatPlan 中真技能 / 免费技能的分类与切人决策。

判定唯一依据是技能图标视觉匹配(classify_skill_visual);不再用时间锚点。
单测把视觉判定打桩成固定结果来驱动 plan entry 分支,并单独验证:
- 视觉模板真/免费可分(用提交进 assets 的模板自校验)
- 识别不到(None)时按真技能处理
- 真技能按键没落实时不切人
"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.char.BaseChar import BaseChar
from src.char.Requiem import Requiem
from src.combat.BaseCombatTask import BaseCombatTask
from src.combat.planner import ActionResult, ActionSlot, CombatPlanner, ExpectedEntry
from src.lw import blackbird_coaxis
from src.lw.blackbird_sub_dps import BlackbirdSubDps
from src.lw.requiem_g_skill import MAX_INPUTS, trigger_ready_g
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask
from src.utils import clock as src_clock
from tests.lw_planner_context import bind_plan  # [lw] bind the context like a planner cycle


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def time(self):
        return self.now

    def advance(self, dt):
        self.now += dt


ENGAGE_KEY = RequiemCombatConfigTask.CONF_ENGAGE_ATTACK
ENGAGE_DEFAULT = RequiemCombatConfigTask.DEFAULT_CONFIG[ENGAGE_KEY]


def make_requiem(clock, skill_kind="real", skill_available=True,
                 click_skill_ok=True, click_ultimate=False, in_long_cd=True):
    """构造一个只保留决策逻辑、其余全部打桩的 Requiem 实例。

    skill_kind: 'real' / 'free' / None —— 视觉判定的固定返回(驱动 plan entry 分支)。
    in_long_cd: 放招后图标是否在"长CD"(_real_skill_in_long_cd 的固定返回, 即是否真放成功)。
    """
    r = Requiem.__new__(Requiem)
    r.skill_off_field_until = 0.0
    r._real_skill_sound_dodge_blocked = False
    r._pending_double_4a = None
    r.index = 0
    r.now = lambda: clock.now
    r.task = mock.MagicMock()
    r.task.config = {}
    r.task.in_animation = False
    r.task.is_in_team.return_value = True
    # engage/闪避反击等时长现从"角色自定义配置"任务(get_task_by_class)读; 默认None→走各自默认值。
    r.task.get_task_by_class = mock.MagicMock(return_value=None)
    r.logger = mock.MagicMock()
    r.wait_intro = mock.MagicMock()
    r.click_ultimate = mock.MagicMock(return_value=click_ultimate)
    r.ultimate_available = mock.MagicMock(return_value=False)
    r.skill_available = mock.MagicMock(return_value=skill_available)
    r.click_skill = mock.MagicMock(return_value=click_skill_ok)
    r.lw_click_skill_with_settlement = mock.MagicMock(return_value=click_skill_ok)
    r.should_yield_to_support = mock.MagicMock(return_value=False)
    r.continues_normal_attack = mock.MagicMock()
    r.idle_normal_attack = mock.MagicMock()
    r.normal_attack = mock.MagicMock()
    # sleep 推进假时钟, 否则真技能重试循环(按时间 deadline)在测试里永不结束。
    r.sleep = mock.MagicMock(side_effect=lambda *a, **k: clock.advance(a[0] if a else 0))
    r.free_skill_followup_attack = mock.MagicMock()
    # 免费技能后的"跳A打断a5"是独立的时序IO行为, 这里打桩掉, 只验证 plan 分支是否调它。
    r._free_skill_break_a5 = mock.MagicMock()
    r.engage_before_skill = mock.MagicMock()
    # 放完真技能后的"是否真进CD"确认:默认 False = 技能已落实(进了CD)
    r._skill_still_available_after_input_mode_delay = mock.MagicMock(return_value=False)
    # 放招后图标是否在长CD(=真放成功);区分 16s 长CD vs 被打断的 ~3s 短CD。
    r._real_skill_in_long_cd = mock.MagicMock(return_value=in_long_cd)
    # 视觉判定打桩:固定返回 skill_kind(plan entry 经 is_real_skill_now 读取)
    r.classify_skill_visual = mock.MagicMock(return_value=skill_kind)
    r._maybe_trigger_g_skill = mock.MagicMock(return_value=False)
    r._check_combat_alive = mock.MagicMock()
    return r


def run_requiem_plan(r):
    """按 planner 的 allowed-action 语义执行一次 Requiem entry flow。"""
    flow = bind_plan(r, None).entry()
    result = None
    while True:
        try:
            action = next(flow) if result is None else flow.send(result)
        except StopIteration:
            return
        if action.is_allowed(None):
            result = action.run(None)
        else:
            result = ActionResult(
                name=action.name,
                success=False,
                tags=set(action.tags),
                slot=action.slot,
                reason="action blocked by planner",
            )


class TestRequiemRealSkillReturnLock(unittest.TestCase):
    def test_the_real_skill_refuses_a_switch_back_for_a_while(self):
        # Logs 2026-10-16..18: switches back within ~3.2s of her real skill were refused.
        requiem = make_requiem(FakeClock())
        requiem._coaxis_real_skill_handoff_until = 0.0
        with mock.patch("src.utils.clock.now", return_value=1000.0):
            requiem._mark_real_skill_overlap("cast")
            self.assertTrue(requiem.real_skill_return_locked())
        with mock.patch("src.utils.clock.now", return_value=1000.0 + 3.1):
            self.assertTrue(requiem.real_skill_return_locked())
        with mock.patch("src.utils.clock.now", return_value=1000.0 + 3.3):
            self.assertFalse(requiem.real_skill_return_locked())


class TestRequiemSkillBeforeG(unittest.TestCase):
    """Live 2026-12-31 (report 382): G and the double 4a after her Q kept a ready E for 11.5s."""

    def run_entry(self, **state):
        requiem = make_requiem(FakeClock(), **state)
        requiem.cast_real_skill = mock.MagicMock(return_value=True)
        requiem._maybe_trigger_g_skill.return_value = True
        requiem._run_double_4a_outside = mock.MagicMock(return_value=True)
        requiem._pending_double_4a = object()
        run_requiem_plan(requiem)
        return requiem

    def test_a_ready_real_skill_goes_first_and_g_waits(self):
        requiem = self.run_entry()
        requiem.cast_real_skill.assert_called_once()
        requiem._maybe_trigger_g_skill.assert_not_called()
        requiem._run_double_4a_outside.assert_not_called()
        self.assertIsNone(requiem._pending_double_4a)

    def test_otherwise_the_double_4a_goes_on(self):
        for state in ({"skill_available": False}, {"skill_kind": "free"}):
            with self.subTest(state=state):
                requiem = self.run_entry(**state)
                requiem._run_double_4a_outside.assert_called_once()
                requiem.cast_real_skill.assert_not_called()


class TestRequiemInBlackbirdsGap(unittest.TestCase):
    """Live 2027-01-01 19:47:58: 5.3s on field while Blackbird's A4 waited for A5."""

    def test_no_g_while_blackbirds_a5_waits(self):
        for waits in (True, False):
            with self.subTest(waits=waits):
                requiem = make_requiem(FakeClock(), skill_available=False)
                with mock.patch("src.char.Requiem.a5_waits_for", return_value=waits):
                    run_requiem_plan(requiem)
                self.assertEqual(requiem._maybe_trigger_g_skill.called, not waits)

    def test_a_dodge_leaves_her_time_on_field_as_it_was(self):
        for hook in ("on_dodge_counter", "on_ordinary_dodge"):
            for waits in (True, False):
                with self.subTest(hook=hook, waits=waits):
                    requiem = make_requiem(FakeClock())
                    requiem._pending_double_4a = object()
                    requiem._coaxis_ordinary_dodge_restart_pending = False
                    requiem._jump_task = lambda: object()
                    requiem._dodge_double_4a_inside = mock.Mock()
                    with (
                        mock.patch("src.lw.blackbird_coaxis.a5_waits_for", return_value=waits),
                        mock.patch(
                            "src.char.Requiem.coordinated_axis_partner", return_value=object()
                        ),
                    ):
                        getattr(requiem, hook)()
                    longer = (
                        requiem._dodge_double_4a_inside.called
                        or requiem._coaxis_ordinary_dodge_restart_pending
                    )
                    self.assertEqual(longer, not waits)

    def test_an_unfinished_counter_string_ends_when_she_leaves(self):
        requiem = make_requiem(FakeClock())
        requiem._pending_double_4a = object()
        with mock.patch("src.char.Requiem.clear_coaxis_handoff"):
            requiem.switch_out()
        self.assertIsNone(requiem._pending_double_4a)

    def test_a_ready_real_skill_still_goes_out(self):
        requiem = make_requiem(FakeClock())
        requiem.cast_real_skill = mock.MagicMock(return_value=True)
        with mock.patch("src.char.Requiem.a5_waits_for", return_value=True):
            run_requiem_plan(requiem)
        requiem.cast_real_skill.assert_called_once()

    def staying_requiem(self, stage):
        requiem = make_requiem(FakeClock(), skill_available=False)
        blackbird = BlackbirdSubDps.__new__(BlackbirdSubDps)
        blackbird.is_dead, blackbird.witch_axis_stage = False, stage
        requiem.task.chars = [requiem, blackbird]
        requiem.task.switch_next_char = mock.MagicMock()
        requiem.is_current_char = requiem.has_intro = True
        requiem.is_cycle_full = mock.MagicMock(return_value=False)
        requiem.should_force_off_field = mock.MagicMock(return_value=False)
        with (
            mock.patch("src.lw.combat_templates.coaxis_idle_allowed", return_value=True),
            mock.patch("src.char.Requiem.clear_coaxis_handoff"),
        ):
            requiem.switch_next_char()
        return requiem

    def test_staying_on_field_ends_the_ring_entry(self):
        requiem = self.staying_requiem(blackbird_coaxis.STAGE_FIRST)
        requiem.task.switch_next_char.assert_not_called()
        self.assertFalse(requiem.has_intro)

    def test_she_does_not_stay_while_blackbirds_a5_waits(self):
        requiem = self.staying_requiem(blackbird_coaxis.STAGE_SECOND)
        requiem.task.switch_next_char.assert_called_once()


class TestRequiemWithNitsa(unittest.TestCase):
    def run_entry(self, *, charged=False, kept=False, fifth_waits=False, **state):
        requiem = make_requiem(FakeClock(), **state)
        nitsa = SimpleNamespace(charged=charged)
        requiem._pending_double_4a = object()
        requiem.cast_real_skill = mock.MagicMock(return_value=True)
        requiem._burst_ultimate_ready = mock.MagicMock(
            return_value=state.get("click_ultimate", False)
        )
        with (
            mock.patch("src.char.Requiem.nitsa_overlap_partner", return_value=nitsa),
            mock.patch("src.char.Requiem.nitsa_keeps_requiem_for_buff", return_value=kept),
            mock.patch("src.char.Requiem.nitsa_fifth_waits", return_value=fifth_waits),
            mock.patch("src.char.Requiem.requiem_overlap_claims", return_value=[]),
            mock.patch("src.char.Requiem.requiem_overlap_turn", return_value=True) as turn,
        ):
            run_requiem_plan(requiem)
            self.assertEqual(requiem.describe_role().max_field_time, 0)
        requiem._maybe_trigger_g_skill.assert_not_called()
        requiem.idle_normal_attack.assert_not_called()
        return requiem, turn

    def test_her_real_skill_goes_before_the_ultimate(self):
        requiem, turn = self.run_entry(click_ultimate=True)
        requiem.cast_real_skill.assert_called_once()
        requiem.click_ultimate.assert_not_called()
        turn.assert_not_called()

    def test_before_the_burst_both_go_out_ultimate_first(self):
        # Live 2026-12-27 07:07:31: E first sent her off, her Q missed Sakiri's buff.
        requiem, turn = self.run_entry(charged=True, click_ultimate=True)
        requiem.click_ultimate.assert_called_once()
        requiem.cast_real_skill.assert_called_once()
        turn.assert_not_called()

    def test_her_skill_waits_for_the_buff(self):
        requiem, turn = self.run_entry(kept=True)
        requiem.cast_real_skill.assert_not_called()
        turn.assert_called_once_with(requiem, used_ultimate=False)

    def test_ultimate_then_g(self):
        requiem, turn = self.run_entry(skill_available=False, click_ultimate=True)
        requiem.click_ultimate.assert_called_once()
        turn.assert_called_once_with(requiem, used_ultimate=True)

    def test_in_the_gap_she_keeps_her_ultimate(self):
        # User 2026-12-27: the gap is for stealing damage; an ultimate goes after the string.
        requiem, turn = self.run_entry(
            fifth_waits=True, skill_available=False, click_ultimate=True
        )
        requiem.click_ultimate.assert_not_called()
        turn.assert_called_once_with(requiem, used_ultimate=False)

    def test_in_the_gap_she_keeps_her_free_skill(self):
        # Five normals follow it: too long for the gap.
        for fifth_waits in (True, False):
            with self.subTest(fifth_waits=fifth_waits):
                requiem, turn = self.run_entry(fifth_waits=fifth_waits, skill_kind="free")
                requiem.cast_real_skill.assert_not_called()
                self.assertEqual(requiem.click_skill.called, not fifth_waits)
                self.assertEqual(turn.called, fifth_waits)

    def test_without_q_or_e_she_overlaps(self):
        requiem, turn = self.run_entry(skill_available=False)
        turn.assert_called_once_with(requiem, used_ultimate=False)


class TestRequiemGInput(unittest.TestCase):
    def make_char(self):
        clock = FakeClock()
        char = make_requiem(clock)
        char.is_current_char = True
        conf = RequiemCombatConfigTask
        char._jump_task = lambda: SimpleNamespace(
            config={conf.CONF_G_SKILL_ENABLE: True, conf.CONF_G_SKILL_DELAY: 300},
            CONF_G_SKILL_ENABLE=conf.CONF_G_SKILL_ENABLE,
            CONF_G_SKILL_DELAY=conf.CONF_G_SKILL_DELAY,
        )
        return char, clock

    def test_normal_second_entry_retries_ignored_g_within_the_same_visit(self):
        char, clock = self.make_char()
        char.skill_available.return_value = False  # a ready real skill goes before G
        char._maybe_trigger_g_skill = Requiem._maybe_trigger_g_skill.__get__(char)
        char._g_icon_confs = lambda: (
            (0.95, 0.49) if char.task.send_key.call_count >= 2 else (0.49, 0.95)
        )
        started = clock.now

        with mock.patch("src.char.Requiem.setup_relay", return_value=False):
            run_requiem_plan(char)

        self.assertEqual(char.task.send_key.call_count, 2)
        self.assertAlmostEqual(clock.now - started, 0.6)
        char.click_ultimate.assert_not_called()
        char.lw_click_skill_with_settlement.assert_not_called()

    def test_ring_relay_finishes_silent_intro_before_the_first_g_input(self):
        for early, read_cost in ((False, 0.0), (True, 0.0), (False, 0.17), (True, 0.17)):
            with self.subTest(early=early, read_cost=read_cost):
                char, clock = self.make_char()
                char.has_intro = True
                char.wait_intro = Requiem.wait_intro.__get__(char)
                char.intro_motion_freeze_duration = lambda: 1.3
                char._maybe_trigger_g_skill = Requiem._maybe_trigger_g_skill.__get__(char)
                char._g_icon_confs = lambda: (
                    (0.95, 0.49) if char.task.send_key.called else (0.49, 0.95)
                )
                char.task.lw_early_entry_ability_input_enabled.return_value = early
                char._try_default_arc_click = mock.Mock()
                char.switch_next_char = mock.Mock()
                planner = CombatPlanner(char.task)
                planner.reset([char])
                char.task.combat_planner = planner
                input_times = []
                char.task.send_key.side_effect = lambda *a, **kw: input_times.append(clock.now)
                started = clock.now
                char.task.record_first_engage.side_effect = lambda _: clock.advance(0.28)
                char.task.next_frame.side_effect = lambda: clock.advance(read_cost)
                original_plan = char.combat_plan

                def delayed_plan():
                    clock.advance(0.3)
                    return original_plan()

                char.combat_plan = delayed_plan
                char.task.clock = src_clock  # the task is a Mock; RU tasks read time from it
                with (
                    mock.patch("src.utils.clock.now", clock.time),
                    mock.patch("src.char.Requiem.setup_relay", return_value=True),
                ):
                    BaseCombatTask._set_current_char(char.task, None, char, True)
                    clock.advance(0.09)
                    BaseChar.perform(char)
                self.assertEqual(len(input_times), 1)
                self.assertAlmostEqual(input_times[0] - started, 1.3)
                char.continues_normal_attack.assert_not_called()

    def test_stopping_during_relay_intro_sends_no_g_or_switch(self):
        from ok import TaskDisabledException

        char, _clock = self.make_char()
        char.has_intro = True
        char._g_icon_confs = lambda: (0.49, 0.95)
        char.wait_intro = Requiem.wait_intro.__get__(char)
        char.sleep.side_effect = TaskDisabledException("stop in ring intro")
        char.switch_next_char = mock.Mock()
        with mock.patch("src.char.Requiem.setup_relay", return_value=True):
            with self.assertRaises(TaskDisabledException):
                BaseChar.perform(char)
        char.task.send_key.assert_not_called()
        char.switch_next_char.assert_not_called()

    def test_timed_g_rechecks_early_icon_before_the_target(self):
        char, clock = self.make_char()
        reads = []

        def icon():
            reads.append(clock.now)
            return (0.95, 0.49) if len(reads) == 1 or char.task.send_key.called else (0.49, 0.95)

        char._g_icon_confs = icon
        started = clock.now
        inputs = []
        char.task.send_key.side_effect = lambda *a, **kw: inputs.append(clock.now)
        with mock.patch("src.utils.clock.now", clock.time):
            self.assertTrue(trigger_ready_g(char, not_before=started + 1.3))
        self.assertLess(reads[1] - started, 1.3)
        self.assertAlmostEqual(inputs[0] - started, 1.3)

    def test_timed_g_drops_ready_icon_if_character_changes_during_wait(self):
        char, clock = self.make_char()
        char._g_icon_confs = lambda: (0.49, 0.95)

        def switch_during_wait(duration):
            clock.advance(duration)
            char.is_current_char = False

        char.sleep.side_effect = switch_during_wait
        with mock.patch("src.utils.clock.now", clock.time):
            self.assertFalse(trigger_ready_g(char, not_before=clock.now + 1.3))
        char.task.send_key.assert_not_called()

    def test_late_g_preparation_does_not_wait_another_intro(self):
        char, clock = self.make_char()
        char._g_icon_confs = lambda: (
            (0.95, 0.49) if char.task.send_key.called else (0.49, 0.95)
        )
        inputs = []
        started = clock.now
        char.task.send_key.side_effect = lambda *a, **kw: inputs.append(clock.now)
        with mock.patch("src.utils.clock.now", clock.time):
            self.assertTrue(trigger_ready_g(char, not_before=started - 0.2))
        self.assertEqual(inputs, [started])

    def test_disabled_timed_g_preserves_the_entry_wait_without_reading_or_input(self):
        char, clock = self.make_char()
        conf = char._jump_task()
        conf.config[conf.CONF_G_SKILL_ENABLE] = False
        char._jump_task = lambda: conf
        char._g_icon_confs = mock.Mock()
        started = clock.now
        with mock.patch("src.utils.clock.now", clock.time):
            self.assertFalse(trigger_ready_g(char, not_before=started + 1.3))
        self.assertAlmostEqual(clock.now - started, 1.3)
        char._g_icon_confs.assert_not_called()
        char.task.send_key.assert_not_called()

    def test_ready_icon_that_never_changes_has_a_finite_input_budget(self):
        char, clock = self.make_char()
        char._g_icon_confs = lambda: (0.49, 0.95)
        started = clock.now
        self.assertTrue(trigger_ready_g(char))
        self.assertEqual(char.task.send_key.call_count, MAX_INPUTS)
        self.assertAlmostEqual(clock.now - started, MAX_INPUTS * 0.3)

    def test_unclear_icon_after_press_is_polled_without_blind_repeated_input(self):
        char, _clock = self.make_char()
        char._g_icon_confs = mock.Mock(side_effect=[(0.49, 0.95), None, None, (0.95, 0.49)])
        self.assertTrue(trigger_ready_g(char))
        char.task.send_key.assert_called_once()

    def test_persistently_unclear_icon_does_not_count_as_ready_for_retry(self):
        char, _clock = self.make_char()
        char._g_icon_confs = lambda: None if char.task.send_key.called else (0.49, 0.95)
        self.assertTrue(trigger_ready_g(char))
        char.task.send_key.assert_called_once()

    def test_refreshes_frame_before_deciding_that_g_is_unavailable(self):
        char, _clock = self.make_char()
        icon = (0.95, 0.49)

        def capture():
            nonlocal icon
            icon = (0.95, 0.49) if char.task.send_key.called else (0.49, 0.95)

        char.task.next_frame.side_effect = capture
        char._g_icon_confs = lambda: icon
        self.assertTrue(trigger_ready_g(char))
        char.task.send_key.assert_called_once()

    def test_switching_char_during_confirmation_stops_retrying(self):
        char, _clock = self.make_char()
        char._g_icon_confs = lambda: (0.49, 0.95)
        char.sleep.side_effect = lambda duration: setattr(char, "is_current_char", False)
        self.assertTrue(trigger_ready_g(char))
        char.task.send_key.assert_called_once()

    def test_manual_stop_during_confirmation_propagates_without_another_key(self):
        from ok import TaskDisabledException

        char, _clock = self.make_char()
        char._g_icon_confs = lambda: (0.49, 0.95)
        char.sleep.side_effect = TaskDisabledException("manual stop")
        with self.assertRaises(TaskDisabledException):
            trigger_ready_g(char)
        char.task.send_key.assert_called_once()


class TestRequiemSkillClassification(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock(now=1000.0)
        self.patcher = mock.patch("src.utils.clock.now", self.clock.time)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_dark_star_first_entry_triggers_ready_g_before_handing_over(self):
        config = RequiemCombatConfigTask
        for enabled, confs, expected_inputs in (
            (True, (0.49, 0.95), 1),
            (True, (0.95, 0.49), 0),
            (True, (0.50, 0.52), 0),
            (True, None, 0),
            (False, (0.49, 0.95), 0),
        ):
            with self.subTest(enabled=enabled, confs=confs):
                r = make_requiem(self.clock)
                r.is_current_char = True
                r.is_dead = False
                r.has_intro = True
                g_config = SimpleNamespace(
                    config={config.CONF_G_SKILL_ENABLE: enabled, config.CONF_G_SKILL_DELAY: 300},
                    CONF_G_SKILL_ENABLE=config.CONF_G_SKILL_ENABLE,
                    CONF_G_SKILL_DELAY=config.CONF_G_SKILL_DELAY,
                )
                r._jump_task = lambda: g_config
                r._g_icon_confs = mock.Mock(side_effect=lambda: (
                    (0.95, 0.49) if r.task.send_key.called else confs
                ))
                r._maybe_trigger_g_skill = Requiem._maybe_trigger_g_skill.__get__(r)
                planner = CombatPlanner(r.task)
                planner.reset([r])

                with mock.patch("src.char.Requiem.setup_relay", return_value=True):
                    bind_plan(r, None)
                    r.task.send_key.assert_not_called()
                    result = planner.perform_current_char(r)
                    self.assertTrue(r.should_force_off_field())

                self.assertTrue(result.success)
                self.assertEqual(result.name, "Requiem_setup_relay")
                self.assertEqual(r.task.send_key.call_count, expected_inputs)
                if expected_inputs:
                    r.task.send_key.assert_called_once_with("g", down_time=0.05)
                    r.sleep.assert_called_once_with(0.3)
                else:
                    r.sleep.assert_not_called()
                r.click_ultimate.assert_not_called()
                r.lw_click_skill_with_settlement.assert_not_called()
                r.idle_normal_attack.assert_not_called()
                r.continues_normal_attack.assert_not_called()

    # ---- 视觉判真 → 起手平A + 放 + 切人 ----
    def test_real_skill_switches(self):
        r = make_requiem(self.clock, skill_kind="real")
        r.engage_attack_duration = mock.Mock(return_value=0.15)
        run_requiem_plan(r)
        r.engage_before_skill.assert_called_once_with(0.15)
        self.assertTrue(r.should_force_off_field(), "真技能后应触发下场")
        r.free_skill_followup_attack.assert_not_called()
        r._free_skill_break_a5.assert_not_called()  # 真技能分支不走免费打断

    def test_real_skill_blocks_sound_dodge_from_cast_until_switch_out(self):
        r = make_requiem(self.clock, skill_kind="real")
        observed_reasons = []
        r.lw_click_skill_with_settlement.side_effect = lambda **_kwargs: (
            observed_reasons.append(r.lw_sound_dodge_block_reason()) or True
        )

        run_requiem_plan(r)

        self.assertEqual(
            observed_reasons,
            ["requiem real skill waiting for off-field switch"],
        )
        self.assertEqual(
            r.lw_sound_dodge_block_reason(),
            "requiem real skill waiting for off-field switch",
        )
        r.is_current_char = True
        r.has_intro = False
        r.switch_out()
        self.assertIsNone(r.lw_sound_dodge_block_reason())

    def test_failed_real_skill_restores_sound_dodge(self):
        r = make_requiem(self.clock, skill_kind="real", in_long_cd=False)
        observed_reasons = []
        r.lw_click_skill_with_settlement.side_effect = lambda **_kwargs: (
            observed_reasons.append(r.lw_sound_dodge_block_reason()) or True
        )

        run_requiem_plan(r)

        self.assertEqual(
            observed_reasons,
            ["requiem real skill waiting for off-field switch"],
        )
        self.assertIsNone(r.lw_sound_dodge_block_reason())

    def test_free_skill_attacks_then_yields_without_a_scripted_dodge(self):
        r = make_requiem(self.clock, skill_kind="free")
        run_requiem_plan(r)
        r.engage_before_skill.assert_not_called()
        self.assertTrue(r.should_force_off_field())
        r.normal_attack.assert_called()
        r.task.send_key_down.assert_not_called()
        r._free_skill_break_a5.assert_not_called()
        r.free_skill_followup_attack.assert_not_called()

    # ---- 识别不到(None)→ 按真技能处理(切人)----
    def test_unknown_treated_as_real(self):
        r = make_requiem(self.clock, skill_kind=None)
        r.engage_attack_duration = mock.Mock(return_value=0.15)
        run_requiem_plan(r)
        r.engage_before_skill.assert_called_once_with(0.15)
        self.assertTrue(r.should_force_off_field(), "识别不到应按真技能切人")
        r.free_skill_followup_attack.assert_not_called()

    # ---- 一次放成功(进长CD)→ 直接 overlap ----
    def test_real_skill_first_try_long_cd_switches(self):
        r = make_requiem(self.clock, skill_kind="real", in_long_cd=True)
        run_requiem_plan(r)
        self.assertTrue(r.should_force_off_field(), "进长CD=放成功, 应 overlap 下场")
        r.lw_click_skill_with_settlement.assert_called_with(
            cooldown=r.REAL_SKILL_CD,
            max_duration=r.REAL_SKILL_RETRY_MAX_DURATION,
        )

    def test_real_skill_overlap_skips_field_time_fallback(self):
        r = make_requiem(self.clock, skill_kind="real", in_long_cd=True)
        r.is_dead = False
        r.has_intro = False
        planner = CombatPlanner(r.task)
        planner.reset([r])

        result = planner.perform_current_char(r)

        self.assertTrue(result.success)
        self.assertEqual(result.name, "Requiem_real_skill")
        r.continues_normal_attack.assert_not_called()

    def test_preconfirmed_real_skill_skips_followup_ultimate(self):
        r = make_requiem(self.clock)
        r.is_dead = False
        r.has_intro = False
        r.ultimate_available.return_value = True
        r.click_ultimate.return_value = True
        planner = CombatPlanner(r.task)
        planner.reset([r])

        planner.state.set_pending_entry_expectation(r, ExpectedEntry(slot=ActionSlot.SKILL))
        pre_entry = planner.perform_entry_lead_action(r)
        r.skill_available.return_value = False
        result = planner.perform_current_char(r)

        self.assertEqual(pre_entry.name, "Requiem_real_skill")
        self.assertEqual(result.name, "Requiem_real_skill")
        r.click_ultimate.assert_not_called()

    def test_preconfirmed_real_skill_skips_followup_axis(self):
        r = make_requiem(self.clock)
        r.is_dead = False
        r.has_intro = False
        planner = CombatPlanner(r.task)
        planner.reset([r])

        planner.state.set_pending_entry_expectation(r, ExpectedEntry(slot=ActionSlot.SKILL))
        pre_entry = planner.perform_entry_lead_action(r)
        r.skill_available.return_value = False
        result = planner.perform_current_char(r)

        self.assertEqual(pre_entry.name, "Requiem_real_skill")
        self.assertEqual(result.name, "Requiem_real_skill")
        r.idle_normal_attack.assert_not_called()

    # ---- 进的是短CD(被闪避打断的假成功)→ 不切, 修掉"短CD误当放成功" ----
    def test_real_skill_short_cd_does_not_switch(self):
        r = make_requiem(self.clock, skill_kind="real", in_long_cd=False)
        run_requiem_plan(r)
        self.assertFalse(r.should_force_off_field(), "短CD=被打断, 不该 overlap")
        r.lw_click_skill_with_settlement.assert_called_with(
            cooldown=r.REAL_SKILL_CD,
            max_duration=r.REAL_SKILL_RETRY_MAX_DURATION,
        )

    # ---- 没按出去，经公共 click_skill 恢复后进长CD → overlap ----
    def test_real_skill_common_recovery_lands_long_cd_switches(self):
        r = make_requiem(self.clock, skill_kind="real", in_long_cd=True)
        # 首次确认仍可用 = 没按出去 → _try_land 返回 False，复查公共恢复后的最终 CD。
        r._skill_still_available_after_input_mode_delay = mock.MagicMock(return_value=True)
        run_requiem_plan(r)
        self.assertTrue(r.should_force_off_field(), "settle 后进长CD应 overlap 下场")

    # ---- 没按出去，公共恢复后仍没进长CD → 不切, 下轮重试 ----
    def test_real_skill_common_recovery_fails_no_switch(self):
        r = make_requiem(self.clock, skill_kind="real", in_long_cd=False)
        r._skill_still_available_after_input_mode_delay = mock.MagicMock(return_value=True)
        run_requiem_plan(r)
        self.assertFalse(r.should_force_off_field(), "settle 后仍没进长CD, 不该 overlap")

    # ---- _real_skill_in_long_cd 轮询: CD数字滞后, 几帧后刷出长CD → 提前判成功 ----
    def test_real_skill_in_long_cd_polls_until_cd_appears(self):
        r = make_requiem(self.clock)
        del r._real_skill_in_long_cd  # 用真方法(make_requiem 默认 mock 掉了)
        r.normal_attack = mock.MagicMock()
        # 放招瞬间没数字/短CD, 第三帧才刷出 15 → 立即 True
        r.task.skill_ocr_raw = mock.MagicMock(side_effect=[None, 3.0, 15.0])
        r.task.next_frame = mock.MagicMock()
        self.assertTrue(r._real_skill_in_long_cd())

    # ---- _real_skill_in_long_cd 轮询: 窗口内始终只有短CD → 超时判失败 ----
    def test_real_skill_in_long_cd_times_out_when_never_long(self):
        r = make_requiem(self.clock)
        del r._real_skill_in_long_cd
        r.normal_attack = mock.MagicMock()
        r.task.skill_ocr_raw = mock.MagicMock(return_value=3.0)  # 始终短CD(被打断)
        r.task.next_frame = mock.MagicMock()
        self.assertFalse(r._real_skill_in_long_cd())
        self.assertGreater(r.normal_attack.call_count, 1, "轮询期间应持续平A, 不站着干等")

    # ---- 没读到数字(就绪/没放出)→ 判失败, 不会被锚点/就绪图标误导 ----
    def test_real_skill_in_long_cd_no_number_is_failure(self):
        r = make_requiem(self.clock)
        del r._real_skill_in_long_cd
        r.normal_attack = mock.MagicMock()
        r.task.skill_ocr_raw = mock.MagicMock(return_value=None)  # 全程没数字
        r.task.next_frame = mock.MagicMock()
        self.assertFalse(r._real_skill_in_long_cd())

    # ---- 没技能可放(图标没亮)→ 不放技能,走 idle ----
    def test_no_skill_when_unavailable(self):
        r = make_requiem(self.clock, skill_available=False)
        run_requiem_plan(r)
        r.click_skill.assert_not_called()
        r.idle_normal_attack.assert_called_once()

    # ---- is_real_skill_now:免费=False,真/None=True(None 按真处理)----
    def test_is_real_skill_now(self):
        r = make_requiem(self.clock)
        r.classify_skill_visual = mock.MagicMock(return_value="free")
        self.assertFalse(r.is_real_skill_now())
        r.classify_skill_visual = mock.MagicMock(return_value="real")
        self.assertTrue(r.is_real_skill_now())
        r.classify_skill_visual = mock.MagicMock(return_value=None)
        self.assertTrue(r.is_real_skill_now(), "识别不到按真技能处理")

    # ---- 起手平A至少出手一次,用 normal_attack(无守卫)----
    def test_engage_before_skill_attacks_at_least_once(self):
        r = make_requiem(self.clock)
        del r.engage_before_skill  # 用真方法
        r.sleep = mock.MagicMock(side_effect=lambda *a, **k: self.clock.advance(a[0] if a else 0))
        r.engage_before_skill(0.0)
        self.assertGreaterEqual(r.normal_attack.call_count, 1)
        r.normal_attack.reset_mock()
        r.engage_before_skill(0.25)
        self.assertGreaterEqual(r.normal_attack.call_count, 2)

    # ---- 起手平A时长可被自动战斗任务配置覆盖 ----
    def test_engage_attack_reads_task_config(self):
        r = make_requiem(self.clock)
        # get_task_by_class 默认 None → 走角色配置的代码默认值
        self.assertEqual(r.engage_attack_duration(), ENGAGE_DEFAULT)
        # 从"角色自定义配置"任务读: 配置该任务的 config
        jump_task = mock.MagicMock()
        jump_task.config = {ENGAGE_KEY: 0.45}
        r.task.get_task_by_class = mock.MagicMock(return_value=jump_task)
        self.assertEqual(r.engage_attack_duration(), 0.45)
        # 配置为 0 → 不起手平A,但真技能仍正常放出+切人
        jump_task.config = {ENGAGE_KEY: 0}
        run_requiem_plan(r)
        r.engage_before_skill.assert_not_called()
        self.assertTrue(r.should_force_off_field(), "真技能仍应切下场")
        jump_task.config = {ENGAGE_KEY: "abc"}
        self.assertEqual(r.engage_attack_duration(), ENGAGE_DEFAULT)

    # ---- 视觉模板:真/免费图标能分开(用提交进 assets 的模板自校验)----
    def test_template_conf_separates_real_and_free(self):
        import cv2
        real = cv2.imread(Requiem.SKILL_REAL_TEMPLATE_PATH)
        free = cv2.imread(Requiem.SKILL_FREE_TEMPLATE_PATH)
        self.assertIsNotNone(real, "缺少真技能图标模板")
        self.assertIsNotNone(free, "缺少免费技能图标模板")
        self.assertGreater(Requiem._template_conf(real, real),
                           Requiem._template_conf(real, free) + 0.2)
        self.assertGreater(Requiem._template_conf(free, free),
                           Requiem._template_conf(free, real) + 0.2)
        r = make_requiem(self.clock)
        self.assertEqual(
            r._decide_skill_kind(Requiem._template_conf(real, real),
                                 Requiem._template_conf(real, free)), "real")
        self.assertEqual(
            r._decide_skill_kind(Requiem._template_conf(free, real),
                                 Requiem._template_conf(free, free)), "free")

    # ---- 判定阈值:低置信/差距小 → None(按真技能处理)----
    def test_decide_skill_kind_thresholds(self):
        r = make_requiem(self.clock)
        self.assertEqual(r._decide_skill_kind(0.9, 0.5), "real")
        self.assertEqual(r._decide_skill_kind(0.5, 0.9), "free")
        self.assertIsNone(r._decide_skill_kind(0.2, 0.1), "都低于 min_conf → None")
        self.assertIsNone(r._decide_skill_kind(0.90, 0.88), "差距 < margin → None")


if __name__ == '__main__':
    unittest.main(verbosity=2)
