import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

import src.lw.volleyball_timing_test as timing
from src.lw.volleyball_timing_test import (
    CONF_SERVE_STEPS,
    CONF_SPIKE_STEPS,
    CONF_TIMING_TEST,
    CONF_TIMING_TEST_EXP_ONLY,
    current_offset,
    lw_serve_k_sent,
    lw_serve_toss_seen,
    lw_spike_trial,
    lw_watch_serve_result,
    parse_steps,
    record_timing_result,
    serve_burst_pixels,
    validate_timing_test_config,
)


def bgr(h, s, v):
    return tuple(int(c) for c in cv2.cvtColor(np.uint8([[[h, s, v]]]), cv2.COLOR_HSV2BGR)[0, 0])


BURST_GOLD = bgr(16, 100, 235)
STAND_YELLOW = bgr(26, 220, 230)  # the yellow seats: more saturated, other hue


def court(burst=False, seats=False):
    frame = np.zeros((1440, 2560, 3), np.uint8)
    frame[:] = bgr(105, 120, 70)  # dark blue hall wall
    frame[900:] = (210, 215, 220)  # floor
    if burst:
        # An irregular outline about 90x70 court pixels (512 wide), like the recorded burst.
        cv2.ellipse(frame, (1000, 350), (230, 170), 0, 0, 360, BURST_GOLD, 6)
    if seats:
        frame[600:640, 400:2200] = STAND_YELLOW
    return frame


class ServeTask:
    def __init__(self, test=False):
        # Tests everywhere unless a case opts into the exp-farming-only default.
        self.config = {CONF_TIMING_TEST: test, CONF_TIMING_TEST_EXP_ONLY: False}
        self.frame = None
        self.log_info = Mock()
        self.info_set = Mock()
        self._service_j_sent_at = 10.0
        self._service_k_due_at = 12.5


class TimingTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.object(timing, "STATS_PATH", Path(self.tmp.name) / "stats.json")
        patcher.start()
        self.addCleanup(patcher.stop)


class TestSteps(unittest.TestCase):
    def test_steps_parse_and_validate(self):
        self.assertEqual(parse_steps("-0.04, -0.02,0，0.02"), [-0.04, -0.02, 0.0, 0.02])
        self.assertIsNone(parse_steps("a,b"))
        self.assertIsNone(parse_steps("0.5"))
        self.assertIsNone(parse_steps(""))
        self.assertIsNotNone(validate_timing_test_config(CONF_SERVE_STEPS, "0.4"))
        self.assertIsNone(validate_timing_test_config(CONF_SPIKE_STEPS, "-0.03,0,0.03"))
        self.assertIsNone(validate_timing_test_config("other", "x"))


class TestServeBurst(unittest.TestCase):
    def test_gold_outline_above_the_net_counts(self):
        self.assertGreaterEqual(serve_burst_pixels(court(burst=True)), timing.SERVE_BURST_MIN_PIXELS)

    def test_plain_hall_and_yellow_seats_do_not(self):
        self.assertLess(serve_burst_pixels(court(seats=True)), timing.SERVE_BURST_MIN_PIXELS)
        self.assertEqual(serve_burst_pixels(None), 0)


class TestServeTrial(TimingTestCase):
    def test_late_toss_is_someone_elses_serve(self):
        task = ServeTask(test=True)
        lw_serve_toss_seen(task, 1.0)
        self.assertEqual(task._service_k_due_at, 12.5)
        self.assertIsNone(getattr(task, "_lw_serve_trial", None))

    def test_our_serve_without_the_test_keeps_its_time_and_is_judged(self):
        task = ServeTask()
        lw_serve_toss_seen(task, 0.35)
        self.assertEqual(task._service_k_due_at, 12.5)
        lw_serve_k_sent(task, 12.5)
        task.frame = court(burst=True)
        lw_watch_serve_result(task, 12.6)  # before the window
        task.log_info.reset_mock()
        lw_watch_serve_result(task, 12.85)
        self.assertIn("serve result: perfect", task.log_info.call_args.args[0])
        task.info_set.assert_called_once_with("完美发球", "1/1")
        self.assertFalse(timing.STATS_PATH.exists())  # not a test trial

    def test_no_outline_in_the_window_is_not_perfect(self):
        task = ServeTask()
        lw_serve_toss_seen(task, 0.35)
        lw_serve_k_sent(task, 12.5)
        for now in (12.8, 12.9):
            task.frame = court(seats=True)
            lw_watch_serve_result(task, now)
        task.frame = court(burst=True)
        lw_watch_serve_result(task, 13.1)  # too late to count
        self.assertIn("not perfect", task.log_info.call_args.args[0])
        task.info_set.assert_called_once_with("完美发球", "0/1")

    def test_the_test_rotates_tiers_and_counts_each(self):
        task = ServeTask(test=True)
        task.config[CONF_SERVE_STEPS] = "-0.02,0.02"
        delays = []
        for round_, perfect in enumerate((True, False, True)):
            task._service_j_sent_at = 10.0
            task._service_k_due_at = 12.5
            lw_serve_toss_seen(task, 0.3)
            delays.append(round(task._service_k_due_at - 10.0, 3))
            lw_serve_k_sent(task, 20.0 * (round_ + 1))
            task.frame = court(burst=perfect)
            lw_watch_serve_result(task, 20.0 * (round_ + 1) + 0.35)
            lw_watch_serve_result(task, 20.0 * (round_ + 1) + 0.5)
        self.assertEqual(delays, [2.48, 2.52, 2.48])
        stats = timing._load_stats()
        self.assertEqual(stats["其他"]["serve"], {"2.480": [2, 2], "2.520": [0, 1]})
        task.info_set.assert_any_call("发球分档", "2.480s:2/2 2.520s:0/1")


