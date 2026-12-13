import unittest
from types import SimpleNamespace
from unittest import mock

from src.lw import fountain_ext
from src.lw.fountain_ext import FountainTaskExtMixin
from src.lw.nte_task_ext import NTETaskExtMixin

LEAVE_ICON = SimpleNamespace(name="dialog_history", x=1770, y=1060, width=40, height=40)
UPPER_ICON = SimpleNamespace(name="dialog_history", x=1770, y=860, width=40, height=40)


class _DialogTask(NTETaskExtMixin):
    def __init__(self, icons=(), in_team=False, dialog_line=False, texts=()):
        self.icons = icons
        self.texts = texts
        self.in_team = in_team
        self.dialog_line = dialog_line
        self.box_of_screen = lambda *args: args
        self.pos = SimpleNamespace(
            screen=SimpleNamespace(dialog_icon=SimpleNamespace(to_box=lambda: "dialog_icon"))
        )
        self.operate_click = mock.Mock(return_value=True)
        self.send_key = mock.Mock(return_value=True)

    def is_in_team(self):
        return self.in_team

    def find_feature(self, label, box=None, threshold=0):
        return list(self.icons)

    def ocr(self, box=None, match=None):
        return [t for t in self.texts if match is None or match.search(t.name)]

    def find_one(self, label, **_kwargs):
        # dialog_history (top-right) and dialog_click (bottom ▼) both show on a dialog line
        return object() if self.dialog_line else None


class TestLeaveDialog(unittest.TestCase):
    def test_clicks_the_bottom_option(self):
        # Live 2026-11-07: ESC spam could not close the fountain menu; 离开 is the last option.
        task = _DialogTask([UPPER_ICON, LEAVE_ICON], dialog_line=True)

        self.assertTrue(task.lw_leave_dialog())
        self.assertIs(task.operate_click.call_args.args[0], LEAVE_ICON)
        task.send_key.assert_not_called()  # space on the menu would pick the hovered option

    def test_hovered_leave_is_found_by_text(self):
        # Live 2026-12-14: the hovered 离开 turns pink and its icon no longer matches;
        # the two upper icons still do, so the icon fallback would pick 硬币.
        task = _DialogTask([UPPER_ICON], texts=[_text("离开", 1061)])

        self.assertTrue(task.lw_leave_dialog())
        self.assertEqual(task.operate_click.call_args.args[0].name, "离开")

    def test_closing_line_after_leave_is_advanced_with_space(self):
        # Live 2026-11-07: 离开 leads to "池子里的硬币太多，不缺这一个。" with a ▼ prompt.
        task = _DialogTask(dialog_line=True)

        self.assertTrue(task.lw_leave_dialog())
        self.assertEqual(task.send_key.call_args.args[0], "space")
        task.operate_click.assert_not_called()

    def test_does_nothing_outside_a_dialog(self):
        task = _DialogTask()

        self.assertFalse(task.lw_leave_dialog())
        task.operate_click.assert_not_called()
        task.send_key.assert_not_called()

    def test_does_nothing_in_the_world(self):
        task = _DialogTask([LEAVE_ICON], in_team=True, dialog_line=True)

        self.assertFalse(task.lw_leave_dialog())
        task.operate_click.assert_not_called()
        task.send_key.assert_not_called()


def _text(name, y):
    return SimpleNamespace(name=name, x=1820, y=y, width=100, height=40)


MENU = [_text("虔诚许愿", 863), _text("硬币，喜欢，捞捞", 963), _text("离开", 1061)]


class _OptionTask(FountainTaskExtMixin):
    def __init__(self, texts, pink=None):
        self.texts = texts
        self.pink = pink
        self.box_of_screen = lambda *args: args
        self.operate_click = mock.Mock()
        self.click_sign_action = mock.Mock()
        self.log_info = mock.Mock()

    def ocr(self, box=None, match=None):
        return [t for t in self.texts if match is None or match.search(t.name)]

    def find_sign_in_btn(self):
        return self.pink


class TestSignOption(unittest.TestCase):
    def test_option_found_by_text_wherever_the_highlight_is(self):
        # Live 2026-12-14: hover put the pink highlight on 离开, the row-1 pink check waited 30s.
        task = _OptionTask(MENU)

        self.assertEqual(task.lw_find_sign_option("签到")[0].name, "虔诚许愿")
        self.assertEqual(task.lw_find_sign_option("捞币")[0].name, "硬币，喜欢，捞捞")

    def test_text_outside_the_menu_is_ignored(self):
        # The world prompt shares the column; without 离开 the menu is not open yet.
        task = _OptionTask([_text("许愿池 1/1", 863)])

        self.assertIsNone(task.lw_find_sign_option("签到"))

    def test_falls_back_to_the_pink_highlight(self):
        task = _OptionTask([], pink="pink")

        self.assertEqual(task.lw_find_sign_option("捞币"), ("pink", False))

    def test_text_option_is_clicked_directly(self):
        task = _OptionTask(MENU)
        option = task.lw_find_sign_option("捞币")

        task.lw_click_sign_option(option, "捞币")
        task.operate_click.assert_called_once()
        task.click_sign_action.assert_not_called()  # no +0.07 coin offset on a text box

    def test_pink_option_keeps_the_original_click(self):
        task = _OptionTask([], pink="pink")

        task.lw_click_sign_option(("pink", False), "捞币")
        task.click_sign_action.assert_called_once_with("pink", "捞币")


class _FountainTask(FountainTaskExtMixin):
    def __init__(self, frames):
        # frames: list of (menu_visible, in_world) per loop iteration
        self.frames = list(frames)
        self.current = self.frames[0]
        self.lw_click_sign_option = mock.Mock()
        self.check_skip = mock.Mock()
        self.log_info = mock.Mock()

    def next_frame(self):
        self.current = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]

    def in_team_and_world(self):
        return self.current[1]

    def lw_find_dialog_leave_option(self):
        return LEAVE_ICON if self.current[0] else None

    now = 0.0

    def sleep(self, seconds):
        self.now += seconds


class TestWishReclick(unittest.TestCase):
    def run_wait(self, task, time_out=20):
        # Each loop iteration sleeps 0.2s of fake time.
        with mock.patch.object(fountain_ext.time, "time", lambda: task.now):
            return task.lw_wait_wish_until_world("btn", "签到", time_out)

    def test_animation_then_world_needs_no_reclick(self):
        task = _FountainTask([(False, False)] * 5 + [(False, True)])

        self.assertTrue(self.run_wait(task))
        task.lw_click_sign_option.assert_not_called()

    def test_lost_click_is_retried_while_menu_stays(self):
        # Menu still up after the first click, wish animation after the re-click.
        task = _FountainTask([(True, False)] * 12 + [(False, False)] * 3 + [(False, True)])

        self.assertTrue(self.run_wait(task))
        task.lw_click_sign_option.assert_called_once_with("btn", "签到")

    def test_gives_up_after_two_reclicks(self):
        task = _FountainTask([(True, False)])

        self.assertFalse(self.run_wait(task))
        self.assertEqual(task.lw_click_sign_option.call_count, 2)


if __name__ == "__main__":
    unittest.main()
