import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from src.lw.volleyball_spike_result import (
    find_perfect_ring,
    lw_start_spike_result,
    lw_watch_spike_result,
)

GOLD = (192, 218, 245)  # BGR; HSV about (15, 55, 245) like the recorded ring line.
PALE_YELLOW = (150, 225, 240)  # BGR; hue about 25, the point-transition ball overlay.


def court(ring=None, blob=None):
    frame = np.zeros((1440, 2560, 3), np.uint8)
    frame[:] = (200, 140, 60)  # sky blue
    frame[900:] = (190, 200, 210)  # sand
    if ring is not None:
        cv2.circle(frame, ring, 90, GOLD, 8)
    if blob is not None:
        cv2.ellipse(frame, blob, (60, 160), 0, 0, 360, GOLD, -1)
    return frame


class Task:
    def __init__(self):
        self.frame = None
        self.log_info = Mock()
        self.info_set = Mock()


class TestFindPerfectRing(unittest.TestCase):
    def test_ring_above_the_net_is_found(self):
        self.assertIsNotNone(find_perfect_ring(court(ring=(1200, 400))))

    def test_solid_skin_coloured_body_is_not_a_ring(self):
        self.assertIsNone(find_perfect_ring(court(blob=(1200, 450))))

    def test_ring_shape_at_court_level_is_ignored(self):
        self.assertIsNone(find_perfect_ring(court(ring=(1200, 1000))))

    def test_pale_yellow_loop_is_not_a_ring(self):
        frame = court()
        cv2.circle(frame, (1200, 400), 90, PALE_YELLOW, 8)
        self.assertIsNone(find_perfect_ring(frame))

    def test_open_arc_is_not_a_ring(self):
        frame = court()
        cv2.ellipse(frame, (1200, 400), (90, 90), 0, 0, 180, GOLD, 8)
        self.assertIsNone(find_perfect_ring(frame))

    def test_plain_court_and_bad_frames(self):
        self.assertIsNone(find_perfect_ring(court()))
        self.assertIsNone(find_perfect_ring(None))
        self.assertIsNone(find_perfect_ring(np.zeros((0, 0, 3), np.uint8)))


class TestSpikeResultWatcher(unittest.TestCase):
    def setUp(self):
        self.task = Task()
        lw_start_spike_result(self.task, 10.0, lock_to_clear=0.6, clear_to_k=0.64)

    def feed(self, now, frame):
        self.task.frame = frame
        lw_watch_spike_result(self.task, now)

    def test_ring_after_k_is_logged_as_perfect_once(self):
        self.feed(10.1, court(ring=(1200, 400)))  # before the window: ignored
        self.task.log_info.assert_not_called()
        self.feed(10.3, court())
        self.feed(10.42, court(ring=(1200, 400)))
        self.feed(10.5, court(ring=(1200, 400)))
        self.task.log_info.assert_called_once()
        message = self.task.log_info.call_args.args[0]
        self.assertIn("perfect, golden ring 0.42s after K", message)
        self.assertIn("clear_to_k=0.640s", message)
        self.task.info_set.assert_called_once_with("完美扣球", "1/1")

    def test_no_ring_in_window_is_not_perfect(self):
        for now in (10.3, 10.5, 10.65):
            self.feed(now, court())
        self.task.log_info.assert_not_called()
        # Live 2026-11-09 23:25:49: a plain spike showed a ring-like shape 0.83s after K.
        self.feed(10.83, court(ring=(1200, 400)))  # after the window: too late to count
        message = self.task.log_info.call_args.args[0]
        self.assertIn("not perfect, no golden ring in 3 frames", message)
        self.task.info_set.assert_called_once_with("完美扣球", "0/1")
        # Next spike accumulates.
        lw_start_spike_result(self.task, 20.0, lock_to_clear=0.6, clear_to_k=0.63)
        self.feed(20.4, court(ring=(1200, 400)))
        self.task.info_set.assert_called_with("完美扣球", "1/2")

    def test_same_frame_counts_once_and_unwatched_window_is_unchecked(self):
        frame = court()
        self.feed(10.3, frame)
        self.feed(10.4, frame)
        self.feed(11.0, frame)
        self.assertIn("in 1 frames", self.task.log_info.call_args.args[0])
        lw_start_spike_result(self.task, 20.0, lock_to_clear=0.6, clear_to_k=0.63)
        self.feed(21.0, court())
        self.assertIn("unchecked", self.task.log_info.call_args.args[0])
        self.task.info_set.assert_called_once()


if __name__ == "__main__":
    unittest.main()
