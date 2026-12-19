"""[lw] 商店购买纽扣不够买完时, 日常最后刷 999、返回登录回大世界再补买 (用户 2026-12-18)."""

import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.lw.daily_routine_ext import DailyRoutineExtMixin
from src.lw.dsd_loot import CONF_DRY, CONF_TRACE
from src.tasks.NTEOneTimeTask import NTEOneTimeTask
from src.tasks.daily.DailyRoutineTask import DailyRoutineTask, _RoutineStatus
from src.lw.store_ext import CONF_FARM_ROUNDS, StoreTaskExtMixin
from src.tasks.daily.store.contracts import StoreFlow, StorePurchaseResult

UNIT = "event_999nights_item_heterogeneous_unit"


def _with_info(obj):
    obj.info = {}
    obj.info_set = lambda key, value: obj.info.__setitem__(key, value)
    return obj


class TestStoreItemsLeft(unittest.TestCase):
    def _store(self, still_on_sale):
        store = SimpleNamespace(
            next_frame=Mock(),
            log_info=Mock(),
            find_one=Mock(return_value=object() if still_on_sale else None),
        )
        return _with_info(store)

    def test_item_still_on_sale_after_buying_max_is_left(self):
        store = self._store(still_on_sale=True)
        result = StorePurchaseResult("nine_nights", bought=[UNIT])

        self.assertEqual(StoreTaskExtMixin.lw_note_items_left(store, "box", result), [UNIT])
        self.assertEqual(store.lw_items_left, [UNIT])
        self.assertEqual(store.info["已购买"], "异构单元")
        self.assertEqual(store.info["没买完(纽扣不够)"], "异构单元")

    def test_sold_out_item_is_not_left(self):
        store = self._store(still_on_sale=False)
        result = StorePurchaseResult("nine_nights", bought=[UNIT])

        self.assertEqual(StoreTaskExtMixin.lw_note_items_left(store, "box", result), [])

    def test_purchase_reports_to_the_task_hook(self):
        task = Mock()
        task.box_of_screen.return_value = "box"
        task.find_one.return_value = object()
        flow = StoreFlow(task)
        flow.ITEM_LABELS = (UNIT,)
        flow.buy_item = Mock(return_value=True)

        result = flow.purchase()

        task.lw_note_items_left.assert_called_once_with("box", result)


