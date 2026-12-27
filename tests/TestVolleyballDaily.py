"""[lw] 排球接入日常: 先刷经验到 0, 没输再打周赛 (用户 2026-12-28 定的规则)。"""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import Box, CannotFindException

from src.lw import volleyball_daily as vd
from src.lw.daily_routine_ext import DailyRoutineExtMixin
from src.lw.volleyball_daily import CONF_START_DAY, CityFun, ExpSegment, parse_city_fun
from src.lw.volleyball_exp import ExpPage, ExpScreen
from src.tasks.daily.DailyRoutineTask import DAILY_ROUTINE_ENTRIES, DailyRoutineTask
from src.tasks.onetime.VolleyballTask import VolleyballTask

SUNDAY, MONDAY, WEDNESDAY, THURSDAY = "2026-12-27", "2026-12-28", "2026-12-30", "2026-12-31"
LIMIT = 1_150_000


class Daily(VolleyballTask):
    """The court and the 都市闲趣 page simulated; the daily rules and result handling are real."""

    def __init__(self, incentive=0, vitality=700, start_day="周一", cost=24):
        self.config = {self.CONF_MODE: self.MODE_WEEKLY, self.CONF_WEEKLY_THEN_EXP: False}
        if start_day:
            self.config[CONF_START_DAY] = start_day
        self.incentive, self.vitality, self.cost = incentive, vitality, cost
        self.results = []  # upcoming exp results; wins once used up
        self.weekly_result, self.placing = "获得冠军", None
        self.exp_matches = self.weeklies = self.leaves = 0
        self.info = {}
        self.log_info = Mock()
        self.log_warning = Mock()
        self.reset_match_state = Mock()
        self.lw_reset_weekly_flow = Mock()
        self.lw_enter_exp = Mock(return_value=True)
        self.after_batch = None

    def info_set(self, key, value):
        self.info[key] = value

    def lw_read_city_fun(self):
        return CityFun(self.incentive, LIMIT, self.vitality, 700), "acc"

    def lw_enter_weekly(self):
        self.weeklies += 1
        return True

    def lw_weekly_result(self):
        return self.weekly_result

    def _lw_leave_exp_court(self, won):
        self.leaves += 1

    def auto_play(self):
        if self._lw_exp_segment is None:
            self._lw_weekly_placing = self.placing
            return
        while not self.lw_daily_exp_finished():
            self._match_result_recorded = False
            self.exp_matches += 1
            self.vitality = max(0, self.vitality - self.cost)
            self.lw_daily_exp_result(self.results.pop(0) if self.results else True)
        if self.after_batch:
            self.after_batch()


