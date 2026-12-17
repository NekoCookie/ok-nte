import math
import unittest
from unittest import mock

import cv2
import numpy as np

from src.combat.BaseCombatTask import BaseCombatTask
from src.lw.offscreen_enemy import MARKER_BGR, find_offscreen_markers, nearest_direction


def draw_skull(frame, center, disc_width, arrow_deg=None):
    """A skull marker like the game's: outer ring, concentric filled disc, small arrow."""
    cx, cy = center
    disc_r = disc_width / 2
    ring_r = disc_r * 1.47
    cv2.circle(frame, (cx, cy), int(round(ring_r)), MARKER_BGR, max(1, int(disc_width / 10)))
    cv2.circle(frame, (cx, cy), int(round(disc_r)), MARKER_BGR, -1)
    # dark eyes, as the skull face cuts into the disc
    eye = max(1, int(disc_width / 8))
    cv2.circle(frame, (int(cx - disc_r / 2.5), cy), eye, (40, 40, 40), -1)
    cv2.circle(frame, (int(cx + disc_r / 2.5), cy), eye, (40, 40, 40), -1)
    if arrow_deg is not None:
        rad = math.radians(arrow_deg)
        dist = disc_width * 1.9
        ax, ay = cx + dist * math.cos(rad), cy + dist * math.sin(rad)
        size = disc_width * 0.3
        tip = (ax + size * math.cos(rad), ay + size * math.sin(rad))
        left = (ax + size * math.cos(rad + 2.4), ay + size * math.sin(rad + 2.4))
        right = (ax + size * math.cos(rad - 2.4), ay + size * math.sin(rad - 2.4))
        cv2.fillPoly(frame, [np.array([tip, left, right], dtype=np.int32)], MARKER_BGR)


def blank(height=1440, width=2560):
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    frame[:] = (90, 80, 70)
    return frame


class TestOffscreenMarkers(unittest.TestCase):
    def test_finds_markers_of_any_size_with_their_arrow_direction(self):
        for disc_width in (12, 16, 25, 40):
            with self.subTest(disc_width=disc_width):
                frame = blank()
                draw_skull(frame, (600, 800), disc_width, arrow_deg=180)
                markers = find_offscreen_markers(frame)
                self.assertEqual(len(markers), 1)
                self.assertAlmostEqual(markers[0].x, 600, delta=2)
                self.assertAlmostEqual(markers[0].direction, 180, delta=15)

    def test_largest_marker_gives_the_direction(self):
        frame = blank()
        draw_skull(frame, (400, 1000), 14, arrow_deg=0)
        draw_skull(frame, (900, 1200), 25, arrow_deg=90)

        markers = find_offscreen_markers(frame)

        self.assertGreater(markers[0].size, markers[1].size)
        self.assertAlmostEqual(nearest_direction(markers), 90, delta=15)

    def test_scales_with_a_smaller_window(self):
        frame = blank(1080, 1920)
        draw_skull(frame, (500, 600), 19, arrow_deg=125)

        markers = find_offscreen_markers(frame)

        self.assertEqual(len(markers), 1)
        self.assertAlmostEqual(markers[0].direction, 125, delta=15)

    def test_pink_disc_without_ring_is_not_a_marker(self):
        frame = blank()
        cv2.circle(frame, (700, 700), 12, MARKER_BGR, -1)

        self.assertEqual(find_offscreen_markers(frame), [])

    def test_no_pink_no_marker(self):
        self.assertEqual(find_offscreen_markers(blank()), [])
        self.assertEqual(find_offscreen_markers(None), [])


class TestFaceOffscreenEnemy(unittest.TestCase):
    def make_task(self, markers_frames, in_sight=False, over=False, config=None):
        task = object.__new__(BaseCombatTask)
        task.config = config if config is not None else {}
        task.lw_enemy_in_sight = mock.Mock(return_value=in_sight)
        task.lw_retarget_interrupt = mock.Mock(return_value=over)
        task.send_key = mock.Mock()
        task.middle_click = mock.Mock()
        task.sleep = mock.Mock()
        task.next_frame = mock.Mock()
        task.log_info = mock.Mock()
        return task

    def run_with_frames(self, task, frames):
        with mock.patch.object(
            BaseCombatTask, "frame", new_callable=mock.PropertyMock, side_effect=frames
        ):
            return task.lw_face_offscreen_enemy()

    def skull_frame(self, arrow_deg):
        frame = blank()
        draw_skull(frame, (300, 740), 25, arrow_deg=arrow_deg)
        return frame

    def test_turns_toward_the_arrow_until_markers_are_gone(self):
        task = self.make_task([])

        turned = self.run_with_frames(task, [self.skull_frame(180), blank()])

        self.assertTrue(turned)
        task.send_key.assert_called_once_with("a", down_time=0.1)
        task.middle_click.assert_called_once_with()

    def test_end_banner_wins_over_markers(self):
        task = self.make_task([], over=True)

        self.assertFalse(self.run_with_frames(task, [self.skull_frame(90)]))

        task.send_key.assert_not_called()

    def test_enemy_already_in_sight_needs_no_turn(self):
        task = self.make_task([], in_sight=True)

        self.assertFalse(self.run_with_frames(task, [self.skull_frame(90)]))

        task.send_key.assert_not_called()

    def test_switch_off_in_auto_combat(self):
        task = self.make_task([], config={"画面外有怪时转向": False})
        task.CONF_OFFSCREEN_TURN = "画面外有怪时转向"

        self.assertFalse(self.run_with_frames(task, [self.skull_frame(90)]))

        task.send_key.assert_not_called()

    def test_turn_count_is_capped(self):
        task = self.make_task([])

        frames = [self.skull_frame(90)] * (BaseCombatTask.OFFSCREEN_TURN_LIMIT + 2)
        self.assertTrue(self.run_with_frames(task, frames))

        self.assertEqual(task.send_key.call_count, BaseCombatTask.OFFSCREEN_TURN_LIMIT)
        task.send_key.assert_called_with("s", down_time=0.1)

    def test_retarget_faces_offscreen_enemies_before_locking_on(self):
        task = object.__new__(BaseCombatTask)
        calls = []
        task.lw_face_offscreen_enemy = mock.Mock(side_effect=lambda: calls.append("face"))
        task.lw_retarget_interrupt = mock.Mock(return_value=False)
        task._turn_on_retarget = False
        task.target_enemy = mock.Mock(side_effect=lambda **_: calls.append("target") or False)
        task.check_monthly_card = mock.Mock(return_value=False)
        task.reset_to_false = mock.Mock(return_value=False)

        task._recover_or_end_combat()

        self.assertEqual(calls, ["face", "target"])


if __name__ == "__main__":
    unittest.main()
