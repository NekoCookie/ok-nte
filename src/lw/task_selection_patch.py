"""[lw] Reselect the last picked task when the tasks page is rebuilt or the app restarts.

ok-script 3 remembers the filter tab of the tasks page (``tasks_page.json``) but always
selects the first listed task, so after a restart the detail panel showed the first task of
the group instead of the one in use. The picked task's class name is kept per page in
``lw_task_selection.json`` and selected again when the list is built. It cannot share
``tasks_page.json``: Config drops keys missing from its defaults when loading. If that task
is gone, or the remembered filter hides it, the framework's own choice stays.

The same store keeps the sidebar page shown last (user 2026-12-19): ok-script 3 always opens
on the Tasks page, so closing on the daily page came back on an old task of the Tasks page.
The daily page also gets its picked item back (closing on 商店购买 opens on 商店购买).

One-time tasks started lately are listed first, most recent on top (user 2026-12-22); the
rest keep the configured order. The order is kept in the same store (``recent``) and applies
when the list is built (on start), so rows do not jump while the user is picking.
"""

from functools import wraps

STORE_NAME = "lw_task_selection"
STORE_KEY = "selected"  # {page state_name: task class name}
PAGE_KEY = "page"  # sidebar label of the page shown last
DAILY_KEY = "DailyRoutineTab"  # in STORE_KEY: the daily item id, "" for the routine itself
RECENT_KEY = "recent"  # one-time task class names, last started first
RECENT_LIMIT = 50
_store = None
_window_starting = False


def selection_store():
    global _store
    if _store is None:
        from ok.util.config import Config

        _store = Config(STORE_NAME, {STORE_KEY: {}, PAGE_KEY: "", RECENT_KEY: []})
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


def remember_started(task, store):
    recent = list(store.get(RECENT_KEY) or [])
    key = task_key(task)
    if recent[:1] == [key]:
        return
    store[RECENT_KEY] = [key, *(k for k in recent if k != key)][:RECENT_LIMIT]


def recent_first(tasks, recent):
    rank = {key: index for index, key in enumerate(recent or [])}
    return sorted(tasks, key=lambda task: rank.get(task_key(task), len(rank)))  # stable


def wrap_collect_tasks(original, store_of=selection_store):
    @wraps(original)
    def collect_tasks(self, *args, **kwargs):
        onetime, triggers = original(self, *args, **kwargs)
        return recent_first(onetime, store_of().get(RECENT_KEY)), triggers

    return collect_tasks


def wrap_remember_run(original, store_of=selection_store):
    @wraps(original)
    def remember_run(self, task, *args, **kwargs):
        result = original(self, task, *args, **kwargs)
        if task in self.onetime_tasks and getattr(task, "running", False):
            remember_started(task, store_of())
        return result

    return remember_run


def save_selected(key, value, store):
    selected = dict(store.get(STORE_KEY, {}))
    if selected.get(key) == value:
        return
    selected[key] = value
    store[STORE_KEY] = selected


def wrap_add_page(original):
    @wraps(original)
    def add_page(self, widget, icon, text, *args, **kwargs):
        key = original(self, widget, icon, text, *args, **kwargs)
        if getattr(self, "_lw_page_labels", None) is None:
            self._lw_page_labels = {}
        self._lw_page_labels[widget.objectName()] = text
        return key

    return add_page


def wrap_switch_to(original, store_of=selection_store):
    @wraps(original)
    def switch_to(self, widget):
        original(self, widget)
        label = (getattr(self, "_lw_page_labels", None) or {}).get(widget.objectName())
        if label and not _window_starting and store_of().get(PAGE_KEY) != label:
            store_of()[PAGE_KEY] = label

    return switch_to


def wrap_window_init(original, store_of=selection_store):
    @wraps(original)
    def __init__(self, *args, **kwargs):
        global _window_starting
        saved = store_of().get(PAGE_KEY)
        _window_starting = True  # the framework's own start page is not the user's pick
        try:
            original(self, *args, **kwargs)
        finally:
            _window_starting = False
        labels = (getattr(self, "_lw_page_labels", None) or {})
        key = next((key for key, label in labels.items() if saved and label == saved), None)
        page = self._pages.get(key) if key else None
        if page is not None:
            self.switch_to(page)

    return __init__


def wrap_daily_select(original, store_of=selection_store):
    @wraps(original)
    def select_task(self, task_id):
        original(self, task_id)
        if getattr(self, "_lw_daily_restored", False):
            save_selected(DAILY_KEY, self.selected_task_id or "", store_of())

    return select_task


def wrap_daily_refresh(original, store_of=selection_store):
    @wraps(original)
    def refresh_tasks(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        if self.rows and not getattr(self, "_lw_daily_restored", False):
            self._lw_daily_restored = True
            saved = store_of().get(STORE_KEY, {}).get(DAILY_KEY)
            if saved in self.rows and self.selected_task_id is None:
                self.select_task(saved)
        return result

    return refresh_tasks


def install_page_restore_patch():
    from ok.ui.qt import MainWindow as main_window_module

    from src.ui.DailyRoutineTab import DailyRoutineTab

    window = main_window_module.MainWindow
    if getattr(window.switch_to, "_lw_page_restore", False):
        return
    window.add_page = wrap_add_page(window.add_page)
    window.switch_to = wrap_switch_to(window.switch_to)
    window.switch_to._lw_page_restore = True
    window.__init__ = wrap_window_init(window.__init__)
    DailyRoutineTab.select_task = wrap_daily_select(DailyRoutineTab.select_task)
    DailyRoutineTab.refresh_tasks = wrap_daily_refresh(DailyRoutineTab.refresh_tasks)


def install_task_selection_patch():
    from ok.ui.qt.tasks import tasks_page

    page_class = tasks_page.TasksPage
    if getattr(page_class.select_task, "_lw_task_selection", False):
        return
    page_class.select_task = wrap_select_task(page_class.select_task)
    page_class.refresh_tasks = wrap_refresh_tasks(page_class.refresh_tasks)
    page_class.collect_tasks = wrap_collect_tasks(page_class.collect_tasks)
    page_class._remember_run = wrap_remember_run(page_class._remember_run)
    install_page_restore_patch()
