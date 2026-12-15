"""[lw] 主窗口在关闭时所在的屏幕上重新打开."""

import unittest
from unittest import mock

from PySide6.QtCore import QRect, Qt

from src.lw import window_screen_patch
from src.lw.window_screen_patch import restore_on_saved_screen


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

    def test_install_wraps_framework_sizing_once(self):
        from ok.ui.qt import MainWindow as main_window_module

        original = main_window_module.MainWindow.set_window_size
        self.addCleanup(setattr, main_window_module.MainWindow, "set_window_size", original)
        window_screen_patch.install_window_screen_patch()
        patched = main_window_module.MainWindow.set_window_size
        window_screen_patch.install_window_screen_patch()

        self.assertIs(main_window_module.MainWindow.set_window_size, patched)
        self.assertIs(patched.__wrapped__, original)


if __name__ == "__main__":
    unittest.main()
