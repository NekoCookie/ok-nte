"""[lw] 点停止后, 停止信号被吞掉也能停下来 (2026-12-28 日常追猎闪避时点停止没反应).

ok-script 的 check_enabled 只抛一次 TaskDisabledException 就清掉 current_task. 途中被
except Exception 接住, 或是在子线程里抛出, 任务就再也收不到停止, 会一直跑下去.
这里记住还没退出来的任务: 再点一次停止马上重发, 没人点则过 RESEND_AFTER 秒自动重发.
不能更早自动重发: 异象, 轨外之境停止后还要用最多约 30 秒退出关卡.
"""

from __future__ import annotations

from functools import wraps

from ok import Logger, TaskDisabledException

from src.utils import clock

logger = Logger.get_logger(__name__)

RESEND_AFTER = 40.0

_PATCH_INSTALLED = False


class StopSignal:
    """The task that was told to stop but has not returned yet."""

    def __init__(self):
        self.task = None
        self.due_at = 0.0

    def sent(self, task, reached_task: bool) -> None:
        # Raised in a helper thread the task itself has not seen it: send it again at once.
        self.task = task
        self.due_at = clock.now() + RESEND_AFTER if reached_task else 0.0

    def stop_pressed(self, task) -> None:
        if task is self.task:
            self.due_at = 0.0

    def must_resend(self) -> bool:
        task = self.task
        if task is None:
            return False
        if task._enabled or not task.running:  # started again, or it has ended
            self.task = None
            return False
        return clock.now() >= self.due_at


def wrap_check_enabled(original, signal: StopSignal):
    @wraps(original)
    def check_enabled(self, check_pause=True):
        task = self.current_task
        on_executor = self.is_executor_thread()
        try:
            result = original(self, check_pause)
        except TaskDisabledException:
            if task is not None and self.current_task is None:
                signal.sent(task, on_executor)
            raise
        if on_executor and self.current_job is None and signal.must_resend():
            task = signal.task
            logger.info(f"{task} 停止信号没有生效, 重新发送")
            signal.sent(task, True)
            raise TaskDisabledException()
        return result

    return check_enabled


def install_stop_signal_patch():
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return

    from ok.task.task import BaseTask
    from ok.task.TaskExecutor import TaskExecutor

    signal = StopSignal()
    original_disable = BaseTask.disable

    @wraps(original_disable)
    def disable(self):
        signal.stop_pressed(self)
        return original_disable(self)

    TaskExecutor.check_enabled = wrap_check_enabled(TaskExecutor.check_enabled, signal)
    BaseTask.disable = disable
    _PATCH_INSTALLED = True
