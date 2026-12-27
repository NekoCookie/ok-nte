"""[lw] Dead teammates read from the team-bar portraits (grey or Iroi's lamb)."""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import cv2
import numpy as np

from src.lw import dead_portrait
from src.lw.combat_ext import CombatExtMixin

BOXES = [SimpleNamespace(x=2374, y=279 + 176 * i, width=60, height=77) for i in range(4)]


def _frame(looks):
    """looks: one of "alive", "grey", "translucent", "lamb" per slot."""

    rng = np.random.default_rng(0)
    frame = np.full((1440, 2560, 3), 40, np.uint8)
    lamb = cv2.imread(dead_portrait.LAMB_TEMPLATE)
    for box, look in zip(BOXES, looks):
        region = frame[box.y: box.y + box.height, box.x: box.x + box.width]
        if look == "alive":
            region[:] = rng.integers(0, 255, region.shape, dtype=np.uint8)
            region[..., 2] = 230  # warm, saturated
            region[..., 0] = 30
        elif look == "grey":
            region[:] = rng.integers(60, 200, region.shape[:2], dtype=np.uint8)[..., None]
        elif look == "translucent":
            # A pale portrait over a bright scene: washed out, a little colour, no dark pixel.
            region[:] = rng.integers(160, 230, region.shape[:2], dtype=np.uint8)[..., None]
            region[::40, :] = (90, 90, 230)
        else:
            region[:] = lamb
    return frame


class _Char:
    def __init__(self, index):
        self.index = index
        self.char_name = f"char{index}"
        self.is_dead = False
        self.is_current_char = index == 0

    def mark_dead(self, reason=""):
        self.is_dead = True

    def clear_dead(self):
        self.is_dead = False


class _Task:
    lw_refresh_dead_from_portraits = CombatExtMixin.lw_refresh_dead_from_portraits
    _lw_dead_portrait_changes = CombatExtMixin._lw_dead_portrait_changes
    _lw_dead_portrait_diag = CombatExtMixin._lw_dead_portrait_diag

    def __init__(self, frames):
        self.frames = list(frames)
        self.frame = self.frames.pop(0)
        self.chars = [_Char(i) for i in range(4)]
        self.combat_session = object()
        self.log_info = MagicMock()

    def is_in_team(self):
        return True

    def next_frame(self):
        if self.frames:
            self.frame = self.frames.pop(0)
        return self.frame

    def get_char_box(self, index):
        return BOXES[index]


ALIVE = ("alive",) * 4


class TestDeadPortrait(unittest.TestCase):
    def setUp(self):
        self.diag_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.diag_dir.cleanup)
        for name, value in (("DIAG_DIR", self.diag_dir.name), ("_diag_saved", 0)):
            patcher = patch.object(dead_portrait, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_grey_and_lamb_portraits_read_dead(self):
        frame = _frame(("alive", "grey", "lamb", "alive"))
        self.assertEqual(
            [dead_portrait.portrait_dead(frame, box) for box in BOXES],
            [False, True, True, False],
        )

    def test_a_translucent_pale_portrait_is_not_dead(self):
        # Live 11-17: Zankou and Sakiri see-through over a bright scene read 0.02-0.05
        # colourful with no dark pixel; dead Zankou (11-05) was 0.001 with 0.025 dark.
        frame = _frame(("alive", "translucent", "alive", "alive"))
        self.assertLess(dead_portrait.colourful_ratio(frame, BOXES[1]), 0.05)
        self.assertFalse(dead_portrait.portrait_dead(frame, BOXES[1]))
        task = _Task([frame] * dead_portrait.CONFIRM_FRAMES)
        task.lw_refresh_dead_from_portraits()
        self.assertFalse(task.chars[1].is_dead)

    def test_a_dead_look_over_consecutive_frames_marks_the_teammate(self):
        dead = _frame(("alive", "grey", "alive", "lamb"))
        task = _Task([dead] * dead_portrait.CONFIRM_FRAMES)
        task.lw_refresh_dead_from_portraits()
        self.assertEqual([char.is_dead for char in task.chars], [False, True, False, True])

    def test_one_dead_looking_frame_is_not_enough(self):
        task = _Task([_frame(("alive", "grey", "alive", "alive")), _frame(ALIVE), _frame(ALIVE)])
        task.lw_refresh_dead_from_portraits()
        self.assertFalse(task.chars[1].is_dead)

    def test_the_mark_goes_once_the_portrait_is_normal_again(self):
        dead = _frame(("alive", "grey", "alive", "alive"))
        task = _Task([dead] * dead_portrait.CONFIRM_FRAMES + [_frame(ALIVE)] * 3)
        task.lw_refresh_dead_from_portraits()
        self.assertTrue(task.chars[1].is_dead)
        task.next_frame()
        task.lw_refresh_dead_from_portraits()
        self.assertFalse(task.chars[1].is_dead)

    def test_a_see_through_dead_portrait_does_not_bring_her_back(self):
        # Live 2026-12-27 18:23:27: the sunset behind dead Nitsa's portrait read 0.047.
        dead = _frame(("alive", "grey", "alive", "alive"))
        sunset = _frame(("alive", "translucent", "alive", "alive"))
        task = _Task([dead] * dead_portrait.CONFIRM_FRAMES + [sunset] * 3)
        task.lw_refresh_dead_from_portraits()
        task.next_frame()
        task.lw_refresh_dead_from_portraits()
        self.assertTrue(task.chars[1].is_dead)

    def test_a_switch_timeout_mark_the_portrait_never_showed_stays(self):
        task = _Task([_frame(ALIVE)] * 3)
        task.chars[2].is_dead = True  # marked by the 10s switch timeout
        task.lw_refresh_dead_from_portraits()
        self.assertTrue(task.chars[2].is_dead)

    def test_the_current_char_is_never_read(self):
        task = _Task([_frame(("grey",) * 4)] * 3)
        task.lw_refresh_dead_from_portraits()
        self.assertEqual([char.is_dead for char in task.chars], [False, True, True, True])

    def test_each_mark_and_unmark_saves_its_confirming_frame(self):
        dead = _frame(("alive", "grey", "alive", "alive"))
        task = _Task([dead] * dead_portrait.CONFIRM_FRAMES + [_frame(ALIVE)] * 3)
        task.lw_refresh_dead_from_portraits()
        task.next_frame()
        task.lw_refresh_dead_from_portraits()
        saved = sorted(os.listdir(self.diag_dir.name))
        self.assertEqual(len(saved), 2)
        self.assertIn("slot2dead", saved[0])
        self.assertIn("slot2alive", saved[1])
        frame = cv2.imread(os.path.join(self.diag_dir.name, saved[0]))
        self.assertTrue(np.array_equal(frame, dead))

    def test_no_frame_is_saved_without_a_change(self):
        task = _Task([_frame(ALIVE)] * 3)
        task.lw_refresh_dead_from_portraits()
        self.assertEqual(os.listdir(self.diag_dir.name), [])


if __name__ == "__main__":
    unittest.main()