class TestVenueAndFrames(TimingTestCase):
    def test_results_are_kept_per_venue(self):
        task = ServeTask(test=True)
        task.CONF_MODE = "模式"
        trial = {"offset": 0.0, "delay": 2.5, "test": True}
        task.config["模式"] = "自动周赛"
        record_timing_result(task, "serve", trial, True)
        task.config["模式"] = "刷经验"
        record_timing_result(task, "serve", trial, False)
        task._lw_mode_override = "刷经验"
        task.config["模式"] = "自动周赛"  # the weekly run handed over to exp farming
        record_timing_result(task, "serve", trial, False)
        stats = timing._load_stats()
        self.assertEqual(stats["理想馆(周赛)"]["serve"], {"2.500": [1, 1]})
        self.assertEqual(stats["星沉湾(刷经验)"]["serve"], {"2.500": [0, 2]})

    def test_judged_serve_frames_are_saved_with_the_result(self):
        task = ServeTask()
        task._lw_volleyball_recorder = Mock(root=Path(self.tmp.name), error=None,
                                            lw_result_frames=0)
        lw_serve_toss_seen(task, 0.35)
        lw_serve_k_sent(task, 12.5)
        with patch.object(timing, "record_volleyball_frame"):
            for now in (12.8, 12.9):
                task.frame = court(seats=True)
                lw_watch_serve_result(task, now)
            lw_watch_serve_result(task, 13.0)
        files = list(Path(self.tmp.name).glob("serve_0001_notperfect_*px.jpg"))
        self.assertEqual(len(files), 1)
        image = cv2.imread(str(files[0]))
        self.assertEqual(image.shape[1], 2 * timing.RESULT_FRAME_WIDTH)  # both frames
        self.assertIn(files[0].name, task.log_info.call_args.args[0])

    def test_frames_are_not_saved_without_diagnostics(self):
        task = ServeTask()
        self.assertEqual(timing.save_result_frames(task, "serve", "x", [np.zeros((4, 4, 3))]), "")


class TestSpikeTrial(TimingTestCase):
    def test_spike_tiers_rotate_only_when_counted(self):
        task = ServeTask(test=True)
        task.SPIKE_DELAY_AFTER_CLEAR_SECONDS = 0.6
        task.config[CONF_SPIKE_STEPS] = "-0.03,0.03"
        first = lw_spike_trial(task)
        self.assertAlmostEqual(first["delay"], 0.57)
        self.assertAlmostEqual(lw_spike_trial(task)["delay"], 0.57)  # not counted yet
        record_timing_result(task, "spike", first, True)
        self.assertAlmostEqual(lw_spike_trial(task)["delay"], 0.63)

    def test_exp_only_tests_while_farming_and_plays_weekly_matches_at_the_base(self):
        task = ServeTask(test=True)
        task.CONF_MODE = "模式"
        task.SPIKE_DELAY_AFTER_CLEAR_SECONDS = 0.6
        task.config.update({CONF_TIMING_TEST_EXP_ONLY: True, CONF_SPIKE_STEPS: "0.03", "模式": "自动周赛"})
        self.assertEqual(lw_spike_trial(task), {"offset": 0.0, "delay": 0.6, "test": False})
        task._lw_mode_override = "刷经验"  # the weekly run handed over to exp farming
        trial = lw_spike_trial(task)
        self.assertTrue(trial["test"])
        self.assertAlmostEqual(trial["delay"], 0.63)

    def test_without_the_test_the_base_delay_is_used(self):
        task = ServeTask()
        task.SPIKE_DELAY_AFTER_CLEAR_SECONDS = 0.6
        self.assertEqual(lw_spike_trial(task)["delay"], 0.6)
        self.assertEqual(current_offset(task, "serve"), 0.0)


class TestPreciseSpikeK(unittest.TestCase):
    def test_k_lands_at_the_exact_delay_after_the_clear(self):
        from tests.TestVolleyballRecovery import SpikeTimingHarness

        class CoarseHarness(SpikeTimingHarness):
            def wait_until(self, condition, time_out):  # one capture every 70ms
                deadline = self.now + time_out
                while self.now <= deadline:
                    if condition():
                        return True
                    self.now = round(self.now + 0.07, 6)
                return False

        task = CoarseHarness(lambda t: "blue" if t < 0.1 else "grey")
        task.now = 0.0

        def sleep(seconds):
            task.now = round(task.now + seconds, 6)

        with patch("src.lw.volleyball_ext.time.perf_counter", side_effect=lambda: task.now), \
                patch("src.lw.volleyball_ext.time.sleep", side_effect=sleep):
            task.run_spike()
        # First clear seen at 0.14; K exactly the base delay later, not on the next capture.
        self.assertEqual(len(task.sent_at), 1)
        self.assertAlmostEqual(
            task.sent_at[0][1], 0.14 + task.SPIKE_DELAY_AFTER_CLEAR_SECONDS, places=6
        )


class TestTimingTestConfigLayout(unittest.TestCase):
    def test_switch_folds_every_tier_setting_when_off(self):
        from src.lw.volleyball_timing_test import (
            CONF_TIMING_TEST,
            TIMING_TEST_CONFIG_TYPE,
            TIMING_TEST_DEFAULTS,
        )

        children = TIMING_TEST_CONFIG_TYPE[CONF_TIMING_TEST]["sub_configs"][True]
        self.assertEqual(set(children), set(TIMING_TEST_DEFAULTS) - {CONF_TIMING_TEST})
        self.assertNotIn(False, TIMING_TEST_CONFIG_TYPE[CONF_TIMING_TEST]["sub_configs"])


if __name__ == "__main__":
    unittest.main()
