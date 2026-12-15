import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from ok import TaskDisabledException

from src.lw import daily_progress as progress
from src.tasks.SwitchAccountTask import SwitchAccountTask
from src.tasks.daily.DailyRoutineTask import DailyRoutineTask

BEIJING = timezone(timedelta(hours=8))
ITEMS = ["daily_claim", "coffee", "fountain"]


def make_routine(store, outcomes, cycle=False, switch_back=False):
    """outcomes: task_id -> True / False / "stop"(用户停止, 抛 TaskDisabledException),
    或按运行次数依次取的列表。"""
    task = object.__new__(DailyRoutineTask)
    task.scene = Mock()
    task.normalize_items = Mock(return_value=[{"id": i, "enabled": True} for i in ITEMS])
    for name in ("log_info", "log_warning", "log_error", "screenshot", "info_set", "ensure_main"):
        setattr(task, name, Mock())
    task._task_display_name = lambda task_id: task_id
    task.task_status = {}
    task.single_task_request = None
    task.log_bot_info = Mock()
    task.is_chinese = Mock(return_value=True)
    task._active_routine_task = None
    task.sleep_check_interval = 1
    task.config = {}
    task.routine_task_configs = {}
    task._retry_plan = ()
    task._retry_return_account = None
    task._retry_home_account = None
    task._active_retry_task_ids = frozenset()
    task._current_daily_account_uid = None
    task._recorded_status_id = None
    task.account_results = []
    task.task_failure_details = {}
    task._lw_progress_store = store
    task._lw_clear_round()
    switch = Mock()
    switch.config = {
        SwitchAccountTask.CONF_CYCLE_WITH_DAILY: cycle,
        SwitchAccountTask.CONF_SWITCH_BACK: switch_back,
    }
    task.get_task_by_class = Mock(return_value=switch)
    task.ran = []

    def child_for(task_id):
        child = Mock(name=task_id, enabled=False, running=False)
        child.info = {}
        child.info_clear = Mock()
        child.lw_daily_skip_reason = None
        child.sleep_check_interval = 1
        child.config = {}
        child.default_config = {}
        child.config_description = {}
        child.config_type = {}

        def do_run():
            task.ran.append(task_id)
            outcome = outcomes.get(task_id, True)
            if isinstance(outcome, list):
                outcome = outcome.pop(0)
            if callable(outcome):
                outcome = outcome(child)
            if outcome == "stop":
                raise TaskDisabledException()
            return outcome

        child.do_run.side_effect = do_run
        return child

    task.task_for_id = Mock(side_effect=child_for)
    return task


class _StoreCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = progress.DailyProgressStore(os.path.join(self.dir.name, "progress.json"))

    def tearDown(self):
        self.dir.cleanup()

    def saved(self):
        with open(self.store.path, encoding="utf-8") as file:
            return json.load(file)


class TestGameDay(unittest.TestCase):
    def test_day_turns_over_at_five_beijing(self):
        self.assertEqual(progress.game_day(datetime(2026, 12, 14, 4, 59, tzinfo=BEIJING)), "2026-12-13")
        self.assertEqual(progress.game_day(datetime(2026, 12, 14, 5, 0, tzinfo=BEIJING)), "2026-12-14")

    def test_day_ignores_the_process_timezone(self):
        # 2026-12-13 21:30 UTC = 12-14 05:30 Beijing
        utc = datetime(2026, 12, 13, 21, 30, tzinfo=timezone.utc)
        self.assertEqual(progress.game_day(utc), "2026-12-14")


