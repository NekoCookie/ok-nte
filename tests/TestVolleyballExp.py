import unittest
from unittest.mock import Mock, patch

from ok import Box

from src.lw.volleyball_exp import ExpPage, ExpScreen, VolleyballExpMixin


W, H = 1920, 1080


def text(name, rx, ry):
    return Box(int(rx * W) - 20, int(ry * H) - 10, 40, 20, name=name)


class ExpHarness(VolleyballExpMixin):
    INFO_LEVEL_STATUS = "关卡状态"

    def __init__(self):
        self.clock = 0.0
        self.operate_click = Mock(return_value=True)
        self.info_set = Mock()
        self.is_in_team = Mock(return_value=None)
        self.border_ratio = 0.0
        self.texts = {}
        self.ocr = Mock(side_effect=lambda box, **kwargs: self.texts.get(box.name, []))

    def box_of_screen(self, *roi):
        x, y, x2, y2 = roi
        return Box(x * W, y * H, to_x=x2 * W, to_y=y2 * H, name=roi)

    def calculate_color_percentage(self, color, box):
        return self.border_ratio

    def sleep(self, seconds):
        self.clock += seconds

    def set_page(self, title=None, **regions):
        self.texts = {}
        if title:
            self.texts[self.EXP_TITLE_ROI] = [Box(100, 50, 100, 30, name=title)]
        for roi, boxes in regions.items():
            self.texts[getattr(self, roi)] = boxes


LEVELS = [
    text("Lv.20", 0.3155, 0.286), text("Lv.20", 0.405, 0.286), text("Lv.20", 0.4925, 0.286),
    text("Lv.20", 0.3155, 0.442), text("Lv.20", 0.405, 0.442), text("Lv.20", 0.4925, 0.442),
    text("Lv.19", 0.3155, 0.597),
]
PICKER_TITLE = Box(540, 110, 200, 30, name="选择参赛球员")
START = Box(1620, 985, 160, 40, name="开始比赛")
CARD = Box(70, 200, 180, 30, name="热身时间01")
MAIN_TAG = text("主控", 0.4675, 0.338)
TEAM_TAG = text("队友", 0.38, 0.187)


