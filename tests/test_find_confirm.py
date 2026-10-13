import unittest
from unittest import mock

from ok import Box

from src.lw.nte_task_ext import NTETaskExtMixin
from src.tasks.BaseNTETask import BaseNTETask


class TestFindConfirm(unittest.TestCase):
    def test_cancel_is_not_selected_when_its_template_score_is_higher(self):
        task = object.__new__(NTETaskExtMixin)
        cancel = Box(0, 0, 10, 10, name="cancel", confidence=0.99)
        confirm = Box(20, 0, 10, 10, name="confirm", confidence=0.8)
        task._read_confirm_btn_text = lambda button: "取消" if button is cancel else "确认"

        self.assertIs(task._pick_confirm_button([cancel, confirm]), confirm)

    def test_only_cancel_candidates_return_no_confirmation(self):
        task = object.__new__(NTETaskExtMixin)
        task._read_confirm_btn_text = lambda _button: "取消"

        self.assertIsNone(
            task._pick_confirm_button([Box(0, 0, 10, 10, name="cancel", confidence=0.99)])
        )

    def test_lw_confirm_forwards_the_current_mask_contract_to_each_template_search(self):
        task = object.__new__(NTETaskExtMixin)
        viewport = object()
        task.pos = mock.Mock()
        task.pos.screen.main_viewport.to_box.return_value = viewport
        task.find_feature = mock.Mock(return_value=[])
        mask_function = object()

        self.assertIsNone(task.lw_find_confirm(mask_function=mask_function))

        self.assertEqual(task.find_feature.call_count, 2)
        for call in task.find_feature.call_args_list:
            self.assertIs(call.kwargs["mask_function"], mask_function)
            self.assertIs(call.kwargs["box"], viewport)

    def test_current_wait_click_confirm_clicks_the_detected_confirmation(self):
        task = object.__new__(BaseNTETask)
        button = object()
        on_found = mock.Mock()
        task.find_confirm = mock.Mock(side_effect=[button, None])
        task.operate_click = mock.Mock()
        task.sleep = mock.Mock()

        def wait_until(condition, **kwargs):
            if pre_action := kwargs.get("pre_action"):
                pre_action()
            return condition()

        task.wait_until = mock.Mock(side_effect=wait_until)

        self.assertTrue(
            BaseNTETask.wait_click_confirm(
                task,
                range=Box(0, 0, 10, 10, name="confirm_area"),
                on_found=on_found,
            )
        )

        on_found.assert_called_once_with()
        task.operate_click.assert_called_once_with(button, interval=2)


if __name__ == "__main__":
    unittest.main()
