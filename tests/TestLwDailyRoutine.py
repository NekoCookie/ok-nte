"""[lw] Daily-routine retry, per-account summaries, failure reasons and isolation."""

import inspect
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import TaskDisabledException, WaitFailedException
from ok.task.exceptions import CannotFindException

from src.lw.daily_routine_ext import CONF_ACCOUNT_CYCLE, DailyRoutineAccountResult, status_lists
from src.lw.daily_routine_ui_ext import DailyRoutineTabExtMixin
from src.tasks.daily.DailyRoutineTask import DailyRoutineTask, _RoutineStatus


class LwTestDailyRoutineStart(unittest.TestCase):
    def test_retry_button_prepares_the_failed_account_plan_then_starts_the_routine(self):
        tab = SimpleNamespace(
            task=Mock(),
            retry_button=Mock(),
            _routine_is_active=Mock(return_value=False),
            _refresh_state=Mock(),
        )
        tab.task.lw_prepare_retry_failed_items.return_value = True

        with patch("src.lw.daily_routine_ui_ext.start_task") as start:
            DailyRoutineTabExtMixin.lw_retry_failed_items(tab)

        tab.task.lw_prepare_retry_failed_items.assert_called_once_with()
        start.assert_called_once_with(tab.task, tab)
        tab.retry_button.setEnabled.assert_called_once_with(False)

        tab.task.lw_prepare_retry_failed_items.return_value = False
        with patch("src.lw.daily_routine_ui_ext.start_task") as start:
            DailyRoutineTabExtMixin.lw_retry_failed_items(tab)
        start.assert_not_called()

    def test_daily_routine_keeps_exception_for_lw_failure_recording(self):
        task = object.__new__(DailyRoutineTask)
        task.task_status = {"coffee": _RoutineStatus.PENDING}
        task.task_failure_details = {}
        for name in ("log_info", "log_error", "screenshot", "info_set", "ensure_main"):
            setattr(task, name, Mock())
        task.lw_show_routine_progress = Mock()
        task.lw_is_retrying_task = Mock(return_value=False)
        task.lw_record_task_failure = Mock()
        task.lw_capture_routine_failure = Mock()
        task._active_task_context = lambda *_args: nullcontext()
        child = Mock(info={}, lw_daily_skip_reason=None)
        child.do_run.side_effect = RuntimeError("boom")

        task._execute_routine_item("coffee", child)

        self.assertEqual(task.task_status["coffee"], _RoutineStatus.FAILED)
        failure = task.lw_record_task_failure.call_args.args
        self.assertEqual(failure[0], "coffee")
        self.assertIsInstance(failure[2], RuntimeError)

    def test_daily_routine_records_a_separate_summary_for_each_account(self):
        task = object.__new__(DailyRoutineTask)
        task._task_display_name = lambda task_id: {"coffee": "一咖舍", "gift": "羁遇赠礼"}[task_id]
        task.info_set = Mock()
        task.log_info = Mock()
        task.task_status = {"coffee": _RoutineStatus.SUCCESS, "gift": _RoutineStatus.FAILED}
        task.task_failure_details = {"gift": ["gift_a: 未找到目标"]}
        task.account_results = []
        task._recorded_status_id = None

        task.lw_record_current_routine_result("账号 A")
        task.task_status = {"coffee": _RoutineStatus.SKIPPED}
        task.task_failure_details = {}
        task.lw_record_current_routine_result("账号 B")
        task.lw_finish_daily_run()

        self.assertEqual(len(task.account_results), 2)
        self.assertEqual(task.account_results[0].account_name, "账号 A")
        self.assertEqual(task.account_results[0].failed, ("gift",))
        failed_summary = next(call.args[1] for call in task.info_set.call_args_list if call.args[0] == "failed")
        self.assertIn("账号 A", failed_summary)
        self.assertIn("gift_a: 未找到目标", failed_summary)
        self.assertIn("账号 B", failed_summary)

    def test_daily_routine_failure_details_text_lists_account_task_and_reason(self):
        task = object.__new__(DailyRoutineTask)
        task._task_display_name = lambda task_id: {"gift": "羁遇赠礼"}[task_id]
        task.account_results = [
            DailyRoutineAccountResult(
                "账号 A",
                "1001",
                (),
                ("gift",),
                (),
                (("gift", ("gift_a: 未找到目标", "TimeoutError: 等待超时")),),
            )
        ]

        details = task.lw_failure_details_text()

        self.assertEqual(
            details.splitlines(),
            ["账号: 账号 A", "羁遇赠礼: gift_a: 未找到目标; TimeoutError: 等待超时"],
        )

    def test_failure_without_details_uses_the_child_warning(self):
        task = object.__new__(DailyRoutineTask)
        task.task_failure_details = {}
        child = SimpleNamespace(info={"Warning": "体力不足，退出异象追猎任务"})

        task.lw_record_task_failure("daily_anomaly_hunter", child)

        self.assertEqual(
            task.task_failure_details["daily_anomaly_hunter"], ["体力不足，退出异象追猎任务"]
        )

    def test_failure_reason_prefers_error_then_warning_then_labeled_log(self):
        cases = [
            ({"Error": "e", "Warning": "w", "Log": "l"}, ["e"]),
            ({"Warning": "w", "Log": "l"}, ["w"]),
            ({"Log": "l"}, ["最后日志: l"]),
        ]
        for info, expected in cases:
            with self.subTest(info=info):
                task = object.__new__(DailyRoutineTask)
                task.task_failure_details = {}

                task.lw_record_task_failure("coffee", SimpleNamespace(info=dict(info)))

                self.assertEqual(task.task_failure_details["coffee"], expected)

    def test_bare_wait_failure_reads_as_one_plain_reason_with_step(self):
        task = object.__new__(DailyRoutineTask)
        task.task_failure_details = {}

        def find_traval_button():
            return None

        def wait_until(condition, time_out=0):
            # Stand-in for the ok wait chain: raises with no message on timeout.
            raise WaitFailedException()

        try:
            wait_until(find_traval_button, time_out=10)
        except WaitFailedException as error:
            caught = error
        child = SimpleNamespace(info={"Log": "正在选择第 3 个异象追猎目标并前往传送"})

        task.lw_record_task_failure("daily_anomaly_hunter", child, caught)

        self.assertEqual(
            task.task_failure_details["daily_anomaly_hunter"],
            ["10秒内没等到传送按钮，当时在: 正在选择第 3 个异象追猎目标并前往传送"],
        )

    def test_bare_wait_failure_on_unnamed_condition_says_timeout(self):
        task = object.__new__(DailyRoutineTask)
        task.task_failure_details = {}

        def wait_until(condition, time_out=0):
            raise WaitFailedException()

        try:
            wait_until(lambda: False, time_out=20)
        except WaitFailedException as error:
            caught = error

        task.lw_record_task_failure("coffee", SimpleNamespace(info={}), caught)

        self.assertEqual(task.task_failure_details["coffee"], ["等待超时(20秒)"])

    def test_bare_error_prefers_child_error_over_last_log(self):
        task = object.__new__(DailyRoutineTask)
        task.task_failure_details = {}
        child = SimpleNamespace(info={"Error": "主界面检测失败", "Log": "l"})

        task.lw_record_task_failure("coffee", child, RuntimeError())

        self.assertEqual(
            task.task_failure_details["coffee"], ["程序异常(RuntimeError)，当时在: 主界面检测失败"]
        )

    def test_failure_capture_ignores_messages_from_an_earlier_run(self):
        task = object.__new__(DailyRoutineTask)
        task.task_failure_details = {}
        child = SimpleNamespace(info={"Warning": "old warning", "Log": "old log"})

        task.lw_begin_task_failure_capture(child, "coffee")
        task.lw_record_task_failure("coffee", child)

        self.assertNotIn("coffee", task.task_failure_details)

    def test_daily_routine_retry_runs_only_failed_task_ids(self):
        task = object.__new__(DailyRoutineTask)
        task.scene = Mock()
        task.normalize_items = Mock(
            return_value=[
                {"id": "daily_claim", "enabled": True},
                {"id": "coffee", "enabled": True},
                {"id": "gift", "enabled": True},
            ]
        )
        task.log_info = Mock()
        task.log_warning = Mock()
        task.log_error = Mock()
        task.screenshot = Mock()
        task.info_set = Mock()
        task.ensure_main = Mock()
        task.task_status = {}
        task.single_task_request = None
        task.log_bot_info = Mock()
        task.is_chinese = Mock(return_value=True)
        task._active_routine_task = None
        task.sleep_check_interval = 1
        task.config = {}
        task.routine_task_configs = {}
        task.task_failure_details = {}
        task._active_retry_task_ids = frozenset({"coffee"})
        child = Mock(name="一咖舍", enabled=False, running=False)
        child.info = {}
        child.lw_daily_skip_reason = None
        child.sleep_check_interval = 1
        child.config = {}
        child.default_config = {}
        child.config_description = {}
        child.config_type = {}
        child.do_run.return_value = True
        task.task_for_id = Mock(return_value=child)

        result = task.do_run()

        self.assertTrue(result)
        self.assertEqual(task.task_status, {"coffee": _RoutineStatus.SUCCESS})
        child.do_run.assert_called_once_with()

    def test_daily_retry_does_not_extend_the_ru_do_run_signature(self):
        self.assertEqual(list(inspect.signature(DailyRoutineTask.do_run).parameters), ["self"])

    def test_retry_run_uses_the_account_retry_plan_without_starting_account_cycle(self):
        task = object.__new__(DailyRoutineTask)
        task.lw_begin_daily_run = Mock()
        retry_plan = (Mock(),)
        return_account = Mock()
        task.lw_take_retry_plan = Mock(return_value=(retry_plan, return_account))
        task.lw_run_retry_plan = Mock()
        task.lw_daily_account_cycle = Mock()
        task.lw_finish_daily_run = Mock()

        task.lw_run_daily()

        task.lw_run_retry_plan.assert_called_once_with(retry_plan, return_account)
        task.lw_daily_account_cycle.assert_not_called()

    def test_retry_plan_includes_failures_from_both_accounts_and_returns_to_first(self):
        first = DailyRoutineAccountResult(
            "账号 1", "1001", (), ("coffee",), (), ()
        )
        second = DailyRoutineAccountResult(
            "账号 2", "1002", (), ("gift",), (), ()
        )
        task = object.__new__(DailyRoutineTask)
        task.account_results = [first, second]
        task._retry_plan = ()
        task._retry_return_account = None
        task._retry_home_account = None

        self.assertTrue(task.lw_prepare_retry_failed_items())
        self.assertEqual(task._retry_plan, (first, second))
        self.assertIs(task._retry_return_account, first)

    def test_repeated_retry_keeps_the_original_first_account_as_return_target(self):
        first = DailyRoutineAccountResult("账号 1", "1001", (), (), (), ())
        second = DailyRoutineAccountResult("账号 2", "1002", (), ("gift",), (), ())
        task = object.__new__(DailyRoutineTask)
        task.account_results = [second]
        task._retry_home_account = first
        task._retry_plan = ()
        task._retry_return_account = None
        task._current_daily_account_uid = "1001"
        task.do_run = Mock()
        task.lw_record_current_routine_result = Mock()

        self.assertTrue(task.lw_prepare_retry_failed_items())
        with patch(
            "src.tasks.SwitchAccountTask.switch_account",
            side_effect=[("1002", "1001"), ("1001", "1002")],
        ) as switch_account:
            task.lw_run_retry_plan(task._retry_plan, task._retry_return_account)

        self.assertEqual(
            [call.args for call in switch_account.call_args_list],
            [(task, "1002"), (task, "1001")],
        )

    def test_multi_account_retry_requires_identified_account_ids(self):
        first = DailyRoutineAccountResult(
            "账号 1", None, (), ("coffee",), (), ()
        )
        second = DailyRoutineAccountResult(
            "账号 2", "1002", (), ("gift",), (), ()
        )
        task = object.__new__(DailyRoutineTask)
        task.account_results = [first, second]
        task._retry_plan = ()
        task._retry_return_account = None

        self.assertFalse(task.lw_can_retry_failed_items())
        self.assertFalse(task.lw_prepare_retry_failed_items())
        self.assertEqual(task._retry_plan, ())

    def test_retry_plan_runs_each_failed_account_then_returns_to_first(self):
        first = DailyRoutineAccountResult(
            "账号 1", "1001", (), ("coffee",), (), ()
        )
        second = DailyRoutineAccountResult(
            "账号 2", "1002", (), ("gift",), (), ()
        )
        task = object.__new__(DailyRoutineTask)
        task._current_daily_account_uid = "1002"
        task.do_run = Mock()
        task.lw_record_current_routine_result = Mock()

        with patch(
            "src.tasks.SwitchAccountTask.switch_account",
            side_effect=[("1001", "1002"), ("1002", "1001"), ("1001", "1002")],
        ) as switch_account:
            task.lw_run_retry_plan((first, second), first)

        self.assertEqual(
            [call.args for call in switch_account.call_args_list],
            [(task, "1001"), (task, "1002"), (task, "1001")],
        )
        self.assertEqual(task.do_run.call_count, 2)
        self.assertEqual(
            [call.args for call in task.lw_record_current_routine_result.call_args_list],
            [("账号 1", "1001"), ("账号 2", "1002")],
        )

    def test_account_cycle_records_second_account_when_run_raises(self):
        task = object.__new__(DailyRoutineTask)
        task.config = {CONF_ACCOUNT_CYCLE: True}
        task.log_info = Mock()
        task.account_results = []
        task.task_failure_details = {}
        task._recorded_status_id = None
        task.task_status = {"daily_claim": _RoutineStatus.SUCCESS}
        task._current_daily_account_uid = "1001"

        def fail_second_run():
            task.task_status = {"daily_anomaly": _RoutineStatus.FAILED}
            raise RuntimeError("second account failed")

        task.do_run = Mock(side_effect=fail_second_run)

        with patch(
            "src.tasks.SwitchAccountTask.switch_account",
            return_value=("1002", "1001"),
        ):
            with self.assertRaisesRegex(RuntimeError, "second account failed"):
                task.lw_daily_account_cycle()

        self.assertEqual(
            [(result.account_name, result.account_uid, result.failed) for result in task.account_results],
            [("账号 1", "1001", ()), ("账号 2", "1002", ("daily_anomaly",))],
        )
        self.assertTrue(task.lw_can_retry_failed_items())