class TestDailyRules(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(vd, "WEEKLY_RECORD_PATH", os.path.join(folder, "r.json")))
        self.day = self.enterContext(patch.object(vd, "game_day", return_value=MONDAY))

    def reason(self, task):
        return task.info[task.INFO_DAILY_FAILURE_REASON]

    def test_exp_is_farmed_to_zero_then_the_weekly_is_won_once_a_week(self):
        task = Daily()
        self.assertTrue(task.do_run())
        self.assertEqual((task.vitality, task.weeklies), (0, 1))
        self.assertLessEqual(task.exp_matches, 32)
        self.assertEqual(task.leaves, task.lw_enter_exp.call_count)

        self.day.return_value = WEDNESDAY
        again = Daily(incentive=950_000, vitality=0)
        self.assertIsNone(again.do_run())
        self.assertIn("本周周赛已打过", again.lw_daily_skip_reason)
        self.assertEqual((again.weeklies, again.exp_matches), (0, 0))

        self.day.return_value = "2027-01-04"
        next_week = Daily(incentive=950_000)
        self.assertTrue(next_week.do_run())
        self.assertEqual(next_week.weeklies, 1)

    def test_both_done_skips(self):
        task = Daily(incentive=LIMIT, vitality=0)
        self.assertIsNone(task.do_run())
        self.assertIn("大亨激励已满", task.lw_daily_skip_reason)
        self.assertEqual((task.weeklies, task.exp_matches), (0, 0))

    def test_full_incentive_still_farms_exp_and_a_loss_does_not_matter(self):
        task = Daily(incentive=LIMIT)
        task.results = [False]
        self.assertTrue(task.do_run())
        self.assertEqual((task.vitality, task.weeklies), (0, 0))

    def test_one_exp_loss_finishes_exp_but_blocks_the_weekly(self):
        task = Daily()
        task.results = [True, False]
        self.assertIs(task.do_run(), False)
        self.assertEqual((task.vitality, task.weeklies), (0, 0))
        self.assertIn("输了 1 把", self.reason(task))

    def test_trial_before_the_weekly_when_no_exp_is_left(self):
        for results, plays, matches in (
            ([], True, 3),
            ([None, True, True, True], True, 4),
            ([True, False], False, 2),
            ([None] * 6, False, 6),
        ):
            with self.subTest(results=results):
                self.day.return_value = MONDAY
                if os.path.exists(vd.WEEKLY_RECORD_PATH):
                    os.remove(vd.WEEKLY_RECORD_PATH)
                task = Daily(vitality=0)
                task.results = list(results)
                self.assertIs(task.do_run(), plays)
                self.assertEqual((task.weeklies, task.exp_matches), (int(plays), matches))

    def test_lost_weekly_fails_with_the_placing_and_is_not_replayed(self):
        task = Daily()
        task.weekly_result, task.placing = "未夺冠", "止步四强"
        self.assertIs(task.do_run(), False)
        self.assertIn("止步四强", self.reason(task))
        again = Daily(vitality=0)
        self.assertIsNone(again.do_run())
        self.assertEqual(again.weeklies, 0)

    def test_weekly_records_are_per_account(self):
        vd.save_weekly_result("other", MONDAY, "获得冠军")
        self.assertIsNone(vd.load_weekly_result("acc"))
        self.assertEqual(vd.load_weekly_result("other"), "获得冠军")

    def test_unchanged_vitality_stops_with_an_error(self):
        task = Daily(cost=0)
        with self.assertRaises(RuntimeError):
            task.do_run()
        self.assertEqual((task.weeklies, task.lw_enter_exp.call_count), (0, 1))

    def test_week_change_while_farming_stops_without_a_second_round(self):
        self.day.return_value = SUNDAY
        task = Daily()

        def refresh():
            self.day.return_value = MONDAY
            task.vitality = 700

        task.after_batch = refresh
        self.assertTrue(task.do_run())
        self.assertEqual((task.lw_enter_exp.call_count, task.weeklies), (1, 0))

    def test_start_day(self):
        for day, runs in ((MONDAY, False), (THURSDAY, True), (SUNDAY, True)):
            with self.subTest(day=day):
                self.day.return_value = day
                task = Daily(incentive=LIMIT, start_day="周四")
                self.assertEqual(bool(task.do_run()), runs)
                self.assertEqual(task.exp_matches > 0, runs)


class TestExpCourt(unittest.TestCase):
    def test_result_page_restarts_until_the_segment_is_done_then_leaves(self):
        task = Daily()
        task._lw_mode_override = task.MODE_EXP
        task._lw_exp_segment = ExpSegment(2)
        task.get_match_end_button = Mock(return_value="restart")
        task.lw_read_match_outcome = Mock(return_value=True)
        task.handle_match_result = Mock()
        task._match_result_recorded = False
        self.assertTrue(task.handle_match_end())
        task.handle_match_result.assert_called_once()
        self.assertFalse(task.lw_daily_exp_finished())
        self.assertTrue(task.handle_match_end())
        task.handle_match_result.assert_called_once()
        self.assertTrue(task.lw_daily_exp_finished())

    def test_stuck_result_page_counts_once_and_ends_in_an_error(self):
        task = Daily()
        task._lw_exp_segment = segment = ExpSegment(30)
        task._match_result_recorded = False
        task.lw_daily_exp_result(True)
        task._match_result_recorded = True
        with self.assertRaises(RuntimeError):
            for _ in range(segment.MAX_REPEATED_RESULTS + 1):
                task.lw_daily_exp_result(True)
        self.assertEqual(segment.matches, 1)

    def test_standalone_exp_farming_never_leaves(self):
        task = Daily(start_day=None)
        self.assertFalse(task.lw_is_daily_run())
        self.assertFalse(task.lw_daily_exp_result(True))
        self.assertFalse(task.lw_daily_exp_finished())
        task.lw_check_daily_exp_stall()

    def test_stall_ignores_pauses_and_restarts_after_a_match_frame(self):
        segment = ExpSegment(1)
        self.assertFalse(segment.stalled(0, None))
        self.assertFalse(segment.stalled(1, 1))
        self.assertFalse(segment.stalled(1000, 1))  # paused
        self.assertFalse(segment.stalled(1001, 1001))
        self.assertTrue(any(segment.stalled(1001 + i, 1001) for i in range(1, 125)))

    def test_leaving_clicks_leave_or_escapes_from_the_level_page(self):
        task = Daily()
        in_team = iter([False, False, True])
        task.is_in_team = lambda: next(in_team)
        task.box_of_screen = lambda *roi, **_k: roi
        leave = Box(100, 1280, 80, 40, name="离开")
        texts = iter([[leave], []])
        task.ocr = lambda **_k: next(texts)
        task.click_match_end_button = Mock()
        task.lw_read_exp_screen = Mock(return_value=ExpScreen(ExpPage.LEVEL))
        task.send_key = Mock()
        task.sleep = Mock()
        task.ensure_main = Mock()
        task.wait_until = lambda condition, **_k: any(condition() for _ in range(3))
        VolleyballTask._lw_leave_exp_court(task, True)
        task.click_match_end_button.assert_called_once_with(leave, True)
        task.send_key.assert_called_once_with("esc", interval=2)
        task.ensure_main.assert_called_once()