class TestResumeRound(_StoreCase):
    def test_full_round_is_saved_as_finished(self):
        task = make_routine(self.store, {"coffee": False})

        task.lw_run_daily()

        state = self.saved()
        self.assertTrue(state["finished"])
        self.assertEqual(state["passes"][0]["success"], ["daily_claim", "fountain"])
        self.assertEqual(state["passes"][0]["failed"], ["coffee"])

    def test_restart_after_stop_runs_only_the_rest(self):
        first = make_routine(self.store, {"coffee": False, "fountain": "stop"})
        with self.assertRaises(TaskDisabledException):
            first.lw_run_daily()
        self.assertFalse(self.saved()["finished"])

        # 重启: 新的任务对象, 同一个进度文件
        second = make_routine(self.store, {})
        second.lw_run_daily()

        self.assertEqual(second.ran, ["fountain"])  # coffee 已失败, 留给"重试失败项"
        state = self.saved()
        self.assertTrue(state["finished"])
        self.assertEqual(state["passes"][0]["success"], ["daily_claim", "fountain"])
        self.assertEqual(state["passes"][0]["failed"], ["coffee"])
        result = second.account_results[0]
        self.assertEqual(result.success, ("daily_claim", "fountain"))
        self.assertEqual(result.failed, ("coffee",))

    def test_start_after_a_finished_round_runs_a_new_round(self):
        make_routine(self.store, {"coffee": False}).lw_run_daily()

        again = make_routine(self.store, {})
        again.lw_run_daily()

        self.assertEqual(again.ran, ITEMS)
        self.assertEqual(self.saved()["passes"][0]["failed"], [])

    def test_progress_from_before_five_oclock_is_not_resumed(self):
        stale = progress.new_round(cycle=False, day="2000-01-01")
        stale["passes"].append({**progress.new_pass(), "success": ["daily_claim"]})
        self.store.save(stale)

        task = make_routine(self.store, {})
        task.lw_run_daily()

        self.assertEqual(task.ran, ITEMS)

    def test_items_unticked_after_the_stop_are_not_resumed(self):
        first = make_routine(self.store, {"coffee": "stop"})
        with self.assertRaises(TaskDisabledException):
            first.lw_run_daily()

        second = make_routine(self.store, {})
        second.normalize_items = Mock(
            return_value=[{"id": "daily_claim", "enabled": True}, {"id": "coffee", "enabled": True},
                          {"id": "fountain", "enabled": False}]
        )
        second.lw_run_daily()

        self.assertEqual(second.ran, ["coffee"])


class TestRetryAfterRestart(_StoreCase):
    def test_failures_can_be_retried_after_restart(self):
        make_routine(self.store, {"coffee": False}).lw_run_daily()

        restarted = make_routine(self.store, {})
        restarted.account_results = restarted._lw_results_from_state(self.store.load())
        self.assertTrue(restarted.lw_can_retry_failed_items())
        self.assertTrue(restarted.lw_prepare_retry_failed_items())
        restarted.lw_run_daily()

        self.assertEqual(restarted.ran, ["coffee"])
        state = self.saved()
        self.assertEqual(state["passes"][0]["failed"], [])
        self.assertEqual(state["passes"][0]["success"], ["daily_claim", "fountain", "coffee"])
        self.assertFalse(restarted.lw_can_retry_failed_items())


class TestResumeSecondAccount(_StoreCase):
    def test_stop_on_the_second_account_resumes_there_and_switches_back(self):
        with patch("src.tasks.SwitchAccountTask.switch_account", return_value=("1002", "1001")):
            # 第一个号 coffee 成功; 换号后第二个号跑到 coffee 时用户停止
            first = make_routine(self.store, {"coffee": [True, "stop"]}, cycle=True, switch_back=True)
            with self.assertRaises(TaskDisabledException):
                first.lw_run_daily()
        state = self.saved()
        self.assertEqual([p["uid"] for p in state["passes"]], ["1001", "1002"])
        self.assertEqual(state["passes"][1]["success"], ["daily_claim"])

        second = make_routine(self.store, {}, cycle=True, switch_back=True)
        with patch(
            "src.tasks.SwitchAccountTask.switch_account",
            side_effect=[("1002", "1001"), ("1001", "1002")],
        ) as switch_account:
            second.lw_run_daily()

        self.assertEqual([c.args[1] for c in switch_account.call_args_list], ["1002", "1001"])
        self.assertEqual(second.ran, ["coffee", "fountain"])
        self.assertTrue(self.saved()["finished"])
        self.assertEqual(
            [(r.account_name, r.account_uid, r.success) for r in second.account_results],
            [("账号 1", "1001", tuple(ITEMS)), ("账号 2", "1002", tuple(ITEMS))],
        )

    def test_stop_before_switching_starts_from_the_switch(self):
        state = progress.new_round(cycle=True)
        state["passes"].append({**progress.new_pass(), "success": list(ITEMS)})
        self.store.save(state)

        task = make_routine(self.store, {}, cycle=True)
        with patch("src.tasks.SwitchAccountTask.switch_account", return_value=("1002", "1001")):
            task.lw_run_daily()

        self.assertEqual(task.ran, ITEMS)  # 第二个号整段跑
        saved = self.saved()
        self.assertTrue(saved["finished"])
        self.assertEqual([p["uid"] for p in saved["passes"]], ["1001", "1002"])
        self.assertEqual(saved["passes"][0]["success"], ITEMS)


