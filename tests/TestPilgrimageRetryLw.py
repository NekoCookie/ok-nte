"""[lw] 异象巡礼奖励页"再次挑战"原地连打同一目标。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from src.lw.pilgrimage_ext import retry_same_target


def _task(screens, retry_shown=True, retry_clicked=True):
    """``screens``: one ``(confirm_box_or_None, in_team)`` per wait step after the retry click."""
    task = SimpleNamespace(
        REWARD_RETRY_BOX=("retry",),
        CHALLENGE_CONFIRM_BOX=("challenge",),
        TEAM_CONFIRM_BOX=("team",),
        log_info=Mock(),
        log_warning=Mock(),
        operate_click=Mock(),
    )
    task.box_of_screen = lambda *coords, **_kw: coords[0]
    state = {"screen": (None, False)}
    task.find_confirm = Mock(
        side_effect=lambda box: (retry_shown and box == "retry")
        or (box if state["screen"][0] == box else None)
    )
    task.wait_click_confirm = Mock(return_value=retry_clicked)
    task.is_in_team = lambda: state["screen"][1]

    def wait_until(condition, time_out=0, settle_time=0):
        for screen in screens:
            state["screen"] = screen
            if condition():
                return True
        return False

    task.wait_until = wait_until
    return task


class TestPilgrimageRetry(unittest.TestCase):
    def test_retry_confirms_dialogs_then_fights_in_place(self):
        task = _task([("challenge", False), ("team", False), (None, False), (None, True)])

        self.assertTrue(retry_same_target(task))

        task.wait_click_confirm.assert_called_once_with(range="retry", raise_if_not_found=False)
        clicked = [c.args[0] for c in task.operate_click.call_args_list]
        self.assertEqual(clicked, ["challenge", "team"])

    def test_no_retry_button_leaves_the_page_alone(self):
        task = _task([], retry_shown=False)

        self.assertFalse(retry_same_target(task))
        task.wait_click_confirm.assert_not_called()

    def test_retry_that_never_gets_back_in_falls_back(self):
        task = _task([(None, False)] * 3)

        self.assertFalse(retry_same_target(task))
        task.log_warning.assert_called_once()

    def test_retry_click_that_does_nothing_falls_back(self):
        task = _task([], retry_clicked=False)

        self.assertFalse(retry_same_target(task))


if __name__ == "__main__":
    unittest.main()
