"""[lw] Reopen the main window on the screen it was closed on.

ok-script 3 clamps the saved position into ``self.screen()``, which is the primary screen
while the window is being built, so a window closed on a second screen always reopened on
the first. The old ok-script placed it at the saved position. After the framework sizes the
window, this moves it onto the screen under the saved geometry, clamped to that screen.
When that screen is gone or is the one the framework used, the framework result stays.

A maximized window: the framework saves only ``window_maximized`` and keeps the position
from before it was maximized, so a window maximized on the second screen and moved to the
first kept reopening on the second (2026-12-17). The screen the window is on is therefore
recorded with every geometry save in ``lw_window_screen.json`` (Config drops keys missing
from its defaults, so it cannot live in ``_ok.json``), and a maximized window reopens on
that screen. The framework also restores maximized only when ``window_y > 0``; a window
maximized at the top edge saved y=0, so maximized state is always applied here.
"""

from functools import wraps

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QGuiApplication

STORE_NAME = "lw_window_screen"
STORE_KEY = "screen"  # availableGeometry of the window's screen: [x, y, width, height]
_store = None


def screen_store():
    global _store
    if _store is None:
        from ok.util.config import Config

        _store = Config(STORE_NAME, {STORE_KEY: []})
    return _store


def record_window_screen(window, store):
    screen = window.screen()
    if screen is None:
        return
    rect = list(screen.availableGeometry().getRect())
    if store.get(STORE_KEY) != rect:
        store[STORE_KEY] = rect  # Config persists on top-level assignment only.


def find_saved_screen(rect):
    if not isinstance(rect, list) or len(rect) != 4:
        return None
    try:
        saved = QRect(*(int(value) for value in rect))
    except (TypeError, ValueError):
        return None
    for screen in QGuiApplication.screens():
        if screen.availableGeometry() == saved:
            return screen
    # The taskbar may have changed the available area; the screen still holds its center.
    return QGuiApplication.screenAt(saved.center())


def restore_on_saved_screen(window, min_width, min_height, fit_window_size, saved_screen=None):
    config = window.ok_config
    try:
        x, y = int(config["window_x"]), int(config["window_y"])
        width, height = int(config["window_width"]), int(config["window_height"])
    except (KeyError, TypeError, ValueError):
        return False
    if width <= 0 or height <= 0:
        return False
    maximized = bool(config.get("window_maximized"))
    position_screen = QGuiApplication.screenAt(QPoint(x + width // 2, y + height // 2))
    if position_screen is None:
        position_screen = QGuiApplication.screenAt(QPoint(x, y))
    screen = saved_screen if maximized and saved_screen is not None else position_screen
    if screen is None or (screen == window.screen() and not maximized):
        return False
    area = screen.availableGeometry()
    if position_screen is not None and position_screen != screen:
        # Keep the restore size and its place relative to the screen it was saved on.
        source = position_screen.availableGeometry()
        x += area.left() - source.left()
        y += area.top() - source.top()
    width, height, _, _ = fit_window_size(width, height, min_width, min_height,
                                          area.width(), area.height())
    x = max(area.left(), min(x, area.right() - width))
    y = max(area.top(), min(y, area.bottom() - height))
    if maximized:
        window.setWindowState(Qt.WindowState.WindowNoState)
    window.setGeometry(x, y, width, height)
    if maximized:
        window.setWindowState(Qt.WindowState.WindowMaximized)
    return True


def install_window_screen_patch(store_of=screen_store):
    from ok.ui.qt import MainWindow as main_window_module

    window_class = main_window_module.MainWindow
    original = window_class.set_window_size
    if getattr(original, "_lw_window_screen", False):
        return
    original_update = window_class.update_ok_config

    @wraps(original)
    def set_window_size(self, width, height, min_width, min_height):
        original(self, width, height, min_width, min_height)
        saved_screen = find_saved_screen(store_of().get(STORE_KEY))
        restore_on_saved_screen(self, min_width, min_height, main_window_module.fit_window_size,
                                saved_screen)

    @wraps(original_update)
    def update_ok_config(self, *args, **kwargs):
        result = original_update(self, *args, **kwargs)
        record_window_screen(self, store_of())
        return result

    set_window_size._lw_window_screen = True
    window_class.set_window_size = set_window_size
    window_class.update_ok_config = update_ok_config
