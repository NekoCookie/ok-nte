"""[lw] 点击启动一次性任务时, 先停掉正在运行和排队中的其他一次性任务.

ok-script 的 StartController 在已有任务运行时只把新任务排队, 旧任务(如 999 的长循环)
不结束, 新任务就一直显示"等待中". 这里在 _do_start 之前停掉旧任务, 新任务随后照常入队.
常驻触发任务(如自动战斗)不在这里关闭, 以免改掉它的开关; 改由 trigger_yield_reason()
让它在有一次性任务等待时退出当前战斗循环.
"""

from __future__ import annotations

from functools import wraps

from ok import Logger, TriggerTask

logger = Logger.get_logger(__name__)

_PATCH_INSTALLED = False


def preempt_other_onetime_tasks(executor, task) -> list:
    """Stop every other running or queued onetime task before ``task`` starts."""
    if task is None or isinstance(task, TriggerTask) or task not in executor.onetime_tasks:
        return []
    if task.enabled and task.paused:
        return []  # resuming a paused task, nothing to replace
    stopped = []
    current = executor.current_task
    if current is not None and current is not task and current in executor.onetime_tasks:
        executor.stop_current_task()
        stopped.append(current)
    for other in executor.onetime_tasks:
        if other is not task and other is not current and other.enabled:
            other.disable()
            stopped.append(other)
    return stopped


def trigger_yield_reason(task) -> str | None:
    """A trigger task's reason to leave its loop because a onetime task waits to run.

    Tasks marked ``enable_after_start`` (RU's "Start Game") are queued by every start,
    including the hotkey that resumes a pause; with the game up they do nothing, so a
    fight does not end for them: it would restart as a new fight (opening, Dark Star
    round and cooldown estimates reset). They run once the combat loop returns.
    """
    if not isinstance(task, TriggerTask):
        return None
    for onetime in task.executor.onetime_tasks:
        if getattr(onetime, "enable_after_start", False) is True:  # a Mock attribute is not
            continue
        if onetime.enabled and not onetime.running:
            return f"让位给一次性任务 {onetime.name}"
    return None


def install_task_preempt_patch():
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return

    from ok import og
    from ok.core.start_controller import StartController

    original_do_start = StartController._do_start

    @wraps(original_do_start)
    def do_start_replacing_previous_task(self, task=None, exit_after=False):
        executor = og.executor
        try:
            target = executor.onetime_tasks[task] if isinstance(task, int) else task
            if stopped := preempt_other_onetime_tasks(executor, target):
                names = ", ".join(t.name for t in stopped)
                logger.info(f"启动 {target.name}, 先停止之前的任务: {names}")
        except Exception as e:
            logger.error(f"停止之前的任务失败, 照常启动 {task}", e)
        return original_do_start(self, task, exit_after)

    StartController._do_start = do_start_replacing_previous_task
    _PATCH_INSTALLED = True
