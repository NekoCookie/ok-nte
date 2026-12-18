import unittest
from unittest import mock

import cv2
import numpy as np
from ok import Box

from src.lw import dsd_world_entry
from src.lw.dsd_world_entry import DSDWorldEntryMixin
from src.tasks.onetime.AnomalyHunter import AnomalyHunter

START = Box(2040, 1160, 330, 90, name="进入沃伦大陆")


class _EntryTask(DSDWorldEntryMixin):
    CONF_LOCATION = "位置"

    def __init__(self, banner=(), start_screen=False):
        self.config = {"位置": "赤龙古堡-残丝长巷篝火"}
        self.banner = list(banner)
        self.start_visible = start_screen
        self.in_team = True
        self.world = True
        self.calls = []
        self.zooms = []
        self.hunter = mock.Mock()
        self.hunter.normalize_target = lambda target: target

    # --- recorded actions ---
    def ensure_main(self):
        self.calls.append("ensure_main")

    def open_map(self, zoom="mid"):
        self.calls.append("open_map")
        self.zooms.append(zoom)

    def info_set(self, *_args):
        pass

    def get_task_by_class(self, _cls):
        return self.hunter

    def _execute_map_teleport(self, find_func, zoom):
        self.calls.append(("map_teleport", find_func.__name__, zoom))

    def wait_in_team(self, **_kwargs):
        self.calls.append("wait_in_team")

    def lw_walk_to_dsd_chair(self):
        self.calls.append("walk")

    def send_key(self, key, **_kwargs):
        self.calls.append(("key", key))
        self.in_team = False  # F opens the 999 start screen
        self.start_visible = True

    def operate_click(self, box, **_kwargs):
        self.calls.append(("click", box.name))
        self.start_visible = False

    def deside_map_zoom(self):
        self.calls.append("zoom")

    def lw_teleport_back_to_location(self):
        self.calls.append("teleport_back")

    # --- screen reads ---
    def is_in_team(self):
        return self.in_team

    def in_world(self):
        self.calls.append("in_world")
        return self.world

    def box_of_screen(self, *args):
        return args

    def ocr(self, box=None):
        if box == self.LW_DSD_START_ROI:
            return [START] if self.start_visible else []
        if box == self.LW_DSD_MAP_BANNER_ROI:
            return [Box(0, 0, 1, 1, name=text) for text in self.banner]
        return []

    def wait_until(self, condition, time_out=0, pre_action=None, raise_if_not_found=False, **_kw):
        for _ in range(5):
            if result := condition():
                return result
            if pre_action:
                pre_action()
        if raise_if_not_found:
            raise AssertionError("wait_until timed out")
        return None


class TestEnterDsdFromWorld(unittest.TestCase):
    def test_already_inside_999_does_nothing(self):
        task = _EntryTask(banner=["赤龙古堡"])

        self.assertFalse(task.lw_enter_dsd_from_world())
        task.hunter.open_hunter_page.assert_not_called()
        self.assertNotIn("teleport_back", task.calls)
        self.assertEqual(task.zooms, [None])  # the 999 banner is read on the unzoomed map

    def test_open_world_runs_the_whole_prefix_then_returns_to_the_bonfire(self):
        task = _EntryTask(banner=["摇曳镇"])

        self.assertTrue(task.lw_enter_dsd_from_world())
        task.hunter.travel_to_hunter_target.assert_called_once_with(
            AnomalyHunter.LEGACY_TARGET_MAP["黑之书"]
        )
        flow = [c for c in task.calls if c not in ("ensure_main", "open_map")]
        self.assertEqual(
            flow,
            [
                ("map_teleport", "lw_find_dsd_map_icon", "mid"),
                "wait_in_team",
                "walk",
                ("key", "f"),
                ("click", "进入沃伦大陆"),
                "in_world",
                "zoom",
                "teleport_back",
            ],
        )

    def test_started_on_the_999_start_screen_just_enters(self):
        task = _EntryTask(start_screen=True)
        task.in_team = False

        self.assertTrue(task.lw_enter_dsd_from_world())
        task.hunter.open_hunter_page.assert_not_called()
        self.assertEqual(
            task.calls,
            [("click", "进入沃伦大陆"), "in_world", "zoom", "teleport_back"],
        )

    def test_entering_999_waits_for_the_team_bar_or_the_minimap_arrow(self):
        # 2026-12-19: the camera hugged the character, the hp slash sat on bright armour.
        task = _EntryTask(start_screen=True)
        task.in_team = False
        task.world = False

        with self.assertRaises(AssertionError):
            task.lw_enter_dsd_from_world()
        self.assertNotIn("teleport_back", task.calls)


