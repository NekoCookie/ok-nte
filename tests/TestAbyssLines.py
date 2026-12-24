"""[lw] The last station's detail page: choosing a line, and moving on after a won one."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np

from src.lw import abyss_ext as ax
from src.lw import abyss_lines as al
from src.lw.abyss_door import DoorMarker, find_door_marker
from tests.TestAbyssTask import FakeStationTask, text

W, H = 2560, 1440
UP, MID, LOW = al.HALVES


def page(cleared=(), halves=al.HALVES):
    """Real OCR positions of the detail page (user screenshot 2026-12-25 05:53)."""
    texts = [SimpleNamespace(name="Lv.80", x=0.48 * W, y=0.365 * H, width=90, height=30)]
    for half, y in zip(halves, (0.225, 0.428, 0.628)):
        status = "已通关" if half in cleared else "未通关"
        for name, x in ((half, 0.388), ("怪物弱点", 0.465), (status, 0.868)):
            texts.append(SimpleNamespace(name=name, x=x * W - 50, y=y * H - 15, width=100, height=30))
    return texts


class LineTask(al.AbyssLinesMixin):
    width, height = W, H

    def __init__(self, cleared=()):
        self.cleared = set(cleared)
        self.operate_click = Mock()
        self.log_info = Mock()
        self._abyss_ocr = lambda roi, match=None, frame=None: page(self.cleared)

    def abyss_abort(self, reason):
        raise ax.AbyssAbort(reason)


class TestLineSelection(unittest.TestCase):
    def test_page_lists_the_three_lines_and_other_stations_none(self):
        lines = al.parse_station_lines(page({UP}), W, H)
        self.assertEqual([(line.half, line.cleared) for line in lines],
                         [(UP, True), (MID, False), (LOW, False)])
        self.assertEqual(al.parse_station_lines(page(halves=(UP, LOW)), W, H), [])

    def test_line_is_clicked_in_its_free_area_before_the_start_button(self):
        for cleared, y in (((), 470), ((UP,), 763), ((UP, MID), 1051)):
            with self.subTest(cleared=cleared):
                task = LineTask(cleared)
                self.assertTrue(task.abyss_press_start("start"))
                row, start = task.operate_click.call_args_list
                self.assertTrue(1803 < row.args[0] * W < 1940)  # the user's red box
                self.assertAlmostEqual(row.args[1] * H, y, delta=15)
                self.assertEqual(start.args, ("start",))

    def test_polling_does_not_click_the_chosen_line_again_at_once(self):
        task = LineTask()
        task.abyss_press_start("start")
        task.abyss_press_start("start")
        self.assertEqual(task.operate_click.call_count, 2)

    def test_all_cleared_lines_are_replayed_once_each_then_it_ends(self):
        task = LineTask(al.HALVES)
        picked = []
        while line := task._abyss_choose_line(task.abyss_read_lines()):
            picked.append(line.half)
            task._abyss_line_done(line.half)
        self.assertEqual(picked, [UP, MID, LOW])

    def test_a_line_won_twice_but_still_open_stops_instead_of_looping(self):
        task = LineTask()
        task._abyss_lines_won = (UP, UP)
        with self.assertRaises(ax.AbyssAbort):
            task.abyss_press_start("start")


class TestLineLoop(unittest.TestCase):
    def test_won_line_with_unchecked_objective_goes_on_to_the_next_line(self):
        def hud(half, wave):
            return ax.AbyssHud(ax.TERMINAL_STATION, half, wave)

        # 上: fought, then nobody left at wave 1/1. 中: same. 下: the objective gets checked.
        huds = [hud(UP, (0, 1)), hud(UP, (1, 1)),
                hud(MID, (0, 1)), hud(MID, (1, 1)),
                hud(LOW, (0, 1)), hud(LOW, (1, 1))]
        task = FakeStationTask(huds, [True, True, True], cleared=[False] * 5 + [True])
        task._abyss_lines_left = set(al.HALVES)
        task._abyss_line_won = Mock(side_effect=lambda hud, fought: fought)
        task.abyss_next_line = Mock()
        self.assertEqual(task.abyss_play_station(), hud(LOW, (1, 1)))
        self.assertEqual([c.args[0].half for c in task.abyss_next_line.call_args_list], [UP, MID])
        task.abyss_restart_half.assert_not_called()

    def test_lost_target_without_the_attendant_still_restarts(self):
        half = ax.AbyssHud(ax.TERMINAL_STATION, UP, (1, 1))
        done = ax.AbyssHud(ax.TERMINAL_STATION, LOW, (1, 1))
        task = FakeStationTask([half, half, half, done, done], [True, False],
                               cleared=[False, False, False, True, True])
        task.abyss_play_station()
        task.abyss_restart_half.assert_called_once()

    def test_task_started_in_a_won_line_leaves_without_walking(self):
        won = ax.AbyssHud(ax.TERMINAL_STATION, UP, (1, 1))
        done = ax.AbyssHud(ax.TERMINAL_STATION, LOW, (1, 1))
        middle = ax.AbyssHud(ax.TERMINAL_STATION, MID, (1, 1))
        task = FakeStationTask([won, middle, done], [], cleared=[False, False, True])
        task._abyss_line_won = Mock(return_value=True)
        task.abyss_next_line = Mock()
        task._abyss_lines_left = None
        self.assertIsNotNone(task.abyss_play_station())
        task.abyss_walk_until_combat.assert_not_called()
        self.assertEqual(task.abyss_next_line.call_args_list[0].args[0].half, UP)

    def test_page_after_the_last_line_ends_the_station(self):
        task = FakeStationTask([ax.AbyssHud(ax.TERMINAL_STATION, LOW, (0, 1))], [True])
        task.is_in_team = Mock(side_effect=[True, False])
        task.abyss_handle_record_prompt = Mock(return_value=False)
        task._abyss_ocr = Mock(return_value=[text("开始挑战", 0.879, 0.915)])
        task._abyss_lines_won = (UP, MID)
        task.log_info = Mock()
        task.abyss_read_lines = Mock(
            return_value=al.parse_station_lines(page(al.HALVES), W, H))
        self.assertIsNone(task.abyss_play_station())

    def test_ending_the_trip_reenters_the_last_station(self):
        task = object.__new__(ax.AbyssTaskMixin)
        for name in ("log_info", "screenshot", "wait_until", "wait_in_team"):
            setattr(task, name, Mock())
        task.abyss_talk_to_npc = Mock(return_value={ax.EXIT_REPLAY: 1, ax.EXIT_END: 2})
        task.abyss_enter_first_unfinished_station = Mock(return_value=True)
        task.abyss_next_line(ax.AbyssHud(ax.TERMINAL_STATION, UP, (1, 1)))
        task.abyss_enter_first_unfinished_station.assert_called_once_with(ax.TERMINAL_STATION)


def draw_door(frame, x, y, height=43, arrow=None):
    """The attendant's icon: a green arch outline around a filled green door."""
    green, width = (140, 220, 10), int(height * 0.81)
    cv2.rectangle(frame, (x, y), (x + width - 1, y + height - 1), green, 2)
    inner_w, inner_h = int(width * 0.6), int(height * 0.7)
    left, top = x + (width - inner_w) // 2, y + 5
    cv2.rectangle(frame, (left, top), (left + inner_w - 1, top + inner_h - 1), green, -1)
    if arrow:
        cx, cy = x + width // 2 + arrow[0], y + height // 2 + arrow[1]
        points = np.array([[cx - 7, cy - 9], [cx - 7, cy + 9], [cx + 8, cy]])
        cv2.fillPoly(frame, [points], (255, 255, 255))
    return frame


