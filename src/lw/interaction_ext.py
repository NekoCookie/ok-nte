# [lw] NTEInteraction 的用户扩展: 窗口前台状态稳定后再投递点击,
# 避免游戏窗口真实前台切换的瞬间吞掉后台投递的鼠标消息。

from ok.util.logger import Logger

from src.lw.window_focus import WindowFocusStabilizer

logger = Logger.get_logger(__name__)


class NTEInteractionExtMixin:
    LW_FOCUS_STABILIZE_RETRIES = 2

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lw_input_block_warning = False

    def lw_report_input_block_result(self, blocked):
        """Report a failed Windows input guard once until it succeeds again."""

        if not blocked and not self._lw_input_block_warning:
            logger.warning(
                "Windows BlockInput failed; physical mouse/keyboard input may interfere "
                "with this operation"
            )
        self._lw_input_block_warning = not blocked

    def lw_init_focus_stabilizer(self):
        self._focus_stabilizer = WindowFocusStabilizer(
            lambda: self.hwnd_window.is_foreground()
        )

    def lw_observe_focus(self, visible):
        self._focus_stabilizer.observe(visible)

    def lw_stabilize_focus(self):
        """Return whether input may be posted after the foreground has settled."""
        return self._focus_stabilizer.stable()

    def lw_stabilize_click_focus(self):
        """Retry one activation while a foreground transition is still settling."""

        for attempt in range(self.LW_FOCUS_STABILIZE_RETRIES):
            if self.lw_stabilize_focus():
                return True
            if attempt + 1 < self.LW_FOCUS_STABILIZE_RETRIES:
                self.try_activate()
        return False