class TestVolleyballExp(unittest.TestCase):
    def setUp(self):
        self.task = ExpHarness()
        patcher = patch("src.lw.volleyball_exp.time.monotonic", side_effect=lambda: self.task.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def picker(self, *tags):
        self.task.set_page(
            "选择关卡",
            EXP_PICKER_ROI=[PICKER_TITLE, *LEVELS, *tags],
            EXP_START_ROI=[START],
            EXP_LEVEL_CARDS_ROI=[CARD],
        )

    def test_reads_difficulty_level_and_picker_pages(self):
        self.task.set_page("选择难度", EXP_DIFFICULTY_NAME_ROI=[Box(240, 655, 180, 40, name="热身时间")])
        screen = self.task.lw_read_exp_screen()
        self.assertEqual(screen.page, ExpPage.DIFFICULTY)
        self.assertEqual(screen.button, self.task.box_of_screen(*self.task.EXP_DIFFICULTY_BADGE_ROI))

        self.task.set_page("选择关卡", EXP_LEVEL_CARDS_ROI=[CARD], EXP_START_ROI=[START])
        screen = self.task.lw_read_exp_screen()
        self.assertEqual((screen.page, screen.selected, screen.button), (ExpPage.LEVEL, False, CARD))
        self.task.border_ratio = 0.2
        screen = self.task.lw_read_exp_screen()
        self.assertEqual((screen.selected, screen.button), (True, START))

        self.picker(MAIN_TAG, TEAM_TAG)
        screen = self.task.lw_read_exp_screen()
        self.assertEqual(screen.page, ExpPage.PICKER)
        self.assertEqual((screen.main_role, screen.teammate_role), ("主控", "队友"))
        self.assertTrue(screen.grid_valid)
        self.assertFalse(screen.unexpected_role)
        self.assertEqual(screen.start, START)

        self.task.set_page(None)
        self.assertEqual(self.task.lw_read_exp_screen().page, ExpPage.UNKNOWN)

    def test_full_entry_sequence_clicks_in_order_and_returns_when_match_loads(self):
        steps = iter([
            ("difficulty", lambda: self.task.set_page(
                "选择难度", EXP_DIFFICULTY_NAME_ROI=[Box(240, 655, 180, 40, name="热身时间")]
            )),
            ("level", lambda: self.task.set_page(
                "选择关卡", EXP_LEVEL_CARDS_ROI=[CARD], EXP_START_ROI=[START]
            )),
            ("main", lambda: (setattr(self.task, "border_ratio", 0.2), self.picker())),
            ("teammate", lambda: self.picker(MAIN_TAG)),
            ("start", lambda: self.picker(MAIN_TAG, TEAM_TAG)),
            ("loading", lambda: self.task.set_page(None)),
        ])
        expected = []
        def advance():
            name, apply = next(steps)
            apply()
            if name != "loading":
                expected.append(name)
        advance()
        def on_click(box, after_sleep=0):
            self.task.clock += after_sleep
            advance()
            return True
        self.task.operate_click.side_effect = on_click

        self.assertTrue(self.task.lw_enter_exp())
        clicked = [call.args[0] for call in self.task.operate_click.call_args_list]
        self.assertEqual(clicked, [
            self.task.box_of_screen(*self.task.EXP_DIFFICULTY_BADGE_ROI),
            CARD,
            self.task.box_of_screen(*self.task.EXP_MAIN_ROI),
            self.task.box_of_screen(*self.task.EXP_TEAMMATE_ROI),
            START,
        ])
        statuses = [call.args[1] for call in self.task.info_set.call_args_list]
        self.assertEqual(statuses, [self.task.EXP_STATUS[name] for name in expected])

    def test_inside_match_returns_without_clicking(self):
        self.task.set_page(None)
        self.assertFalse(self.task.lw_enter_exp())
        self.task.operate_click.assert_not_called()

    def test_wrong_roles_stop_and_unreadable_grid_waits(self):
        self.picker(text("主控", 0.3155, 0.2))
        with self.assertRaises(RuntimeError):
            self.task.lw_decide_exp_action(self.task.lw_read_exp_screen())
        self.picker(text("队友", 0.4675, 0.338))
        with self.assertRaises(RuntimeError):
            self.task.lw_decide_exp_action(self.task.lw_read_exp_screen())
        self.task.set_page(
            "选择关卡", EXP_PICKER_ROI=[PICKER_TITLE, *LEVELS[:6]], EXP_START_ROI=[START]
        )
        self.assertIsNone(self.task.lw_decide_exp_action(self.task.lw_read_exp_screen()))

    def test_repeated_unchanged_page_and_timeout_stop(self):
        self.task.border_ratio = 0.2
        self.task.set_page("选择关卡", EXP_LEVEL_CARDS_ROI=[CARD], EXP_START_ROI=[START])
        with self.assertRaises(RuntimeError) as stuck:
            self.task.lw_select_exp_level()
        self.assertIn("未变化", str(stuck.exception))
        self.assertEqual(self.task.operate_click.call_count, 3)

        self.task.operate_click.reset_mock()
        self.task.set_page("选择关卡", EXP_PICKER_ROI=[PICKER_TITLE, *LEVELS[:6]], EXP_START_ROI=[START])
        with self.assertRaises(RuntimeError) as timeout:
            self.task.lw_select_exp_level()
        self.assertIn("超时", str(timeout.exception))
        self.task.operate_click.assert_not_called()

    def test_a_pause_does_not_count_toward_the_entry_timeout(self):
        # User 2026-11-09: resuming after a pause timed out at once.
        self.task.border_ratio = 0.2
        self.task.set_page("选择关卡", EXP_PICKER_ROI=[PICKER_TITLE, *LEVELS[:6]], EXP_START_ROI=[START])
        turns = []

        def sleep(seconds):
            turns.append(seconds)
            self.task.clock += 600.0 if len(turns) == 3 else seconds  # paused on the 3rd turn

        self.task.sleep = sleep
        with self.assertRaises(RuntimeError) as timeout:
            self.task.lw_select_exp_level()
        self.assertIn("超时", str(timeout.exception))
        self.assertGreaterEqual(self.task.clock, 600.0 + self.task.EXP_ENTRY_TIMEOUT_SECONDS - 1.0)


if __name__ == "__main__":
    unittest.main()
