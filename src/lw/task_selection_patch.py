"""[lw] Reselect the last picked task when the tasks page is rebuilt or the app restarts.

ok-script 3 remembers the filter tab of the tasks page (``tasks_page.json``) but always
selects the first listed task, so after a restart the detail panel showed the first task of
the group instead of the one in use. The picked task's class name is kept in the same state
file and selected again when the list is built. If that task is gone, or the remembered
filter hides it, the framework's own choice stays.
"""

from functools import wraps

STATE_KEY = "task"


def task_key(task) -> str:
    return type(task).__name__


def find_task(tasks, key):
    if not key:
        return None
    return next((task for task in tasks if task_key(task) == key), None)


def wrap_select_task(original):
    @wraps(original)
    def select_task(self, task, *args, **kwargs):
        original(self, task, *args, **kwargs)
        if task is not None and self.state.get(STATE_KEY) != task_key(task):
            self.state[STATE_KEY] = task_key(task)

    select_task._lw_task_selection = True
    return select_task


def wrap_refresh_tasks(original):
    @wraps(original)
    def refresh_tasks(self, *args, **kwargs):
        if self.selected_task is None:
            onetime, triggers = self.collect_tasks()
            # The framework keeps selected_task when it is still listed after the rebuild.
            self.selected_task = find_task([*onetime, *triggers], self.state.get(STATE_KEY))
        return original(self, *args, **kwargs)

    return refresh_tasks


def install_task_selection_patch():
    from ok.ui.qt.tasks import tasks_page

    page_class = tasks_page.TasksPage
    if getattr(page_class.select_task, "_lw_task_selection", False):
        return
    page_class.select_task = wrap_select_task(page_class.select_task)
    page_class.refresh_tasks = wrap_refresh_tasks(page_class.refresh_tasks)
