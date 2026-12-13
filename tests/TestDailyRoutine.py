import inspect
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import TaskDisabledException, WaitFailedException
from ok.task.exceptions import CannotFindException

from src.Labels import Labels
from src.lw.daily_routine_ext import DailyRoutineAccountResult, DailyRoutineExtMixin
from src.lw.daily_routine_ui_ext import DailyRoutineTabExtMixin, RoutineTaskInfoCard
from src.tasks.AnomalyHunter import AnomalyHunter
from src.tasks.AnomalyTask import AnomalyTask
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.SwitchAccountTask import SwitchAccountTask
from src.tasks.daily.DailyRoutineTask import (
    DailyRoutineTask,
    routine_has_active_tasks,
    selected_routine_tasks,
    selection_is_complete,
    start_routine_tasks,
)
from src.tasks.daily.FurnitureTask import FurnitureTask


class TestDailyRoutineConfig(unittest.TestCase):
    def _routine_task(self, items):
        task = object.__new__(DailyRoutineTask)
        task.config = {DailyRoutineTask.CONF_ITEMS: items}
        task.routine_task_configs = {}
        return task

    def test_normalize_appends_missing_items_and_keeps_defaults(self):
        task = self._routine_task([{"id": "daily_claim", "enabled": False}])

        items = task.normalize_items()

        self.assertEqual(items[0], {"id": "daily_claim", "enabled": False})
        self.assertEqual(len(items), len(task.entries_by_id()))
        self.assertIn({"id": "daily_anomaly", "enabled": True}, items)

    def test_normalize_keeps_first_enabled_task_in_exclusive_group(self):
        task = self._routine_task(
            [
                {"id": "daily_anomaly_hunter", "enabled": True},
                {"id": "daily_anomaly", "enabled": True},
            ]
        )

        items = task.normalize_items()
        enabled = {item["id"] for item in items if item["enabled"]}

        self.assertIn("daily_anomaly_hunter", enabled)
        self.assertNotIn("daily_anomaly", enabled)

    def test_anomaly_routine_entries_use_the_original_task_classes(self):
        entries = DailyRoutineTask.entries_by_id()

        self.assertIs(entries["daily_anomaly"].task_class, AnomalyTask)
        self.assertIs(entries["daily_anomaly_hunter"].task_class, AnomalyHunter)

    @patch("src.tasks.daily.DailyRoutineTask.Config")
    def test_on_create_uses_a_separate_task_config_store(self, config_class):
        task = self._routine_task([])

        task.on_create()

        config_class.assert_called_once_with(
            DailyRoutineTask.TASK_CONFIGS_FILE_NAME,
            DailyRoutineTask.default_task_configs(),
        )
        self.assertIs(task.routine_task_configs, config_class.return_value)

    def test_daily_task_config_is_saved_separately_without_changing_normal_config(self):
        routine_task = self._routine_task([])
        normal_config = {"领取邮件": True}
        candidate = SimpleNamespace(
            config=normal_config,
            default_config={"领取邮件": True},
            config_description={},
            config_type={},
        )

        config = routine_task.daily_task_config("daily_claim", candidate)
        config["领取邮件"] = False

        self.assertEqual(normal_config, {"领取邮件": True})
        self.assertEqual(
            routine_task.routine_task_configs["daily_claim"],
            {"领取邮件": False},
        )

    def test_daily_anomaly_schema_hides_normal_reward_count(self):
        routine_task = self._routine_task([])
        candidate = SimpleNamespace(
            default_config={BaseNTETask.CONF_CLAIM_REWARD_COUNT: 0},
            config_description={BaseNTETask.CONF_CLAIM_REWARD_COUNT: "normal"},
            config_type={},
        )

        schema = routine_task.daily_task_schema("daily_anomaly", candidate)

        self.assertEqual(next(iter(schema.default_config)), AnomalyTask.CONF_STAMINA_TARGET)
        self.assertIn(AnomalyTask.CONF_CYCLEB_TASK_MODE, schema.default_config)
        self.assertNotIn(BaseNTETask.CONF_CLAIM_REWARD_COUNT, schema.default_config)
        self.assertNotIn(BaseNTETask.CONF_CLAIM_REWARD_COUNT, schema.config_description)

    def test_daily_anomaly_config_normalizes_existing_field_order(self):
        routine_task = self._routine_task([])
        routine_task.routine_task_configs = {
            "daily_anomaly": {
                AnomalyTask.CONF_TASK_TYPE: AnomalyTask.TASK_EXP_COIN,
                AnomalyTask.CONF_STAMINA_TARGET: 120,
            }
        }
        candidate = SimpleNamespace(
            default_config={BaseNTETask.CONF_CLAIM_REWARD_COUNT: 0},
            config_description={},
            config_type={},
        )

        routine_task.daily_task_config("daily_anomaly", candidate)

        saved = routine_task.routine_task_configs["daily_anomaly"]
        self.assertEqual(next(iter(saved)), AnomalyTask.CONF_STAMINA_TARGET)
        self.assertEqual(saved[AnomalyTask.CONF_STAMINA_TARGET], 120)

    def test_daily_anomaly_cycle_is_saved_to_the_routine_config(self):
        task = object.__new__(DailyRoutineTask)
        task.routine_task_configs = {}
        task.task_status = {
            "success": [],
            "failed": [],
            "skipped": [],
            "pending": ["daily_anomaly"],
        }
        task.current_task_key = None
        task._active_routine_task = None
        task.sleep_check_interval = 1
        task.info_set = Mock()
        task.log_info = Mock()
        task.log_error = Mock()
        task.log_warning = Mock()
        task.screenshot = Mock()
        task.ensure_main = Mock()
        normal_config = {BaseNTETask.CONF_CLAIM_REWARD_COUNT: 3}
        observed = {}

        def shift_id(active_task):
            observed["config"] = active_task.config
            active_task.config[AnomalyTask.CONF_CYCLEB_TASK_MODE] = AnomalyTask.CYCLE_SUB_TASK

        child = SimpleNamespace(
            name=AnomalyTask.TASK_NAME,
            enabled=False,
            running=False,
            sleep_check_interval=1,
            config=normal_config,
            default_config={BaseNTETask.CONF_CLAIM_REWARD_COUNT: 0},
            config_description={BaseNTETask.CONF_CLAIM_REWARD_COUNT: "normal"},
            config_type={},
            do_run=Mock(return_value=True),
            shift_id=shift_id,
        )
        task.task_for_id = Mock(return_value=child)

        task._execute_routine_item({"id": "daily_anomaly", "enabled": True})

        self.assertIs(child.config, normal_config)
        self.assertIsNot(observed["config"], normal_config)
        self.assertIn(
            AnomalyTask.CONF_CYCLEB_TASK_MODE,
            task.routine_task_configs["daily_anomaly"],
        )
        self.assertNotIn(
            BaseNTETask.CONF_CLAIM_REWARD_COUNT,
            task.routine_task_configs["daily_anomaly"],
        )

    def test_selected_tasks_follow_persisted_order(self):
        first = Mock(enabled=False, running=False)
        second = Mock(enabled=False, running=False)
        task = self._routine_task(
            [
                {"id": "daily_claim", "enabled": True},
                {"id": "coffee", "enabled": True},
            ]
        )
        task.task_for_id = Mock(side_effect=[first, second, *[Mock() for _ in range(8)]])

        selected = selected_routine_tasks(task)

        self.assertEqual(selected[:2], [first, second])

    def test_selected_tasks_skip_tasks_unavailable_in_the_current_language(self):
        task = self._routine_task(
            [
                {"id": entry.task_id, "enabled": entry.task_id == "coffee"}
                for entry in DailyRoutineTask.entries_by_id().values()
            ]
        )
        task.task_for_id = Mock(return_value=None)

        self.assertEqual(selected_routine_tasks(task), [])

    def test_full_selection_accepts_one_choice_per_exclusive_group(self):
        entries = DailyRoutineTask.entries_by_id()
        items = [
            {
                "id": entry.task_id,
                "enabled": entry.exclusive_group is None or entry.task_id == "daily_anomaly",
            }
            for entry in entries.values()
        ]

        self.assertTrue(selection_is_complete(items, entries))

        for item in items:
            if item["id"] == "daily_anomaly":
                item["enabled"] = False

        self.assertFalse(selection_is_complete(items, entries))

    def test_enabling_an_exclusive_item_disables_its_peer(self):
        task = self._routine_task(
            [
                {"id": "daily_anomaly", "enabled": True},
                {"id": "daily_anomaly_hunter", "enabled": False},
            ]
        )

        items = task.set_item_enabled("daily_anomaly_hunter", True)

        enabled = {item["id"] for item in items if item["enabled"]}
        self.assertIn("daily_anomaly_hunter", enabled)
        self.assertNotIn("daily_anomaly", enabled)

    def test_select_all_only_changes_tasks_available_in_the_current_language(self):
        task = self._routine_task(
            [
                {"id": "daily_claim", "enabled": False},
                {"id": "gift", "enabled": True},
            ]
        )
        task.task_for_id = Mock(side_effect=lambda task_id: None if task_id == "gift" else Mock())

        items = task.set_all_available_items_selected(False)

        self.assertFalse(next(item for item in items if item["id"] == "daily_claim")["enabled"])
        self.assertTrue(next(item for item in items if item["id"] == "gift")["enabled"])


