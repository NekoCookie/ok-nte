"""[lw] Reselect the last picked task when the tasks page is rebuilt or the app restarts.

ok-script 3 remembers the filter tab of the tasks page (``tasks_page.json``) but always
selects the first listed task, so after a restart the detail panel showed the first task of
the group instead of the one in use. The picked task's class name is kept per page in
``lw_task_selection.json`` and selected again when the list is built. It cannot share
``tasks_page.json``: Config drops keys missing from its defaults when loading. If that task
is gone, or the remembered filter hides it, the framework's own choice stays.
"""

from functools import wraps

STORE_NAME = "lw_task_selection"
STORE_KEY = "selected"  # {page state_name: task class name}
_store = None


def selection_store():
    global _store
    if _store is None:
        from ok.util.config import Config

        _store = Config(STORE_NAME, {STORE_KEY: {}})
    return _store


def task_key(task) -> str:
    return type(task).__name__


def page_key(page) -> str:
    return getattr(page, "state_name", "tasks_page")


def find_task(tasks, key):
    if not key:
        return None
    return next((task for task in tasks if task_key(task) == key), None)


def saved_task_key(page, store):
    return store.get(STORE_KEY, {}).get(page_key(page))


def save_task_key(page, task, store):
    selected = dict(store.get(STORE_KEY, {}))
    if selected.get(page_key(page)) == task_key(task):
        return
    selected[page_key(page)] = task_key(task)
    store[STORE_KEY] = selected  # Config persists on top-level assignment only.


def wrap_select_task(original, store_of=selection_store):
    @wraps(original)
    def select_task(self, task, *args, **kwargs):
        original(self, task, *args, **kwargs)
        if task is not None:
            save_task_key(self, task, store_of())

    select_task._lw_task_selection = True
    return select_task


def wrap_refresh_tasks(original, store_of=selection_store):
    @wraps(original)
    def refresh_tasks(self, *args, **kwargs):
        if self.selected_task is None:
            onetime, triggers = self.collect_tasks()
            # The framework keeps selected_task when it is still listed after the rebuild.
            self.selected_task = find_task([*onetime, *triggers], saved_task_key(self, store_of()))
        return original(self, *args, **kwargs)

    return refresh_tasks


def install_task_selection_patch():
    from ok.ui.qt.tasks import tasks_page

    page_class = tasks_page.TasksPage
    if getattr(page_class.select_task, "_lw_task_selection", False):
        return
    page_class.select_task = wrap_select_task(page_class.select_task)
    page_class.refresh_tasks = wrap_refresh_tasks(page_class.refresh_tasks)
