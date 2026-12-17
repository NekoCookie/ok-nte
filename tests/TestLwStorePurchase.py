"""[lw] 商店购买纽扣不够买完时, 日常最后刷 999、返回登录回大世界再补买 (用户 2026-12-18)."""

import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

from src.lw.daily_routine_ext import DailyRoutineExtMixin
from src.lw.store_ext import CONF_FARM_ROUNDS, StoreTaskExtMixin
from src.tasks.daily.store.contracts import StoreFlow, StorePurchaseResult

UNIT = "event_999nights_item_heterogeneous_unit"


class TestStoreItemsLeft(unittest.TestCase):
    def _store(self, still_on_sale):
        store = SimpleNamespace(
            next_frame=Mock(),
            log_info=Mock(),
            find_one=Mock(return_value=object() if still_on_sale else None),
        )
        return store

    def test_item_still_on_sale_after_buying_max_is_left(self):
        store = self._store(still_on_sale=True)
        result = StorePurchaseResult("nine_nights", bought=[UNIT])

        self.assertEqual(StoreTaskExtMixin.lw_note_items_left(store, "box", result), [UNIT])
        self.assertEqual(store.lw_items_left, [UNIT])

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
        )
        farm.do_run = Mock(side_effect=lambda: calls.append(("farm", dict(farm.config))))
        store = SimpleNamespace(lw_items_left=list(left))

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
            _execute_routine_item=Mock(side_effect=lambda *a: calls.append(("buy", a[0]))),
            info_set=Mock(),
            log_info=Mock(),
            log_warning=Mock(),
            log_error=Mock(),
        )
        return routine, farm, store, calls

    def test_left_items_farm_999_then_relog_to_the_world_and_buy_again(self):
        routine, farm, store, calls = self._routine([UNIT], rounds=3)

        DailyRoutineExtMixin.lw_after_routine_items(routine, {"store_purchase": store})

        self.assertEqual(
            calls,
            [("farm", {"循环次数": 3, "位置": "x"}), ("relog",), ("main",), ("buy", "store_purchase")],
        )
        self.assertEqual(farm.config["循环次数"], 0)  # 999 自己保存的轮数不变
        self.assertEqual(store.lw_items_left, [])

    def test_zero_rounds_farms_without_a_limit(self):
        routine, _farm, store, calls = self._routine([UNIT], rounds=0)

        DailyRoutineExtMixin.lw_after_routine_items(routine, {"store_purchase": store})

        self.assertEqual(calls[0], ("farm", {"循环次数": 0, "位置": "x"}))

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
