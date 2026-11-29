import unittest
from unittest import mock

import cv2
import numpy as np

from src.lw import hunter_treasure
from src.lw.hunter_treasure import (
    TreasureOffScreen,
    face_boss_treasure,
    offscreen_direction,
    turn_key,
    walk_to_boss_treasure,
)


class _Box:
    def __init__(self, cx, cy):
        self.cx, self.cy = cx, cy

    def center(self):
        return self.cx, self.cy


def _marker_frame(triangle_at=None, width=2560, height=1440):
    """A dark frame with a treasure marker at (1280, 700): white ring inside 22px, and an
    optional white pointer triangle about 33px from the centre (2560-wide measurements)."""
    frame = np.full((height, width, 3), 30, np.uint8)
    cv2.circle(frame, (1280, 700), 15, (255, 255, 255), 2)
    cv2.circle(frame, (1274, 698), 3, (255, 255, 255), -1)
    cv2.circle(frame, (1286, 698), 3, (255, 255, 255), -1)
    if triangle_at is not None:
        dx, dy = triangle_at
        cx, cy = 1280 + dx, 700 + dy
        points = np.array([[cx - 6, cy - 7], [cx - 6, cy + 7], [cx + 7, cy]], np.int32)
        cv2.fillPoly(frame, [points], (255, 255, 255))
    return frame


class TestOffscreenDirection(unittest.TestCase):
    def test_marker_on_screen_has_no_pointer(self):
        self.assertIsNone(offscreen_direction(_marker_frame(), _Box(1280, 700)))

    def test_pointer_direction_follows_the_triangle(self):
        # 2026-11-30: triangle right of the marker = chest off-screen to the right,
        # down-left = chest behind the character on the left.
        right = offscreen_direction(_marker_frame((33, -7)), _Box(1280, 700))
        behind_left = offscreen_direction(_marker_frame((-30, 15)), _Box(1280, 700))

        self.assertEqual(turn_key(right), "d")
        self.assertEqual(turn_key(behind_left), "a")
        self.assertEqual(turn_key(offscreen_direction(_marker_frame((0, 34)), _Box(1280, 700))), "s")

    def test_scales_with_the_window_width(self):
        frame = cv2.resize(_marker_frame((33, 0)), (1280, 720), interpolation=cv2.INTER_AREA)
        self.assertEqual(turn_key(offscreen_direction(frame, _Box(640, 350))), "d")


class _Task:
    def __init__(self, frames):
        self.frames = list(frames)
        self.frame = None
        self.send_key = mock.Mock()
        self.middle_click = mock.Mock()
        self.log_info = mock.Mock()
        self.find_interac = mock.Mock(return_value=None)
        self.walk_to_box = mock.Mock(return_value=True)

    def find_boss_treasure(self):
        self.frame = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        return _Box(1280, 700)


class TestFaceAndWalk(unittest.TestCase):
    def test_turns_toward_the_pointer_until_the_marker_is_on_screen(self):
        task = _Task([_marker_frame((0, 34)), _marker_frame((33, 0)), _marker_frame()])

        self.assertTrue(face_boss_treasure(task))

        self.assertEqual([c.args[0] for c in task.send_key.call_args_list], ["s", "d"])
        self.assertEqual(task.middle_click.call_count, 2)

    def test_chest_leaving_the_screen_mid_walk_stops_and_faces_it_again(self):
        task = _Task([_marker_frame()])
        task.walk_to_box = mock.Mock(side_effect=[TreasureOffScreen(150.0), True])

        self.assertTrue(walk_to_boss_treasure(task, walk_timeout=15))

        self.assertEqual(task.walk_to_box.call_count, 2)
        _, kwargs = task.walk_to_box.call_args
        self.assertIs(kwargs["end_condition"], task.find_interac)

    def test_walk_find_function_refuses_a_pointer_marker(self):
        task = _Task([_marker_frame((33, 0))])
        captured = {}

        def walk(find_function, **_kwargs):
            captured["find"] = find_function
            return True

        task.walk_to_box = mock.Mock(side_effect=walk)
        with mock.patch.object(hunter_treasure, "face_boss_treasure", return_value=True):
            walk_to_boss_treasure(task, walk_timeout=15)

        with self.assertRaises(TreasureOffScreen):
            captured["find"]()

    def test_gives_up_when_the_marker_is_gone(self):
        task = _Task([_marker_frame()])
        task.find_boss_treasure = mock.Mock(return_value=None)

        self.assertFalse(walk_to_boss_treasure(task, walk_timeout=15))
        task.walk_to_box.assert_not_called()


if __name__ == "__main__":
    unittest.main()
