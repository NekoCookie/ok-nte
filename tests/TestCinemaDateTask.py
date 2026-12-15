import unittest
from unittest.mock import Mock

from ok import Box

from src.tasks.daily.CinemaDateTask import CinemaDateTask


class TestCinemaDateTask(unittest.TestCase):
    def make_task(self, names, phones, scroll_results):
        task = object.__new__(CinemaDateTask)
        task.config = {task.CONF_TARGET_FALLBACK: True}
        task.box_of_screen = lambda x1, y1, x2, y2: Box(
            round(x1 * 1920), round(y1 * 1080), round((x2 - x1) * 1920), round((y2 - y1) * 1080)
        )
        task.ocr = Mock(side_effect=names)
        task._find_selectable_target = Mock(side_effect=phones)
        task.scroll_and_is_end = Mock(side_effect=scroll_results)
        task.log_info = Mock()
        task.log_warning = Mock()
        task.operate_click = Mock(return_value=None)
        task.wait_click_confirm = lambda pre_action, **_: pre_action() or True
        return task

    def test_clipped_target_is_rechecked_and_clicked_at_the_new_position(self):
        clipped = Box(1506, 940, 31, 32, name="浔")
        visible = Box(1506, 792, 31, 32, name="浔")
        phone = Box(1761, 789, 45, 62)
        task = self.make_task([[clipped], [visible]], [[], [phone]], [False])

        self.assertTrue(task._select_date("浔"))
        task.scroll_and_is_end.assert_called_once()
        self.assertLess(task.scroll_and_is_end.call_args.args[2], 0)
        task.operate_click.assert_called_once_with(visible, interval=1)
        self.assertFalse(task.fallback_target)

    def test_locked_target_on_first_page_falls_back_to_an_available_character(self):
        locked = Box(1506, 420, 31, 32, name="浔")
        for on_first_page in (True, False):
            with self.subTest(on_first_page=on_first_page):
                phone = Box(1761, 277, 45, 62)
                first_phones = [phone] if on_first_page else []
                scroll_results = [] if on_first_page else [False]
                task = self.make_task(
                    [[locked]], [first_phones, first_phones, [phone]], scroll_results
                )

                self.assertTrue(task._select_date("浔"))
                task.operate_click.assert_called_once_with(phone, interval=1)
                self.assertTrue(task.fallback_target)
                if on_first_page:
                    task.scroll_and_is_end.assert_not_called()
                else:
                    task.scroll_and_is_end.assert_called_once()
                    self.assertLess(task.scroll_and_is_end.call_args.args[2], 0)


class TestCinemaDateNamedTarget(unittest.TestCase):
    """[lw] With fallback off (the default) a named target never dates another character."""

    def make_task(self):
        task = object.__new__(CinemaDateTask)
        task.config = {task.CONF_TARGET_FALLBACK: False}
        task.box_of_screen = Mock()
        task.ocr = Mock(return_value=[])
        task.scroll_and_is_end = Mock(return_value=True)
        task._find_selectable_target = Mock(return_value=[])
        task._top_selectable_target = Mock(return_value=Box(1761, 277, 45, 62, name="top"))
        task.operate_click = Mock()
        task.wait_click_confirm = Mock(return_value=True)
        task.log_info = Mock()
        task.log_warning = Mock()
        return task

    def test_unavailable_named_target_does_not_date_another_character(self):
        task = self.make_task()

        self.assertFalse(task._select_date("黑羽"))

        task._top_selectable_target.assert_not_called()
        task.wait_click_confirm.assert_not_called()

    def test_empty_target_still_dates_the_top_selectable_character(self):
        task = self.make_task()

        self.assertTrue(task._select_date(""))

        task._top_selectable_target.assert_called_once_with()
        task.wait_click_confirm.assert_called_once()