class TestCityFunPage(unittest.TestCase):
    def test_parse(self):
        full = parse_city_fun("大亨计划激励金1,150,000/1,150,000", "0/700")
        self.assertEqual(full, CityFun(LIMIT, LIMIT, 0, 700))
        self.assertTrue(full.incentive_full)
        raised = parse_city_fun("950,000 / 1,300,000", "35|900")
        self.assertEqual(raised, CityFun(950_000, 1_300_000, 35, 900))
        self.assertFalse(raised.incentive_full)
        for texts in (("", "0/700"), ("1,150,000", "0/700"), ("0/1,150,000", "700"), ("0/0", "0/700")):
            with self.subTest(texts=texts):
                self.assertIsNone(parse_city_fun(*texts))

    def page(self, vitality_texts):
        task = Daily()
        texts = {
            task.CITY_FUN_TITLE_ROI: ["都市闲趣"],
            task.CITY_FUN_INCENTIVE_ROI: ["大亨计划激励金", "1,150,000/1,150,000"],
            task.CITY_FUN_UID_ROI: ["UID: 123456789012"],
        }
        frames = iter(vitality_texts)

        def ocr(box):
            names = [next(frames, "")] if box == task.CITY_FUN_VITALITY_ROI else texts[box]
            return [Box(i, 0, 1, 1, name=name) for i, name in enumerate(names)]

        task.ocr = ocr
        task.box_of_screen = lambda *roi, **_k: roi
        task.pos = SimpleNamespace(panels=SimpleNamespace(f5=SimpleNamespace(hobbies=(0.5, 0.5))))
        task.openF5panel = Mock()
        task.operate_click = Mock()
        task.ensure_main = Mock()
        task.retry_on_action = lambda action, _reset: action()
        task.wait_until = lambda condition, **_k: next(
            (found for _ in range(5) if (found := condition())), None
        )
        return task

    def test_a_number_counts_only_after_two_equal_reads(self):
        task = self.page(["300/700", "35/700", "35/700"])
        status, account = VolleyballTask.lw_read_city_fun(task)
        self.assertEqual((status.vitality, account), (35, "123456789012"))
        task.ensure_main.assert_called_once()

    def test_unreadable_page_fails(self):
        with (
            patch.object(Daily, "frame", None, create=True),
            self.assertRaises(CannotFindException),
        ):
            VolleyballTask.lw_read_city_fun(self.page([]))


class TestRoutineConfig(unittest.TestCase):
    def test_routine_shows_only_the_start_day(self):
        entry = next(e for e in DAILY_ROUTINE_ENTRIES if e.task_class is VolleyballTask)
        schema = DailyRoutineTask.daily_task_schema(
            SimpleNamespace(entries_by_id=DailyRoutineTask.entries_by_id), entry.task_id, None
        )
        self.assertEqual(list(schema.default_config), [CONF_START_DAY])
        self.assertFalse(entry.enabled_by_default)

    def test_routine_keeps_the_tasks_own_play_settings(self):
        task = Daily(start_day=None)
        task.config = {task.CONF_MODE: task.MODE_EXP, task.CONF_SERVE_DELAY: 2.7}
        own = dict(task.config)
        merged = DailyRoutineExtMixin.lw_merge_task_config(task, {CONF_START_DAY: "周三"})
        self.assertEqual(
            merged,
            {
                task.CONF_MODE: task.MODE_WEEKLY,
                task.CONF_WEEKLY_THEN_EXP: False,
                task.CONF_SERVE_DELAY: 2.7,
                CONF_START_DAY: "周三",
            },
        )
        self.assertEqual(task.config, own)
        daily = {"x": 1}
        self.assertIs(DailyRoutineExtMixin.lw_merge_task_config(SimpleNamespace(), daily), daily)


if __name__ == "__main__":
    unittest.main()
