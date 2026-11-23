import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.lw.volleyball_landing import (
    CONF_SELF_MARGIN,
    CONF_TEAMMATE_REACH,
    analyze_landing,
    landing_self_margin,
    landing_teammate_reach,
    lw_rally_keys_allowed,
    validate_landing_config,
)

SAND = (205, 210, 215)
RING_BGR = (120, 210, 90)  # H~70 green, like the controlled player's ring
PALE_RING_BGR = (180, 200, 170)  # H~70, S~38: the ring once the camera pulls back
MARKER_BGR = (252, 203, 151)  # H~105, V~252, like the landing marker
LINE_BGR = (200, 150, 95)  # same hue as the marker but darker, like court lines
HAIR_BGR = (200, 164, 22)  # H~96, S~227, like the teammate's cyan hair
SHOE_BGR = (40, 70, 110)  # dark brown wooden heels
SKIN_BGR = (150, 175, 215)  # H~11, S~77, V~215, like her legs
BALL_SHADOW_BGR = (60, 85, 112)  # H~12, S~118, V~112: the ball's shadow on the floor
NEAR_US = (199, 1012)  # supplied screenshot: 1.43 ring radii from our ring
NEAR_MATE = (1000, 860)


def draw_player(frame, head, feet):
    cv2.ellipse(frame, head, (28, 42), 0, 0, 360, HAIR_BGR, -1)
    fx, fy = feet
    # Legs from the hair down onto each heel.
    cv2.line(frame, (head[0], head[1] + 42), (fx - 18, fy - 14), SKIN_BGR, 10)
    cv2.line(frame, (head[0], head[1] + 42), (fx + 14, fy - 8), SKIN_BGR, 10)
    cv2.rectangle(frame, (fx - 30, fy - 14), (fx - 6, fy - 6), SHOE_BGR, -1)
    cv2.rectangle(frame, (fx + 2, fy - 8), (fx + 26, fy), SHOE_BGR, -1)


def court(ring=(386, 1027, 136, 37), marker=None, line=False, mate=(980, 830), own_shoes=True):
    frame = np.full((1125, 2000, 3), SAND, np.uint8)
    if mate:
        draw_player(frame, (mate[0], mate[1] - 200), mate)
    if line:
        cv2.line(frame, (830, 1100), (1670, 990), LINE_BGR, 18)
    if ring:
        cx, cy, rx, ry = ring
        cv2.ellipse(frame, (cx, cy), (rx, ry), 0, 0, 360, RING_BGR, 6)
        # A leg covering part of the front arc.
        cv2.rectangle(frame, (cx - 30, cy + ry - 8), (cx + 10, cy + ry + 8), (40, 60, 90), -1)
        if own_shoes:
            # Our own heels are as brown as the teammate's but stand inside our ring.
            cv2.rectangle(frame, (cx - 40, cy - 12), (cx - 16, cy - 4), SHOE_BGR, -1)
            cv2.rectangle(frame, (cx + 10, cy - 6), (cx + 34, cy + 2), SHOE_BGR, -1)
    if marker:
        mx, my = marker
        cv2.ellipse(frame, (mx, my), (34, 9), 0, 0, 360, MARKER_BGR, 3)
        cv2.ellipse(frame, (mx, my), (11, 3), 0, 0, 360, MARKER_BGR, -1)
    return frame


