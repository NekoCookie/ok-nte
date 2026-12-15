import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea

from ok.ui.qt.util import touch_scroll
from src.lw import touch_scroll_patch


def _mouse(kind):
    return QMouseEvent(kind, QPointF(1, 1), QPointF(1, 1), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)


class TestTouchScrollPatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._qt_app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.areas = []
        for _ in range(3):
            area = QScrollArea()
            area.setWidget(QLabel("content"))
            self.areas.append(area)
        self.installs = mock.patch.object(QApplication, "installEventFilter", autospec=True).start()
        self.addCleanup(mock.patch.stopall)
        touch_scroll_patch._dispatcher = None

    def test_all_scroll_areas_share_one_application_filter(self):
        # 2026-11-25: ok installed one app-wide filter per scroll area (16), doubling window build time.
        for area in self.areas:
            touch_scroll_patch.enable_touch_scrolling(area)

        self.assertEqual(self.installs.call_count, 1)
        guards = touch_scroll_patch._dispatcher.guards
        self.assertEqual(guards, [area._touch_scroll_click_guard for area in self.areas])

    def test_only_mouse_press_and_release_reach_the_guards(self):
        for area in self.areas:
            touch_scroll_patch.enable_touch_scrolling(area)
        dispatcher = touch_scroll_patch._dispatcher
        content = self.areas[0].widget()

        with mock.patch.object(touch_scroll._TouchScrollClickGuard, "eventFilter", return_value=False) as guard:
            self.assertFalse(dispatcher.eventFilter(content, QEvent(QEvent.Type.Paint)))
            guard.assert_not_called()

            dispatcher.eventFilter(content, _mouse(QEvent.Type.MouseButtonPress))
            self.assertEqual(guard.call_count, 3)

    def test_a_guard_swallowing_a_drag_release_stops_the_event(self):
        touch_scroll_patch.enable_touch_scrolling(self.areas[0])
        guard = self.areas[0]._touch_scroll_click_guard
        guard.dragged = True  # the release that ends a touch drag must not click the child

        swallowed = touch_scroll_patch._dispatcher.eventFilter(
            self.areas[0].widget(), _mouse(QEvent.Type.MouseButtonRelease))

        self.assertTrue(swallowed)

    def test_install_replaces_every_imported_copy(self):
        from ok.ui.qt.tasks import TemplateTab
        from ok.ui.qt.widget import Tab

        original = touch_scroll.enable_touch_scrolling
        self.addCleanup(setattr, touch_scroll, "enable_touch_scrolling", original)
        self.addCleanup(setattr, TemplateTab, "enable_touch_scrolling", TemplateTab.enable_touch_scrolling)
        self.addCleanup(setattr, Tab, "enable_touch_scrolling", Tab.enable_touch_scrolling)

        touch_scroll_patch.install_touch_scroll_patch()

        for module in (touch_scroll, TemplateTab, Tab):
            self.assertIs(module.enable_touch_scrolling, touch_scroll_patch.enable_touch_scrolling)


if __name__ == "__main__":
    unittest.main()
