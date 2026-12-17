"""[lw] 主窗口在关闭时所在的屏幕上重新打开."""

import unittest
from unittest import mock

from PySide6.QtCore import QRect, Qt

from src.lw import window_screen_patch
from src.lw.window_screen_patch import (
    STORE_KEY,
    find_saved_screen,
    keep_maximized,
    record_window_screen,
    restore_on_saved_screen,
)


def _fit(width, height, min_width, min_height, available_width, available_height):
    return min(width, available_width), min(height, available_height), min_width, min_height


class _Screen:
    def __init__(self, rect):
        self.rect = rect

    def availableGeometry(self):
        return self.rect


# 用户本机的两块 150% 缩放屏在 Qt 里的可用区域: 第二屏左上角是物理坐标 2560
PRIMARY = _Screen(QRect(0, 0, 1707, 929))
SECOND = _Screen(QRect(2560, 0, 1707, 929))


def _screen_at(point):
    for screen in (PRIMARY, SECOND):
        if screen.rect.contains(point):
            return screen
    return None


class TestWindowScreenPatch(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(window_screen_patch.QGuiApplication, "screenAt",
                                    side_effect=_screen_at)
        patcher.start()
        self.addCleanup(patcher.stop)

    def window(self, **config):
        window = mock.MagicMock()
        window.screen.return_value = PRIMARY
        window.ok_config = {"window_x": 2715, "window_y": 63, "window_width": 1200,
                            "window_height": 800, "window_maximized": False, **config}
        return window

    def test_window_closed_on_second_screen_reopens_there(self):
        # 2026-12-16: ok-script 3 clamped x=2715 into the primary screen.
        window = self.window()

        self.assertTrue(restore_on_saved_screen(window, 800, 600, _fit))
        window.setGeometry.assert_called_once_with(2715, 63, 1200, 800)

    def test_position_is_clamped_inside_the_saved_screen(self):
        window = self.window(window_x=3500)

        restore_on_saved_screen(window, 800, 600, _fit)
        window.setGeometry.assert_called_once_with(2560 + 1706 - 1200, 63, 1200, 800)

    def test_maximized_window_maximizes_on_the_saved_screen(self):
        window = self.window(window_maximized=True)

        restore_on_saved_screen(window, 800, 600, _fit)
        window.setGeometry.assert_called_once_with(2715, 63, 1200, 800)
        self.assertEqual(window.setWindowState.call_args_list[-1],
                         mock.call(Qt.WindowState.WindowMaximized))

    def test_primary_screen_or_missing_screen_keeps_framework_result(self):
        for config in ({"window_x": 300}, {"window_x": 2000, "window_width": 300},
                       {"window_width": 0}, {"window_x": None}):
            window = self.window(**config)
            self.assertFalse(restore_on_saved_screen(window, 800, 600, _fit), config)
            window.setGeometry.assert_not_called()

    def test_maximized_window_reopens_on_the_screen_it_was_maximized_on(self):
        # 2026-12-17: maximized on the second screen, moved to the first, closed there; the
        # framework kept x=3052 from before maximizing and the window reopened on the second.
        window = self.window(window_x=3052, window_y=0, window_width=1215, window_height=929,
                             window_maximized=True)

        self.assertTrue(restore_on_saved_screen(window, 800, 600, _fit, PRIMARY))
        window.setGeometry.assert_called_once_with(1706 - 1215, 0, 1215, 929)
        self.assertEqual(window.setWindowState.call_args_list[-1],
                         mock.call(Qt.WindowState.WindowMaximized))

    def test_maximized_on_primary_with_top_edge_position_still_maximizes(self):
        # The framework restores maximized only when window_y > 0.
        window = self.window(window_x=141, window_y=0, window_maximized=True)

        self.assertTrue(restore_on_saved_screen(window, 800, 600, _fit, PRIMARY))
        self.assertEqual(window.setWindowState.call_args_list[-1],
                         mock.call(Qt.WindowState.WindowMaximized))

    def test_top_edge_window_is_restored_on_the_screen_it_was_built_on(self):
        # 2026-12-18: saved y=0 on the second screen; the framework skips y=0 and centered a
        # 1200-wide window; built on the second screen, the patch returned early and kept it.
        window = self.window(window_x=2638, window_y=0, window_width=1628, window_height=929)
        window.screen.return_value = SECOND

        self.assertTrue(restore_on_saved_screen(window, 800, 600, _fit))
        window.setGeometry.assert_called_once_with(2638, 0, 1628, 929)

    def test_saved_screen_is_ignored_for_a_normal_window(self):
        window = self.window()

        restore_on_saved_screen(window, 800, 600, _fit, PRIMARY)
        window.setGeometry.assert_called_once_with(2715, 63, 1200, 800)

    def test_records_the_window_screen_once(self):
        window = mock.MagicMock()
        window.screen.return_value = SECOND
        store = mock.MagicMock()
        store.get.return_value = None

        record_window_screen(window, store)
        store.__setitem__.assert_called_once_with(STORE_KEY, [2560, 0, 1707, 929])

        store.reset_mock()
        store.get.return_value = [2560, 0, 1707, 929]
        record_window_screen(window, store)
        store.__setitem__.assert_not_called()

    def test_find_saved_screen(self):
        with mock.patch.object(window_screen_patch.QGuiApplication, "screens",
                               return_value=[PRIMARY, SECOND]):
            self.assertIs(find_saved_screen([2560, 0, 1707, 929]), SECOND)
            self.assertIs(find_saved_screen([2560, 0, 1707, 880]), SECOND)  # taskbar moved
            self.assertIsNone(find_saved_screen([9000, 0, 100, 100]))  # screen unplugged
            self.assertIsNone(find_saved_screen([]))

    def test_bring_to_front_keeps_a_maximized_window_maximized(self):
        # 2026-12-17: the framework's bring_to_front calls SW_RESTORE right after showing.
        window = mock.MagicMock()
        window.isMaximized.return_value = True
        maximize = mock.Mock()

        keep_maximized(window, mock.Mock(), lambda: False, maximize)
        maximize.assert_called_once_with()

        maximize.reset_mock()
        keep_maximized(window, mock.Mock(), lambda: True, maximize)
        maximize.assert_not_called()

        window.isMaximized.return_value = False
        keep_maximized(window, mock.Mock(), lambda: False, maximize)
        maximize.assert_not_called()

    def test_close_saves_geometry_before_the_framework_closes(self):
        from ok.ui.qt import MainWindow as main_window_module

        window_class = main_window_module.MainWindow
        for name in ("set_window_size", "update_ok_config", "bring_to_front", "closeEvent"):
            self.addCleanup(setattr, window_class, name, getattr(window_class, name))
        calls = []
        window_class.closeEvent = lambda self, event: calls.append("close")
        window_screen_patch.install_window_screen_patch(store_of=mock.MagicMock)
        window = mock.MagicMock(shown=True)
        window.isMinimized.return_value = False
        window.update_ok_config.side_effect = lambda: calls.append("save")

        window_class.closeEvent(window, object())
        self.assertEqual(calls, ["save", "close"])

        calls.clear()
        window.update_ok_config.side_effect = RuntimeError("disk full")
        window_class.closeEvent(window, object())
        self.assertEqual(calls, ["close"])

    def test_install_wraps_framework_sizing_once(self):
        from ok.ui.qt import MainWindow as main_window_module

        window_class = main_window_module.MainWindow
        original = window_class.set_window_size
        original_update = window_class.update_ok_config
        for name in ("set_window_size", "update_ok_config", "bring_to_front", "closeEvent"):
            self.addCleanup(setattr, window_class, name, getattr(window_class, name))
        window_screen_patch.install_window_screen_patch()
        patched = window_class.set_window_size
        patched_update = window_class.update_ok_config
        window_screen_patch.install_window_screen_patch()

        self.assertIs(window_class.set_window_size, patched)
        self.assertIs(window_class.update_ok_config, patched_update)
        self.assertIs(patched.__wrapped__, original)
        self.assertIs(patched_update.__wrapped__, original_update)


if __name__ == "__main__":
    unittest.main()
