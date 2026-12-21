"""[lw] The map's travel button stuck in its pressed (pink) state still counts as shown."""

import unittest
from unittest import mock

import cv2
import numpy as np
from ok import Box

from src.lw.travel_button import find_pressed_travel_button
from src.tasks.BaseNTETask import BaseNTETask

# 2026-12-21: a card's "传送" button stayed pink until the real mouse moved over it.
CARD = "tests/images/lw/travel_btn_pressed_card_1840_1150.png"
CARD_ORIGIN = (1840, 1150)
GREY_TEMPLATE = "assets/templates/teleport_2560x1440_2133_1233.png"
# Same area find_traval_button searches on a 2560x1440 frame.
SEARCH_BOX = Box(2133, 1211, 427, 131)


def _frame_with(image, origin, fill=0):
    frame = np.full((1440, 2560, 3), fill, dtype=np.uint8)
    x, y = origin
    frame[y : y + image.shape[0], x : x + image.shape[1]] = image
    return frame


class TestPressedTravelButton(unittest.TestCase):
    def test_pressed_button_is_found(self):
        frame = _frame_with(cv2.imread(CARD), CARD_ORIGIN)

        btn = find_pressed_travel_button(frame, SEARCH_BOX)

        self.assertIsNotNone(btn)
        self.assertGreater(btn.confidence, 0.95)
        # The pink button spans x 1882-2519, y 1238-1331 on that screenshot.
        x, y = btn.center()
        self.assertTrue(1882 <= x <= 2519 and 1238 <= y <= 1331, (x, y))

    def test_pressed_button_is_found_on_a_1080p_frame(self):
        frame = cv2.resize(_frame_with(cv2.imread(CARD), CARD_ORIGIN), (1920, 1080))
        scale = 1920 / 2560
        box = Box(
            round(SEARCH_BOX.x * scale),
            round(SEARCH_BOX.y * scale),
            round(SEARCH_BOX.width * scale),
            round(SEARCH_BOX.height * scale),
        )

        self.assertIsNotNone(find_pressed_travel_button(frame, box))

    def test_grey_button_is_not_taken_for_pressed(self):
        frame = _frame_with(cv2.imread(GREY_TEMPLATE), (2455, 1233), fill=178)

        self.assertIsNone(find_pressed_travel_button(frame, SEARCH_BOX))

    def test_find_traval_button_falls_back_to_the_pressed_button(self):
        task = self._task()
        with self._frame(_frame_with(cv2.imread(CARD), CARD_ORIGIN)), mock.patch(
            "src.lw.hunter_treasure.save_diag_frame", return_value="x.png"
        ) as save, self._at(10.0):
            btn = task.find_traval_button()

        self.assertEqual(btn.name, "travel_button_pressed")
        save.assert_not_called()  # 刚点下去的一闪不算卡住
        task.log_info.assert_not_called()

    def test_pink_lasting_a_second_is_logged_as_stuck_and_when_it_ends(self):
        task = self._task()
        pressed = _frame_with(cv2.imread(CARD), CARD_ORIGIN)
        with mock.patch("src.lw.hunter_treasure.save_diag_frame", return_value="x.png") as save:
            for t in (10.0, 10.4, 10.8, 11.2, 11.6):
                with self._frame(pressed), self._at(t):
                    self.assertIsNotNone(task.find_traval_button())
            with self._frame(np.zeros((1440, 2560, 3), np.uint8)), self._at(12.0):
                self.assertIsNone(task.find_traval_button())

        save.assert_called_once_with(pressed, "travel_btn_stuck")
        logs = [call.args[0] for call in task.log_info.call_args_list]
        self.assertEqual(len(logs), 2)
        self.assertIn("卡在按下状态", logs[0])
        self.assertIn("之前的点击", logs[0])
        self.assertIn("不再是粉色", logs[1])

    def test_separate_flashes_are_not_stuck(self):
        task = self._task()
        pressed = _frame_with(cv2.imread(CARD), CARD_ORIGIN)
        with mock.patch("src.lw.hunter_treasure.save_diag_frame") as save:
            for t in (10.0, 10.2, 11.0, 11.2, 12.0):  # 每段之间隔 0.8 秒, 各自不到 1 秒
                with self._frame(pressed), self._at(t):
                    task.find_traval_button()

        save.assert_not_called()

    @staticmethod
    def _task():
        task = object.__new__(BaseNTETask)
        task.get_box_by_name = mock.Mock(return_value=Box(2133, 1233, 66, 109))
        task.width_of_screen = lambda ratio: ratio * 2560
        task.find_one = mock.Mock(return_value=None)  # RU's grey template misses it
        task.log_info = mock.Mock()
        return task

    @staticmethod
    def _frame(frame):
        return mock.patch.object(BaseNTETask, "frame", new=frame)

    @staticmethod
    def _at(seconds):
        return mock.patch("src.utils.clock.now", return_value=seconds)


class TestClickTrace(unittest.TestCase):
    def test_plain_click_is_recorded_without_cursor_move(self):
        from ok import BaseTask

        from src.lw import click_trace

        task = object.__new__(BaseNTETask)
        task._check_action_interval = lambda *_: True
        with mock.patch.object(BaseTask, "click", return_value=True), mock.patch.object(
            BaseNTETask, "hwnd", new=None, create=True
        ), mock.patch.object(BaseNTETask, "executor", new=None, create=True):
            task.click(2135, 1254, name="派遣")

        rec = click_trace.recent()[-1]
        got = (rec["name"], rec["x"], rec["y"], rec["move"])
        self.assertEqual(got, ("派遣", 2135, 1254, False))
        self.assertIn("不挪光标", click_trace.describe(rec))

    def test_skipped_click_is_not_recorded(self):
        from ok import BaseTask

        from src.lw import click_trace

        task = object.__new__(BaseNTETask)
        before = len(click_trace.recent(60))
        with mock.patch.object(BaseTask, "click", return_value=False), mock.patch.object(
            BaseNTETask, "hwnd", new=None, create=True
        ):
            task.click(10, 10)

        self.assertEqual(len(click_trace.recent(60)), before)


if __name__ == "__main__":
    unittest.main()
