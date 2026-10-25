"""[lw] 自动炭团: 蛋糕多尺度定位和守卫主循环分支."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

import cv2
import numpy as np

from src.lw.cake_guard_ext import CakeGuardTaskMixin, locate_cake


class _Stop(Exception):
    pass


def _textured(height, width, seed):
    rng = np.random.default_rng(seed)
    image = rng.integers(0, 255, (height // 8, width // 8, 3), dtype=np.uint8)
    return cv2.resize(image, (width, height), interpolation=cv2.INTER_NEAREST)


class TestLocateCake(unittest.TestCase):
    def setUp(self):
        self.template = _textured(136, 144, seed=1)

    def test_finds_scaled_cake_in_full_frame_pixels(self):
        frame = _textured(1080, 1920, seed=2)
        # Frame 1920 wide vs source 2000: scale 0.75 of the source template.
        w, h = round(144 * 0.96 * 0.75), round(136 * 0.96 * 0.75)
        frame[400:400 + h, 700:700 + w] = cv2.resize(self.template, (w, h))
        match = locate_cake(frame, self.template, threshold=0.6)
        self.assertIsNotNone(match)
        self.assertEqual(match.scale, 0.75)
        self.assertLess(abs(match.x - 700), 6)
        self.assertLess(abs(match.y - 400), 6)

    def test_missing_cake_returns_none(self):
        self.assertIsNone(locate_cake(_textured(1080, 1920, seed=3), self.template, 0.6))
        self.assertIsNone(locate_cake(None, self.template, 0.6))


class _FakeTask(CakeGuardTaskMixin):
    def __init__(self, screens, words=""):
        self.default_config, self.config_description = {}, {}
        self.configure_cake_guard()
        self.config = dict(self.default_config, **{self.CONF_CARD_WORDS: words})
        # Each screen: (in_combat, in_team, ocr texts, near cake after walking).
        self.screens = iter(screens)
        self.screen = None
        self.log_info = self.log_error = self.info_set = MagicMock()
        self.operate_click = MagicMock(return_value=True)
        self.lw_combat_run = MagicMock()
        self.middle_click = MagicMock()
        self.walk_to_box = MagicMock()
        self.rotate_and_find = MagicMock()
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

    def find_cake(self):
        return object()

    def near_cake(self):
        return self.screen[3]


class TestCakeGuardLoop(unittest.TestCase):
    def run_task(self, task):
        with self.assertRaises(_Stop):
            task.cake_guard_run()

    def test_returns_to_cake_after_losing_target(self):
        task = _FakeTask([(True, True, [], False), (False, True, [], True)])
        self.run_task(task)
        task.lw_combat_run.assert_called_once()
        task.walk_to_box.assert_called_once()
        task.operate_click.assert_not_called()

    def test_card_screen_clicks_highest_priority_word(self):
        task = _FakeTask([(False, False, ["普通卡", "强力卡", "确认"], False)],
                         words="强力卡/确认")
        self.run_task(task)
        task.operate_click.assert_called_once()
        self.assertEqual(task.operate_click.call_args.args[0].name, "强力卡")
        task.walk_to_box.assert_not_called()

    def test_combat_wins_over_card_words(self):
        task = _FakeTask([(True, False, ["强力卡"], False)], words="强力卡")
        self.run_task(task)
        task.lw_combat_run.assert_called_once()
        task.operate_click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
