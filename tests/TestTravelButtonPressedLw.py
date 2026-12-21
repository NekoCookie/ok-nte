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
        task = object.__new__(BaseNTETask)
        task.get_box_by_name = mock.Mock(return_value=Box(2133, 1233, 66, 109))
        task.width_of_screen = lambda ratio: ratio * 2560
        task.find_one = mock.Mock(return_value=None)  # RU's grey template misses it
        task.log_info = mock.Mock()
        frame = _frame_with(cv2.imread(CARD), CARD_ORIGIN)

        with mock.patch.object(BaseNTETask, "frame", new=frame), mock.patch(
            "src.lw.hunter_treasure.save_diag_frame", return_value="x.png"
        ) as save:
            btn = task.find_traval_button()

        self.assertEqual(btn.name, "travel_button_pressed")
        save.assert_called_once_with(frame, "travel_btn_pressed")


if __name__ == "__main__":
    unittest.main()
