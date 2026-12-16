import time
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
    def __init__(self, cx, cy, height=34):
        self.cx, self.cy, self.height = cx, cy, height

    def center(self):
        return self.cx, self.cy


def _marker_frame(triangle_at=None, width=2560, height=1440, distance_label=False):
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
    if distance_label:  # "5m" above an on-screen marker, glyphs centred ~44px up
        cv2.putText(frame, "5m", (1262, 664), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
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

    def test_distance_label_above_an_on_screen_marker_is_not_a_pointer(self):
        # 2026-11-30 22:08: "5m" over the marker read as a pointer straight up; the walk
        # stopped and "turned" in place 440 times until it timed out.
        self.assertIsNone(offscreen_direction(_marker_frame(distance_label=True), _Box(1280, 700)))

    def test_scales_with_the_window_width(self):
        frame = cv2.resize(_marker_frame((33, 0)), (1280, 720), interpolation=cv2.INTER_AREA)
        self.assertEqual(turn_key(offscreen_direction(frame, _Box(640, 350, height=17))), "d")

    def test_distance_label_over_a_far_small_marker_is_not_a_pointer(self):
        # 2026-12-02: chest 21m away, marker matched at 0.8x (box 27px high) and "21m" sat
        # 37px above it, inside the full-size triangle ring; read as a pointer straight up.
        frame = np.full((1440, 2560, 3), 30, np.uint8)
        cv2.circle(frame, (1380, 483), 12, (255, 255, 255), 2)
        cv2.putText(frame, "21m", (1362, 452), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

        self.assertIsNone(offscreen_direction(frame, _Box(1380, 483, height=27)))


class _Task:
    def __init__(self, frames):
        self.frames = list(frames)
        self.frame = None
        self.send_key = mock.Mock()
        self.middle_click = mock.Mock()
        self.log_info = mock.Mock()
        self.find_interac = mock.Mock(return_value=[])
        self.in_combat = mock.Mock(return_value=False)
        self.combat_once = mock.Mock()
        self.next_frame = mock.Mock()
        self.walk_to_box = mock.Mock(side_effect=self._arrive)
        self.rotate_and_find = mock.Mock(return_value=None)
        self.is_boss = mock.Mock(return_value=False)

    def _arrive(self, *args, **kwargs):
        self.find_interac.return_value = ["interact"]
        return True

    def find_boss_treasure(self):
        self.frame = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        return _Box(1280, 700)


class TestFaceAndWalk(unittest.TestCase):
    def setUp(self):
        # Synthetic frames carry no prompt bar; colour is covered by TestPromptColour.
        patcher = mock.patch.object(hunter_treasure, "prompt_active", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_turns_toward_the_pointer_until_the_marker_is_on_screen(self):
        task = _Task([_marker_frame((0, 34)), _marker_frame((33, 0)), _marker_frame()])

        self.assertTrue(face_boss_treasure(task))

        self.assertEqual([c.args[0] for c in task.send_key.call_args_list], ["s", "d"])
        self.assertEqual(task.middle_click.call_count, 2)

    def test_chest_leaving_the_screen_mid_walk_stops_and_faces_it_again(self):
        task = _Task([_marker_frame()])

        def walk(*args, **kwargs):
            outcome = next(outcomes)
            if isinstance(outcome, Exception):
                raise outcome
            return task._arrive()

        outcomes = iter([TreasureOffScreen(150.0), None])
        task.walk_to_box = mock.Mock(side_effect=walk)

        self.assertTrue(walk_to_boss_treasure(task, walk_timeout=15))

        self.assertEqual(task.walk_to_box.call_count, 2)
        _, kwargs = task.walk_to_box.call_args
        task.find_interac.return_value = []
        task.in_combat.return_value = True
        self.assertTrue(kwargs["end_condition"]())  # stops for a fight as well as for the chest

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

    def test_pointer_straight_up_walks_forward_instead_of_turning(self):
        task = _Task([_marker_frame((0, -34)), _marker_frame()])

        self.assertTrue(face_boss_treasure(task))

        task.send_key.assert_called_once_with("w", down_time=hunter_treasure.FORWARD_STEP_SECONDS)
        task.middle_click.assert_not_called()

    def test_boss_still_alive_is_fought_before_looking_for_the_chest(self):
        # 2026-11-30 22:07: the boss could not be targeted for a moment, combat was judged
        # over, and the "chest" marker was the living boss.
        task = _Task([_marker_frame()])
        task.in_combat.side_effect = [True, False, False]

        self.assertTrue(walk_to_boss_treasure(task, walk_timeout=15))

        task.combat_once.assert_called_once_with(retarget_turn=False)
        task.walk_to_box.assert_called_once()

    def test_gives_up_when_the_marker_is_gone(self):
        task = _Task([_marker_frame()])
        task.find_boss_treasure = mock.Mock(return_value=None)

        with mock.patch.object(hunter_treasure, "_find_far_marker", return_value=None):
            self.assertFalse(walk_to_boss_treasure(task, walk_timeout=15))
        task.walk_to_box.assert_not_called()
        task.rotate_and_find.assert_called_once()

    def test_far_marker_missed_by_the_near_templates_is_still_found(self):
        # 2026-12-02: right after teleporting the chest was 21m away; the 1.0x/0.9x
        # templates missed its 0.8x marker and the run was failed on the spot.
        task = _Task([_marker_frame()])
        near = task.find_boss_treasure
        task.find_boss_treasure = mock.Mock(return_value=None)

        with mock.patch.object(hunter_treasure, "_find_far_marker", side_effect=lambda _t: near()):
            self.assertTrue(walk_to_boss_treasure(task, walk_timeout=15))
        task.rotate_and_find.assert_not_called()

    def test_lost_marker_is_searched_for_once_by_rotating(self):
        task = _Task([_marker_frame()])
        near = task.find_boss_treasure
        misses = iter([True])  # first look (before rotating) finds nothing
        task.find_boss_treasure = mock.Mock(side_effect=lambda: None if next(misses, False) else near())
        task.rotate_and_find = mock.Mock(return_value=True)

        with mock.patch.object(hunter_treasure, "_find_far_marker", return_value=None):
            self.assertTrue(walk_to_boss_treasure(task, walk_timeout=15))
        task.rotate_and_find.assert_called_once()

    def test_arrival_seen_during_the_walk_counts_even_if_the_prompt_flickers_off(self):
        # 2026-12-02 05:19: the walk ended on the "F" prompt next to the chest, the prompt was
        # gone on the very next frame, and the run was judged a timeout.
        task = _Task([_marker_frame()])

        def walk(_find, end_condition, **_kwargs):
            task.find_interac.return_value = ["interact"]
            ended = end_condition()
            task.find_interac.return_value = []
            return ended

        task.walk_to_box = mock.Mock(side_effect=walk)

        self.assertTrue(walk_to_boss_treasure(task, walk_timeout=15))


class _Prompt:
    x, y, width, height = 1536, 751, 63, 65


def _prompt_frame(bgr):
    frame = np.full((1440, 2560, 3), 40, np.uint8)
    frame[760:810, 1600:1950] = bgr
    return frame


class TestPromptColour(unittest.TestCase):
    PINK = (130, 70, 200)  # BGR, the claimable "F 炭团的谢礼" bar
    GREY = (95, 85, 80)

    def test_pink_bar_is_claimable_and_grey_is_not(self):
        # 2026-12-02 17:52 / 17:57: grey prompt, F pressed for 5s, no reward page.
        self.assertTrue(hunter_treasure.prompt_active(_prompt_frame(self.PINK), _Prompt()))
        self.assertFalse(hunter_treasure.prompt_active(_prompt_frame(self.GREY), _Prompt()))

    def test_grey_prompt_from_ru_interac_list_is_not_active(self):
        # RU find_interac returns a list of boxes; the grey check must still see the prompt.
        task = _Task([_prompt_frame(self.GREY)])
        task.frame = _prompt_frame(self.GREY)
        task.find_interac.return_value = [_Prompt()]
        self.assertIsNone(hunter_treasure.find_active_interac(task))
        task.frame = _prompt_frame(self.PINK)
        self.assertIsNotNone(hunter_treasure.find_active_interac(task))

    def test_unmeasurable_prompt_does_not_block(self):
        self.assertTrue(hunter_treasure.prompt_active(None, _Prompt()))
        self.assertTrue(hunter_treasure.prompt_active(_prompt_frame(self.GREY), "interact"))

    def test_grey_prompt_keeps_walking_until_it_turns_pink(self):
        task = _Task([_marker_frame()])
        colours = iter([False] * 4 + [True])  # grey for the whole first walk, then pink

        def walk(_find, end_condition, **_kwargs):
            task.find_interac.return_value = ["interact"]
            return end_condition()

        task.walk_to_box = mock.Mock(side_effect=walk)
        with mock.patch.object(
            hunter_treasure, "prompt_active", side_effect=lambda *_: next(colours, True)
        ):
            self.assertTrue(walk_to_boss_treasure(task, walk_timeout=15))
        task.walk_to_box.assert_called()
        self.assertEqual(next(colours, "used up"), "used up")  # pink was waited for

    def test_prompt_still_grey_when_time_runs_out_still_tries_to_claim(self):
        task = _Task([_marker_frame()])
        task.find_interac.return_value = ["interact"]
        task.walk_to_box = mock.Mock(side_effect=lambda *_a, **_k: time.sleep(0.01))

        with mock.patch.object(hunter_treasure, "prompt_active", return_value=False), mock.patch.object(
            hunter_treasure, "TREASURE_WALK_TOTAL_SECONDS", 0.05
        ):
            self.assertTrue(walk_to_boss_treasure(task, walk_timeout=15))
        self.assertGreater(task.walk_to_box.call_count, 1)

    def test_standing_on_the_chest_with_a_grey_prompt_side_steps_instead_of_giving_up(self):
        # Marker turned into the gold ring right on the chest, prompt grey: nudge it pink.
        task = _Task([_marker_frame()])
        task.find_boss_treasure = mock.Mock(return_value=None)
        task.find_interac.return_value = ["interact"]
        colours = iter([False, False, True])

        with mock.patch.object(hunter_treasure, "_find_far_marker", return_value=None), mock.patch.object(
            hunter_treasure, "prompt_active", side_effect=lambda *_: next(colours, True)
        ):
            self.assertTrue(walk_to_boss_treasure(task, walk_timeout=15))
        self.assertEqual([c.args[0] for c in task.send_key.call_args_list], ["a", "d"])
        task.rotate_and_find.assert_not_called()


if __name__ == "__main__":
    unittest.main()
