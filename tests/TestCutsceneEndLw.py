"""[lw] A cutscene ends only once the team HUD stays on screen."""

import unittest
from types import SimpleNamespace
from unittest import mock

from src.char.BaseChar import BaseChar


def _char(hud):
    """A character whose task shows ``hud`` frame by frame, then the HUD for good."""

    frames = iter(hud)
    char = BaseChar.__new__(BaseChar)
    char.logger = mock.Mock()
    char.clock = SimpleNamespace(now=lambda: 0.0)
    char.reads = 0

    def is_in_team():
        char.reads += 1
        return next(frames, True)

    char.task = SimpleNamespace(is_in_team=is_in_team, in_animation=False)
    char.sleep = mock.Mock()
    return char


class TestCutsceneEnd(unittest.TestCase):
    def test_a_flash_of_the_hud_inside_the_cutscene_does_not_end_it(self):
        # Live 2026-12-26 00:22:49: Sakiri's Q ended at 1.16s instead of 2.3s.
        hud = [False, False, True, True, False, False, False]
        char = _char(hud)

        self.assertTrue(char._wait_action_animation(start=0))

        self.assertEqual(char.reads, len(hud) + 1 + BaseChar.TEAM_HUD_CONFIRM_CHECKS)
        self.assertFalse(char.task.in_animation)

    def test_a_cutscene_of_full_length_ends_on_the_first_hud(self):
        for now, extra in ((11.28, BaseChar.TEAM_HUD_CONFIRM_CHECKS), (12.4, 0)):
            with self.subTest(now=now):
                char = _char([False, False])
                char.clock = SimpleNamespace(now=lambda now=now: now)

                self.assertTrue(char._wait_action_animation(start=10.0))

                self.assertEqual(char.reads, 3 + extra)

    def test_no_cutscene_costs_no_confirmation(self):
        char = _char([True])

        self.assertFalse(char._wait_action_animation(start=0))

        self.assertEqual(char.reads, 1)
        char.sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
