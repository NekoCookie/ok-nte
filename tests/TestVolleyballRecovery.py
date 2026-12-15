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
    spike_cue_steady,
)
from src.tasks.onetime.VolleyballTask import VolleyballTask


class SpikeTimingHarness(VolleyballSpikeExtMixin):
    # Flow tests below are written against a 0.6s base; the tuned live value is a separate concern.
    SPIKE_DELAY_AFTER_CLEAR_SECONDS = 0.6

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


CUE_BLUE = (177, 165, 85)


def held_cue_image(h=106, w=148):
    """The cue after its entry burst: blue over 5 of the 9 grid cells."""
    image = np.zeros((h, w, 3), dtype=np.uint8)
    for gx, gy in ((1, 0), (0, 1), (1, 1), (2, 1), (1, 2)):
        image[gy * h // 3:(gy + 1) * h // 3, gx * w // 3:(gx + 1) * w // 3] = CUE_BLUE
    return image


class SpikeEntryHarness(VolleyballSpikeExtMixin):
    """Runs the real lw_is_spike_cue on a painted frame."""

    W, H = 1600, 900

    def __init__(self):
        super().__init__()
        self.log_info = Mock()
        self.frame = np.zeros((self.H, self.W, 3), dtype=np.uint8)

    def box_of_screen(self, x, y, to_x, to_y, name=None):
        return Box(
            round(x * self.W), round(y * self.H),
            to_x=round(to_x * self.W), to_y=round(to_y * self.H), name=name,
        )

    def calculate_color_percentage(self, color, box):
        return 0.1  # the permanent HUD glyphs are visible

    def draw_boxes(self, *args, **kwargs):
        pass

    def show(self, cue):
        """``cue`` paints the crop at the cue box's own size (resizing moves grid cells)."""
        self.frame[:] = 0
        if cue is not None:
            box = self.box_of_screen(*self.SPIKE_CUE_ROI)
            self.frame[box.y:box.y + box.height, box.x:box.x + box.width] = cue(
                box.height, box.width
            )

    def observe(self, cue):
        self.show(cue)
        return self.lw_observe_spike_phase(True, now=0.0)


class TestSpikeEntryWithoutTheBurst(unittest.TestCase):
    """Live 2026-11-09 22:34:50 and 22:35:21: a loop turn missed the cue's ~0.1s entry burst
    (6-7 cells) and saw only the held 5-cell cue, so the spike was never sent."""

    def setUp(self):
        self.held = held_cue_image

        def burst(h=106, w=148):
            image = np.zeros((h, w, 3), dtype=np.uint8)
            cv2.ellipse(image, (w * 78 // 148, h * 62 // 106), (w * 43 // 148, h * 36 // 106),
                        0, 0, 360, CUE_BLUE, -1)
            return image

        self.burst = burst
        self.task = SpikeEntryHarness()

    def test_the_held_cue_is_not_active_but_steady(self):
        held = analyze_volleyball_spike_cue(self.held())
        self.assertTrue(analyze_volleyball_spike_cue(self.burst()).active)
        self.assertFalse(held.active)
        self.assertEqual(held.active_cell_count, 5)
        self.assertTrue(spike_cue_steady(held))

    def test_court_lines_over_five_cells_are_not_a_held_cue(self):
        lines = np.zeros_like(self.held())
        lines[50:54, :] = CUE_BLUE
        lines[:, 70:74] = CUE_BLUE
        metrics = analyze_volleyball_spike_cue(lines)
        self.assertEqual(metrics.active_cell_count, 5)
        self.assertFalse(spike_cue_steady(metrics))

    def test_a_held_cue_alone_confirms_after_three_frames(self):
        task = self.task
        self.assertEqual(task.observe(self.held), task.LW_SPIKE_CANDIDATE)
        self.assertEqual(task.observe(self.held), task.LW_SPIKE_CANDIDATE)
        self.assertEqual(task.observe(self.held), task.LW_SPIKE_CONFIRMED)

    def test_a_burst_frame_then_the_held_cue_needs_three_frames(self):
        task = self.task
        self.assertEqual(task.observe(self.burst), task.LW_SPIKE_CANDIDATE)
        self.assertEqual(task.observe(self.held), task.LW_SPIKE_CANDIDATE)
        self.assertEqual(task.observe(self.held), task.LW_SPIKE_CONFIRMED)

    def test_two_burst_frames_still_confirm_at_once(self):
        task = self.task
        self.assertEqual(task.observe(self.burst), task.LW_SPIKE_CANDIDATE)
        self.assertEqual(task.observe(self.burst), task.LW_SPIKE_CONFIRMED)

    def test_two_held_frames_then_nothing_do_not_spike(self):
        task = self.task
        task.observe(self.held)
        task.observe(self.held)
        self.assertIsNone(task.observe(None))
        # A fresh burst afterwards is judged on its own frames.
        self.assertEqual(task.observe(self.burst), task.LW_SPIKE_CANDIDATE)
        self.assertEqual(task.observe(self.burst), task.LW_SPIKE_CONFIRMED)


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
