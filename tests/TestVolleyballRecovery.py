import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
from ok import Box

from src.lw.volleyball_ext import (
    VolleyballSpikeExtMixin,
    analyze_volleyball_spike_cue,
    spike_cue_present,
)
from src.tasks.VolleyballTask import VolleyballTask


class SpikeTimingHarness(VolleyballSpikeExtMixin):
    def __init__(self, observations):
        super().__init__()
        self.now = 0.0
        self.observations = observations
        self.sent_at = []
        self.log_info = Mock()
        self.log_warning = Mock()
        image = np.zeros((106, 148, 3), dtype=np.uint8)
        cv2.ellipse(image, (78, 62), (43, 36), 0, 0, 360, (177, 165, 85), -1)
        self.blue = analyze_volleyball_spike_cue(image)
        self.partial = replace(self.blue, active=False, active_cell_count=5)
        self.grey = analyze_volleyball_spike_cue(None)

    def lw_is_spike_cue(self):
        state = self.observations(self.now)
        self._lw_spike_cue_readable = state != "missing"
        self._lw_spike_cue_metrics = {
            "blue": self.blue, "partial": self.partial,
            "grey": self.grey, "missing": self.grey,
        }[state]
        return self._lw_spike_cue_metrics.active

    def wait_until(self, condition, time_out):
        deadline = self.now + time_out
        while self.now <= deadline:
            if condition():
                return True
            self.now = round(self.now + 0.01, 6)
        return False

    def send_key(self, key):
        self.sent_at.append((key, self.now))
        return True

    def run_spike(self):
        with patch("src.lw.volleyball_ext.time.monotonic", side_effect=lambda: self.now):
            self.lw_handle_spike_cue()


class TestVolleyballRecovery(unittest.TestCase):
    def test_five_cell_blue_animation_is_not_a_clear_frame(self):
        task = SpikeTimingHarness(lambda t: "partial" if t < 0.70 else "grey")
        self.assertFalse(task.partial.active)
        self.assertTrue(spike_cue_present(task.partial))
        task.run_spike()
        self.assertEqual(task.sent_at, [("k", 1.30)])

    def test_blue_reappearance_restarts_the_entire_delay(self):
        task = SpikeTimingHarness(
            lambda t: "blue" if t < 0.10 or 0.35 <= t < 0.55 else "grey"
        )
        task.run_spike()
        self.assertEqual(len(task.sent_at), 1)
        self.assertEqual(task.sent_at[0][0], "k")
        self.assertGreaterEqual(task.sent_at[0][1], 1.15)
        self.assertLessEqual(task.sent_at[0][1], 1.16)

    def test_missing_frame_cannot_confirm_clear_or_keep_an_old_deadline(self):
        task = SpikeTimingHarness(
            lambda t: "missing" if 0.25 <= t < 0.45 else "grey"
        )
        task.run_spike()
        self.assertEqual(task.sent_at, [("k", 1.05)])

    def test_uncleared_or_unreadable_cue_never_sends_timeout_k(self):
        for state in ("blue", "partial", "missing"):
            with self.subTest(state=state):
                task = SpikeTimingHarness(lambda t: state)
                task.run_spike()
                self.assertEqual(task.sent_at, [])
                self.assertTrue(task._lw_spike_recovery_active)
                self.assertLess(task.now, 1.7)

    def test_court_line_cannot_hold_a_confirmed_blue_cue(self):
        image = np.zeros((106, 148, 3), dtype=np.uint8)
        cv2.line(image, (0, 100), (147, 30), (177, 165, 85), 1)
        self.assertFalse(spike_cue_present(analyze_volleyball_spike_cue(image)))

    def test_blue_pixels_without_match_hud_are_not_a_readable_spike_cue(self):
        image = np.zeros((106, 148, 3), dtype=np.uint8)
        cv2.ellipse(image, (78, 62), (43, 36), 0, 0, 360, (177, 165, 85), -1)
        task = SimpleNamespace(
            frame=image, SPIKE_CUE_ROI=VolleyballSpikeExtMixin.SPIKE_CUE_ROI,
            box_of_screen=Mock(return_value=Box(0, 0, 148, 106)),
            calculate_color_percentage=Mock(return_value=0.0), draw_boxes=Mock(),
        )
        self.assertFalse(VolleyballSpikeExtMixin.lw_is_spike_cue(task))
        self.assertFalse(task._lw_spike_cue_readable)
        self.assertTrue(task._lw_spike_cue_metrics.active)

    def test_service_and_rally_reject_missing_hud_and_reward_flash(self):
        for ratios in ([0.0], [1.0], [0.1, 0.0]):
            with self.subTest(ratios=ratios):
                for detector in (VolleyballTask.is_service, VolleyballTask.is_rally):
                    task = SimpleNamespace(
                        calculate_color_percentage=Mock(side_effect=ratios), box_of_screen=Mock(),
                        are_actions_highlighted=Mock(return_value=True),
                        SERVICE_ACTION_ROIS=VolleyballTask.SERVICE_ACTION_ROIS,
                        RALLY_ACTION_ROIS=VolleyballTask.RALLY_ACTION_ROIS,
                    )
                    self.assertFalse(detector(task))

    def test_rally_help_cannot_be_overridden_by_simultaneous_serve_help(self):
        task = SimpleNamespace(
            calculate_color_percentage=Mock(return_value=0.1), box_of_screen=Mock(),
            are_actions_highlighted=Mock(return_value=True),
            SERVICE_ACTION_ROIS=VolleyballTask.SERVICE_ACTION_ROIS,
            RALLY_ACTION_ROIS=VolleyballTask.RALLY_ACTION_ROIS,
        )
        self.assertFalse(VolleyballTask.is_service(task))
        self.assertTrue(VolleyballTask.is_rally(task))

    def test_valid_serve_hud_preserves_the_existing_action_detector(self):
        task = SimpleNamespace(
            calculate_color_percentage=Mock(return_value=0.1), box_of_screen=Mock(),
            are_actions_highlighted=Mock(side_effect=[True, False]),
            SERVICE_ACTION_ROIS=VolleyballTask.SERVICE_ACTION_ROIS,
            RALLY_ACTION_ROIS=VolleyballTask.RALLY_ACTION_ROIS,
        )
        self.assertTrue(VolleyballTask.is_service(task))

    def test_reward_or_missing_hud_cancels_pending_serve_k(self):
        task = SimpleNamespace(
            _lw_match_hud_visible=False, _service_phase_active=True, _service_k_due_at=10.0,
            reset_service_phase=Mock(), advance_service_phase=Mock(),
        )
        self.assertFalse(VolleyballTask.handle_service_unknown(task, 10.1))
        task.reset_service_phase.assert_called_once()
        task.advance_service_phase.assert_not_called()


if __name__ == "__main__":
    unittest.main()
