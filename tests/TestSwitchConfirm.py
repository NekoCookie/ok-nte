import unittest
from types import SimpleNamespace

from src.char.BaseChar import Element
from src.combat.BaseCombatTask import BaseCombatTask
from src.utils.current_char_detector import CurrentCharDetection


def detection(index, active_scores=None):
    accepted = index >= 0
    return CurrentCharDetection(
        index=index,
        score=0.2 if accepted else 1.0,
        scores=[0.75] * 4,
        accepted=accepted,
        strong=accepted,
        reason="active_marker" if accepted else "rejected",
        active_scores=active_scores or [0.0] * 4,
    )


def switch_task(marker_index, health_changed, ring_full=False, active_scores=None):
    task = BaseCombatTask.__new__(BaseCombatTask)
    task._detect_current_char_once = lambda frame=None, char_count=None: detection(
        marker_index, active_scores
    )
    task.is_health_changed = lambda frame: health_changed
    task.is_char_at_index = lambda index, **kwargs: index == marker_index
    task.run_with_interval = lambda func, interval, *args, **kwargs: func()
    task.chars = [None] * 4
    task.scene = SimpleNamespace(health_snapshot=lambda: object())
    task._lw_switch_ring_full = ring_full
    return task


def reason(task, target_index, since_key, since_index_check=0.0):
    detected, _ = task._switch_detection_reason(
        SimpleNamespace(index=target_index),
        None,
        10.0,
        10.0 + since_key,
        10.0 + since_key - since_index_check,
        10.0,
        10,
    )
    return detected


class TestSwitchConfirm(unittest.TestCase):
    def test_health_change_with_the_marker_still_on_the_old_slot_is_not_the_switch(self):
        # Diagnostic shots 03:24: the game had not taken Blackbird -> Zankou after her Q1
        # (her slot kept the marker) but a white model behind the full bar changed its match.
        task = switch_task(1, True, active_scores=[0.0, 0.194, 0.048, 0.099])
        self.assertIsNone(reason(task, 3, since_key=0.2))
        self.assertTrue(task._lw_switch_in_progress)  # the switch shows ahead of the marker

    def test_a_health_change_with_the_marker_settled_is_no_switch_in_progress(self):
        # Live 02:09: the bar changed 1.4s before the switch, Zankou's slot still at 0.002;
        # taking it as the switch under way stopped Blackbird's Q1-exit normals too early.
        task = switch_task(1, True, active_scores=[0.048, 0.277, 0.049, 0.002])
        task._lw_switch_in_progress = False
        self.assertIsNone(reason(task, 3, since_key=0.2))
        self.assertFalse(task._lw_switch_in_progress)

    def test_health_change_counts_once_the_marker_moved_or_is_mid_transition(self):
        self.assertEqual(reason(switch_task(-1, True), 3, 0.2), "active health change")

    def test_without_a_full_ring_the_marker_is_read_every_frame_from_the_key(self):
        # User: confirm sooner; equal health bars leave only the marker.
        self.assertEqual(reason(switch_task(3, False), 3, since_key=0.1), "char index fallback")
        self.assertIsNone(reason(switch_task(3, False), 3, since_key=0.02))

    def test_a_full_ring_keeps_rus_marker_delay(self):
        self.assertIsNone(reason(switch_task(3, False, ring_full=True), 3, since_key=0.1))
        self.assertEqual(
            reason(switch_task(3, False, ring_full=True), 3, since_key=0.5, since_index_check=0.4),
            "char index fallback",
        )

    def full_ring_switch(self, scores, icon, elements=(Element.RED, Element.BLUE)):
        """Zankou (slot 1) -> Blackbird (slot 2), 0.1s after the key with a full ring."""

        marker = max(range(4), key=lambda slot: scores[slot])
        task = switch_task(marker, False, ring_full=True, active_scores=scores)
        source, target = (
            SimpleNamespace(index=index, element=element)
            for index, element in enumerate(elements)
        )
        task._lw_switch_source = source
        task._lw_slots_of_field_element = lambda frame, chars, slots: (
            [slot for slot in slots if elements[slot] == icon], icon
        )
        detected, _ = task._switch_detection_reason(
            target, object(), 10.0, 10.1, 10.1, 10.0, 10
        )
        return detected

    def test_a_full_ring_switch_counts_once_portraits_and_element_icon_agree(self):
        # Live 2026-12-26 02:19:17: the marker had moved 0.36s after the key, read at 0.56s.
        moved = [0.004, 0.238, 0.0, 0.0]
        self.assertEqual(self.full_ring_switch(moved, Element.BLUE), "char index fallback")
        self.assertIsNone(self.full_ring_switch(moved, Element.RED))  # icon still Zankou's
        self.assertIsNone(self.full_ring_switch(moved, None))  # icon not readable

    def test_a_full_ring_lit_target_with_the_source_still_marked_is_no_switch(self):
        lit = [0.12, 0.24, 0.0, 0.0]
        self.assertIsNone(self.full_ring_switch(lit, Element.BLUE))

    def test_characters_of_one_element_keep_the_marker_delay(self):
        moved = [0.004, 0.238, 0.0, 0.0]
        self.assertIsNone(
            self.full_ring_switch(moved, Element.BLUE, elements=(Element.BLUE, Element.BLUE))
        )


if __name__ == "__main__":
    unittest.main()