class TestDailyFarmsAndRebuys(unittest.TestCase):
    def _routine(self, left, rounds=3):
        calls = []
        farm = SimpleNamespace(
            name="九百九十九夜",
            config={"循环次数": 0, "位置": "x"},
            CONF_ROUNDS="循环次数",
            info={"own": 1},
        )

        def farm_run():
            calls.append(("farm", dict(farm.config)))
            farm.info["当前轮次"] = "3/3"  # written while the farm runs

        farm.do_run = Mock(side_effect=farm_run)
        store = _with_info(SimpleNamespace(lw_items_left=list(left), name="商店购买"))

        def buy(task_id, _task):
            store.info.clear()  # RU clears a task's info when it starts
            routine.task_status[task_id] = _RoutineStatus.SUCCESS
            calls.append(("buy", task_id))

        @contextmanager
        def context(task_id, task, task_config=None):
            original = task.config
            task.config = task_config
            try:
                yield task
            finally:
                task.config = original

        routine = SimpleNamespace(
            daily_task_config=Mock(return_value={CONF_FARM_ROUNDS: rounds}),
            get_task_by_class=Mock(return_value=farm),
            _active_task_context=context,
            back_to_login=Mock(side_effect=lambda: calls.append(("relog",))),
            ensure_main=Mock(side_effect=lambda: calls.append(("main",))),
            _execute_routine_item=Mock(side_effect=buy),
            lw_record_task_failure=Mock(),
            task_status={"store_purchase": _RoutineStatus.SUCCESS},
            info_set=Mock(),
            log_info=Mock(),
            log_warning=Mock(),
            log_error=Mock(),
        )
        return routine, farm, store, calls

    @patch.object(NTEOneTimeTask, "run")
    def test_single_store_farms_once_then_uses_rebuy_status_without_batch_progress(self, prepare):
        fixture, farm, store, calls = self._routine([], rounds=3)
        routine = object.__new__(DailyRoutineTask)
        routine._active_routine_task = None
        routine.sleep_check_interval = farm.sleep_check_interval = store.sleep_check_interval = 0.2
        routine.task_for_id = Mock(return_value=store)
        routine.daily_task_config = fixture.daily_task_config
        routine.get_task_by_class = fixture.get_task_by_class
        routine.back_to_login = fixture.back_to_login
        routine.ensure_main = Mock()
        routine.info_set = routine.log_info = Mock()
        routine.lw_show_routine_progress = Mock()
        store.enabled = store.running = False
        store.config = {}
        store.info_clear = store.info.clear
        store.on_daily_end = Mock()

        def buy():
            calls.append(("buy",))
            store.lw_items_left = [UNIT]
            return False

        store.do_run = buy
        routine.request_single_task("store_purchase")
        routine.run()
        self.assertEqual([call[0] for call in calls], ["buy", "farm", "relog", "buy"])
        self.assertEqual(routine.task_status, {"store_purchase": _RoutineStatus.FAILED})
        self.assertEqual(store.info["阶段"], "补买失败")
        prepare.assert_called_once()
        routine.lw_show_routine_progress.assert_not_called()
        store.on_daily_end.assert_not_called()

        # A later failure before the shop opens must not reuse the previous shortage.
        calls.clear()
        store.do_run = Mock(return_value=False)
        routine.request_single_task("store_purchase")
        routine.run()
        self.assertEqual(calls, [])

    def test_left_items_farm_999_then_relog_to_the_world_and_buy_again(self):
        routine, farm, store, calls = self._routine([UNIT], rounds=3)

        DailyRoutineExtMixin.lw_after_routine_items(routine, {"store_purchase": store})

        self.assertEqual(
            calls,
            [
                ("farm", {"循环次数": 3, "位置": "x", CONF_DRY: 30, CONF_TRACE: True}),
                ("relog",), ("main",), ("buy", "store_purchase"),
            ],
        )
        self.assertEqual(farm.config["循环次数"], 0)  # 999 自己保存的轮数不变
        self.assertEqual(store.lw_items_left, [])
        # The store page keeps what the farm showed, the farm gets its own info back.
        self.assertEqual(store.info["当前轮次"], "3/3")
        self.assertEqual(store.info["阶段"], "刷完九百九十九夜, 已补买")
        self.assertEqual(farm.info, {"own": 1})

    def test_failing_to_get_back_to_the_world_fails_the_item_not_the_routine(self):
        routine, _farm, store, calls = self._routine([UNIT])
        routine.back_to_login.side_effect = RuntimeError("主界面检测失败")

        DailyRoutineExtMixin.lw_after_routine_items(routine, {"store_purchase": store})

        self.assertNotIn(("buy", "store_purchase"), calls)
        self.assertEqual(routine.task_status["store_purchase"], _RoutineStatus.FAILED)
        routine.lw_record_task_failure.assert_called_once()

    def test_zero_rounds_farms_without_a_limit(self):
        routine, _farm, store, calls = self._routine([UNIT], rounds=0)

        DailyRoutineExtMixin.lw_after_routine_items(routine, {"store_purchase": store})

        self.assertEqual(calls[0][1]["循环次数"], 0)

    def test_store_threshold_and_diagnostics_do_not_change_standalone_config(self):
        routine, farm, store, calls = self._routine([UNIT], rounds=8)
        farm.config.update({CONF_DRY: 0, CONF_TRACE: True})
        routine.daily_task_config.return_value.update({CONF_DRY: 20, CONF_TRACE: False})
        DailyRoutineExtMixin.lw_after_routine_items(routine, {"store_purchase": store})
        self.assertEqual(calls[0][1][CONF_DRY], 20)
        self.assertFalse(calls[0][1][CONF_TRACE])
        self.assertEqual(farm.config[CONF_DRY], 0)
        self.assertTrue(farm.config[CONF_TRACE])

    def test_bought_out_or_minus_one_does_nothing(self):
        routine, _farm, store, calls = self._routine([])
        DailyRoutineExtMixin.lw_after_routine_items(routine, {"store_purchase": store})
        self.assertEqual(calls, [])

        routine, _farm, store, calls = self._routine([UNIT], rounds=-1)
        DailyRoutineExtMixin.lw_after_routine_items(routine, {"store_purchase": store})
        self.assertEqual(calls, [])

        DailyRoutineExtMixin.lw_after_routine_items(routine, {})
        self.assertEqual(calls, [])

    def test_a_failed_farm_still_goes_back_and_buys(self):
        routine, farm, store, calls = self._routine([UNIT])
        farm.do_run.side_effect = RuntimeError("boom")

        DailyRoutineExtMixin.lw_after_routine_items(routine, {"store_purchase": store})

        self.assertEqual(calls, [("relog",), ("main",), ("buy", "store_purchase")])
        routine.log_error.assert_called_once()


if __name__ == "__main__":
    unittest.main()