class _WalkTask(DSDWorldEntryMixin):
    def __init__(self, prompts):
        self.prompts = list(prompts)  # per-frame prompt visibility
        self.keys = []
        self.held = set()
        self.now = 0.0
        self.screenshot = mock.Mock()
        self.log_info = mock.Mock()

    def middle_click(self, **_kwargs):
        self.keys.append("middle")

    def sleep(self, _seconds):
        pass

    def send_key_down(self, key):
        self.keys.append(f"{key}↓")
        self.held.add(key)

    def send_key_up(self, key):
        self.keys.append(f"{key}↑")
        self.held.discard(key)

    def next_frame(self):
        self.now += 0.25

    def lw_find_dsd_entry_prompt(self):
        return self.prompts.pop(0) if self.prompts else False


class TestWalkToChair(unittest.TestCase):
    CAMERA = ["middle"] * 3

    def run_walk(self, task):
        with mock.patch.object(dsd_world_entry.time, "monotonic", lambda: task.now):
            task.lw_walk_to_dsd_chair()

    def test_user_route_forward_two_seconds_then_right_until_the_prompt(self):
        # User route 2026-11-07: W about 1.5s to the end of the kitchen island, then D about 0.5s.
        # Walking W alone ends at the far wall without ever showing the prompt.
        task = _WalkTask([False] * 6 + [False, True])

        self.run_walk(task)
        self.assertEqual(task.keys, self.CAMERA + ["w↓", "w↑", "d↓", "d↑"])
        self.assertEqual(task.held, set())

    def test_forward_walk_lasts_one_and_a_half_seconds(self):
        task = _WalkTask([False] * 6 + [True])

        self.run_walk(task)
        self.assertEqual(task.now, 1.75)  # 6 frames of W (1.5s), first D frame finds it

    def test_prompt_seen_while_walking_forward_skips_the_right_step(self):
        task = _WalkTask([False, True])

        self.run_walk(task)
        self.assertEqual(task.keys, self.CAMERA + ["w↓", "w↑"])

    def test_stops_with_a_screenshot_when_the_chair_is_never_found(self):
        task = _WalkTask([])

        with self.assertRaises(RuntimeError):
            self.run_walk(task)
        self.assertEqual(task.held, set())
        self.assertEqual(task.keys, self.CAMERA + ["w↓", "w↑", "d↓", "d↑"])
        self.assertEqual(task.now, 3.0)  # bounded: 1.5s forward + 1.5s right, no further walking


class TestDsdMapIcon(unittest.TestCase):
    def find_in(self, frame):
        task = DSDWorldEntryMixin()
        task.frame = frame
        return task.lw_find_dsd_map_icon()

    def test_icon_is_found_where_it_is_drawn(self):
        template = cv2.imread(DSDWorldEntryMixin.LW_DSD_MAP_ICON_PATH)
        self.assertIsNotNone(template)
        frame = np.full((1440, 2560, 3), 40, np.uint8)
        frame[600:600 + template.shape[0], 1500:1500 + template.shape[1]] = template

        box = self.find_in(frame)
        self.assertEqual((box.x, box.y), (1500, 600))

    def test_empty_map_has_no_icon(self):
        rng = np.random.default_rng(0)
        frame = rng.integers(0, 80, (1440, 2560, 3), dtype=np.uint8)

        self.assertIsNone(self.find_in(frame))


if __name__ == "__main__":
    unittest.main()
