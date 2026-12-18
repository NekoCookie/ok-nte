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


if __name__ == "__main__":
    unittest.main()