class TestDailyRoutineStart(unittest.TestCase):
    def test_starts_daily_routine_task_through_the_standard_controller(self):
        routine_task = Mock(enabled=False, running=False)
        controller = Mock()
        controller.do_start.return_value = True

        started = start_routine_tasks(controller, routine_task)

        self.assertTrue(started)
        controller.do_start.assert_called_once_with(routine_task)

    def test_starts_the_failed_account_retry_plan(self):
        routine_task = Mock(enabled=False, running=False)
        routine_task.lw_prepare_retry_failed_items.return_value = True
        controller = Mock()
        controller.do_start.return_value = True

        started = DailyRoutineExtMixin.lw_start_retry_failed_items(routine_task, controller)

        self.assertTrue(started)
        routine_task.lw_prepare_retry_failed_items.assert_called_once_with()
        controller.do_start.assert_called_once_with(routine_task)

    def test_rejected_retry_start_clears_the_pending_retry_queue(self):
        routine_task = Mock()
        routine_task.lw_prepare_retry_failed_items.return_value = True
        routine_task._retry_plan = (Mock(),)
        routine_task._retry_return_account = Mock()
        controller = Mock()
        controller.do_start.return_value = False

        started = DailyRoutineExtMixin.lw_start_retry_failed_items(routine_task, controller)

        self.assertFalse(started)
        self.assertEqual(routine_task._retry_plan, ())
        self.assertIsNone(routine_task._retry_return_account)

    def test_daily_routine_do_run_executes_selected_tasks_in_order_and_records_results(self):
        task = object.__new__(DailyRoutineTask)
        task.scene = Mock()
        task.normalize_items = Mock(
            return_value=[
                {"id": "daily_claim", "enabled": True},
                {"id": "coffee", "enabled": True},
                {"id": "gift", "enabled": False},
            ]
        )
        task.log_info = Mock()
        task.log_warning = Mock()
        task.log_error = Mock()
        task.screenshot = Mock()
        task.info_set = Mock()
        task.ensure_main = Mock()
        task.current_task_key = None
        task._active_routine_task = None
        task.sleep_check_interval = 1
        task.config = {}
        task.routine_task_configs = {}
        first = Mock(name="领取", enabled=False, running=False)
        second = Mock(name="一咖舍", enabled=False, running=False)
        for child in (first, second):
            child.sleep_check_interval = 1
            child.config = {}
            child.default_config = {}
            child.config_description = {}
            child.config_type = {}
        first.do_run.return_value = True
        second.do_run.return_value = False
        task.task_for_id = Mock(
            side_effect=lambda task_id: {"daily_claim": first, "coffee": second}.get(task_id)
        )

        result = task.do_run()

        self.assertFalse(result)
        self.assertEqual(task.task_status["success"], ["daily_claim"])
        self.assertEqual(task.task_status["failed"], ["coffee"])
        self.assertEqual(task.task_status["skipped"], ["gift"])
        self.assertEqual(task.ensure_main.call_count, 3)
        first.do_run.assert_called_once_with()
        second.do_run.assert_called_once_with()

    def test_daily_routine_keeps_exception_for_lw_failure_recording(self):
        task = object.__new__(DailyRoutineTask)
        task.task_status = {"success": [], "failed": [], "skipped": [], "pending": ["coffee"]}
        task.task_failure_details = {}
        task.current_task_key = None
        task.log_info = Mock()
        task.log_error = Mock()
        task.screenshot = Mock()
        task.info_set = Mock()
        task.ensure_main = Mock()
        task.lw_is_retrying_task = Mock(return_value=False)
        task.lw_record_task_failure = Mock()
        task._active_task_context = lambda *_args: nullcontext()
        task.task_for_id = Mock()
        task.task_for_id.return_value = Mock(do_run=Mock(side_effect=RuntimeError("boom")))

        task._execute_routine_item({"id": "coffee", "enabled": True})

        self.assertEqual(task.task_status["failed"], ["coffee"])
        failure = task.lw_record_task_failure.call_args.args
        self.assertEqual(failure[0], "coffee")
        self.assertIsInstance(failure[2], RuntimeError)


    def test_active_task_context_delegates_sleep_checks(self):
        task = object.__new__(DailyRoutineTask)
        task._active_routine_task = None
        task.sleep_check_interval = 1
        task.config = {}
        task.routine_task_configs = {}
        normal_config = {"normal": True}
        child = SimpleNamespace(
            sleep_check_interval=0.2,
            sleep_check=Mock(),
            config=normal_config,
            default_config={"daily": True},
            config_description={},
            config_type={},
        )

        with task._active_task_context("daily_claim", child):
            self.assertIs(task._active_routine_task, child)
            self.assertEqual(task.sleep_check_interval, 0.2)
            self.assertIsNot(child.config, normal_config)
            task.sleep_check()

        child.sleep_check.assert_called_once_with()
        self.assertIsNone(task._active_routine_task)
        self.assertEqual(task.sleep_check_interval, 1)
        self.assertIs(child.config, normal_config)

    def test_daily_routine_do_run_skips_already_active_tasks(self):
        task = object.__new__(DailyRoutineTask)
        task.scene = Mock()
        task.normalize_items = Mock(return_value=[{"id": "daily_claim", "enabled": True}])
        task.log_info = Mock()
        task.log_warning = Mock()
        active = Mock(enabled=True, running=False)
        task.task_for_id = Mock(return_value=active)

        result = task.do_run()

        self.assertFalse(result)
        task.task_for_id.assert_called_once_with("daily_claim")

    def test_active_task_detection(self):
        self.assertTrue(routine_has_active_tasks([SimpleNamespace(enabled=True, running=False)]))
        self.assertTrue(routine_has_active_tasks([SimpleNamespace(enabled=False, running=True)]))
        self.assertFalse(routine_has_active_tasks([SimpleNamespace(enabled=False, running=False)]))

    def test_daily_routine_records_a_separate_summary_for_each_account(self):
        task = object.__new__(DailyRoutineTask)
        task._task_display_name = lambda task_id: {"coffee": "一咖舍", "gift": "羁遇赠礼"}[task_id]
        task.info_set = Mock()
        task.log_info = Mock()
        task.task_status = {"success": ["coffee"], "failed": ["gift"], "skipped": [], "pending": []}
        task.task_failure_details = {"gift": ["gift_a: 未找到目标"]}
        task.account_results = []
        task._recorded_status_id = None

        task.lw_record_current_routine_result("账号 A")
        task.task_status = {"success": [], "failed": [], "skipped": ["coffee"], "pending": []}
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

        task.lw_begin_task_failure_capture(child)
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
        task.current_task_key = None
        task._active_routine_task = None
        task.sleep_check_interval = 1
        task.config = {}
        task.routine_task_configs = {}
        task.task_failure_details = {}
        task._active_retry_task_ids = frozenset({"coffee"})
        child = Mock(name="一咖舍", enabled=False, running=False)
        child.sleep_check_interval = 1
        child.config = {}
        child.default_config = {}
        child.config_description = {}
        child.config_type = {}
        child.do_run.return_value = True
        task.task_for_id = Mock(return_value=child)

        result = task.do_run()

        self.assertTrue(result)
        self.assertEqual(task.task_status["success"], ["coffee"])
        self.assertEqual(task.task_status["failed"], [])
        self.assertEqual(task.task_status["skipped"], [])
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
        switch = Mock()
        switch.config = {SwitchAccountTask.CONF_CYCLE_WITH_DAILY: True}
        task.get_task_by_class = Mock(return_value=switch)
        task.log_info = Mock()
        task.account_results = []
        task.task_failure_details = {}
        task._recorded_status_id = None
        task.task_status = {"success": ["daily_claim"], "failed": [], "skipped": [], "pending": []}
        task._current_daily_account_uid = "1001"

        def fail_second_run():
            task.task_status = {
                "success": [],
                "failed": ["daily_anomaly"],
                "skipped": [],
                "pending": [],
            }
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