class LwTestDailyRoutineFailureIsolation(unittest.TestCase):
    def make_routine(self):
        task = object.__new__(DailyRoutineTask)
        ids = ("cinema_date", "fountain", "daily_claim")
        task.scene = Mock()
        task.normalize_items = Mock(return_value=[{"id": key, "enabled": True} for key in ids])
        for name in ("log_info", "log_warning", "log_error", "screenshot", "info_set", "ensure_main"):
            setattr(task, name, Mock())
        task.task_status = {}
        task.single_task_request = None
        task.log_bot_info = Mock()
        task.is_chinese = Mock(return_value=True)
        task._active_routine_task = None
        task.sleep_check_interval = 1
        task.config = {}
        task.routine_task_configs = {}
        task.task_failure_details = {}
        task.account_results = []
        task._recorded_status_id = None
        task.children = {
            key: SimpleNamespace(
                name=key, enabled=False, running=False, sleep_check_interval=0.2,
                config={}, default_config={}, config_description={}, config_type={},
                info={}, info_clear=Mock(), info_set=Mock(), lw_daily_skip_reason=None,
                do_run=Mock(return_value=True),
            )
            for key in ids
        }
        task.task_for_id = Mock(side_effect=task.children.get)
        return task

    def test_cinema_exception_and_next_preflight_timeout_do_not_stop_later_items(self):
        task = self.make_routine()
        cursor_error = OSError("SetCursorPos failed")
        task.children["cinema_date"].do_run.side_effect = cursor_error
        task.ensure_main.side_effect = [None, CannotFindException("main unavailable"), None, None]

        self.assertFalse(task.do_run())

        self.assertEqual(status_lists(task.task_status)["failed"], ["cinema_date", "fountain"])
        self.assertEqual(status_lists(task.task_status)["success"], ["daily_claim"])
        self.assertNotIn(_RoutineStatus.PENDING, task.task_status.values())
        task.children["fountain"].do_run.assert_not_called()
        task.children["daily_claim"].do_run.assert_called_once_with()
        self.assertIn("OSError", task.task_failure_details["cinema_date"][0])
        self.assertIn("CannotFindException", task.task_failure_details["fountain"][0])
        self.assertIsNone(task.current_task_key)  # RU: no item left running
        self.assertIsNone(task._active_routine_task)
        self.assertEqual(task.sleep_check_interval, 1)

        task.lw_record_current_routine_result("当前账号")
        self.assertTrue(task.lw_prepare_retry_failed_items())
        task._active_retry_task_ids = frozenset(task._retry_plan[0].failed)
        task.children["cinema_date"].do_run.side_effect = None
        task.ensure_main.side_effect = None
        for child in task.children.values():
            child.do_run.reset_mock()

        self.assertTrue(task.do_run())
        task.children["cinema_date"].do_run.assert_called_once_with()
        task.children["fountain"].do_run.assert_called_once_with()
        task.children["daily_claim"].do_run.assert_not_called()
        self.assertEqual(status_lists(task.task_status)["success"], ["cinema_date", "fountain"])

    def test_failed_screenshot_does_not_stop_remaining_items(self):
        task = self.make_routine()
        task.children["cinema_date"].do_run.side_effect = RuntimeError("invitation failed")
        task.screenshot.side_effect = OSError("disk unavailable")

        self.assertFalse(task.do_run())

        self.assertEqual(status_lists(task.task_status)["failed"], ["cinema_date"])
        self.assertEqual(status_lists(task.task_status)["success"], ["fountain", "daily_claim"])
        self.assertNotIn(_RoutineStatus.PENDING, task.task_status.values())
        self.assertIn("invitation failed", task.task_failure_details["cinema_date"][0])

    def test_final_main_recovery_failure_preserves_successful_results(self):
        task = self.make_routine()
        task.ensure_main.side_effect = [None, None, None, CannotFindException("main unavailable")]
        task.screenshot.side_effect = OSError("disk unavailable")

        self.assertTrue(task.do_run())

        self.assertEqual(status_lists(task.task_status)["success"], ["cinema_date", "fountain", "daily_claim"])
        self.assertEqual(status_lists(task.task_status)["failed"], [])
        self.assertNotIn(_RoutineStatus.PENDING, task.task_status.values())

    def test_progress_rows_follow_selected_items_and_finish(self):
        task = self.make_routine()
        task.task_for_id = Mock(side_effect=task.children.get)

        self.assertTrue(task.do_run())

        progress = [call.args[1] for call in task.info_set.call_args_list if call.args[0] == "进度"]
        queued = [call.args[1] for call in task.info_set.call_args_list if call.args[0] == "待执行"]
        self.assertEqual(progress, ["0/3", "1/3", "2/3", "3/3", "3/3 已结束"])
        self.assertEqual(queued, ["fountain、daily_claim", "daily_claim", "无", "无"])

    def test_progress_of_a_second_pass_names_its_round(self):
        task = self.make_routine()
        task.do_run()
        task.info_set.reset_mock()

        task.do_run()

        progress = [call.args[1] for call in task.info_set.call_args_list if call.args[0] == "进度"]
        self.assertEqual(progress[0], "第2轮 0/3")
        self.assertEqual(progress[-1], "第2轮 3/3 已结束")

    def test_manual_stop_is_never_swallowed(self):
        for phase in ("preflight", "child", "screenshot", "cleanup"):
            with self.subTest(phase=phase):
                task = self.make_routine()
                if phase == "preflight":
                    task.ensure_main.side_effect = TaskDisabledException()
                elif phase == "child":
                    task.children["cinema_date"].do_run.side_effect = TaskDisabledException()
                elif phase == "screenshot":
                    task.children["cinema_date"].do_run.return_value = False
                    task.screenshot.side_effect = TaskDisabledException()
                else:
                    task.ensure_main.side_effect = [None, None, None, TaskDisabledException()]

                with self.assertRaises(TaskDisabledException):
                    task.do_run()

                if phase != "cleanup":
                    task.children["fountain"].do_run.assert_not_called()
                    task.children["daily_claim"].do_run.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class LwTestLateRegisteredDailyItem(unittest.TestCase):
    """运通全城 registers its daily entry when the plugin loads, after the task normalized."""

    def _normalize_before_and_after_registration(self, saved_items):
        from src.tasks.daily import DailyRoutineTask as host

        # Other tests may have loaded the plugin into the module-level entry list.
        builtin = tuple(e for e in host.DAILY_ROUTINE_ENTRIES if e.task_id != "city_delivery")
        plugin_entry = host.DailyRoutineEntry(
            task_id="city_delivery", task_class=Mock(), enabled_by_default=False
        )
        task = object.__new__(DailyRoutineTask)
        task.config = {DailyRoutineTask.CONF_ITEMS: saved_items}
        with patch.object(host, "DAILY_ROUTINE_ENTRIES", builtin):
            before = [item["id"] for item in task.normalize_items()]
        with patch.object(host, "DAILY_ROUTINE_ENTRIES", builtin + (plugin_entry,)):
            after = task.normalize_items()
        return before, after

    def test_saved_tick_survives_an_entry_that_registers_after_normalize(self):
        before, after = self._normalize_before_and_after_registration(
            [
                {"id": "store_purchase", "enabled": True},
                {"id": "city_delivery", "enabled": True},
                {"id": "daily_claim", "enabled": True},
            ]
        )
        self.assertNotIn("city_delivery", before)  # RU drops the id it does not know yet
        self.assertIn({"id": "city_delivery", "enabled": True}, after)

    def test_unseen_late_entry_keeps_its_default(self):
        _before, after = self._normalize_before_and_after_registration(
            [{"id": "daily_claim", "enabled": True}]
        )
        self.assertIn({"id": "city_delivery", "enabled": False}, after)
