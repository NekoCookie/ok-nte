"""[lw] 排球周赛接入日常: 开始日、都市活力 0/700 跳过、日常里实际用的配置。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import Box

from src.lw.daily_routine_ext import DailyRoutineExtMixin
from src.lw.volleyball_daily import CONF_START_DAY, parse_vitality
from src.tasks.daily.DailyRoutineTask import DAILY_ROUTINE_ENTRIES, DailyRoutineTask
from src.tasks.onetime.VolleyballTask import VolleyballTask

SUNDAY, MONDAY, THURSDAY = "2026-12-27", "2026-12-28", "2026-12-31"


class DailyHarness(VolleyballTask):
    def __init__(self, vitality="0/700", start_day="周一"):
        self.config = {self.CONF_MODE: self.MODE_WEEKLY, self.CONF_WEEKLY_THEN_EXP: False}
        if start_day is not None:
            self.config[CONF_START_DAY] = start_day
        self.info_set = Mock()
        self.log_info = Mock()
        self.log_warning = Mock()
        self.ensure_main = Mock()
        self.open_map = Mock()
        self.lw_enter_weekly = Mock()
        self.lw_enter_exp = Mock()
        self.auto_play = Mock(return_value=True)
        self.reset_match_state = Mock()
        self.ocr = Mock(return_value=[Box(0, 0, 10, 10, name=vitality)] if vitality else [])

    frame = None

    def box_of_screen(self, *roi, **_kwargs):
        return roi

    def wait_until(self, condition, **_kwargs):
        return condition()


class TestVolleyballDaily(unittest.TestCase):
    def setUp(self):
        self.day = self.enterContext(patch("src.lw.volleyball_daily.game_day", return_value=MONDAY))

    def test_vitality_text(self):
        for text, expected in {
            "0/700": 0,
            "0 / 700": 0,
            "700/700": 700,
            "35/700": 35,
            "01700": 0,
            "0|700": 0,
            "": None,
            "700": None,
            "0700": None,
            "/700": None,
            "236/320": None,
            "999/700": None,
        }.items():
            with self.subTest(text=text):
                self.assertEqual(parse_vitality(text), expected)

    def test_used_up_vitality_skips_the_day_with_a_reason(self):
        task = DailyHarness("0/700")
        self.assertIsNone(task.do_run())
        self.assertIn("0/700", task.lw_daily_skip_reason)
        task.lw_enter_weekly.assert_not_called()
        self.assertEqual(task.ensure_main.call_count, 2)  # the map is closed again

    def test_remaining_or_unreadable_vitality_plays(self):
        for text in ("700/700", "120/700", ""):
            with self.subTest(text=text):
                task = DailyHarness(text)
                self.assertTrue(task.do_run())
                self.assertIsNone(task.lw_daily_skip_reason)
                task.lw_enter_weekly.assert_called_once_with()

    def test_days_before_the_start_day_skip_without_opening_the_map(self):
        for day, plays in ((MONDAY, False), (THURSDAY, True), (SUNDAY, True)):
            with self.subTest(day=day):
                self.day.return_value = day
                task = DailyHarness("700/700", start_day="周四")
                self.assertEqual(bool(task.do_run()), plays)
                self.assertEqual(task.open_map.called, plays)

    def test_standalone_task_never_checks(self):
        task = DailyHarness("0/700", start_day=None)
        self.assertTrue(task.do_run())
        task.open_map.assert_not_called()

    def test_routine_shows_only_the_start_day(self):
        entry = next(e for e in DAILY_ROUTINE_ENTRIES if e.task_class is VolleyballTask)
        schema = DailyRoutineTask.daily_task_schema(
            SimpleNamespace(entries_by_id=DailyRoutineTask.entries_by_id), entry.task_id, None
        )
        self.assertEqual(list(schema.default_config), [CONF_START_DAY])
        self.assertFalse(entry.enabled_by_default)

    def test_routine_keeps_play_settings_but_forces_a_weekly_run_that_ends(self):
        task = DailyHarness()
        task.config = {
            task.CONF_MODE: task.MODE_EXP,
            task.CONF_WEEKLY_THEN_EXP: True,
            task.CONF_SERVE_DELAY: 2.7,
        }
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
