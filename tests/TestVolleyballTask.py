import unittest
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from src.lw.volleyball_daily import VolleyballDailyMixin  # [lw]
from src.lw.volleyball_ext import (
    VolleyballSpikeCueMetrics,
    VolleyballSpikeExtMixin,
    analyze_volleyball_spike_cue,
)
from src.tasks.onetime.VolleyballTask import VolleyballMatchState, VolleyballTask


class TestVolleyballTask(unittest.TestCase):
    def test_lose_pattern_accepts_partial_ocr_result(self):
        self.assertIsNotNone(VolleyballTask.LOSE_TEXT_RE.search("LO"))
        self.assertIsNotNone(VolleyballTask.LOSE_TEXT_RE.search("LOSE"))
        self.assertIsNotNone(VolleyballTask.WIN_TEXT_RE.search("WIN"))

    def make_task(
        self,
        mode=None,
        next_button="next_button",
        restart_button="restart_button",
        stars=0,
        lost=False,
        won=True,
    ):
        class MatchEndTask(VolleyballDailyMixin):  # [lw]
            CONF_MODE = VolleyballTask.CONF_MODE
            MODE_EXP = VolleyballTask.MODE_EXP
            MODE_AUTO = VolleyballTask.MODE_AUTO
            MODE_SUP = VolleyballTask.MODE_SUP
            INFO_LEVEL_STATUS = VolleyballTask.INFO_LEVEL_STATUS

            def __init__(self):
                self.config = {VolleyballTask.CONF_MODE: mode or VolleyballTask.MODE_EXP}
                self.get_match_end_button = Mock(
                    side_effect=lambda next_level: next_button if next_level else restart_button
                )
                self.has_three_stars = Mock(return_value=stars == 3)
                self.is_match_lost = Mock(return_value=lost)
                self.is_match_won = Mock(return_value=won)
                self.info_set = Mock()
                self.handle_match_result = Mock()
                self.log_warning = Mock()
                self.log_info = Mock()
                self.sleep = Mock()
                self.next_frame = Mock()
                self.frame = None
                self.ocr = Mock(return_value=[])  # [lw]
                self.box_of_screen = Mock()  # [lw]

            RESULT_TEXT_ROI = VolleyballTask.RESULT_TEXT_ROI  # [lw]
            has_three_stars = VolleyballTask.has_three_stars
            get_match_outcome = VolleyballTask.get_match_outcome
            lw_read_match_outcome = VolleyballTask.lw_read_match_outcome
            RESULT_TITLE_TRIES = VolleyballTask.RESULT_TITLE_TRIES
            RESULT_TITLE_RETRY_SECONDS = VolleyballTask.RESULT_TITLE_RETRY_SECONDS

        task = MatchEndTask()
        return task

    def test_experience_mode_restarts_without_advancing(self):
        next_button = object()
        restart_button = object()
        task = self.make_task(next_button=next_button, restart_button=restart_button)

        self.assertTrue(VolleyballTask.handle_match_end(task))

        task.handle_match_result.assert_called_once_with(restart_button, won=True, next_level=False)
        task.get_match_end_button.assert_called_once_with(next_level=False)

    def test_auto_mode_advances_only_after_three_stars(self):
        next_button = object()
        task = self.make_task(
            mode=VolleyballTask.MODE_AUTO,
            next_button=next_button,
            restart_button=object(),
            stars=3,
        )

        self.assertTrue(VolleyballTask.handle_match_end(task))

        task.handle_match_result.assert_called_once_with(next_button, won=True, next_level=True)
        self.assertEqual(
            task.get_match_end_button.call_args_list,
            [call(next_level=False), call(next_level=True)],
        )

    def test_auto_mode_restarts_when_not_three_stars(self):
        restart_button = object()
        task = self.make_task(
            mode=VolleyballTask.MODE_AUTO,
            restart_button=restart_button,
            stars=2,
        )

        self.assertTrue(VolleyballTask.handle_match_end(task))

        task.handle_match_result.assert_called_once_with(restart_button, won=True, next_level=False)
        task.get_match_end_button.assert_called_once_with(next_level=False)

    def test_auto_mode_restarts_after_lost_match(self):
        restart_button = object()
        task = self.make_task(
            mode=VolleyballTask.MODE_AUTO,
            restart_button=restart_button,
            stars=3,
            lost=True,
        )

        self.assertTrue(VolleyballTask.handle_match_end(task))

        task.handle_match_result.assert_called_once_with(restart_button, won=False, next_level=False)
        task.get_match_end_button.assert_called_once_with(next_level=False)

    def test_experience_mode_restarts_when_result_title_is_unreadable(self):
        task = self.make_task(won=False)

        with patch("src.lw.hunter_treasure.save_diag_frame", return_value="x.png") as save:
            self.assertTrue(VolleyballTask.handle_match_end(task))

        save.assert_called_once_with(None, "volleyball_result_unknown")
        self.assertEqual(task.is_match_won.call_count, VolleyballTask.RESULT_TITLE_TRIES + 1)

        task.handle_match_result.assert_called_once_with(
            "restart_button",
            won=None,
            next_level=False,
        )
        task.get_match_end_button.assert_called_once_with(next_level=False)

    def test_title_shown_after_the_restart_button_is_still_counted(self):
        # 2026-12-17: the restart button came up first; the match was counted without a result.
        task = self.make_task(won=False)
        task.is_match_won.side_effect = [False, False, True]

        self.assertTrue(VolleyballTask.handle_match_end(task))

        task.handle_match_result.assert_called_once_with(
            "restart_button", won=True, next_level=False
        )
        self.assertEqual(task.next_frame.call_count, 2)

    def test_result_text_without_match_end_actions_is_not_a_match_end(self):
        task = self.make_task(restart_button=None)

        self.assertFalse(VolleyballTask.handle_match_end(task))

        task.handle_match_result.assert_not_called()
        task.get_match_end_button.assert_called_once_with(next_level=False)

    def test_auto_mode_never_restarts_a_three_star_win_when_next_is_not_found(self):
        task = self.make_task(
            mode=VolleyballTask.MODE_AUTO,
            next_button=None,
            stars=3,
        )

        self.assertFalse(VolleyballTask.handle_match_end(task))

        task.handle_match_result.assert_not_called()
        self.assertEqual(
            task.get_match_end_button.call_args_list,
            [call(next_level=False), call(next_level=True)],
        )

    def test_match_loss_restarts_without_marking_final_level(self):
        restart_button = object()
        task = self.make_task(restart_button=restart_button)
        task.is_match_lost.return_value = True

        self.assertTrue(VolleyballTask.handle_match_end(task))

        task.handle_match_result.assert_called_once_with(
            restart_button,
            won=False,
            next_level=False,
        )

    def test_three_gold_stars_are_required_to_advance(self):
        task = Mock()
        task.STAR_ROIS = VolleyballTask.STAR_ROIS
        task.STAR_GOLD_COLOR = VolleyballTask.STAR_GOLD_COLOR
        task.STAR_GOLD_THRESHOLD = VolleyballTask.STAR_GOLD_THRESHOLD
        task.box_of_screen.side_effect = ["star_1", "star_2", "star_3"]
        task.calculate_color_percentage.side_effect = [0.24, 0.24, 0.24]

        self.assertTrue(VolleyballTask.has_three_stars(task))

        task.box_of_screen.side_effect = ["star_1", "star_2", "star_3"]
        task.calculate_color_percentage.side_effect = [0.24, 0.02, 0.24]
        self.assertFalse(VolleyballTask.has_three_stars(task))

    def test_match_end_button_is_located_by_action_text(self):
        task = Mock()
        task.RESULT_ACTIONS_ROI = VolleyballTask.RESULT_ACTIONS_ROI
        task.NEXT_LEVEL_ACTION_RE = VolleyballTask.NEXT_LEVEL_ACTION_RE
        task.RESTART_ACTION_RE = VolleyballTask.RESTART_ACTION_RE
        task.box_of_screen.return_value = "actions"
        task.ocr.return_value = ["restart_button"]

        self.assertEqual(
            VolleyballTask.get_match_end_button(task, next_level=False),
            "restart_button",
        )
        task.ocr.assert_called_once_with(
            box="actions",
            match=VolleyballTask.RESTART_ACTION_RE,
        )

    def test_match_end_button_increments_match_count(self):
        class MatchCounter:
            INFO_MATCH_COUNT = VolleyballTask.INFO_MATCH_COUNT
            INFO_WIN_COUNT = VolleyballTask.INFO_WIN_COUNT
            INFO_LOSS_COUNT = VolleyballTask.INFO_LOSS_COUNT

            def __init__(self):
                self.match_count = 0
                self.win_count = 0
                self.loss_count = 0
                self._match_result_recorded = False
                self.operate_click = Mock()
                self.info_set = Mock()

        task = MatchCounter()
        button = object()

        VolleyballTask.click_match_end_button(task, button, won=False)

        task.operate_click.assert_called_once_with(button, after_sleep=0.5)
        self.assertEqual(task.match_count, 1)
        self.assertEqual(task.win_count, 0)
        self.assertEqual(task.loss_count, 1)
        task.info_set.assert_any_call(VolleyballTask.INFO_MATCH_COUNT, 1)
        task.info_set.assert_any_call(VolleyballTask.INFO_LOSS_COUNT, 1)

    def test_result_is_not_counted_twice_while_result_page_is_visible(self):
        class MatchCounter:
            INFO_MATCH_COUNT = VolleyballTask.INFO_MATCH_COUNT
            INFO_WIN_COUNT = VolleyballTask.INFO_WIN_COUNT
            INFO_LOSS_COUNT = VolleyballTask.INFO_LOSS_COUNT

            def __init__(self):
                self.match_count = 0
                self.win_count = 0
                self.loss_count = 0
                self._match_result_recorded = False
                self.operate_click = Mock()
                self.info_set = Mock()

        task = MatchCounter()
        button = object()

        VolleyballTask.click_match_end_button(task, button, won=True)
        VolleyballTask.click_match_end_button(task, button, won=True)

        self.assertEqual(task.match_count, 1)
        self.assertEqual(task.win_count, 1)
        self.assertEqual(task.loss_count, 0)

    def test_unknown_result_still_counts_the_match_without_guessing_win_or_loss(self):
        class MatchCounter:
            INFO_MATCH_COUNT = VolleyballTask.INFO_MATCH_COUNT
            INFO_WIN_COUNT = VolleyballTask.INFO_WIN_COUNT
            INFO_LOSS_COUNT = VolleyballTask.INFO_LOSS_COUNT

            def __init__(self):
                self.match_count = 0
                self.win_count = 0
                self.loss_count = 0
                self._match_result_recorded = False
                self.operate_click = Mock()
                self.info_set = Mock()

        task = MatchCounter()

        VolleyballTask.click_match_end_button(task, object(), won=None)

        self.assertEqual(task.match_count, 1)
        self.assertEqual(task.win_count, 0)
        self.assertEqual(task.loss_count, 0)
        task.info_set.assert_called_once_with(VolleyballTask.INFO_MATCH_COUNT, 1)

    def test_loss_status_is_not_final_level(self):
        class ResultHandler:
            INFO_LEVEL_STATUS = VolleyballTask.INFO_LEVEL_STATUS

            def __init__(self):
                self.info_set = Mock()
                self.click_match_end_button = Mock()
                self.reset_match_state = Mock()

        task = ResultHandler()
        button = object()

        VolleyballTask.handle_match_result(task, button, won=False, next_level=False)

        task.info_set.assert_called_once_with(VolleyballTask.INFO_LEVEL_STATUS, "本局失败")
        task.click_match_end_button.assert_called_once_with(button, False)

    def test_win_without_advancing_reports_restarting_the_current_level(self):
        class ResultHandler:
            INFO_LEVEL_STATUS = VolleyballTask.INFO_LEVEL_STATUS

            def __init__(self):
                self.info_set = Mock()
                self.click_match_end_button = Mock()
                self.reset_match_state = Mock()

        task = ResultHandler()

        VolleyballTask.handle_match_result(task, object(), won=True, next_level=False)

        task.info_set.assert_called_once_with(VolleyballTask.INFO_LEVEL_STATUS, "重开当前关")

    def test_match_start_resets_per_match_state_after_a_recognized_phase(self):
        class MatchStarter:
            def __init__(self):
                self._match_result_recorded = True
                self._position_adjust_key = "s"
                self.log_info = Mock()
                self.reset_service_phase = Mock()
                self.reset_spike_phase = Mock()

        task = MatchStarter()

        self.assertTrue(VolleyballTask.begin_match(task))
        self.assertFalse(task._match_result_recorded)
        self.assertEqual(task._position_adjust_key, "a")
        task.reset_service_phase.assert_called_once_with()
        task.reset_spike_phase.assert_called_once_with()

    def test_two_consecutive_blue_frames_are_required_before_spike_lock(self):
        task = Mock()
        task.is_service.return_value = False
        task.is_rally.return_value = True
        task.LW_SPIKE_CANDIDATE = VolleyballSpikeExtMixin.LW_SPIKE_CANDIDATE
        task.LW_SPIKE_CONFIRMED = VolleyballSpikeExtMixin.LW_SPIKE_CONFIRMED
        task.LW_SPIKE_RECOVERY = VolleyballSpikeExtMixin.LW_SPIKE_RECOVERY
        task.lw_observe_spike_phase.side_effect = [
            VolleyballSpikeExtMixin.LW_SPIKE_CANDIDATE,
            VolleyballSpikeExtMixin.LW_SPIKE_CONFIRMED,
        ]

        self.assertEqual(
            VolleyballTask.get_match_state(task),
            VolleyballMatchState.SPIKE_CANDIDATE,
        )
        self.assertEqual(VolleyballTask.get_match_state(task), VolleyballMatchState.SPIKE_CUE)

    def test_spike_observer_confirms_only_after_two_real_positive_observations(self):
        class SpikeTask:
            LW_SPIKE_CANDIDATE = VolleyballSpikeExtMixin.LW_SPIKE_CANDIDATE
            LW_SPIKE_CONFIRMED = VolleyballSpikeExtMixin.LW_SPIKE_CONFIRMED
            SPIKE_CUE_CONFIRM_FRAMES = VolleyballSpikeExtMixin.SPIKE_CUE_CONFIRM_FRAMES

            def __init__(self):
                self._lw_spike_recovery_active = False
                self._spike_phase_active = False
                self._lw_spike_candidate_frames = 0
                self._lw_spike_cue_metrics = VolleyballSpikeCueMetrics(
                    True,
                    0.11,
                    0.20,
                    0.05,
                    0.38,
                    0.26,
                    0.50,
                    0.75,
                    0.55,
                    8,
                )
                self.lw_is_spike_cue = Mock(return_value=True)
                self.log_info = Mock()

            lw_observe_spike_phase = VolleyballSpikeExtMixin.lw_observe_spike_phase

        task = SpikeTask()

        self.assertEqual(
            task.lw_observe_spike_phase(True, 10.0),
            task.LW_SPIKE_CANDIDATE,
        )
        self.assertEqual(
            task.lw_observe_spike_phase(True, 10.02),
            task.LW_SPIKE_CONFIRMED,
        )
        self.assertEqual(task.lw_is_spike_cue.call_count, 2)

    def test_unknown_transition_does_not_run_the_ru_blue_spike_detector(self):
        task = Mock()
        task.is_service.return_value = False
        task.is_rally.return_value = False
        task.lw_observe_spike_phase.return_value = None

        self.assertIsNone(VolleyballTask.get_match_state(task))
        task.lw_observe_spike_phase.assert_called_once_with(False)

    def test_rally_remains_rally_when_the_ru_blue_cue_is_absent(self):
        task = Mock()
        task.is_service.return_value = False
        task.is_rally.return_value = True
        task.lw_observe_spike_phase.return_value = None

        self.assertEqual(VolleyballTask.get_match_state(task), VolleyballMatchState.RALLY)

    def test_spike_cue_schedules_only_k_from_the_first_stable_clear_frame(self):
        class SpikeTask:
            SPIKE_DELAY_AFTER_CLEAR_SECONDS = (
                VolleyballSpikeExtMixin.SPIKE_DELAY_AFTER_CLEAR_SECONDS
            )

            def __init__(self):
                self._spike_phase_active = False
                self._lw_spike_candidate_frames = 2
                self._lw_spike_recovery_active = False
                self._lw_spike_recovery_rally_frames = 0
                self._lw_spike_k_sent_at = 0.0
                self.log_info = Mock()
                self.log_warning = Mock()
                self.lw_wait_for_spike_timing = Mock(return_value=(True, 10.2))
                self.sleep = Mock()
                self.send_key = Mock(return_value=True)

            lw_handle_spike_cue = VolleyballSpikeExtMixin.lw_handle_spike_cue

        task = SpikeTask()

        with patch(
            "src.lw.volleyball_ext.time.monotonic",
            side_effect=[10.0, 10.8, 10.8],
        ):
            VolleyballTask.handle_spike_cue(task)

        task.sleep.assert_not_called()
        task.send_key.assert_called_once_with("k")
        self.assertTrue(task._lw_spike_recovery_active)

    def test_spike_recovery_blocks_rally_until_post_k_lock_and_two_clean_frames(self):
        class SpikeTask:
            SPIKE_POST_K_LOCK_SECONDS = VolleyballSpikeExtMixin.SPIKE_POST_K_LOCK_SECONDS
            SPIKE_RECOVERY_RALLY_FRAMES = (
                VolleyballSpikeExtMixin.SPIKE_RECOVERY_RALLY_FRAMES
            )
            SPIKE_RECOVERY_TIMEOUT_SECONDS = (
                VolleyballSpikeExtMixin.SPIKE_RECOVERY_TIMEOUT_SECONDS
            )
            LW_SPIKE_RECOVERY = VolleyballSpikeExtMixin.LW_SPIKE_RECOVERY

            def __init__(self):
                self._spike_phase_active = True
                self._lw_spike_candidate_frames = 0
                self._lw_spike_recovery_active = True
                self._lw_spike_recovery_rally_frames = 0
                self._lw_spike_k_sent_at = 10.0
                self.lw_is_spike_jump_action_active = Mock(return_value=False)
                self.log_info = Mock()
                self.log_warning = Mock()

            lw_observe_spike_recovery = VolleyballSpikeExtMixin.lw_observe_spike_recovery
            lw_reset_spike_state = VolleyballSpikeExtMixin.lw_reset_spike_state

        task = SpikeTask()

        self.assertEqual(task.lw_observe_spike_recovery(True, 10.1), task.LW_SPIKE_RECOVERY)
        self.assertEqual(task.lw_observe_spike_recovery(True, 10.4), task.LW_SPIKE_RECOVERY)
        self.assertIsNone(task.lw_observe_spike_recovery(True, 10.42))
        self.assertFalse(task._lw_spike_recovery_active)

    def test_spike_recovery_does_not_release_while_jump_action_is_still_highlighted(self):
        class SpikeTask:
            SPIKE_POST_K_LOCK_SECONDS = VolleyballSpikeExtMixin.SPIKE_POST_K_LOCK_SECONDS
            SPIKE_RECOVERY_RALLY_FRAMES = (
                VolleyballSpikeExtMixin.SPIKE_RECOVERY_RALLY_FRAMES
            )
            SPIKE_RECOVERY_TIMEOUT_SECONDS = (
                VolleyballSpikeExtMixin.SPIKE_RECOVERY_TIMEOUT_SECONDS
            )
            LW_SPIKE_RECOVERY = VolleyballSpikeExtMixin.LW_SPIKE_RECOVERY

            def __init__(self):
                self._spike_phase_active = True
                self._lw_spike_candidate_frames = 0
                self._lw_spike_recovery_active = True
                self._lw_spike_recovery_rally_frames = 1
                self._lw_spike_k_sent_at = 10.0
                self.lw_is_spike_jump_action_active = Mock(return_value=True)
                self.log_info = Mock()
                self.log_warning = Mock()

            lw_observe_spike_recovery = VolleyballSpikeExtMixin.lw_observe_spike_recovery
            lw_reset_spike_state = VolleyballSpikeExtMixin.lw_reset_spike_state

        task = SpikeTask()

        self.assertEqual(
            task.lw_observe_spike_recovery(True, 10.5),
            task.LW_SPIKE_RECOVERY,
        )
        self.assertEqual(task._lw_spike_recovery_rally_frames, 0)
        self.assertTrue(task._lw_spike_recovery_active)

    def test_spike_color_geometry_accepts_cue_and_rejects_thin_court_line(self):
        cue = np.zeros((106, 148, 3), dtype=np.uint8)
        cv2.ellipse(cue, (78, 62), (43, 36), 0, 0, 360, (177, 165, 85), -1)
        line = np.zeros_like(cue)
        cv2.line(line, (0, 100), (147, 30), (177, 165, 85), 9)

        cue_metrics = analyze_volleyball_spike_cue(cue)
        line_metrics = analyze_volleyball_spike_cue(line)

        self.assertTrue(cue_metrics.active)
        self.assertFalse(line_metrics.active)

    def test_spike_candidate_pauses_regular_rally_input_before_confirmation(self):
        class StopLoop(Exception):
            pass

        class RecognitionTask:
            MATCH_RECOGNITION_INTERVAL = VolleyballTask.MATCH_RECOGNITION_INTERVAL
            CONF_MODE = VolleyballTask.CONF_MODE

            def __init__(self):
                self.config = {self.CONF_MODE: VolleyballTask.MODE_EXP}
                self.get_task_by_class = Mock(return_value=Mock())
                self.get_match_state = Mock(return_value=VolleyballMatchState.SPIKE_CANDIDATE)
                self.begin_match = Mock()
                self.mark_match_state = Mock()
                self.handle_service_rally = Mock(return_value=False)
                self.handle_spike_cue = Mock()
                self.play_once = Mock()
                self.sleep = Mock(side_effect=StopLoop)

        task = RecognitionTask()

        with self.assertRaises(StopLoop):
            VolleyballTask.auto_play(task)

        task.handle_spike_cue.assert_not_called()
        task.play_once.assert_not_called()

    def test_unknown_state_records_duration_without_preserving_rally_input(self):
        class StateTask:
            INFO_LEVEL_STATUS = VolleyballTask.INFO_LEVEL_STATUS
            MATCH_STATE_LABELS = VolleyballTask.MATCH_STATE_LABELS
            UNKNOWN_STATE_WARNING_SECONDS = VolleyballTask.UNKNOWN_STATE_WARNING_SECONDS

            def __init__(self):
                self._match_state = VolleyballMatchState.RALLY
                self._unknown_state_started_at = None
                self._unknown_state_warning_logged = False
                self.info_set = Mock()
                self.log_info = Mock()
                self.log_warning = Mock()

        task = StateTask()

        self.assertEqual(VolleyballTask.mark_match_state_unknown(task, 10.0), 0.0)
        self.assertEqual(task._match_state, VolleyballMatchState.UNKNOWN)
        self.assertAlmostEqual(VolleyballTask.mark_match_state_unknown(task, 10.4), 0.4)
        task.log_warning.assert_not_called()

    def test_service_is_advanced_without_blocking_recognition(self):
        class ServiceTask:
            CONF_SERVE_DELAY = VolleyballTask.CONF_SERVE_DELAY
            DEFAULT_SERVE_DELAY = VolleyballTask.DEFAULT_SERVE_DELAY
            MIN_SERVE_DELAY = VolleyballTask.MIN_SERVE_DELAY
            MAX_SERVE_DELAY = VolleyballTask.MAX_SERVE_DELAY
            SERVICE_PHASE_WARNING_SECONDS = VolleyballTask.SERVICE_PHASE_WARNING_SECONDS

            def __init__(self):
                self.config = {self.CONF_SERVE_DELAY: 2.8}
                self._service_phase_active = False
                self._service_phase_started_at = 0.0
                self._service_phase_warning_logged = False
                self._service_rally_frame_count = 0
                self.is_service = Mock(return_value=True)
                self.log_info = Mock()
                self.log_warning = Mock()
                self.send_key = Mock()
                self.sleep = Mock()

            check_service_phase_timeout = VolleyballTask.check_service_phase_timeout
            advance_service_phase = VolleyballTask.advance_service_phase
            get_serve_delay = VolleyballTask.get_serve_delay
            handle_service_release = VolleyballTask.handle_service_release
            reset_service_phase = VolleyballTask.reset_service_phase

        task = ServiceTask()

        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=10.0):
            self.assertTrue(VolleyballTask.handle_service(task))
        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=12.7):
            self.assertTrue(VolleyballTask.handle_service(task))

        task.send_key.assert_called_once_with("j")
        task.sleep.assert_not_called()

        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=12.8):
            self.assertTrue(VolleyballTask.handle_service(task))
        task.send_key.assert_has_calls([call("j"), call("k")])

    def test_serve_delay_is_read_when_each_new_service_phase_starts(self):
        class ServiceTask:
            CONF_SERVE_DELAY = VolleyballTask.CONF_SERVE_DELAY
            DEFAULT_SERVE_DELAY = VolleyballTask.DEFAULT_SERVE_DELAY
            MIN_SERVE_DELAY = VolleyballTask.MIN_SERVE_DELAY
            MAX_SERVE_DELAY = VolleyballTask.MAX_SERVE_DELAY

            def __init__(self):
                self.config = {self.CONF_SERVE_DELAY: 2.5}
                self._service_phase_active = False
                self._service_phase_started_at = 0.0
                self._service_phase_warning_logged = False
                self.is_service = Mock(return_value=True)
                self.log_info = Mock()
                self.log_warning = Mock()
                self.send_key = Mock()
                self.sleep = Mock()

            get_serve_delay = VolleyballTask.get_serve_delay

        task = ServiceTask()

        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=10.0):
            VolleyballTask.handle_service(task)
        self.assertEqual(task._service_k_due_at, 12.5)
        task._service_phase_active = False
        task.config[VolleyballTask.CONF_SERVE_DELAY] = 3.1
        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=20.0):
            VolleyballTask.handle_service(task)

        self.assertEqual(task._service_k_due_at, 23.1)
        task.sleep.assert_not_called()

    def test_serve_delay_uses_a_safe_range_and_invalid_value_falls_back(self):
        class DelayTask:
            CONF_SERVE_DELAY = VolleyballTask.CONF_SERVE_DELAY
            DEFAULT_SERVE_DELAY = VolleyballTask.DEFAULT_SERVE_DELAY
            MIN_SERVE_DELAY = VolleyballTask.MIN_SERVE_DELAY
            MAX_SERVE_DELAY = VolleyballTask.MAX_SERVE_DELAY

            def __init__(self, delay):
                self.config = {self.CONF_SERVE_DELAY: delay}
                self.log_warning = Mock()

        for configured_delay, expected_delay in [(0.1, 0.5), (8, 5.0), ("bad", 2.5)]:
            task = DelayTask(configured_delay)
            self.assertEqual(VolleyballTask.get_serve_delay(task), expected_delay)

    def test_serve_delay_config_rejects_values_outside_the_safe_range(self):
        task = object.__new__(VolleyballTask)
        task.config_type, task.default_config = {}, {}  # RU OgMixin checks the schema first

        self.assertIsNone(task.validate_config(VolleyballTask.CONF_SERVE_DELAY, 2.5))
        for invalid_delay in (0.1, 8, "bad"):
            self.assertEqual(
                task.validate_config(VolleyballTask.CONF_SERVE_DELAY, invalid_delay),
                VolleyballTask.SERVE_DELAY_RANGE_ERROR,
            )

    def test_play_interval_uses_a_safe_range_and_invalid_value_falls_back(self):
        class IntervalTask:
            CONF_PLAY_INTERVAL = VolleyballTask.CONF_PLAY_INTERVAL
            DEFAULT_PLAY_INTERVAL = VolleyballTask.DEFAULT_PLAY_INTERVAL
            MIN_PLAY_INTERVAL = VolleyballTask.MIN_PLAY_INTERVAL
            MAX_PLAY_INTERVAL = VolleyballTask.MAX_PLAY_INTERVAL

            def __init__(self, interval):
                self.config = {self.CONF_PLAY_INTERVAL: interval}
                self.log_warning = Mock()

        for configured_interval, expected_interval in [(0.05, 0.1), (3, 2.0), ("bad", VolleyballTask.DEFAULT_PLAY_INTERVAL)]:
            task = IntervalTask(configured_interval)
            self.assertEqual(VolleyballTask.get_play_interval(task), expected_interval)

    def test_play_interval_config_rejects_values_outside_the_safe_range(self):
        task = object.__new__(VolleyballTask)
        task.config_type, task.default_config = {}, {}  # RU OgMixin checks the schema first

        self.assertIsNone(task.validate_config(VolleyballTask.CONF_PLAY_INTERVAL, 0.5))
        for invalid_interval in (0.05, 3, "bad"):
            self.assertEqual(
                task.validate_config(VolleyballTask.CONF_PLAY_INTERVAL, invalid_interval),
                VolleyballTask.PLAY_INTERVAL_RANGE_ERROR,
            )

    def test_position_adjust_interval_uses_a_safe_range_and_invalid_value_falls_back(self):
        class IntervalTask:
            CONF_POSITION_ADJUST_INTERVAL = VolleyballTask.CONF_POSITION_ADJUST_INTERVAL
            DEFAULT_POSITION_ADJUST_INTERVAL = VolleyballTask.DEFAULT_POSITION_ADJUST_INTERVAL
            MIN_POSITION_ADJUST_INTERVAL = VolleyballTask.MIN_POSITION_ADJUST_INTERVAL
            MAX_POSITION_ADJUST_INTERVAL = VolleyballTask.MAX_POSITION_ADJUST_INTERVAL

            def __init__(self, interval):
                self.config = {self.CONF_POSITION_ADJUST_INTERVAL: interval}
                self.log_warning = Mock()

        for configured_interval, expected_interval in [(0.05, 0.05), (3, 2.0), ("bad", VolleyballTask.DEFAULT_POSITION_ADJUST_INTERVAL)]:
            task = IntervalTask(configured_interval)
            self.assertEqual(
                VolleyballTask.get_position_adjust_interval(task),
                expected_interval,
            )

    def test_position_adjust_interval_config_rejects_values_outside_the_safe_range(self):
        task = object.__new__(VolleyballTask)
        task.config_type, task.default_config = {}, {}  # RU OgMixin checks the schema first

        self.assertIsNone(
            task.validate_config(VolleyballTask.CONF_POSITION_ADJUST_INTERVAL, 0.05)
        )
        for invalid_interval in (0.04, 3, "bad"):
            self.assertEqual(
                task.validate_config(
                    VolleyballTask.CONF_POSITION_ADJUST_INTERVAL,
                    invalid_interval,
                ),
                VolleyballTask.POSITION_ADJUST_INTERVAL_RANGE_ERROR,
            )

    def test_active_service_phase_blocks_duplicate_inputs_after_four_seconds(self):
        class ServiceTask:
            SERVICE_PHASE_WARNING_SECONDS = VolleyballTask.SERVICE_PHASE_WARNING_SECONDS

            def __init__(self):
                self._service_phase_active = True
                self._service_phase_started_at = 9.0
                self._service_phase_warning_logged = False
                self._service_j_sent_at = 9.0
                self._service_k_due_at = None
                self._service_rally_frame_count = 0
                self.is_service = Mock(return_value=True)
                self.log_info = Mock()
                self.log_warning = Mock()
                self.send_key = Mock()
                self.sleep = Mock()

            check_service_phase_timeout = VolleyballTask.check_service_phase_timeout
            advance_service_phase = VolleyballTask.advance_service_phase
            handle_service_release = VolleyballTask.handle_service_release
            reset_service_phase = VolleyballTask.reset_service_phase

        task = ServiceTask()

        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=13.1):
            self.assertTrue(VolleyballTask.handle_service(task))

        task.send_key.assert_not_called()

    def test_unknown_frame_preserves_the_original_service_deadline_without_duplicate_j(self):
        class ServiceTask:
            CONF_SERVE_DELAY = VolleyballTask.CONF_SERVE_DELAY
            DEFAULT_SERVE_DELAY = VolleyballTask.DEFAULT_SERVE_DELAY
            MIN_SERVE_DELAY = VolleyballTask.MIN_SERVE_DELAY
            MAX_SERVE_DELAY = VolleyballTask.MAX_SERVE_DELAY
            SERVICE_PHASE_WARNING_SECONDS = VolleyballTask.SERVICE_PHASE_WARNING_SECONDS

            def __init__(self):
                self.config = {self.CONF_SERVE_DELAY: 2.5}
                self._service_phase_active = False
                self._service_phase_started_at = 0.0
                self._service_phase_warning_logged = False
                self._service_j_sent_at = 0.0
                self._service_k_due_at = None
                self._service_rally_frame_count = 0
                self.is_service = Mock(return_value=True)
                self.log_info = Mock()
                self.log_warning = Mock()
                self.send_key = Mock(return_value=True)

            advance_service_phase = VolleyballTask.advance_service_phase
            check_service_phase_timeout = VolleyballTask.check_service_phase_timeout
            get_serve_delay = VolleyballTask.get_serve_delay
            handle_service_unknown = VolleyballTask.handle_service_unknown
            reset_service_phase = VolleyballTask.reset_service_phase

        task = ServiceTask()

        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=10.0):
            self.assertTrue(VolleyballTask.handle_service(task, is_service=True))
        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=10.125):
            self.assertTrue(VolleyballTask.handle_service(task, is_service=False))
        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=10.189):
            self.assertTrue(VolleyballTask.handle_service(task, is_service=True))

        self.assertEqual(task._service_k_due_at, 12.5)
        task.send_key.assert_called_once_with("j")

        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=12.5):
            self.assertTrue(VolleyballTask.handle_service(task, is_service=False))

        self.assertEqual(task.send_key.call_args_list, [call("j"), call("k")])
        task.log_info.assert_any_call("volleyball input: service K; 2.500s after service J")

    def test_two_consecutive_rally_frames_cancel_pending_service_k(self):
        class ServiceTask:
            SERVICE_RALLY_CONFIRM_FRAMES = VolleyballTask.SERVICE_RALLY_CONFIRM_FRAMES

            def __init__(self):
                self._service_phase_active = True
                self._service_phase_started_at = 10.0
                self._service_phase_warning_logged = False
                self._service_j_sent_at = 10.0
                self._service_k_due_at = 12.5
                self._service_rally_frame_count = 0
                self.log_info = Mock()
                self.log_warning = Mock()
                self.send_key = Mock()

            advance_service_phase = VolleyballTask.advance_service_phase
            handle_service_release = VolleyballTask.handle_service_release
            reset_service_phase = VolleyballTask.reset_service_phase

        task = ServiceTask()

        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=10.4):
            self.assertTrue(VolleyballTask.handle_service_rally(task))
        self.assertTrue(task._service_phase_active)
        self.assertEqual(task._service_rally_frame_count, 1)

        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=10.42):
            self.assertFalse(VolleyballTask.handle_service_rally(task))

        task.send_key.assert_not_called()
        self.assertFalse(task._service_phase_active)
        self.assertIsNone(task._service_k_due_at)

    def test_unknown_frame_breaks_rally_confirmation_sequence(self):
        class ServiceTask:
            SERVICE_RALLY_CONFIRM_FRAMES = VolleyballTask.SERVICE_RALLY_CONFIRM_FRAMES

            def __init__(self):
                self._service_phase_active = True
                self._service_phase_started_at = 10.0
                self._service_phase_warning_logged = False
                self._service_j_sent_at = 10.0
                self._service_k_due_at = 12.5
                self._service_rally_frame_count = 0
                self.log_info = Mock()
                self.log_warning = Mock()
                self.send_key = Mock()

            advance_service_phase = VolleyballTask.advance_service_phase
            handle_service_release = VolleyballTask.handle_service_release
            handle_service_unknown = VolleyballTask.handle_service_unknown
            reset_service_phase = VolleyballTask.reset_service_phase

        task = ServiceTask()

        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=10.4):
            self.assertTrue(VolleyballTask.handle_service_rally(task))
        self.assertTrue(VolleyballTask.handle_service_unknown(task, 10.42))
        with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=10.44):
            self.assertTrue(VolleyballTask.handle_service_rally(task))

        self.assertTrue(task._service_phase_active)
        self.assertEqual(task._service_rally_frame_count, 1)
        task.send_key.assert_not_called()

    def test_waiting_service_never_replays_keys_or_stops_after_timeout(self):
        class ServiceTask:
            SERVICE_PHASE_WARNING_SECONDS = VolleyballTask.SERVICE_PHASE_WARNING_SECONDS

            def __init__(self):
                self._service_phase_active = True
                self._service_phase_started_at = 0.0
                self._service_phase_warning_logged = False
                self._service_j_sent_at = 0.0
                self._service_k_due_at = None
                self._service_rally_frame_count = 0
                self.is_service = Mock(return_value=True)
                self.log_info = Mock()
                self.log_warning = Mock()
                self.send_key = Mock()
                self.get_serve_delay = Mock(return_value=2.5)
                self.sleep = Mock()

            check_service_phase_timeout = VolleyballTask.check_service_phase_timeout
            advance_service_phase = VolleyballTask.advance_service_phase
            handle_service_release = VolleyballTask.handle_service_release
            reset_service_phase = VolleyballTask.reset_service_phase

        task = ServiceTask()

        with patch(
            "src.tasks.onetime.VolleyballTask.time.monotonic",
            return_value=VolleyballTask.SERVICE_PHASE_WARNING_SECONDS,
        ):
            self.assertTrue(VolleyballTask.handle_service(task))

        for now in (12.5, 20.0, 60.0):
            with patch("src.tasks.onetime.VolleyballTask.time.monotonic", return_value=now):
                self.assertTrue(VolleyballTask.handle_service(task))
        task.send_key.assert_not_called()
        self.assertIsNone(task._service_k_due_at)
        self.assertTrue(task._service_phase_active)
        self.assertEqual(task.log_warning.call_count, 1)

    def test_play_once_runs_rally_and_position_inputs_on_independent_intervals(self):
        class PlayTask:
            CONF_MODE = VolleyballTask.CONF_MODE
            CONF_PLAY_INTERVAL = VolleyballTask.CONF_PLAY_INTERVAL
            CONF_RALLY_KEY_MODE = VolleyballTask.CONF_RALLY_KEY_MODE
            CONF_POSITION_ADJUST = VolleyballTask.CONF_POSITION_ADJUST
            CONF_POSITION_ADJUST_INTERVAL = VolleyballTask.CONF_POSITION_ADJUST_INTERVAL
            MODE_EXP = VolleyballTask.MODE_EXP
            MODE_AUTO = VolleyballTask.MODE_AUTO
            MODE_SUP = VolleyballTask.MODE_SUP
            RALLY_KEY_MODE_ALTERNATE = VolleyballTask.RALLY_KEY_MODE_ALTERNATE
            RALLY_KEY_MODE_J = VolleyballTask.RALLY_KEY_MODE_J
            RALLY_KEY_MODE_K = VolleyballTask.RALLY_KEY_MODE_K
            DEFAULT_PLAY_INTERVAL = VolleyballTask.DEFAULT_PLAY_INTERVAL
            MIN_PLAY_INTERVAL = VolleyballTask.MIN_PLAY_INTERVAL
            MAX_PLAY_INTERVAL = VolleyballTask.MAX_PLAY_INTERVAL
            DEFAULT_POSITION_ADJUST = VolleyballTask.DEFAULT_POSITION_ADJUST
            DEFAULT_POSITION_ADJUST_INTERVAL = VolleyballTask.DEFAULT_POSITION_ADJUST_INTERVAL
            MIN_POSITION_ADJUST_INTERVAL = VolleyballTask.MIN_POSITION_ADJUST_INTERVAL
            MAX_POSITION_ADJUST_INTERVAL = VolleyballTask.MAX_POSITION_ADJUST_INTERVAL
            POSITION_ADJUST_DOWN_TIME = VolleyballTask.POSITION_ADJUST_DOWN_TIME

            def __init__(self):
                self.config = {
                    VolleyballTask.CONF_MODE: VolleyballTask.MODE_AUTO,
                    VolleyballTask.CONF_PLAY_INTERVAL: 0.3,
                    VolleyballTask.CONF_POSITION_ADJUST: True,
                    VolleyballTask.CONF_POSITION_ADJUST_INTERVAL: 0.2,
                }
                self._position_adjust_key = "a"
                self.sleep = Mock()
                self.send_key = Mock(return_value=True)
                self.log_info = Mock()

            get_play_interval = VolleyballTask.get_play_interval
            get_position_adjust_interval = VolleyballTask.get_position_adjust_interval
            get_rally_key = VolleyballTask.get_rally_key

        task = PlayTask()

        key, switch_key = VolleyballTask.play_once(task, "j", False)

        self.assertEqual((key, switch_key), ("k", True))
        self.assertEqual(task._position_adjust_key, "s")
        task.sleep.assert_not_called()
        self.assertEqual(
            task.send_key.call_args_list,
            [
                call("j", interval=0.3, action_name="volleyball_rally"),
                call(
                    "a",
                    down_time=0.02,
                    interval=0.2,
                    action_name="volleyball_position_adjust",
                ),
            ],
        )

    def test_play_once_skips_position_adjustment_when_disabled(self):
        class PlayTask:
            CONF_MODE = VolleyballTask.CONF_MODE
            CONF_PLAY_INTERVAL = VolleyballTask.CONF_PLAY_INTERVAL
            CONF_RALLY_KEY_MODE = VolleyballTask.CONF_RALLY_KEY_MODE
            CONF_POSITION_ADJUST = VolleyballTask.CONF_POSITION_ADJUST
            MODE_EXP = VolleyballTask.MODE_EXP
            MODE_AUTO = VolleyballTask.MODE_AUTO
            MODE_SUP = VolleyballTask.MODE_SUP
            RALLY_KEY_MODE_ALTERNATE = VolleyballTask.RALLY_KEY_MODE_ALTERNATE
            RALLY_KEY_MODE_J = VolleyballTask.RALLY_KEY_MODE_J
            RALLY_KEY_MODE_K = VolleyballTask.RALLY_KEY_MODE_K
            DEFAULT_PLAY_INTERVAL = VolleyballTask.DEFAULT_PLAY_INTERVAL
            MIN_PLAY_INTERVAL = VolleyballTask.MIN_PLAY_INTERVAL
            MAX_PLAY_INTERVAL = VolleyballTask.MAX_PLAY_INTERVAL
            DEFAULT_POSITION_ADJUST = VolleyballTask.DEFAULT_POSITION_ADJUST

            def __init__(self):
                self.config = {
                    VolleyballTask.CONF_MODE: VolleyballTask.MODE_AUTO,
                    VolleyballTask.CONF_PLAY_INTERVAL: 0.3,
                    VolleyballTask.CONF_POSITION_ADJUST: False,
                }
                self._position_adjust_key = "s"
                self.log_warning = Mock()
                self.log_info = Mock()
                self.sleep = Mock()
                self.send_key = Mock(return_value=True)

            get_play_interval = VolleyballTask.get_play_interval
            get_rally_key = VolleyballTask.get_rally_key

        task = PlayTask()

        key, switch_key = VolleyballTask.play_once(task, "j", False)

        self.assertEqual((key, switch_key), ("k", True))
        self.assertEqual(task._position_adjust_key, "a")
        task.sleep.assert_not_called()
        task.send_key.assert_called_once_with(
            "j",
            interval=0.3,
            action_name="volleyball_rally",
        )

    def test_rally_key_mode_replaces_every_alternating_slot_without_reducing_frequency(self):
        class PlayTask:
            CONF_MODE = VolleyballTask.CONF_MODE
            CONF_PLAY_INTERVAL = VolleyballTask.CONF_PLAY_INTERVAL
            CONF_RALLY_KEY_MODE = VolleyballTask.CONF_RALLY_KEY_MODE
            CONF_POSITION_ADJUST = VolleyballTask.CONF_POSITION_ADJUST
            MODE_EXP = VolleyballTask.MODE_EXP
            MODE_AUTO = VolleyballTask.MODE_AUTO
            MODE_SUP = VolleyballTask.MODE_SUP
            RALLY_KEY_MODE_ALTERNATE = VolleyballTask.RALLY_KEY_MODE_ALTERNATE
            RALLY_KEY_MODE_J = VolleyballTask.RALLY_KEY_MODE_J
            RALLY_KEY_MODE_K = VolleyballTask.RALLY_KEY_MODE_K
            DEFAULT_PLAY_INTERVAL = VolleyballTask.DEFAULT_PLAY_INTERVAL
            MIN_PLAY_INTERVAL = VolleyballTask.MIN_PLAY_INTERVAL
            MAX_PLAY_INTERVAL = VolleyballTask.MAX_PLAY_INTERVAL
            DEFAULT_POSITION_ADJUST = VolleyballTask.DEFAULT_POSITION_ADJUST

            def __init__(self, rally_key_mode):
                self.config = {
                    self.CONF_MODE: self.MODE_AUTO,
                    self.CONF_PLAY_INTERVAL: 0.3,
                    self.CONF_RALLY_KEY_MODE: rally_key_mode,
                    self.CONF_POSITION_ADJUST: False,
                }
                self._position_adjust_key = "a"
                self.send_key = Mock(return_value=True)
                self.log_info = Mock()

            get_play_interval = VolleyballTask.get_play_interval
            get_rally_key = VolleyballTask.get_rally_key

        cases = (
            (VolleyballTask.RALLY_KEY_MODE_ALTERNATE, ["j", "k"]),
            (VolleyballTask.RALLY_KEY_MODE_J, ["j", "j"]),
            (VolleyballTask.RALLY_KEY_MODE_K, ["k", "k"]),
        )
        for rally_key_mode, expected_keys in cases:
            with self.subTest(rally_key_mode=rally_key_mode):
                task = PlayTask(rally_key_mode)
                key, switch_key = "j", False

                key, switch_key = VolleyballTask.play_once(task, key, switch_key)
                key, switch_key = VolleyballTask.play_once(task, key, switch_key)

                self.assertEqual((key, switch_key), ("j", False))
                self.assertEqual(
                    task.send_key.call_args_list,
                    [
                        call(
                            expected_key,
                            interval=0.3,
                            action_name="volleyball_rally",
                        )
                        for expected_key in expected_keys
                    ],
                )

    def test_service_requires_both_serve_action_keys_to_be_highlighted(self):
        task = Mock()
        task.SERVICE_ACTION_WHITE_THRESHOLD = VolleyballTask.SERVICE_ACTION_WHITE_THRESHOLD
        task.box_of_screen.side_effect = ["toss_key", "serve_key"]
        task.calculate_color_percentage.side_effect = [0.05, 0.06]

        self.assertTrue(
            VolleyballTask.are_actions_highlighted(task, VolleyballTask.SERVICE_ACTION_ROIS)
        )

        self.assertEqual(
            task.box_of_screen.call_args_list,
            [call(*roi) for roi in VolleyballTask.SERVICE_ACTION_ROIS],
        )

    def test_action_group_rejects_a_partially_highlighted_pair(self):
        task = Mock()
        task.SERVICE_ACTION_WHITE_THRESHOLD = VolleyballTask.SERVICE_ACTION_WHITE_THRESHOLD
        task.box_of_screen.side_effect = ["toss_key", "serve_key"]
        task.calculate_color_percentage.side_effect = [0.05, 0.0]

        self.assertFalse(
            VolleyballTask.are_actions_highlighted(task, VolleyballTask.SERVICE_ACTION_ROIS)
        )

    def test_rally_state_delegates_to_the_rally_action_group(self):
        task = Mock()
        task.RALLY_ACTION_ROIS = VolleyballTask.RALLY_ACTION_ROIS
        task.calculate_color_percentage.return_value = 0.1
        task.are_actions_highlighted.return_value = True

        self.assertTrue(VolleyballTask.is_rally(task))

        task.are_actions_highlighted.assert_called_once_with(VolleyballTask.RALLY_ACTION_ROIS)

    def test_unknown_ui_keeps_running_recognition_without_regular_input(self):
        class StopLoop(Exception):
            pass

        class RecognitionTask:
            MATCH_RECOGNITION_INTERVAL = VolleyballTask.MATCH_RECOGNITION_INTERVAL
            CONF_MODE = VolleyballTask.CONF_MODE
            MATCH_STATE_LABELS = VolleyballTask.MATCH_STATE_LABELS
            UNKNOWN_STATE_WARNING_SECONDS = VolleyballTask.UNKNOWN_STATE_WARNING_SECONDS
            INFO_LEVEL_STATUS = VolleyballTask.INFO_LEVEL_STATUS

            def __init__(self):
                self.config = {self.CONF_MODE: VolleyballTask.MODE_EXP}
                self._match_state = VolleyballMatchState.RALLY
                self._unknown_state_started_at = None
                self._unknown_state_warning_logged = False
                self.get_task_by_class = Mock(return_value=Mock())
                self.get_match_state = Mock(return_value=None)
                self.should_handle_match_end = Mock(return_value=False)
                self.handle_match_end = Mock(return_value=False)
                self.handle_service = Mock(return_value=False)
                self.info_set = Mock()
                self.log_info = Mock()
                self.log_warning = Mock()
                self.play_once = Mock()
                self.sleep = Mock(side_effect=StopLoop)

            mark_match_state_unknown = VolleyballTask.mark_match_state_unknown

        task = RecognitionTask()

        with self.assertRaises(StopLoop):
            VolleyballTask.auto_play(task)

        task.get_match_state.assert_called_once_with()
        task.handle_service.assert_called_once_with(is_service=False)
        task.get_task_by_class.return_value.check_skip.assert_called_once_with()
        task.play_once.assert_not_called()


if __name__ == "__main__":
    unittest.main()
