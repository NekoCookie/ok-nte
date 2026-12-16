"""[lw] LW stop request for RoundMixin rounds."""

import unittest

from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.mixin.RoundMixin import RoundState


class TestLwRoundsStop(unittest.TestCase):
    def _make_task(self):
        task = object.__new__(BaseNTETask)
        task.name = "测试任务"
        task.config = {task.CONF_ROUNDS: "3"}
        task._round_state = RoundState()
        task.info = {}
        task.logs = []
        task.info_set = lambda key, value: task.info.__setitem__(key, value)
        task.log_info = lambda message, **kwargs: task.logs.append(("info", message, kwargs))
        task.log_error = lambda message: task.logs.append(("error", message, {}))
        return task

    def test_stop_blocks_active_and_future_rounds_without_losing_counts(self):
        for total in (0, 3):
            with self.subTest(total=total):
                task = self._make_task()
                task.config[task.CONF_ROUNDS] = total
                task.start_rounds()
                self.assertTrue(task.begin_round())
                task.add_success()
                self.assertTrue(task.begin_round())

                task.stop_rounds(reason="星票已满")
                task.config[task.CONF_ROUNDS] = 10

                self.assertFalse(task.begin_round())
                self.assertFalse(task.has_remaining_rounds())
                self.assertEqual(task.current_round, 2)
                self.assertEqual(task.info[task.INFO_SUCCESS_COUNT], 1)
                self.assertEqual(task.info[task.INFO_STOP_REASON], "星票已满")

    def test_start_clears_previous_stop_request_and_reason(self):
        task = self._make_task()
        task.start_rounds()
        task.stop_rounds(reason="星票已满")

        task.start_rounds()

        self.assertIsNone(task.info[task.INFO_STOP_REASON])
        self.assertTrue(task.has_remaining_rounds())
        self.assertTrue(task.begin_round())


if __name__ == "__main__":
    unittest.main()