class TestDailyRoutineFailureIsolation(unittest.TestCase):
    def make_routine(self):
        task = object.__new__(DailyRoutineTask)
        ids = ("cinema_date", "fountain", "daily_claim")
        task.scene = Mock()
        task.normalize_items = Mock(return_value=[{"id": key, "enabled": True} for key in ids])
        for name in ("log_info", "log_warning", "log_error", "screenshot", "info_set", "ensure_main"):
            setattr(task, name, Mock())
        task.current_task_key = None
        task._active_routine_task = None
        task.sleep_check_interval = 1
        task.routine_task_configs = {}
        task.task_failure_details = {}
        task.account_results = []
        task._recorded_status_id = None
        task.children = {
            key: SimpleNamespace(
                name=key, enabled=False, running=False, sleep_check_interval=0.2,
                config={}, default_config={}, config_description={}, config_type={},
                info={}, do_run=Mock(return_value=True),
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

        self.assertEqual(task.task_status["failed"], ["cinema_date", "fountain"])
        self.assertEqual(task.task_status["success"], ["daily_claim"])
        self.assertEqual(task.task_status["pending"], [])
        task.children["fountain"].do_run.assert_not_called()
        task.children["daily_claim"].do_run.assert_called_once_with()
        self.assertIn("OSError", task.task_failure_details["cinema_date"][0])
        self.assertIn("CannotFindException", task.task_failure_details["fountain"][0])
        self.assertIsNone(task.current_task_key)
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
        self.assertEqual(task.task_status["success"], ["cinema_date", "fountain"])

    def test_failed_screenshot_does_not_stop_remaining_items(self):
        task = self.make_routine()
        task.children["cinema_date"].do_run.side_effect = RuntimeError("invitation failed")
        task.screenshot.side_effect = OSError("disk unavailable")

        self.assertFalse(task.do_run())

        self.assertEqual(task.task_status["failed"], ["cinema_date"])
        self.assertEqual(task.task_status["success"], ["fountain", "daily_claim"])
        self.assertEqual(task.task_status["pending"], [])
        self.assertIn("invitation failed", task.task_failure_details["cinema_date"][0])

    def test_final_main_recovery_failure_preserves_successful_results(self):
        task = self.make_routine()
        task.ensure_main.side_effect = [None, None, None, CannotFindException("main unavailable")]
        task.screenshot.side_effect = OSError("disk unavailable")

        self.assertTrue(task.do_run())

        self.assertEqual(task.task_status["success"], ["cinema_date", "fountain", "daily_claim"])
        self.assertEqual(task.task_status["failed"], [])
        self.assertEqual(task.task_status["pending"], [])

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


class TestFurnitureTask(unittest.TestCase):
    def test_records_each_failed_furniture_and_continues(self):
        task = object.__new__(FurnitureTask)
        task.log_info = Mock()
        task.log_error = Mock()
        task.lw_init_furniture_retry_state()
        task.LW_SUPPORTED_FURNITURE = (
            Labels.anomaly_fluff,
            Labels.anomaly_mammon,
            Labels.anomaly_fluff,
        )
        task.claim_furniture = Mock(side_effect=[True, False, True])

        result = task.claim_anomaly_furniture()

        self.assertFalse(result)
        self.assertEqual(task.claim_furniture.call_count, 3)
        self.assertEqual(len(task.failure_details), 1)
        self.assertIn(Labels.anomaly_mammon.value, task.failure_details[0])

    def test_exception_for_one_furniture_does_not_stop_later_furniture(self):
        task = object.__new__(FurnitureTask)
        task.log_info = Mock()
        task.log_error = Mock()
        task.lw_init_furniture_retry_state()
        task.LW_SUPPORTED_FURNITURE = (Labels.anomaly_fluff, Labels.anomaly_mammon)
        task.claim_furniture = Mock(side_effect=[RuntimeError("house list unavailable"), True])

        result = task.claim_anomaly_furniture()

        self.assertFalse(result)
        self.assertEqual(task.claim_furniture.call_count, 2)
        self.assertTrue(task.furniture_results[Labels.anomaly_mammon])
        self.assertIn(Labels.anomaly_fluff.value, task.failure_details[0])

    def test_missing_house_list_sets_a_furniture_specific_failure_reason(self):
        task = object.__new__(FurnitureTask)
        task.teleport_to_furniture = Mock(return_value=False)
        task.lw_init_furniture_retry_state()

        claimed = task.claim_furniture(Labels.anomaly_fluff)

        self.assertFalse(claimed)
        self.assertIn("房产列表", task._claim_failure_reason)

    def make_house_task(self, teleports, claims):
        """teleports: 每次传送是否成功; claims: 每次到达后领取是否成功(按调用顺序)。"""
        task = object.__new__(FurnitureTask)
        task.log_info = Mock()
        task.log_error = Mock()
        task.ensure_main = Mock()
        task.lw_init_furniture_retry_state()
        task.LW_SUPPORTED_FURNITURE = (Labels.anomaly_fluff, Labels.anomaly_mammon)
        task.teleport_to_furniture = Mock(side_effect=teleports)
        claim_results = list(claims)

        def claim(furniture):
            if not task.lw_reach_furniture(furniture):
                return False
            return claim_results.pop(0)

        task.claim_furniture = Mock(side_effect=claim)
        return task

    def test_furniture_in_the_same_house_teleports_once(self):
        # 12-13: fluff and mammon sit in one house; each used to teleport there again.
        task = self.make_house_task(teleports=[True], claims=[True, True])

        self.assertTrue(task.claim_anomaly_furniture())
        task.teleport_to_furniture.assert_called_once_with(Labels.anomaly_fluff)

    def test_furniture_not_claimed_in_place_teleports_and_retries_once(self):
        task = self.make_house_task(teleports=[True, True], claims=[True, False, True])

        self.assertTrue(task.claim_anomaly_furniture())
        self.assertEqual(
            [c.args[0] for c in task.teleport_to_furniture.call_args_list],
            [Labels.anomaly_fluff, Labels.anomaly_mammon],
        )
        task.ensure_main.assert_called_once_with()
        self.assertEqual(task.failure_details, [])

    def test_failed_teleport_does_not_let_the_next_furniture_skip_it(self):
        task = self.make_house_task(teleports=[False, True], claims=[True])

        self.assertFalse(task.claim_anomaly_furniture())
        self.assertEqual(task.teleport_to_furniture.call_count, 2)
        self.assertTrue(task.furniture_results[Labels.anomaly_mammon])

    def test_prepare_retry_keeps_only_failed_furniture(self):
        task = object.__new__(FurnitureTask)
        task.furniture_results = {
            Labels.anomaly_fluff: True,
            Labels.anomaly_mammon: False,
        }

        self.assertTrue(task.prepare_retry())
        self.assertEqual(task._retry_furniture, (Labels.anomaly_mammon,))

    def test_ru_mammon_switch_is_preserved_by_lw_furniture_wrapper(self):
        task = object.__new__(FurnitureTask)
        task.LW_SUPPORTED_FURNITURE = (Labels.anomaly_fluff,)
        task.config = {task.CONF_MAMMON: True}

        self.assertEqual(
            task._lw_configured_furniture(),
            (Labels.anomaly_fluff, Labels.anomaly_mammon),
        )

        task.config[task.CONF_MAMMON] = False
        self.assertEqual(task._lw_configured_furniture(), (Labels.anomaly_fluff,))

    def test_furniture_retry_does_not_extend_the_ru_claim_signature(self):
        self.assertEqual(
            list(inspect.signature(FurnitureTask.claim_anomaly_furniture).parameters), ["self"]
        )


class _RetryTabHarness(DailyRoutineTabExtMixin):
    def __init__(self, routine_task, controller):
        self._routine_task_value = routine_task
        self._controller = controller
        self.retry_button = Mock()
        self.failure_details_button = Mock()

    @staticmethod
    def tr(text):
        return text

    def _routine_task(self):
        return self._routine_task_value

    def lw_retry_start_controller(self):
        return self._controller


class TestDailyRoutineRetryUi(unittest.TestCase):
    def test_retry_button_requires_a_stopped_task_with_latest_failures(self):
        routine_task = Mock(enabled=False)
        routine_task.lw_can_retry_failed_items.return_value = True
        routine_task.lw_can_view_failure_details.return_value = True
        tab = _RetryTabHarness(routine_task, Mock())

        self.assertTrue(tab.lw_retry_button_enabled())
        tab.lw_sync_retry_button()
        tab.retry_button.setEnabled.assert_called_once_with(True)
        tab.failure_details_button.setEnabled.assert_called_once_with(True)

        routine_task.enabled = True
        self.assertFalse(tab.lw_retry_button_enabled())

    def test_retry_button_starts_the_targeted_retry_and_disables_it(self):
        routine_task = Mock(enabled=False)
        routine_task.lw_start_retry_failed_items.return_value = True
        controller = Mock()
        tab = _RetryTabHarness(routine_task, controller)

        tab.lw_retry_failed_items()

        routine_task.lw_start_retry_failed_items.assert_called_once_with(controller)
        tab.retry_button.setEnabled.assert_called_once_with(False)

    @patch("src.lw.daily_routine_ui_ext.show_dialog_and_wait")
    def test_failure_details_button_opens_copyable_failure_summary(self, show_dialog):
        routine_task = Mock(enabled=False)
        routine_task.lw_can_view_failure_details.return_value = True
        routine_task.lw_failure_details_text.return_value = "账号: 账号 A\n任务: 羁遇赠礼"
        tab = _RetryTabHarness(routine_task, Mock())

        tab.lw_show_failure_details()

        show_dialog.assert_called_once_with(
            "失败原因详情",
            "账号: 账号 A\n任务: 羁遇赠礼",
            parent=tab,
            rich_text=False,
            open_external_links=False,
        )


class _SwitchAccountTabHarness(DailyRoutineTabExtMixin):
    def __init__(self, switch_account_task):
        self._switch_account_task = switch_account_task
        self._lw_switch_account_card = None
        self._lw_bottom_panel = Mock()
        self._lw_switch_account_slot = Mock()

    def get_task(self, task_class):
        return self._switch_account_task


class TestDailyRoutineUiExtensions(unittest.TestCase):
    @patch("src.lw.daily_routine_ui_ext.TaskCard")
    def test_switch_account_card_is_added_once_to_the_bottom_panel(self, task_card_class):
        switch_account_task = Mock()
        tab = _SwitchAccountTabHarness(switch_account_task)

        tab.lw_install_switch_account_card()
        tab.lw_install_switch_account_card()

        task_card_class.assert_called_once_with(switch_account_task, True)
        card = task_card_class.return_value
        card.setParent.assert_called_once_with(tab._lw_bottom_panel)
        tab._lw_switch_account_slot.addWidget.assert_called_once_with(card)
        card.show.assert_called_once_with()

    @patch("src.lw.daily_routine_ui_ext.TaskCard")
    def test_switch_account_card_is_not_created_when_the_task_is_unavailable(self, task_card_class):
        tab = _SwitchAccountTabHarness(None)

        tab.lw_install_switch_account_card()

        task_card_class.assert_not_called()


class TestRoutineTaskInfoCard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls._qt_app = QApplication.instance() or QApplication([])

    def test_card_shows_the_running_routine_like_the_trigger_tab(self):
        import time

        from PySide6.QtWidgets import QWidget

        routine_task = SimpleNamespace(
            name="日常任务",
            enabled=True,
            start_time=time.time() - 65,
            info={"进度": "2/5", "当前任务": "一咖舍"},
        )
        other_task = SimpleNamespace(name="钓鱼", enabled=True, start_time=0, info={})
        fake_og = SimpleNamespace(
            executor=SimpleNamespace(current_task=other_task),
            app=SimpleNamespace(tr=lambda text: text),
        )
        host = QWidget()
        card = RoutineTaskInfoCard(lambda: (routine_task, None), host)
        card.timer.stop()

        with patch("ok.ui.qt.tasks.TaskTab.og", fake_og):
            card.refresh()
            self.assertTrue(card.task_info_container.isHidden())

            fake_og.executor.current_task = routine_task
            card.refresh()
            card.refresh()  # The framework writes the title before computing the task name.

        self.assertFalse(card.task_info_container.isHidden())
        self.assertIn("日常任务", card.task_info_container.titleLabel.text())
        self.assertIn("0h 1m", card.task_info_container.titleLabel.text())
        table = card.task_info_table
        rows = {table.item(row, 0).text(): table.item(row, 1).text() for row in range(table.rowCount())}
        self.assertEqual(rows, {"进度": "2/5", "当前任务": "一咖舍"})
        host.deleteLater()
