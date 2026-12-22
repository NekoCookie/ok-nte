"""[lw] 找到文字或图标后点击(wait_click_ocr / wait_click_feature)也要把光标放回原位。"""

import unittest
from unittest.mock import Mock, patch

from ok import Box

from src.interaction import NTEInteraction as interaction_module
from src.interaction.NTEInteraction import NTEInteraction
from src.tasks.BaseNTETask import BaseNTETask

USER_CURSOR = (3000, 600)


class ClickBoxCursorRestoreTest(unittest.TestCase):
    def setUp(self):
        self.cursor = [USER_CURSOR]
        interaction = NTEInteraction.__new__(NTEInteraction)
        interaction._input_lock = interaction_module.threading.RLock()
        interaction._operating = False
        interaction.capture = Mock(width=2560, height=1440, get_abs_cords=lambda x, y: (x, y))
        interaction._cursor_sync = Mock(set_cursor_pos=self.cursor.append)
        interaction.lw_stabilize_click_focus = lambda: True
        interaction.try_activate = Mock()
        interaction.post = Mock()

        self.task = BaseNTETask.__new__(BaseNTETask)
        self.task._executor = Mock(interaction=interaction)
        self.task.logger = Mock()
        self.task.lw_traced_click = lambda click, *args, **kwargs: click(*args, **kwargs)
        self.task.sleep = Mock()
        self.box = Box(780, 710, 155, 35, name="同城派送")
        self.task.wait_ocr = Mock(return_value=[self.box])
        self.task.wait_until = Mock(return_value=self.box)
        for target in (
            patch.object(interaction_module, "GetCursorPos", lambda: self.cursor[-1]),
            patch.object(interaction_module.time, "sleep"),
        ):
            target.start()
            self.addCleanup(target.stop)

    def assert_moved_and_restored(self):
        self.assertEqual(len(self.cursor), 3)
        self.assertNotEqual(self.cursor[1], USER_CURSOR)
        self.assertEqual(self.cursor[-1], USER_CURSOR)

    def test_ocr_click_restores_cursor(self):
        self.task.wait_click_ocr(match="同城派送", time_out=1)
        self.assert_moved_and_restored()

    def test_feature_click_restores_cursor(self):
        self.task.wait_click_feature("feature")
        self.assert_moved_and_restored()

    def test_explicit_choice_is_kept(self):
        self.task.click_box(self.box, move_back=False)
        self.assertNotEqual(self.cursor[-1], USER_CURSOR)

    def test_click_without_moving_leaves_cursor_alone(self):
        self.task.click(self.box)
        self.assertEqual(self.cursor, [USER_CURSOR])


if __name__ == "__main__":
    unittest.main()
