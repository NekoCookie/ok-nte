"""[lw] 轨外之境接入日常: 只看第二条线, 满了跳过, 打完满了才算成功 (用户 2026-12-28)。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.lw import abyss_ext as ax
from src.lw.abyss_daily import CONFIRM_RE, QUIT_RE
from src.lw.daily_routine_ext import DailyRoutineExtMixin
from src.tasks.AbyssTask import AbyssTask
from src.tasks.daily.DailyRoutineTask import DAILY_ROUTINE_ENTRIES, DailyRoutineTask


def routes(*seals):
    return [ax.AbyssRoute(done, total, f"go{i}") for i, (done, total) in enumerate(seals)]


class DailyAbyss(AbyssTask):
    def __init__(self, *reads):
        self.config = {self.CONF_COMBAT_WAIT: 4.0}
        self.info = {}
        self.abyss_open_route_list = Mock(side_effect=[(r, 0) for r in reads])
        self.abyss_run = Mock()
        for name in ("ensure_main", "log_info", "log_warning", "log_error", "screenshot"):
            setattr(self, name, Mock())
        self._abyss_quit_step = Mock(return_value=True)
        self.wait_until = lambda condition, **_k: condition()

    def info_set(self, key, value):
        self.info[key] = value


class TestAbyssDaily(unittest.TestCase):
    def test_full_second_route_skips_without_entering(self):
        # The first route being unfinished does not matter.
        task = DailyAbyss(routes((27, 30), (36, 36)))
        self.assertIsNone(task.do_run())
        self.assertIn("36/36", task.lw_daily_skip_reason)
        task.abyss_run.assert_not_called()

    def test_success_only_when_the_second_route_is_full_afterwards(self):
        for after, expected in (((36, 36), True), ((35, 36), False)):
            with self.subTest(after=after):
                task = DailyAbyss(routes((30, 30), (33, 36)), routes((30, 30), after))
                self.assertIs(task.do_run(), expected)
                task.abyss_run.assert_called_once()
                self.assertEqual(task.INFO_DAILY_FAILURE_REASON in task.info, not expected)
                self.assertFalse(task._abyss_special_route_only)

    def test_a_missing_second_route_is_an_error_not_a_skip(self):
        task = DailyAbyss(routes((30, 30)))
        with self.assertRaises(ax.AbyssAbort):
            task.do_run()
        task.abyss_run.assert_not_called()

    def test_abort_leaves_the_stage_and_reports_the_reason(self):
        task = DailyAbyss(routes((30, 30), (33, 36)))
        task.abyss_run.side_effect = ax.AbyssAbort("同一半场已重启 3 次仍未完成")
        self.assertIs(task.do_run(), False)
        task._abyss_quit_step.assert_called_once()
        self.assertIn("重启 3 次", task.info[task.INFO_DAILY_FAILURE_REASON])

    def test_unexpected_error_also_leaves_the_stage(self):
        task = DailyAbyss(routes((30, 30), (33, 36)))
        task.abyss_run.side_effect = ValueError("x")
        task.ensure_main.side_effect = RuntimeError("no main")  # must not hide the cause
        with self.assertRaises(ValueError):
            task.do_run()
        task._abyss_quit_step.assert_called_once()

    def test_open_route_in_the_daily_goes_to_the_second_line_only(self):
        for special_only, expected in ((True, "go1"), (False, "go0")):
            with self.subTest(special_only=special_only):
                task = DailyAbyss(routes((27, 30), (33, 36)))
                task._abyss_special_route_only = special_only
                task.operate_click = Mock()
                task.abyss_open_route()
                task.operate_click.assert_called_once_with(expected)

    def test_routine_entry_uses_the_tasks_own_settings(self):
        entry = next(e for e in DAILY_ROUTINE_ENTRIES if e.task_class is AbyssTask)
        self.assertFalse(entry.enabled_by_default)
        schema = DailyRoutineTask.daily_task_schema(
            SimpleNamespace(entries_by_id=DailyRoutineTask.entries_by_id), entry.task_id, None
        )
        self.assertEqual(schema.default_config, {})
        task = DailyAbyss()
        self.assertEqual(DailyRoutineExtMixin.lw_merge_task_config(task, {}), task.config)


class TestAbyssQuit(unittest.TestCase):
    def step(self, in_team=False, hud=None, cards=(), shown=None, failure=False):
        task = object.__new__(AbyssTask)
        task.is_in_team = Mock(return_value=in_team)
        task.abyss_read_hud = Mock(return_value=hud)
        task.abyss_read_station_cards = Mock(return_value=list(cards))
        task.abyss_handle_record_prompt = Mock(return_value=False)
        task.abyss_failure_visible = Mock(return_value=failure)
        task._abyss_ocr = lambda _roi, match=None, frame=None: ["hit"] if match is shown else []
        task._abyss_menu_icon_point = Mock(return_value=(0.76, 0.45))
        task._abyss_click_text = Mock()
        task.operate_click = Mock()
        task.send_key = Mock()
        return task, task._abyss_quit_step()

    def test_steps(self):
        hud = ax.AbyssHud(12, ax.HALF_UPPER, (1, 1))
        task, out = self.step(in_team=True, hud=hud)
        self.assertFalse(out)
        self.assertEqual(task.send_key.call_args.args, ("esc",))

        task, out = self.step(shown=QUIT_RE)
        self.assertFalse(out)
        self.assertEqual(task.operate_click.call_args.args, (0.76, 0.45))

        task, out = self.step(shown=CONFIRM_RE)
        self.assertFalse(out)
        self.assertEqual(task.operate_click.call_args.args, ("hit",))

        self.assertTrue(self.step(in_team=True)[1])
        self.assertTrue(self.step(cards=["card"])[1])


if __name__ == "__main__":
    unittest.main()
