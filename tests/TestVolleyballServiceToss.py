import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.lw.volleyball_service import (
    SERVICE_MAX_RESTARTS,
    SERVICE_RESTART_AFTER_K_SECONDS,
    SERVICE_TOSS_DEADLINE_SECONDS,
    SERVICE_TOSS_MAX_RETRIES,
    lw_check_service_toss,
    lw_note_service_j,
    lw_service_k_elapsed,
    lw_service_k_ready,
)
from src.tasks.onetime.VolleyballTask import VolleyballTask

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


class ServeTask:
    """The task's own serve phase on a fake clock."""

    SERVICE_PHASE_WARNING_SECONDS = VolleyballTask.SERVICE_PHASE_WARNING_SECONDS
    handle_service = VolleyballTask.handle_service
    check_service_phase_timeout = VolleyballTask.check_service_phase_timeout
    advance_service_phase = VolleyballTask.advance_service_phase
    reset_service_phase = VolleyballTask.reset_service_phase

    def __init__(self):
        self.reset_service_phase()
        self.keys = []
        self.frame = None
        self.get_serve_delay = lambda: 2.5
        self.log_info = Mock()
        self.log_warning = Mock()
        self.screenshot = Mock()

    def send_key(self, key):
        self.keys.append(key)
        return True


class TestServeStartsOver(unittest.TestCase):
    """Live 2026-12-28 21:52: J and both retries were dropped, then no key for 19 minutes."""

    ROUND = ["j", "j", "j", "k"]

    def serve(self, task, end, image_at=lambda now: STILL):
        clock = [100.0]
        with patch("src.lw.volleyball_service.time") as fine, \
                patch("src.tasks.onetime.VolleyballTask.time") as coarse:
            for fake in (fine, coarse):
                fake.monotonic = fake.perf_counter = lambda: clock[0]
                fake.sleep = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
            while clock[0] < 100.0 + end:
                task.frame = image_at(clock[0] - 100.0).copy()
                task.handle_service(is_service=True)
                clock[0] += 0.1

    def test_a_serve_without_any_reaction_starts_over(self):
        task = ServeTask()
        self.serve(task, 11.0)
        self.assertEqual(task.keys, self.ROUND)  # the longest logged serve still fits
        task = ServeTask()
        self.serve(task, 19.0)
        self.assertEqual(task.keys, self.ROUND * 2)

    def test_it_gives_up_after_the_last_round(self):
        task = ServeTask()
        with self.assertRaises(RuntimeError):
            self.serve(task, 120.0)
        self.assertEqual(task.keys, self.ROUND * (SERVICE_MAX_RESTARTS + 1))
        task.screenshot.assert_called_once()

    def test_a_running_match_with_the_serve_hud_lit_is_left_alone(self):
        # 2026-10-10: a restart by time alone quit running matches.
        task = ServeTask()
        self.serve(task, 120.0, lambda now: STILL if now < 0.3 else MOVED)
        self.assertEqual(task.keys, ["j", "k"])
        # Movement that only starts after K.
        task = ServeTask()
        self.serve(task, 120.0, lambda now: STILL if now < 6.5 else MOVED)
        self.assertEqual(task.keys, self.ROUND)

    def test_a_finished_serve_gives_the_next_one_all_its_rounds(self):
        task = ServeTask()
        self.serve(task, 2 * (SERVICE_RESTART_AFTER_K_SECONDS + 5.6))
        self.assertEqual(task._lw_service_restarts, 1)
        task.reset_service_phase()
        self.assertEqual(task._lw_service_restarts, 0)


class TestServiceKTiming(unittest.TestCase):
    """User 2026-11-09: K waited for the first recognition turn past 2.5s and landed
    2.500-2.562s after J; it now sleeps the last stretch on the perf counter."""

    def setUp(self):
        self.task = TossTask()  # J at monotonic 10.0, K due 12.5
        self.perf = [100.0]
        patches = (
            patch("src.lw.volleyball_service.time.perf_counter", side_effect=lambda: self.perf[0]),
            patch("src.lw.volleyball_service.time.sleep", side_effect=self.sleep),
        )
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.slept = []
        lw_note_service_j(self.task)  # J at perf 100.0

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.perf[0] += seconds

    def test_a_turn_well_before_the_due_time_waits(self):
        self.perf[0] = 102.2
        self.assertFalse(lw_service_k_ready(self.task, 12.2))
        self.assertEqual(self.slept, [])

    def test_a_turn_within_the_lookahead_sleeps_to_the_exact_due_time(self):
        self.perf[0] = 102.41
        self.assertTrue(lw_service_k_ready(self.task, 12.41))
        self.assertAlmostEqual(self.slept[0], 0.09)
        self.assertAlmostEqual(lw_service_k_elapsed(self.task), 2.5)

    def test_a_turn_past_the_due_time_sends_at_once(self):
        self.perf[0] = 102.53
        self.assertTrue(lw_service_k_ready(self.task, 12.53))
        self.assertEqual(self.slept, [])

    def test_disagreeing_clocks_leave_it_to_the_coarse_due_time(self):
        self.perf[0] = 101.0  # the perf counter says 1.5s are left
        self.assertFalse(lw_service_k_ready(self.task, 12.45))
        self.assertTrue(lw_service_k_ready(self.task, 12.5))
        self.assertEqual(self.slept, [])

    def test_no_pending_k_or_no_precise_anchor(self):
        self.task._service_k_due_at = None
        self.assertFalse(lw_service_k_ready(self.task, 13.0))
        self.task._service_k_due_at = 12.5
        del self.task._lw_service_j_perf
        self.assertFalse(lw_service_k_ready(self.task, 12.45))
        self.assertTrue(lw_service_k_ready(self.task, 12.5))
        self.assertIsNone(lw_service_k_elapsed(self.task))

    def test_a_retried_j_moves_the_precise_anchor(self):
        task = self.task
        with patch("src.lw.volleyball_service.time.monotonic", return_value=11.6):
            task._lw_toss_phase = task._service_phase_started_at
            task._lw_toss_retries = 0
            task._lw_toss_j_at = task._service_j_sent_at
            task._lw_toss_ref = np.zeros((84, 128), np.float32)
            task._lw_toss_hits = 0
            task._lw_toss_seen = False
            task._lw_toss_last_frame = None
            task.frame = np.zeros((144, 256, 3), np.uint8)
            self.perf[0] = 101.6
            self.assertTrue(lw_check_service_toss(task, 11.6))
        self.assertEqual(task._service_k_due_at, 14.1)
        self.assertEqual(task._lw_service_j_perf, 101.6)


if __name__ == "__main__":
    unittest.main()
