"""[lw] Share one application event filter between all touch-scroll click guards.

ok's ``enable_touch_scrolling`` installs a separate Python event filter on the whole
QApplication for every scroll area (16 of them in the main window). Every event of every
widget then makes 16 Python calls, although the guards only act on mouse press/release.
Building the main window measured 12-13s with them and 5.5-6s without (2026-11-25).

The patch keeps each guard and its click logic, but installs a single dispatcher that
drops every other event type before calling into the guards.
"""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QScroller
from shiboken6 import isValid

_GUARDED_EVENTS = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease)
# Modules that bound ``enable_touch_scrolling`` by name with ``from ... import``.
_IMPORTING_MODULES = (
    "ok.ui.qt.MainWindow",
    "ok.ui.qt.widget.Tab",
    "ok.ui.qt.tasks.TemplateTab",
    "ok.ui.qt.tasks.ModifyListDialog",
)


class _GuardDispatcher(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.guards = []

    def eventFilter(self, obj, event):
        if event.type() not in _GUARDED_EVENTS:
            return False
        # Qt asks the most recently installed application filter first; keep that order.
        for guard in reversed(self.guards[:]):
            if not isValid(guard):
                self.guards.remove(guard)
            elif guard.eventFilter(obj, event):
                return True
        return False


_dispatcher = None


def _get_dispatcher():
    global _dispatcher
    if _dispatcher is None or not isValid(_dispatcher):
        app = QApplication.instance()
        _dispatcher = _GuardDispatcher(app)
        app.installEventFilter(_dispatcher)
    return _dispatcher


def enable_touch_scrolling(scroll_area):
    """Same as ok's version, but registers the guard with the shared dispatcher."""
    from ok.ui.qt.util.touch_scroll import _TouchScrollClickGuard

    viewport = scroll_area.viewport()
    viewport.setAttribute(Qt.WA_AcceptTouchEvents, True)
    QScroller.grabGesture(viewport, QScroller.ScrollerGestureType.TouchGesture)
    scroller = QScroller.scroller(viewport)
    guard = _TouchScrollClickGuard(scroll_area, scroller)
    _get_dispatcher().guards.append(guard)
    scroll_area._touch_scroll_click_guard = guard


enable_touch_scrolling._lw_shared_filter = True


def install_touch_scroll_patch():
    import importlib

    from ok.ui.qt.util import touch_scroll

    if getattr(touch_scroll.enable_touch_scrolling, "_lw_shared_filter", False):
        return
    touch_scroll.enable_touch_scrolling = enable_touch_scrolling
    for name in _IMPORTING_MODULES:
        module = importlib.import_module(name)
        if hasattr(module, "enable_touch_scrolling"):
            module.enable_touch_scrolling = enable_touch_scrolling
