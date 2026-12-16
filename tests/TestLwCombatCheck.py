"""[lw] LW additions to RU CombatCheck behavior."""

import unittest
from unittest.mock import Mock, patch

from src.combat.CombatCheck import CombatCheck, CombatDetectPolicy, CombatDetectState


class TestBossMissTolerance(unittest.TestCase):
    """Live 2026-10-19 02:02: one frame without the boss level retargeted for 3s at once."""

    def setUp(self):
        self.task = object.__new__(CombatCheck)
        self.task.combat_detect_policy = CombatDetectPolicy()
        self.task.combat_detect_state = CombatDetectState()
        self.task.log_info = Mock()
        self.task.middle_click = Mock()
        self.task._boss_fight = True
        self.task._recover_or_end_combat = Mock(return_value=False)
        scene = Mock()
        scene.in_combat.return_value = None
        scene.set_in_combat.return_value = True
        self.task.__dict__["scene"] = scene
        char = Mock()
        char.skip_combat_check.return_value = False
        self.task.get_current_char = Mock(return_value=char)
        self.task.on_combat_check = Mock(return_value=True)
        self.task.log_debug_gated = Mock()
        self.boss = [False]
        self.task.is_boss = lambda: self.boss[0]

    def check(self, now):
        with patch("src.utils.clock.now", return_value=now):
            return self.task._check_active_combat()

    def test_a_missed_boss_level_waits_half_a_second_before_retargeting(self):
        self.assertTrue(self.check(10.0))
        self.assertTrue(self.check(10.4))
        self.task._recover_or_end_combat.assert_not_called()
        self.task.middle_click.assert_called_once_with()
        self.assertFalse(self.check(10.5))
        self.task._recover_or_end_combat.assert_called_once_with()

    def test_the_boss_level_back_within_the_window_clears_it(self):
        self.assertTrue(self.check(10.0))
        self.boss[0] = True
        self.assertTrue(self.check(10.2))
        self.assertFalse(self.task.combat_detect_state.uncertain)


if __name__ == "__main__":
    unittest.main()
