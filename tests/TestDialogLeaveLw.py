import unittest
from types import SimpleNamespace
from unittest import mock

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
        # Text first: the icon fallback takes the lowest matched icon, which is wrong
        # whenever the real bottom row is not matched.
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
    SIGN_MODE_COIN = "捞币"
    FOUNTAIN_OPTION_BOX = (0.655, 0.570, 0.790, 0.715)

    def __init__(self, texts, template=None):
        self.texts = texts
        self.template = template
        self.box_of_screen = lambda *args: args
        self.log_info = mock.Mock()

    def find_one(self, label, box=None):
        return self.template

    def ocr(self, box=None, match=None):
        return [t for t in self.texts if match is None or match.search(t.name)]


class TestSignOption(unittest.TestCase):
    def test_ru_option_template_is_used_first(self):
        task = _OptionTask(MENU, template="coin_template")

        self.assertEqual(task.lw_find_sign_option("捞币"), "coin_template")

    def test_option_found_by_text_when_the_template_misses(self):
        # Live 2026-12-14: row 1 never turned pink and the old pink check waited 30s.
        task = _OptionTask(MENU)

        self.assertEqual(task.lw_find_sign_option("签到").name, "虔诚许愿")
        self.assertEqual(task.lw_find_sign_option("捞币").name, "硬币，喜欢，捞捞")

    def test_text_outside_the_menu_is_ignored(self):
        # The world prompt shares the column; without 离开 the menu is not open yet.
        task = _OptionTask([_text("许愿池 1/1", 863)])

        self.assertIsNone(task.lw_find_sign_option("签到"))


class _FountainTask(FountainTaskExtMixin):
    def __init__(self, frames):
        # frames: list of (menu_visible, in_world) per loop iteration
        self.frames = list(frames)
        self.current = self.frames[0]
        self.operate_click = mock.Mock()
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
        with mock.patch("src.utils.clock.now", lambda: task.now):
            return task.lw_wait_wish_until_world("btn", time_out)

    def test_animation_then_world_needs_no_reclick(self):
        task = _FountainTask([(False, False)] * 5 + [(False, True)])

        self.assertTrue(self.run_wait(task))
        task.operate_click.assert_not_called()

    def test_lost_click_is_retried_while_menu_stays(self):
        # Menu still up after the first click, wish animation after the re-click.
        task = _FountainTask([(True, False)] * 12 + [(False, False)] * 3 + [(False, True)])

        self.assertTrue(self.run_wait(task))
        task.operate_click.assert_called_once_with("btn", after_sleep=1)

    def test_gives_up_after_two_reclicks(self):
        task = _FountainTask([(True, False)])

        self.assertFalse(self.run_wait(task))
        self.assertEqual(task.operate_click.call_count, 2)



class _LeaveTask(FountainTaskExtMixin):
    def __init__(self):
        self.executor = SimpleNamespace(current_task=self)
        self.click_nearest_map_teleport = mock.Mock()
        self.log_info = mock.Mock()


class TestLeaveFountain(unittest.TestCase):
    def test_standalone_run_teleports_away(self):
        task = _LeaveTask()

        task.lw_leave_fountain()

        task.click_nearest_map_teleport.assert_called_once()

    def test_daily_routine_skips_teleport(self):
        # 12-17: the next daily item opens its own panel and teleports, the booth trip cost 10-14s.
        task = _LeaveTask()
        task.executor.current_task = SimpleNamespace(_active_routine_task=task)

        task.lw_leave_fountain()

        task.click_nearest_map_teleport.assert_not_called()


if __name__ == "__main__":
    unittest.main()
