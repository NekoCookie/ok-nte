import unittest
from types import SimpleNamespace

from src.combat.BaseCombatTask import BaseCombatTask
from src.utils.current_char_detector import CurrentCharDetection


def detection(index):
    accepted = index >= 0
    return CurrentCharDetection(
        index=index,
        score=0.2 if accepted else 1.0,
        scores=[0.75] * 4,
        accepted=accepted,
        strong=accepted,
        reason="active_marker" if accepted else "rejected",
        active_scores=[0.0] * 4,
    )


def switch_task(marker_index):
    task = BaseCombatTask.__new__(BaseCombatTask)
    task._get_current_char_detection = lambda frame=None, char_count=None: detection(
        marker_index
    )
    task.is_health_changed = lambda frame: True
    task.is_char_at_index = lambda *args, **kwargs: False
    task.run_with_interval = lambda func, interval, *args, **kwargs: func()
    task.chars = [None] * 4
    task.scene = SimpleNamespace(health_snapshot=lambda: object())
    return task


def reason(task, target_index):
    # Key sent 0.8s ago, the index fallback checked just now (so it does not run).
    detected, _ = task._switch_detection_reason(
        SimpleNamespace(index=target_index), None, 10.0, 10.8, 10.8, 10.0, 10
    )
    return detected


class TestSwitchHealthChange(unittest.TestCase):
    def test_health_change_with_the_marker_still_on_the_old_slot_is_not_the_switch(self):
        # Blackbird after her Q1 stint: the game held the switch to Zankou, she took a hit
        # and the bar changed; the marker still sat on her slot.
        self.assertIsNone(reason(switch_task(marker_index=1), target_index=3))

    def test_health_change_counts_once_the_marker_moved_or_is_mid_transition(self):
        self.assertEqual(reason(switch_task(marker_index=3), 3), "active health change")
        self.assertEqual(reason(switch_task(marker_index=-1), 3), "active health change")


if __name__ == "__main__":
    unittest.main()
