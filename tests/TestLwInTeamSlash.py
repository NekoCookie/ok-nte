"""[lw] is_in_team finds the health bar slash when a five digit HP pushes it right (2026-12-19).

Only the health bar is kept in the image (no UID). With RU's horizontal_variance of 0.01 the
slash of "93851/93851" sat out of the search range, ensure_main pressed esc forever in 999.
"""

import unittest

from ok.test.TaskTestCase import TaskTestCase

from src.config import config
from src.tasks.onetime.DSDFarmTask import DSDFarmTask


class TestLwInTeamSlash(TaskTestCase):
    task_class = DSDFarmTask
    config = config

    def test_five_digit_hp_slash_is_found(self):
        self.set_image("tests/images/lw/hp_bar_five_digits.png")
        self.assertIsNotNone(self.task.is_in_team())

    def test_four_digit_hp_slash_is_still_found(self):
        self.set_image("tests/images/01.png")
        self.assertIsNotNone(self.task.is_in_team())

    def test_999_team_moves_right_and_returns_to_world_layout(self):
        # 1440p: 大世界偏左 9px, 两次 999 实测分别偏右 21px 和 32px。
        self.set_image("tests/images/01.png")
        task = self.task
        self.assertEqual(task.in_team(), (True, 2, 4))
        portrait = task.get_char_box(0)
        element = task.get_base_char_element_box()
        for shift in (30, 41):
            with self.subTest(shift=shift):
                self.set_image("tests/images/01.png")
                frame = task.frame
                frame[240:960, 2300:] = frame[240:960, 2300 - shift:-shift].copy()
                self.assertEqual(task.in_team(), (True, 2, 4))
                self.assertEqual(task.get_char_box(0).x, portrait.x + shift)
                self.assertEqual(task.get_base_char_element_box().x, element.x + shift)
                self.assertEqual(task._detect_current_char_once().index, 2)

        self.set_image("tests/images/02.png")
        self.assertEqual(task.in_team(), (True, 1, 4))
        self.assertEqual(task.get_char_box(0).x, portrait.x)


if __name__ == "__main__":
    unittest.main()