class TestTodaySkip(_StoreCase):
    def test_skip_reason_is_recorded_as_skipped_not_failed(self):
        def nothing_to_do(child):
            child.lw_daily_skip_reason = "体力不足 13/320"
            return False

        task = make_routine(self.store, {"coffee": nothing_to_do})
        task.lw_run_daily()

        result = task.account_results[0]
        self.assertEqual(result.failed, ())
        self.assertIn("coffee", result.skipped)
        self.assertEqual(dict(result.skip_details)["coffee"], ("体力不足 13/320",))
        self.assertFalse(task.lw_can_retry_failed_items())
        self.assertEqual(self.saved()["passes"][0]["details"]["coffee"], ["体力不足 13/320"])
        # 重启后读回来, 原因还在
        restored = task._lw_results_from_state(self.store.load())[0]
        self.assertEqual(dict(restored.skip_details)["coffee"], ("体力不足 13/320",))

    def test_next_round_sees_todays_earlier_success(self):
        make_routine(self.store, {}).lw_run_daily()
        seen = {}

        def remember(child):
            seen["at"] = child.lw_today_success_at
            return True

        again = make_routine(self.store, {"coffee": remember})
        again.lw_run_daily()

        self.assertRegex(seen["at"], r"^\d\d:\d\d$")
        self.assertIn("coffee", self.saved()["day_success"]["default"])

    def test_first_run_of_the_day_has_no_earlier_success(self):
        seen = {}

        def remember(child):
            seen["at"] = child.lw_today_success_at
            return True

        make_routine(self.store, {"coffee": remember}).lw_run_daily()

        self.assertIsNone(seen["at"])


class TestStaminaShort(unittest.TestCase):
    def make(self, text, success_at=None):
        from src.lw.daily_skip import DailySkipMixin

        task = DailySkipMixin()
        task.log_info = Mock()
        task.log_warning = Mock()
        task.lw_stamina_text = text
        task.lw_today_success_at = success_at
        return task

    def test_read_stamina_below_cost_is_nothing_to_do_today(self):
        task = self.make("13/320", success_at="01:55")

        task.lw_stamina_short(13, 40)

        self.assertIn("体力不足 13/320", task.lw_daily_skip_reason)
        self.assertIn("今天 01:55 已刷过", task.lw_daily_skip_reason)

    def test_unread_stamina_stays_a_failure(self):
        for stamina, text in ((-1, None), (0, None)):
            task = self.make(text)

            task.lw_stamina_short(stamina, 40)

            self.assertIsNone(task.lw_daily_skip_reason)
            task.log_warning.assert_called_once()


class TestCinemaAlreadyDated(unittest.TestCase):
    def make(self, red_ratio):
        from types import SimpleNamespace

        from src.lw.cinema_ext import CinemaDateTaskExtMixin
        from src.lw.daily_skip import DailySkipMixin

        class _Task(CinemaDateTaskExtMixin, DailySkipMixin):
            height = 1440

        task = _Task()
        task.log_info = Mock()
        task.box_of_screen = Mock(return_value="icon_box")
        task.calculate_color_percentage = Mock(return_value=red_ratio)
        task.lw_today_success_at = None
        return task, SimpleNamespace(y=895, height=50, name="法帝娅")

    def test_red_hangup_means_dated_today(self):
        task, name = self.make(0.2)

        self.assertTrue(task.lw_target_already_dated(name, "法帝娅"))
        self.assertIn("今天已约过 法帝娅", task.lw_daily_skip_reason)
        self.assertIn("可能是手动约的", task.lw_daily_skip_reason)

    def test_no_red_keeps_looking(self):
        task, name = self.make(0.0)

        self.assertFalse(task.lw_target_already_dated(name, "法帝娅"))
        self.assertIsNone(task.lw_daily_skip_reason)


if __name__ == "__main__":
    unittest.main()
