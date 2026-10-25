"""[lw] 自动炭团: 黑球峰值, 血条目标和守卫主循环分支."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np

from src.lw.cake_guard_ext import CakeGuardTaskMixin, GuardTarget, ball_column_peak, bar_target


class _Stop(Exception):
    pass


class TestVision(unittest.TestCase):
    def test_dark_mass_in_sky_gives_its_column(self):
        frame = np.full((1080, 1920, 3), 220, dtype=np.uint8)
        frame[100:400, 1200:1500] = 10
        x, peak = ball_column_peak(frame)
        self.assertAlmostEqual(x, 1350 / 1920, delta=0.03)
        self.assertGreater(peak, 0.5)

    def test_dark_ground_is_ignored(self):
        frame = np.full((1080, 1920, 3), 220, dtype=np.uint8)
        frame[700:1000, 600:1200] = 10
        self.assertLess(ball_column_peak(frame)[1], 0.01)

    def test_bar_target_uses_median(self):
        centers = [(1000, 300), (1100, 310), (1050, 305), (100, 800)]
        self.assertEqual(bar_target(centers), (1025.0, 307.5))
        self.assertIsNone(bar_target([]))


class _FakeTask(CakeGuardTaskMixin):
    def __init__(self, screens, words=""):
        self.default_config, self.config_description = {}, {}
        self.configure_cake_guard()
        self.config = dict(self.default_config, **{self.CONF_CARD_WORDS: words})
        # Each screen: (in_combat, in_team, ocr texts, guard target kind or None).
        self.screens = iter(screens)
        self.screen = None
        self.log_info = self.log_error = self.info_set = MagicMock()
        self.operate_click = MagicMock(return_value=True)
        self.lw_combat_run = MagicMock()
        self.walk_toward_enemies = MagicMock()
        self.scan_step = MagicMock()
        self.click = MagicMock()
        self.sleep = MagicMock()

    def next_frame(self):
        try:
            self.screen = next(self.screens)
        except StopIteration:
            raise _Stop from None

    def in_combat(self):
        return self.screen[0]

    def is_in_team(self):
        return self.screen[1]

    def ocr(self, threshold):
        return [SimpleNamespace(name=name) for name in self.screen[2]]

    def guard_target(self):
        kind = self.screen[3]
        return GuardTarget(kind, object()) if kind else None


class TestCakeGuardLoop(unittest.TestCase):
    def run_task(self, task):
        with self.assertRaises(_Stop):
            task.cake_guard_run()

    def test_walks_toward_monsters_after_losing_target(self):
        task = _FakeTask([(True, True, [], None), (False, True, [], "enemy")])
        self.run_task(task)
        task.lw_combat_run.assert_called_once()
        task.walk_toward_enemies.assert_called_once()
        task.scan_step.assert_not_called()

    def test_attacks_while_staying_at_cake(self):
        task = _FakeTask([(False, True, [], "cake")])
        self.run_task(task)
        task.click.assert_called_once()
        task.walk_toward_enemies.assert_not_called()
        task.scan_step.assert_not_called()

    def test_empty_turn_waits_with_attacks_instead_of_spinning(self):
        nothing = (False, True, [], None)
        task = _FakeTask([nothing] * 7)
        self.run_task(task)
        self.assertEqual(task.scan_step.call_count, task.SCAN_STEPS_PER_TURN)
        # After a full empty turn the next frames are spent attacking, not turning.
        self.assertEqual(task.click.call_count, 2)

    def test_card_screen_clicks_highest_priority_word(self):
        task = _FakeTask([(False, False, ["普通卡", "强力卡", "确认"], None)],
                         words="强力卡/确认")
        self.run_task(task)
        task.operate_click.assert_called_once()
        self.assertEqual(task.operate_click.call_args.args[0].name, "强力卡")

    def test_combat_wins_over_card_words(self):
        task = _FakeTask([(True, False, ["强力卡"], None)], words="强力卡")
        self.run_task(task)
        task.lw_combat_run.assert_called_once()
        task.operate_click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
