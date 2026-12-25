import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from ok.test.TaskTestCase import TaskTestCase

from src.char.BaseChar import Element
from src.config import config
from src.lw import field_element
from src.tasks.trigger.AutoCombatTask import AutoCombatTask

SHOTS = {
    "01.png": Element.RED,
    "02.png": Element.GREEN,
    "03.png": Element.WHITE,
    "04.png": Element.WHITE,
    "elements_1.png": Element.WHITE,
    "current_char/current_0.png": Element.GREEN,
    "current_char/current_0_yellow.png": Element.WHITE,
    "current_char/current_1.png": Element.WHITE,
    "current_char/current_1_yellow.png": Element.GREEN,
    "current_char/current_2_covered.png": Element.GREEN,
    "current_char/current_2_light.png": Element.GREEN,
    "current_char/current_2_low_conf.png": Element.GREEN,
    "current_char/current_2_similar_back.png": Element.GREEN,
    "current_char/current_3_light_2.png": Element.WHITE,
    "backend_ult/01.png": Element.WHITE,
    "backend_ult/02.png": Element.GREEN,
}


class TestFieldElementLw(TaskTestCase):
    task_class = AutoCombatTask
    config = config

    def tearDown(self):
        self.task.chars = []

    def _load(self, name):
        path = Path("tests/images") / name
        if not path.exists():
            self.skipTest(f"{path} not found")
        self.set_image(str(path))
        self.task.in_team()
        return self.task.frame

    def _team(self, *elements):
        return [
            SimpleNamespace(index=i, element=element, is_current_char=False)
            for i, element in enumerate(elements)
        ]

    def _read(self, frame):
        chars = self._team(Element.RED)
        return self.task._lw_slots_of_field_element(frame, chars, [0])[1]

    def test_reads_the_icon_left_of_the_level(self):
        for name, element in SHOTS.items():
            with self.subTest(image=name):
                self.assertEqual(self._read(self._load(name)), element)

    def test_a_screen_without_the_icon_reads_nothing(self):
        frame = np.array(self._load("01.png"))
        frame[int(frame.shape[0] * 0.9) :] = 40
        self.assertIsNone(self._read(frame))
        self.assertIsNone(field_element.read_field_element(None, 1440))

    def test_a_wrong_slot_is_corrected_by_the_icon(self):
        # Live 2026-12-26 00:53:13: Blackbird (slot 3) read as on field, Zankou was.
        frame = self._load("01.png")  # red on field
        chars = self._team(Element.RED, Element.PURPLE, Element.BLUE, Element.GREEN)
        self.assertEqual(self.task._lw_check_field_index(chars, 2, frame), 0)
        self.assertEqual(self.task._lw_check_field_index(chars, 0, frame), 0)
        # Nobody has that element, or one element is unknown: the reading stays.
        chars[0].element = Element.WHITE
        self.assertEqual(self.task._lw_check_field_index(chars, 2, frame), 2)
        chars[0].element = Element.DEFAULT
        self.assertEqual(self.task._lw_check_field_index(chars, 2, frame), 2)

    def test_a_failing_check_keeps_the_reading(self):
        chars = self._team(Element.RED, Element.BLUE)
        with mock.patch.object(field_element, "read_field_element", side_effect=ValueError):
            self.assertEqual(
                self.task._lw_check_field_index(chars, 1, self._load("01.png")), 1
            )

    def test_two_teammates_of_the_element_fall_back_to_the_ring(self):
        frame = self._load("01.png")  # slot 3 on field, red
        chars = self._team(Element.RED, Element.PURPLE, Element.RED, Element.BLUE)
        self.assertEqual(self.task._lw_check_field_index(chars, 1, frame), 2)

    def test_the_opening_acts_on_the_confirmed_character(self):
        self._load("01.png")
        chars = self._team(Element.RED, Element.PURPLE, Element.BLUE, Element.GREEN)
        chars[2].is_current_char = True
        self.task.chars = chars
        with mock.patch.object(type(self.task), "next_frame"):
            self.assertIs(self.task.lw_confirm_field_char(chars[2]), chars[0])
        self.assertEqual([char.is_current_char for char in chars], [True, False, False, False])


if __name__ == "__main__":
    unittest.main()