class TestVolleyballLanding(unittest.TestCase):
    def test_ground_distance_uses_ring_radii_not_raw_pixels(self):
        # Supplied screenshot geometry: marker 187px left of the ring, about 1.43 radii.
        reading = analyze_landing(court(marker=NEAR_US))
        self.assertAlmostEqual(reading.ring[0], 386, delta=4)
        self.assertAlmostEqual(reading.distance_radii, 1.43, delta=0.1)

    def test_teammate_feet_come_from_the_heels_under_her_hair(self):
        reading = analyze_landing(court(marker=NEAR_US))
        self.assertAlmostEqual(reading.teammate[0], 994, delta=8)
        self.assertAlmostEqual(reading.teammate[1], 830, delta=3)
        self.assertTrue(reading.decided)
        self.assertGreater(reading.marker_teammate_radii, reading.distance_radii)
        self.assertFalse(reading.leave_to_teammate(0.0))

    def test_marker_closer_to_the_teammate_is_left_to_her(self):
        reading = analyze_landing(court(marker=NEAR_MATE))
        self.assertTrue(reading.leave_to_teammate(0.0))
        self.assertTrue(reading.leave_to_teammate(0.5))
        # A larger self margin keeps receiving it.
        margin = reading.distance_radii - reading.marker_teammate_radii + 0.1
        self.assertFalse(reading.leave_to_teammate(margin))

    def test_no_teammate_means_no_decision(self):
        reading = analyze_landing(court(marker=NEAR_MATE, mate=None))
        self.assertIsNone(reading.teammate)
        self.assertIsNotNone(reading.distance_radii)
        self.assertFalse(reading.decided)
        self.assertFalse(reading.leave_to_teammate(0.0))

    def test_own_heels_are_never_the_teammate(self):
        frame = court(marker=NEAR_MATE, mate=None)
        # Cyan hair right above our own ring, with only our heels below it.
        cv2.ellipse(frame, (386, 800), (28, 42), 0, 0, 360, HAIR_BGR, -1)
        self.assertIsNone(analyze_landing(frame).teammate)

    def test_overlapping_players_are_not_decided(self):
        reading = analyze_landing(court(marker=NEAR_MATE, mate=(520, 1010)))
        self.assertIsNotNone(reading.teammate)
        self.assertLess(reading.teammate_radii, 2.0)
        self.assertFalse(reading.decided)

    def test_hair_without_heels_under_it_is_skipped(self):
        frame = court(marker=NEAR_MATE)
        # A larger cyan umbrella patch with nothing brown below it.
        cv2.ellipse(frame, (1500, 450), (60, 40), 0, 0, 360, HAIR_BGR, -1)
        reading = analyze_landing(frame)
        self.assertAlmostEqual(reading.teammate[0], 994, delta=8)
        self.assertTrue(reading.leave_to_teammate(0.0))

    def test_ball_shadow_below_her_heels_is_not_her_feet(self):
        # 理想馆 2026-11-24: the in-flight ball's shadow, below and in front of her heels,
        # was taken as her feet; the landing 2.9 radii from her came out at 4.3, ours.
        frame = court(marker=NEAR_MATE)
        cv2.ellipse(frame, (960, 880), (12, 5), 0, 0, 360, BALL_SHADOW_BGR, -1)
        reading = analyze_landing(frame)
        self.assertAlmostEqual(reading.teammate[1], 830, delta=3)
        self.assertTrue(reading.leave_to_teammate(0.5))

    def test_brown_loungers_behind_the_court_are_not_feet(self):
        frame = court(marker=NEAR_MATE, mate=None)
        # Hair over a wooden lounger beyond the far sideline (live run: y 0.56-0.66).
        cv2.ellipse(frame, (980, 520), (28, 42), 0, 0, 360, HAIR_BGR, -1)
        cv2.rectangle(frame, (950, 700), (1010, 712), SHOE_BGR, -1)
        self.assertIsNone(analyze_landing(frame).teammate)

    def test_logged_decisions_keep_an_annotated_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            task = self.make_task()
            task._lw_volleyball_recorder = SimpleNamespace(
                root=Path(folder), error=None, event=Mock(), observe=Mock(),
                SAMPLE_INTERVAL=0.05, last_sample_at=-1e9,
            )
            with patch("src.lw.volleyball_landing.record_volleyball_frame"):
                self.assertFalse(self.allowed(task, 10.0, court(marker=NEAR_MATE)))
            self.assertIn("[landing_0001_yield.jpg]", self.logged(task)[-1])
            image = cv2.imread(str(Path(folder) / "landing_0001_yield.jpg"))
            self.assertEqual(image.shape[1], 1280)

    def test_missing_marker_or_ring_is_never_decided(self):
        self.assertIsNone(analyze_landing(court()).marker)
        self.assertFalse(analyze_landing(court()).decided)
        self.assertFalse(analyze_landing(court(ring=None, marker=NEAR_MATE)).decided)
        self.assertFalse(analyze_landing(None).decided)

    def test_darker_court_lines_are_not_landing_markers(self):
        self.assertIsNone(analyze_landing(court(line=True)).marker)

    def make_task(self):
        task = Mock()
        task.CONF_LANDING_YIELD = "落点靠近队友时不接球"
        task.config = {}
        task._lw_volleyball_recorder = None
        task._lw_landing_far = False
        task._lw_landing_checked_at = -1.0
        task._lw_landing_marker_visible = False
        task._lw_landing_rally_at = None
        task._lw_landing_rally = None
        return task

    def allowed(self, task, now, frame):
        task.frame = frame
        with patch("src.lw.volleyball_landing.time.monotonic", return_value=now):
            return lw_rally_keys_allowed(task)

    def logged(self, task):
        return [call.args[0] for call in task.log_info.call_args_list]

    def test_unjudged_balls_are_ours(self):
        task = self.make_task()
        self.assertTrue(self.allowed(task, 10.0, court(marker=NEAR_US)))
        self.assertIn("landing seen", self.logged(task)[-1])
        self.assertTrue(self.allowed(task, 10.2, court()))
        self.assertTrue(self.allowed(task, 10.4, court(marker=NEAR_MATE, mate=None)))
        self.assertTrue(self.allowed(task, 10.6, court(marker=NEAR_MATE, mate=(520, 1010))))

    def test_yielded_ball_stays_hers_while_she_hides_it(self):
        task = self.make_task()
        self.assertFalse(self.allowed(task, 10.0, court(marker=NEAR_MATE)))
        self.assertIn("leaving the ball to the teammate", self.logged(task)[-1])
        self.assertIn("teammate feet", self.logged(task)[-1])
        # She steps onto the marker, then our hair hides her heels.
        self.assertFalse(self.allowed(task, 10.3, court()))
        self.assertFalse(self.allowed(task, 10.6, court(marker=NEAR_MATE, mate=None)))
        # The hold runs a second from the marker's last sighting at 10.6.
        self.assertFalse(self.allowed(task, 11.5, court()))
        self.assertTrue(self.allowed(task, 11.65, court()))
        self.assertIn("hold expired", self.logged(task)[-1])

    def test_yielded_ball_stays_hers_while_its_marker_stays_up_away_from_us(self):
        # 理想馆 2026-11-24: 薄荷 jumped beside the marker, her feet vanished for 3s and the
        # 1s hold let 残虹 run in from outside the court.
        task = self.make_task()
        self.assertFalse(self.allowed(task, 10.0, court(marker=NEAR_MATE)))
        for now in (10.5, 11.2, 12.0, 13.0):
            self.assertFalse(self.allowed(task, now, court(marker=NEAR_MATE, mate=None)))
        # The ball is played: the marker goes, and the hold runs out a second later.
        self.assertFalse(self.allowed(task, 13.5, court(mate=None)))
        self.assertTrue(self.allowed(task, 14.1, court(mate=None)))
        self.assertIn("hold expired", self.logged(task)[-1])

    def test_marker_at_our_feet_ends_the_hold(self):
        task = self.make_task()
        self.assertFalse(self.allowed(task, 10.0, court(marker=NEAR_MATE)))
        self.assertTrue(self.allowed(task, 10.2, court(marker=NEAR_US, mate=None)))
        self.assertIn("rally keys resumed", self.logged(task)[-1])

    def test_fresh_reading_for_us_ends_the_hold(self):
        task = self.make_task()
        self.assertFalse(self.allowed(task, 10.0, court(marker=NEAR_MATE)))
        self.assertTrue(self.allowed(task, 10.2, court(marker=NEAR_US)))
        self.assertIn("rally keys resumed", self.logged(task)[-1])

    def test_every_teammate_sighting_extends_the_hold(self):
        task = self.make_task()
        for now in (10.0, 10.8):
            self.assertFalse(self.allowed(task, now, court(marker=NEAR_MATE)))
        self.assertFalse(self.allowed(task, 11.7, court()))
        self.assertTrue(self.allowed(task, 11.85, court()))

    def test_landing_far_from_both_players_is_ours(self):
        # ~8.6 radii from us and ~3.9 from the teammate: beyond her default 3.0 reach.
        far_away = (1450, 900)
        reading = analyze_landing(court(marker=far_away))
        self.assertTrue(reading.decided)
        self.assertGreater(reading.distance_radii, reading.marker_teammate_radii)
        self.assertGreater(reading.marker_teammate_radii, 3.0)
        task = self.make_task()
        self.assertTrue(self.allowed(task, 10.0, court(marker=far_away)))
        task = self.make_task()
        task.config[CONF_TEAMMATE_REACH] = 10.0
        self.assertFalse(self.allowed(task, 10.0, court(marker=far_away)))

    def test_no_teammate_keeps_pressing(self):
        task = self.make_task()
        self.assertTrue(self.allowed(task, 10.0, court(marker=NEAR_MATE, mate=None)))
        self.assertIn("teammate feet not found", self.logged(task)[-1])

    def test_disabled_option_never_pauses(self):
        task = self.make_task()
        task.config[task.CONF_LANDING_YIELD] = False
        self.assertTrue(self.allowed(task, 10.0, court(marker=NEAR_MATE)))

    def test_readings_are_reused_within_the_check_interval(self):
        task = self.make_task()
        self.assertFalse(self.allowed(task, 10.0, court(marker=NEAR_MATE)))
        self.assertFalse(self.allowed(task, 10.05, court(marker=NEAR_US)))
        self.assertTrue(self.allowed(task, 10.15, court(marker=NEAR_US)))

    def test_self_margin_setting_keeps_more_balls(self):
        between = (850, 880)  # ~5.3 radii from us, ~1.7 from the teammate
        task = self.make_task()
        self.assertFalse(self.allowed(task, 10.0, court(marker=between)))
        task = self.make_task()
        task.config[CONF_SELF_MARGIN] = 5.0
        self.assertTrue(self.allowed(task, 10.0, court(marker=between)))

    def test_ring_ignores_latency_bars_and_distant_green(self):
        frame = court(marker=NEAR_US)
        # Network-latency bars under the UID, and an unrelated green object far right.
        for x in (237, 250, 262, 276):
            cv2.rectangle(frame, (x, 1103), (x + 8, 1120), RING_BGR, -1)
        cv2.rectangle(frame, (1400, 900), (1460, 960), RING_BGR, -1)
        reading = analyze_landing(frame)
        self.assertAlmostEqual(reading.ring[0], 386, delta=4)
        self.assertAlmostEqual(reading.ring[2], 139, delta=5)
        self.assertAlmostEqual(reading.distance_radii, 1.43, delta=0.15)

    def test_pale_ring_of_a_pulled_back_camera_is_found(self):
        # 理想馆 2026-11-17: mid-rally the ring measured S 27-54 and every reading missed it.
        with patch(f"{__name__}.RING_BGR", PALE_RING_BGR):
            frame = court(marker=NEAR_US)
        reading = analyze_landing(frame)
        self.assertIsNotNone(reading.ring)
        self.assertAlmostEqual(reading.ring[0], 386, delta=4)
        self.assertAlmostEqual(reading.distance_radii, 1.43, delta=0.15)

    @staticmethod
    def far_marker(frame, center, color):
        # A far marker as the strict mask sees it: the thin front and back arcs are gone,
        # leaving the two side ends of the ring and the centre dot in one row.
        mx, my = center
        cv2.ellipse(frame, (mx, my), (12, 3), 0, 0, 360, color, -1)
        cv2.ellipse(frame, (mx - 24, my), (7, 4), 0, 0, 360, color, -1)
        cv2.ellipse(frame, (mx + 24, my), (7, 4), 0, 0, 360, color, -1)

    def test_far_marker_split_into_dot_and_ring_ends_is_found(self):
        # 理想馆 2026-11-17: back-court markers beside 薄荷 were never found and 残虹 dashed.
        frame = court()
        self.far_marker(frame, (1000, 880), (245, 225, 202))  # S~45, V~245
        reading = analyze_landing(frame)
        self.assertIsNotNone(reading.marker)
        self.assertAlmostEqual(reading.marker[0], 1000, delta=3)
        self.assertAlmostEqual(reading.marker[1], 880, delta=3)
        self.assertTrue(reading.leave_to_teammate(0.5))

    def test_small_whole_pale_ring_with_glowing_dot_is_found(self):
        # 理想馆 2026-11-17 second match: mid-court rings were whole but 208-221px, just
        # under the strict minimum, and 残虹 had dashed before the marker was recognised.
        frame = court()
        pale = (245, 225, 202)  # H~104, S~45, V~245
        cv2.ellipse(frame, (1000, 880), (20, 5), 0, 0, 360, pale, 2)
        cv2.ellipse(frame, (1000, 880), (6, 2), 0, 0, 360, pale, -1)
        reading = analyze_landing(frame)
        self.assertIsNotNone(reading.marker)
        self.assertAlmostEqual(reading.marker[0], 1000, delta=3)
        self.assertTrue(reading.leave_to_teammate(0.5))

    def test_far_marker_end_may_overlap_the_dot(self):
        # Second match strips: a left end reached 15px into a 22px dot.
        frame = court()
        pale = (245, 225, 202)
        cv2.ellipse(frame, (1000, 880), (11, 2), 0, 0, 360, pale, -1)
        # Left end: the ring's left half, its box reaching into the dot's without touching.
        cv2.ellipse(frame, (995, 880), (18, 6), 0, 90, 270, pale, 2)
        cv2.ellipse(frame, (1024, 880), (6, 3), 0, 0, 360, pale, -1)
        reading = analyze_landing(frame)
        self.assertIsNotNone(reading.marker)

    def test_flat_far_ring_touching_its_dot_is_found_from_the_strict_pieces(self):
        # 理想馆 2026-11-24: the pale arcs of a very flat far ring touched the dot, so the
        # pale mask saw one blob; 残虹 pressed J four times before the marker was recognised.
        frame = court()
        pale = (245, 225, 202)  # H~104, S~45: only the pale mask keeps the thin arcs
        cv2.ellipse(frame, (1000, 880), (28, 5), 0, 0, 360, pale, 2)
        cv2.ellipse(frame, (1000, 880), (10, 3), 0, 0, 360, MARKER_BGR, -1)
        cv2.ellipse(frame, (976, 880), (5, 3), 0, 0, 360, MARKER_BGR, -1)
        cv2.ellipse(frame, (1024, 880), (5, 3), 0, 0, 360, MARKER_BGR, -1)
        reading = analyze_landing(frame)
        self.assertIsNotNone(reading.marker)
        self.assertAlmostEqual(reading.marker[0], 1000, delta=3)
        self.assertTrue(reading.leave_to_teammate(0.5))

    def test_dim_blue_segments_in_a_row_are_not_a_far_marker(self):
        # The beach court's blue boundary beam, cut by dark ticks, peaks around V 211-234.
        frame = court()
        self.far_marker(frame, (1000, 880), (220, 190, 150))  # same hue, V~220
        self.assertIsNone(analyze_landing(frame).marker)

    def test_ring_split_by_legs_is_joined_and_height_follows_width(self):
        frame = court(marker=NEAR_US, own_shoes=False)
        # Legs hide the whole top arc and the middle of the front arc.
        cv2.rectangle(frame, (240, 980), (540, 1026), SAND, -1)
        cv2.rectangle(frame, (330, 1026), (450, 1075), (40, 60, 90), -1)
        reading = analyze_landing(frame)
        self.assertAlmostEqual(reading.ring[0], 386, delta=6)
        self.assertAlmostEqual(reading.ring[1], 1030, delta=6)
        self.assertAlmostEqual(reading.distance_radii, 1.43, delta=0.2)

    def test_margin_comes_from_settings_with_safe_fallbacks(self):
        task = Mock()
        task.config = {}
        self.assertEqual(landing_self_margin(task), 0.5)
        task.config = {CONF_SELF_MARGIN: 1.5}
        self.assertEqual(landing_self_margin(task), 1.5)
        for bad in (99, -1, "x"):
            task.config = {CONF_SELF_MARGIN: bad}
            self.assertEqual(landing_self_margin(task), 0.5)
        task.config = {}
        self.assertEqual(landing_teammate_reach(task), 3.0)
        task.config = {CONF_TEAMMATE_REACH: 4.5}
        self.assertEqual(landing_teammate_reach(task), 4.5)
        task.config = {CONF_TEAMMATE_REACH: 0.1}
        self.assertEqual(landing_teammate_reach(task), 3.0)

    def test_settings_validation_ranges(self):
        self.assertIsNone(validate_landing_config(CONF_SELF_MARGIN, 0.0))
        self.assertIsNone(validate_landing_config(CONF_SELF_MARGIN, 5.0))
        self.assertIsNotNone(validate_landing_config(CONF_SELF_MARGIN, 5.5))
        self.assertIsNotNone(validate_landing_config(CONF_SELF_MARGIN, "abc"))
        self.assertIsNone(validate_landing_config(CONF_TEAMMATE_REACH, 10.0))
        self.assertIsNotNone(validate_landing_config(CONF_TEAMMATE_REACH, 0.2))
        self.assertIsNone(validate_landing_config("其他", "abc"))



