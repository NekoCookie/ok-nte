import unittest
from unittest.mock import Mock, patch

from src.combat.CombatCheck import (
    CombatCheck,
    CombatDetectPhase,
    CombatDetectPolicy,
    CombatDetectResult,
    CombatDetectState,
)
from src.utils import clock


class TestCombatDetectState(unittest.TestCase):
    def setUp(self):
        self.task = object.__new__(CombatCheck)
        self.task.combat_detect_policy = CombatDetectPolicy(miss_required=3, uncertain_seconds=2)
        self.task.combat_detect_state = CombatDetectState()
        self.task.log_info = Mock()
        self.task.middle_click = Mock()

    @patch("src.utils.clock._read_monotonic", side_effect=[10, 11, 12])
    def test_enters_uncertain_on_configured_miss_count(self, _time):
        miss = CombatDetectResult(False, "miss")

        self.assertIs(
            self.task._update_combat_detect_state(miss), CombatDetectPhase.IN_COMBAT
        )
        self.assertIs(
            self.task._update_combat_detect_state(miss), CombatDetectPhase.IN_COMBAT
        )
        self.assertIs(
            self.task._update_combat_detect_state(miss), CombatDetectPhase.UNCERTAIN
        )
        self.assertEqual(self.task.combat_detect_state.uncertain_until, clock.TimePoint(14))
        self.task.middle_click.assert_called_once_with()

    @patch("src.utils.clock._read_monotonic", return_value=11)
    def test_detection_hit_leaves_uncertain_before_timeout(self, _time):
        self.task.combat_detect_state.uncertain_until = clock.TimePoint(12)

        phase = self.task._update_combat_detect_state(CombatDetectResult(True, "target"))

        self.assertIs(phase, CombatDetectPhase.IN_COMBAT)
        self.assertFalse(self.task.combat_detect_uncertain)

    @patch("src.utils.clock._read_monotonic", return_value=12)
    def test_uncertain_timeout_moves_to_final_retarget_for_pending_detection(self, _time):
        self.task.combat_detect_state.uncertain_until = clock.TimePoint(12)

        phase = self.task._update_combat_detect_state(CombatDetectResult(None, "pending"))

        self.assertIs(phase, CombatDetectPhase.VERIFY_TARGET)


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
