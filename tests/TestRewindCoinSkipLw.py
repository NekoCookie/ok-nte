"""[lw] 自动倒带投币的「跳过识别(只投币)」: 结算后不看槽位, 直接关闭进入下一轮."""

import unittest
from types import MethodType
from unittest.mock import Mock

from src.tasks.onetime import AutoRewindCoinTask as rewind
from src.tasks.onetime.AutoRewindCoinTask import AutoRewindCoinTask


def _task(action_mode, *, rounds=2, start_on_settlement=False):
    task = Mock()
    for name in dir(AutoRewindCoinTask):
        if name.startswith("CONF_"):
            setattr(task, name, getattr(AutoRewindCoinTask, name))
    task.NAME = AutoRewindCoinTask.NAME
    task.config = {
        task.CONF_ACTION_MODE: action_mode,
        task.CONF_MAX_ROUNDS: rounds,
        task.CONF_PLAY_MODE: "",
    }
    for name in ("_process_settlement_page", "_get_nonneg_int", "_get_float"):
        setattr(task, name, MethodType(getattr(AutoRewindCoinTask, name), task))
    task._merge_stats = AutoRewindCoinTask._merge_stats
    task._is_settlement_screen.return_value = start_on_settlement
    task._read_balance.return_value = 10000
    task._read_pull_cost.return_value = 100
    task._wait_settlement_layout.return_value = "ten"
    task._read_current_drive_info.side_effect = lambda idx: rewind.DriveBlockInfo(idx)
    return task


class TestRewindCoinSkip(unittest.TestCase):
    def test_option_is_selectable_and_default_is_unchanged(self):
        self.assertIn(rewind.ACTION_MODE_SKIP, rewind.ACTION_MODE_OPTIONS)
        self.assertEqual(rewind.ACTION_MODE_OPTIONS[0], rewind.ACTION_MODE_BOTH)

    def test_skip_closes_each_settlement_without_touching_slots(self):
        task = _task(rewind.ACTION_MODE_SKIP)
        self.assertTrue(AutoRewindCoinTask.do_run(task))
        self.assertEqual(task._insert_coin_and_wait_settlement.call_count, 2)
        self.assertEqual(task._close_settlement.call_count, 2)
        task._select_slot.assert_not_called()
        task._read_current_drive_info.assert_not_called()
        task._ensure_button_state.assert_not_called()

    def test_skip_also_closes_a_settlement_left_open_at_start(self):
        task = _task(rewind.ACTION_MODE_SKIP, rounds=1, start_on_settlement=True)
        self.assertTrue(AutoRewindCoinTask.do_run(task))
        self.assertEqual(task._close_settlement.call_count, 2)
        task._wait_settlement_layout.assert_not_called()
        task._select_slot.assert_not_called()

    def test_skip_still_stops_when_settlement_cannot_be_closed(self):
        task = _task(rewind.ACTION_MODE_SKIP)
        task._close_settlement.return_value = False
        AutoRewindCoinTask.do_run(task)
        self.assertEqual(task._insert_coin_and_wait_settlement.call_count, 1)

    def test_record_only_mode_still_inspects_every_slot(self):
        task = _task(rewind.ACTION_MODE_NONE, rounds=1)
        AutoRewindCoinTask.do_run(task)
        self.assertEqual(task._read_current_drive_info.call_count, 10)
        task._ensure_button_state.assert_not_called()


if __name__ == "__main__":
    unittest.main()
