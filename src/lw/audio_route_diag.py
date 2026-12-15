"""[lw] Focus-change diagnostics for the background audio route.

接线: src/audio/routing.py 的 _BackgroundAudioRouter.on_window 一行。
只记录前台进程号和窗口类名, 不记录窗口标题和可执行文件路径; 不查进程, 免得给路由多添系统调用。
"""

from ok.util.logger import Logger

logger = Logger.get_logger(__name__)

_last_foreground: object = object()


def foreground_window_context() -> str:
    """Return non-sensitive information about the current foreground window."""
    try:
        import win32gui
        import win32process

        foreground_hwnd = win32gui.GetForegroundWindow()
        if not foreground_hwnd:
            return "none"
        _, process_id = win32process.GetWindowThreadProcessId(foreground_hwnd)
        window_class = win32gui.GetClassName(foreground_hwnd)
        return f"hwnd=0x{foreground_hwnd:x} pid={process_id} class={window_class}"
    except Exception as exc:
        return f"unavailable ({type(exc).__name__})"


def log_foreground_change(window) -> None:
    """Log once per change of the game window's foreground state."""
    global _last_foreground
    foreground = None if window is None else window.foreground
    if foreground == _last_foreground:
        return
    _last_foreground = foreground
    logger.info(
        "background audio routing foreground change: "
        f"game_foreground={foreground} foreground={foreground_window_context()}"
    )
