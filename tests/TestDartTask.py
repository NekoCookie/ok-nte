import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import TaskDisabledException

from src.tasks.AutoHeistTask import AutoHeistTask
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.daily.FurnitureTask import FurnitureTask
from src.tasks.DartTask import DartTask
from src.tasks.mixin.RoundMixin import RoundState
from src.tasks.NTEOneTimeTask import NTEOneTimeTask


def ocr_result(text):
    return [SimpleNamespace(name=text)] if text is not None else []


class TestDartTask(unittest.TestCase):
    def _task(self, rounds=1, tickets=("100",)):
        task = object.__new__(DartTask)
        task.name = "噗卡乐园 - 命中幸运星"
        task.config = {task.CONF_ROUNDS: rounds}
        task._round_state = RoundState()
        task.ticket = -1
        task.info = {}
        task.info_set = lambda key, value: task.info.__setitem__(key, value)
        task.log_info = Mock()
        task.log_warning = Mock()
        task.log_error = Mock()
        task.sleep = Mock()
        task.click = Mock()
        task.box_of_screen = Mock(return_value=object())
        task.find_confirm = Mock(return_value=True)
        task.wait_click_confirm = Mock(return_value=True)
        task.ocr = Mock(side_effect=[ocr_result(text) for text in tickets])
        task.interact_with_npc = Mock()
        return task

    def test_finite_rounds_count_results_and_quit_without_extra_retry(self):
        task = self._task(rounds=2, tickets=("100", "200"))
        task.find_confirm.side_effect = [False, True, False, True]

        task.do_run()

        self.assertEqual(task.info[task.INFO_SUCCESS_COUNT], 2)
        self.assertEqual(task.current_round, 2)
        self.assertEqual(task.click.call_count, 2)
        self.assertEqual(
            [call.kwargs["range"] for call in task.wait_click_confirm.call_args_list],
            [task.RETRY, task.QUIT],
        )
        self.assertFalse(task.begin_round())

    def test_unchanged_positive_tickets_stop_infinite_rounds_and_quit(self):
        task = self._task(rounds=0, tickets=("12,300", "12,300"))

        task.do_run()

        self.assertEqual(task.info[task.INFO_SUCCESS_COUNT], 2)
        self.assertEqual(task.info[task.INFO_STOP_REASON], "星票已满")
        self.assertFalse(task.has_remaining_rounds())
        self.assertEqual(
            [call.kwargs["range"] for call in task.wait_click_confirm.call_args_list],
            [task.RETRY, task.QUIT],
        )

    def test_invalid_ticket_ocr_does_not_stop_or_replace_valid_baseline(self):
        task = self._task(tickets=("100", None, "0", "?", "200", "200"))

        for _ in range(5):
            self.assertFalse(task.check_ticket())
        self.assertEqual(task.ticket, 200)
        self.assertTrue(task.check_ticket())

    def test_restart_clears_ticket_baseline_and_stop_state(self):
        task = self._task(tickets=("100",))
        task.ticket = 100
        task.stop_rounds(reason="星票已满")

        task.do_run()

        self.assertEqual(task.info[task.INFO_SUCCESS_COUNT], 1)
        self.assertIsNone(task.info[task.INFO_STOP_REASON])
        self.assertFalse(task._round_state.stop_requested)

    def test_cancellation_propagates_without_counting_unfinished_round(self):
        task = self._task()
        task.find_confirm.return_value = False
        task.sleep.side_effect = TaskDisabledException()

        with patch.object(NTEOneTimeTask, "run"), self.assertRaises(TaskDisabledException):
            task.run()

        self.assertEqual(task.info[task.INFO_SUCCESS_COUNT], 0)
        task.wait_click_confirm.assert_not_called()

    def test_npc_interaction_waits_then_enters_with_claim_handling_disabled(self):
        task = self._task()
        task.is_in_team = Mock(side_effect=[True, False])
        task.find_interac = Mock(return_value=True)
        task.send_interac = Mock(return_value=True)

        def wait_until(condition, **kwargs):
            if action := kwargs.get("pre_action"):
                action()
            return condition()

        task.wait_until = Mock(side_effect=wait_until)

        DartTask.interact_with_npc(task)

        task.send_interac.assert_called_once_with(handle_claim=False)
        task.wait_click_confirm.assert_called_once_with(range=(0.784, 0.863, 0.855, 0.948))
        for call in task.wait_until.call_args_list:
            self.assertEqual(call.kwargs["time_out"], 10)
            self.assertTrue(call.kwargs["raise_if_not_found"])

    def test_npc_wait_failure_prevents_game_entry_and_clicks(self):
        task = self._task()
        task.is_in_team = Mock(return_value=True)
        task.find_interac = Mock(return_value=False)
        task.wait_until = Mock(side_effect=RuntimeError("NPC unavailable"))

        with self.assertRaisesRegex(RuntimeError, "NPC unavailable"):
            DartTask.interact_with_npc(task)

        task.wait_click_confirm.assert_not_called()
        task.click.assert_not_called()

    def test_common_parser_handles_separators_fragments_and_missing_numbers(self):
        task = self._task()
        cases = [
            (None, 0),
            ([], 0),
            (ocr_result("?"), 0),
            (ocr_result("星票 52,600"), 52600),
            (ocr_result("12.345"), 12345),
            ([SimpleNamespace(name="12,"), SimpleNamespace(name="300")], 12300),
        ]
        for result, expected in cases:
            with self.subTest(result=result):
                self.assertEqual(BaseNTETask.parse_ocr_number(task, result), expected)

    def test_heist_rewards_use_common_parser_without_changing_result_tuple(self):
        task = object.__new__(AutoHeistTask)
        task.ocr = Mock(side_effect=[ocr_result("12,345"), ocr_result("6.789")])

        self.assertEqual(task.get_heist_rewards(), (12345, 6789))

    def test_existing_furniture_record_skips_combat_and_returns_success(self):
        task = object.__new__(FurnitureTask)
        task.ocr = Mock(return_value=ocr_result("1,000"))
        task.combat_once = Mock()
        task.ensure_main = Mock()

        def wait_click_confirm(**kwargs):
            kwargs["on_found"]()
            return True

        task.wait_click_confirm = Mock(side_effect=wait_click_confirm)

        self.assertTrue(task.claim_mammon())
        task.combat_once.assert_not_called()
        task.ensure_main.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