class DoorTask(ax.AbyssTaskMixin):
    def __init__(self, frames, texts=()):
        self.frames = list(frames)
        self.frame = self.frames.pop(0)
        self.texts = list(texts)
        for name in ("log_info", "send_key", "sleep", "middle_click"):
            setattr(self, name, Mock())
        self.lw_enemy_in_sight = Mock(return_value=False)

    def _abyss_ocr(self, roi, match=None, frame=None):
        return self.texts

    def next_frame(self):
        if self.frames:
            self.frame = self.frames.pop(0)


def blank():
    return np.full((H, W, 3), 60, dtype=np.uint8)


class TestDoorMarker(unittest.TestCase):
    WON = ax.AbyssHud(ax.TERMINAL_STATION, UP, (1, 1))

    def test_icon_near_far_and_at_the_screen_edge(self):
        self.assertIsNone(find_door_marker(blank()))
        self.assertIsNone(find_door_marker(draw_door(blank(), 1176, 416)).direction)
        self.assertIsNotNone(find_door_marker(draw_door(blank(), 1554, 533, height=30)))
        edge = find_door_marker(draw_door(blank(), 2248, 756, arrow=(36, 3)))
        self.assertLess(min(edge.direction, 360 - edge.direction), 20)

    def test_minimap_icons_do_not_count(self):
        self.assertIsNone(find_door_marker(draw_door(blank(), 200, 200)))

    def test_turns_with_the_arrow_until_the_attendant_is_in_view(self):
        task = DoorTask([draw_door(blank(), 2248, 756, arrow=(36, 3)),
                         draw_door(blank(), 1554, 533, height=30)])
        self.assertTrue(task.abyss_face_door())
        task.send_key.assert_called_once_with("d", down_time=0.1)
        self.assertIsInstance(task.abyss_find_npc(), DoorMarker)

    def test_door_proves_the_win_only_after_the_last_wave_of_the_last_station(self):
        door = draw_door(blank(), 2248, 756)
        self.assertTrue(DoorTask([door])._abyss_line_won(self.WON, False))
        for hud in (ax.AbyssHud(ax.TERMINAL_STATION, UP, (0, 1)), ax.AbyssHud(9, UP, (1, 1))):
            self.assertFalse(DoorTask([door])._abyss_line_won(hud, True))

    def test_banner_counts_only_right_after_a_fight(self):
        texts = [text("挑战成功", 0.5, 0.2)]
        self.assertTrue(DoorTask([blank()], texts)._abyss_line_won(self.WON, True))
        self.assertFalse(DoorTask([blank()], texts)._abyss_line_won(self.WON, False))

    def test_living_enemy_ends_the_wait_for_a_win_sign(self):
        task = DoorTask([blank()])
        task.lw_enemy_in_sight.return_value = True
        self.assertFalse(task._abyss_line_won(self.WON, True))
        task.sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
