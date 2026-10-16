import unittest
from types import SimpleNamespace

from src.combat.BaseCombatTask import BaseCombatTask


def char(index, redrawn=False):
    return SimpleNamespace(index=index, lw_portrait_unreliable=lambda: redrawn)


def switch_task(marker_on_target):
    task = BaseCombatTask.__new__(BaseCombatTask)
    task.is_health_changed = lambda frame: False  # both bars full: no change to see
    task.is_char_at_index = lambda *args, **kwargs: marker_on_target
    task.chars = [None] * 4
    task.scene = SimpleNamespace(health_snapshot=lambda: object())
    return task


class TestSwitchMarkerUnreliable(unittest.TestCase):
    def test_a_redrawn_target_slot_does_not_confirm_before_the_key(self):
        # Live: Zankou -> Blackbird "confirmed" in 0.03s, before the key was sent, because
        # her Witch form slot still held the marker.
        task = switch_task(marker_on_target=True)
        detected, _ = task._switch_detection_reason(char(1, True), None, 0, 10.0, 0, 10.0, 10)
        self.assertIsNone(detected)
        detected, _ = task._switch_detection_reason(char(1), None, 0, 10.0, 0, 10.0, 10)
        self.assertEqual(detected, "char index fallback")

    def test_switch_out_of_or_into_a_redrawn_slot_is_assumed_after_a_real_switch_time(self):
        # Live: Blackbird -> Zankou right after her Q1 waited 2.3s for the marker to move
        # while Zankou stood idle (user: the game switches at once).
        task = switch_task(marker_on_target=False)
        blackbird, zankou = char(1, True), char(3)
        self.assertIsNone(task.lw_switch_assumed(blackbird, zankou, 10.0, 10.2))
        self.assertTrue(task.lw_switch_assumed(blackbird, zankou, 10.0, 10.4))
        self.assertTrue(task.lw_switch_assumed(zankou, blackbird, 10.0, 10.4))
        self.assertIsNone(task.lw_switch_assumed(blackbird, zankou, 0, 10.4))  # no key yet
        self.assertIsNone(task.lw_switch_assumed(char(0), zankou, 10.0, 10.4))


if __name__ == "__main__":
    unittest.main()
