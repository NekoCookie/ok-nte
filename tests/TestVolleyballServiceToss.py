import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.lw.volleyball_service import (
    SERVICE_TOSS_DEADLINE_SECONDS,
    SERVICE_TOSS_MAX_RETRIES,
    lw_check_service_toss,
)

RNG = np.random.default_rng(7)
STILL = RNG.integers(0, 256, (144, 256, 3), dtype=np.uint8)
MOVED = RNG.integers(0, 256, (144, 256, 3), dtype=np.uint8)


class TossTask:
    def __init__(self):
        self._service_phase_started_at = 10.0
        self._service_j_sent_at = 10.0
        self._service_k_due_at = 12.5
        self.frame = None
        self.send_key = Mock(return_value=True)
        self.get_serve_delay = Mock(return_value=2.5)
        self.log_info = Mock()
        self.log_warning = Mock()


class TestVolleyballServiceToss(unittest.TestCase):
    def setUp(self):
        self.task = TossTask()

    def step(self, now, image):
        # A fresh array per frame, as the capture loop delivers.
        self.task.frame = image.copy()
        with patch("src.lw.volleyball_service.time.monotonic", return_value=now):
            return lw_check_service_toss(self.task, now)

    def run_frames(self, start, end, image_at):
        now = start
        while now <= end + 1e-9:
            self.step(round(now, 2), image_at(now))
            now += 0.05

    def test_idle_server_gets_one_retry_and_k_is_rescheduled(self):
        self.run_frames(10.0, 11.45, lambda now: STILL)
        self.task.send_key.assert_not_called()
        self.assertTrue(self.step(10.0 + SERVICE_TOSS_DEADLINE_SECONDS, STILL))
        self.task.send_key.assert_called_once_with("j")
        self.assertEqual(self.task._service_j_sent_at, 11.5)
        self.assertEqual(self.task._service_k_due_at, 14.0)
        # The retried toss starts moving, so no further J follows.
        self.run_frames(11.55, 13.9, lambda now: STILL if now < 11.8 else MOVED)
        self.assertEqual(self.task.send_key.call_count, 1)

    def test_accepted_toss_motion_never_retries(self):
        self.run_frames(10.0, 12.45, lambda now: STILL if now < 10.3 else MOVED)
        self.task.send_key.assert_not_called()

    def test_teammate_serve_starting_after_one_second_is_left_alone(self):
        self.run_frames(10.0, 12.45, lambda now: STILL if now < 11.1 else MOVED)
        self.task.send_key.assert_not_called()

    def test_single_sweep_frame_does_not_count_as_a_toss(self):
        self.run_frames(10.0, 11.5, lambda now: MOVED if abs(now - 10.4) < 0.01 else STILL)
        self.task.send_key.assert_called_once_with("j")

    def test_retries_are_bounded_within_one_service_phase(self):
        self.run_frames(10.0, 20.0, lambda now: STILL)
        self.assertEqual(self.task.send_key.call_count, SERVICE_TOSS_MAX_RETRIES)
        # A new service phase gets its own retries.
        self.task._service_phase_started_at = 30.0
        self.task._service_j_sent_at = 30.0
        self.task._service_k_due_at = 32.5
        self.run_frames(30.0, 31.5, lambda now: STILL)
        self.assertEqual(self.task.send_key.call_count, SERVICE_TOSS_MAX_RETRIES + 1)

    def test_nothing_happens_after_k_or_without_frames(self):
        self.task._service_k_due_at = None
        self.run_frames(10.0, 12.0, lambda now: STILL)
        self.task._service_k_due_at = 12.5
        self.task.frame = None
        self.assertFalse(lw_check_service_toss(self.task, 11.6))
        self.task.send_key.assert_not_called()

    def test_rejected_retry_keeps_the_original_k_deadline(self):
        self.task.send_key.return_value = False
        self.run_frames(10.0, 11.5, lambda now: STILL)
        self.assertEqual(self.task._service_k_due_at, 12.5)
        self.task.log_warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
