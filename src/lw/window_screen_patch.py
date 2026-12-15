"""[lw] Reopen the main window on the screen it was closed on.

ok-script 3 clamps the saved position into ``self.screen()``, which is the primary screen
while the window is being built, so a window closed on a second screen always reopened on
the first. The old ok-script placed it at the saved position. After the framework sizes the
window, this moves it onto the screen under the saved geometry, clamped to that screen.
When that screen is gone or is the one the framework used, the framework result stays.
"""

from functools import wraps

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication


def restore_on_saved_screen(window, min_width, min_height, fit_window_size):
    config = window.ok_config
    try:
        x, y = int(config["window_x"]), int(config["window_y"])
        width, height = int(config["window_width"]), int(config["window_height"])
    except (KeyError, TypeError, ValueError):
        return False
    if width <= 0 or height <= 0:
        return False
    screen = QGuiApplication.screenAt(QPoint(x + width // 2, y + height // 2))
    if screen is None:
        screen = QGuiApplication.screenAt(QPoint(x, y))
    if screen is None or screen == window.screen():
        return False
    area = screen.availableGeometry()
    width, height, _, _ = fit_window_size(width, height, min_width, min_height,
                                          area.width(), area.height())
    x = max(area.left(), min(x, area.right() - width))
    y = max(area.top(), min(y, area.bottom() - height))
    maximized = bool(config.get("window_maximized"))
    if maximized:
        window.setWindowState(Qt.WindowState.WindowNoState)
    window.setGeometry(x, y, width, height)
    if maximized:
        window.setWindowState(Qt.WindowState.WindowMaximized)
    return True


def install_window_screen_patch():
    from ok.ui.qt import MainWindow as main_window_module

    window_class = main_window_module.MainWindow
    original = window_class.set_window_size
    if getattr(original, "_lw_window_screen", False):
        return

    @wraps(original)
    def set_window_size(self, width, height, min_width, min_height):
        original(self, width, height, min_width, min_height)
        restore_on_saved_screen(self, min_width, min_height, main_window_module.fit_window_size)

    set_window_size._lw_window_screen = True
    window_class.set_window_size = set_window_size
