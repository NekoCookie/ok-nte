import unittest
from pathlib import Path

import numpy as np
from ok.test.TaskTestCase import TaskTestCase

from src.config import config
from src.lw import current_char_number
from src.tasks.trigger.AutoCombatTask import AutoCombatTask


class TestFadedSlot(unittest.TestCase):
    def test_only_a_clear_gap_between_readable_numbers_decides(self):
        read = {0: 100.0, 1: 224.0, 2: 90.0, 3: None}.get
        self.assertEqual(current_char_number.faded_slot([0, 1], read), 0)
        self.assertIsNone(current_char_number.faded_slot([0, 2], read))  # too close
        self.assertIsNone(current_char_number.faded_slot([0, 3], read))  # one unreadable
        self.assertIsNone(current_char_number.faded_slot([0], read))

    def test_rival_slots_ignore_weak_scores_and_empty_slots(self):
        self.assertEqual(current_char_number.rival_slots([0.26, 0.09, 0.27, 0.3], 3), [0, 2])


class TestCurrentCharNumberLw(TaskTestCase):
    """Live 2026-12-26 00:42: Blackbird's portrait kept an on-field ring, Zankou was on field."""

    task_class = AutoCombatTask
    config = config

    SHOTS = (
        ("tests/images/02.png", 1),
        ("tests/images/01.png", 2),
        ("tests/images/current_char/current_0_yellow.png", 0),
        ("tests/images/current_char/current_1_yellow.png", 1),
        ("tests/images/current_char/current_2_yellow.png", 2),
        ("tests/images/current_char/current_3_yellow.png", 3),
    )

    def test_a_second_ring_does_not_change_who_is_on_field(self):
        checked = 0
        for image, on_field in self.SHOTS:
            if not Path(image).exists():
                continue
            self.set_image(image)
            self.task.in_team()
            clean = self.task.frame
            _, boxes = self.task._get_current_char_boxes()
            for other in range(4):
                if other == on_field:
                    continue
                with self.subTest(image=image, second_ring=other + 1):
                    frame = np.array(clean)
                    # The on-field ring copied under a teammate, the real one a bit weaker.
                    ring = boxes[on_field].crop_frame(clean)
                    boxes[other].crop_frame(frame)[:] = ring
                    boxes[on_field].crop_frame(frame)[:] = (ring * 0.93).astype(np.uint8)
                    raw = super(
                        type(self.task).__mro__[self._ext_index()], self.task
                    )._detect_current_char_once(frame=frame, char_count=4)
                    self.assertNotEqual(raw.index, on_field)  # the ring alone is fooled
                    detection = self.task._detect_current_char_once(frame=frame, char_count=4)
                    self.assertTrue(detection.accepted)
                    self.assertEqual(detection.index, on_field)
                    checked += 1
        if not checked:
            self.skipTest("no screenshots")

    def test_the_number_on_field_stands_out_least(self):
        # Bright and dark backgrounds, covered numbers, 1920 and 2560 wide.
        shots = sorted(Path("tests/images/current_char").glob("current_[0-3]*.png"))
        if not shots:
            self.skipTest("no screenshots")
        for shot in shots:
            with self.subTest(shot=shot.name):
                self.set_image(str(shot))
                self.task.in_team()
                frame = self.task.frame
                slot = current_char_number.faded_slot(
                    range(4), lambda i, frame=frame: self.task._lw_slot_number_contrast(frame, i)
                )
                self.assertEqual(slot, int(shot.name.split("_")[1][0]))

    def _ext_index(self):
        names = [cls.__name__ for cls in type(self.task).__mro__]
        return names.index("CombatExtMixin")


if __name__ == "__main__":
    unittest.main()