class TestLandingDiagnostics(unittest.TestCase):
    def make_task(self):
        task = Mock()
        task.CONF_LANDING_YIELD = "落点靠近队友时不接球"
        task.config = {}
        task._lw_volleyball_recorder = None
        task._lw_landing_far = False
        task._lw_landing_checked_at = -1.0
        task._lw_landing_marker_visible = False
        task._lw_landing_rally_at = None
        task._lw_landing_rally = None
        return task

    def test_each_rally_logs_what_was_found_and_snapshots_missing_rings(self):
        task = self.make_task()
        task.frame = np.zeros((1440, 2560, 3), np.uint8)  # neither ring nor marker
        labels = []
        with patch("src.lw.volleyball_landing.save_landing_snapshot",
                   side_effect=lambda t, r, label: labels.append(label) or ""):
            for now in (10.0, 10.2, 10.4, 11.0, 11.9, 12.8):
                with patch("src.lw.volleyball_landing.time.monotonic", return_value=now):
                    lw_rally_keys_allowed(task)
            # A new rally after a gap flushes the summary of the last one.
            with patch("src.lw.volleyball_landing.time.monotonic", return_value=20.0):
                lw_rally_keys_allowed(task)
        summaries = [c.args[0] for c in task.log_info.call_args_list if "rally summary" in c.args[0]]
        self.assertEqual(len(summaries), 1)
        self.assertIn("checks 6, ring 0, marker 0", summaries[0])
        # At most 3 per rally, 0.8s apart: 10.0, 11.0, 11.9; then the new rally's first.
        self.assertEqual(labels, ["diag_noring"] * 4)

    def test_unrecognised_pale_blue_blob_keeps_a_full_resolution_strip(self):
        # Pale blue that neither marker test accepts (dot too dim for a far marker).
        pale = (225, 206, 185)  # H~104, S~45, V~225
        frame = court()
        cv2.ellipse(frame, (1000, 880), (20, 5), 0, 0, 360, pale, 2)
        cv2.ellipse(frame, (1000, 880), (6, 2), 0, 0, 360, pale, -1)
        self.assertIsNone(analyze_landing(frame).marker)
        with tempfile.TemporaryDirectory() as folder:
            task = self.make_task()
            task._lw_volleyball_recorder = SimpleNamespace(root=Path(folder), error=None)
            with patch("src.lw.volleyball_landing.save_landing_snapshot", return_value=""),                     patch("src.lw.volleyball_landing.record_volleyball_frame"):
                for now in (10.0, 10.1, 10.4, 10.8, 11.2, 11.6):
                    with patch("src.lw.volleyball_landing.time.monotonic", return_value=now):
                        task.frame = frame
                        lw_rally_keys_allowed(task)
                with patch("src.lw.volleyball_landing.time.monotonic", return_value=20.0):
                    task.frame = court(marker=NEAR_US)  # strict marker: nothing to keep
                    lw_rally_keys_allowed(task)
            strips = sorted(p.name for p in Path(folder).glob("strip_*.png"))
            # 0.3s apart and at most 3 per rally: 10.0, 10.4, 10.8.
            self.assertEqual(strips, [f"strip_000{i}_faint.png" for i in (1, 2, 3)])
            image = cv2.imread(str(Path(folder) / strips[0]))
            self.assertEqual(image.shape[:2], (303, 1720))  # landing strip of a 2000x1125 frame
        summaries = [c.args[0] for c in task.log_info.call_args_list if "rally summary" in c.args[0]]
        self.assertIn("faint 3", summaries[0])


if __name__ == "__main__":
    unittest.main()
