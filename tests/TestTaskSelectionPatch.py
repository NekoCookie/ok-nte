"""[lw] 任务页重启后选中上次选的任务."""

import os
import tempfile
import unittest

from ok.util.config import Config

from src.lw import task_selection_patch as tsp


class FishCatchingTask:
    pass


class CityTycoonTask:
    pass


class _Page:
    """The parts of ok's TasksPage the patch touches: the first task wins unless one is kept."""

    state_name = "tasks_page"

    def __init__(self, tasks, store):
        self.tasks = tasks
        self.store = store
        self.selected_task = None
        self.rows = {}

    def collect_tasks(self):
        return self.tasks, []

    def select_task(self, task, scroll_to=True):
        self.selected_task = task

    def refresh_tasks(self):
        self.rows = {task: object() for task in self.tasks}
        selected = self.selected_task if self.selected_task in self.rows else None
        if selected is None and self.tasks:
            selected = self.tasks[0]
        self.select_task(selected)


class _Patched(_Page):
    select_task = tsp.wrap_select_task(_Page.select_task, store_of=lambda: _Patched.store)
    refresh_tasks = tsp.wrap_refresh_tasks(_Page.refresh_tasks, store_of=lambda: _Patched.store)


def _saved(name):
    return {tsp.STORE_KEY: {"tasks_page": name}}


class TestTaskSelectionPatch(unittest.TestCase):
    def setUp(self):
        self.fish, self.city = FishCatchingTask(), CityTycoonTask()

    def page(self, store, tasks=None):
        _Patched.store = store
        return _Patched(tasks or [self.fish, self.city], store)

    def test_restores_the_remembered_task(self):
        page = self.page(_saved("CityTycoonTask"))
        page.refresh_tasks()
        self.assertIs(page.selected_task, self.city)

    def test_picking_a_task_is_remembered(self):
        store = {}
        page = self.page(store)
        page.refresh_tasks()
        page.select_task(self.city)
        self.assertEqual(store[tsp.STORE_KEY], {"tasks_page": "CityTycoonTask"})
        restarted = self.page(store, [FishCatchingTask(), CityTycoonTask()])
        restarted.refresh_tasks()
        self.assertIsInstance(restarted.selected_task, CityTycoonTask)

    def test_missing_task_falls_back_to_the_first(self):
        page = self.page(_saved("GoneTask"))
        page.refresh_tasks()
        self.assertIs(page.selected_task, self.fish)

    def test_rebuild_keeps_the_current_selection(self):
        page = self.page(_saved("FishCatchingTask"))
        page.refresh_tasks()
        page.select_task(self.city)
        page.refresh_tasks()
        self.assertIs(page.selected_task, self.city)

    def test_survives_reloading_the_config_file(self):
        # ok's Config drops keys missing from its defaults on load; the selection must not be one.
        with tempfile.TemporaryDirectory() as folder:
            store = Config(tsp.STORE_NAME, {tsp.STORE_KEY: {}}, folder=folder)
            page = self.page(store)
            page.refresh_tasks()
            page.select_task(self.city)
            reloaded = Config(tsp.STORE_NAME, {tsp.STORE_KEY: {}}, folder=folder)
            self.assertTrue(os.path.exists(reloaded.config_file))
            restarted = self.page(reloaded, [FishCatchingTask(), CityTycoonTask()])
            restarted.refresh_tasks()
            self.assertIsInstance(restarted.selected_task, CityTycoonTask)


class AbyssTask:
    pass


class _RunPage:
    """TasksPage's run bookkeeping: _remember_run sees every task event."""

    def __init__(self, tasks):
        self.tasks = tasks

    def collect_tasks(self):
        return list(self.tasks), ["trigger"]

    def _remember_run(self, task):
        pass


class TestRecentFirst(unittest.TestCase):
    def setUp(self):
        self.fish, self.city, self.abyss = FishCatchingTask(), CityTycoonTask(), AbyssTask()
        self.store = {}

        def store_of():
            return self.store

        class Page(_RunPage):
            collect_tasks = tsp.wrap_collect_tasks(_RunPage.collect_tasks, store_of=store_of)
            _remember_run = tsp.wrap_remember_run(_RunPage._remember_run, store_of=store_of)

        self.page = Page([self.fish, self.city, self.abyss])
        self.page.onetime_tasks = self.page.tasks

    def started(self, task):
        task.running = True
        self.page._remember_run(task)
        task.running = False

    def test_last_started_tasks_come_first_and_the_rest_keep_their_order(self):
        self.started(self.abyss)
        self.started(self.city)
        self.started(self.abyss)

        onetime, triggers = self.page.collect_tasks()

        self.assertEqual(onetime, [self.abyss, self.city, self.fish])
        self.assertEqual(triggers, ["trigger"])
        self.assertEqual(self.store[tsp.RECENT_KEY], ["AbyssTask", "CityTycoonTask"])

    def test_events_of_tasks_not_running_change_nothing(self):
        self.page._remember_run(self.city)  # info update of an idle task
        self.assertEqual(self.page.collect_tasks()[0], [self.fish, self.city, self.abyss])

    def test_removed_tasks_in_the_history_are_ignored(self):
        self.store[tsp.RECENT_KEY] = ["GoneTask", "CityTycoonTask"]
        self.assertEqual(self.page.collect_tasks()[0], [self.city, self.fish, self.abyss])

    def test_history_survives_reloading_the_config_file(self):
        defaults = {tsp.STORE_KEY: {}, tsp.PAGE_KEY: "", tsp.RECENT_KEY: []}
        with tempfile.TemporaryDirectory() as folder:
            store = Config(tsp.STORE_NAME, defaults, folder=folder)
            tsp.remember_started(self.city, store)
            reloaded = Config(tsp.STORE_NAME, defaults, folder=folder)
            self.assertEqual(reloaded[tsp.RECENT_KEY], ["CityTycoonTask"])


class _Window:
    """ok's MainWindow: pages get a sidebar label, it always starts on the Tasks page."""

    def __init__(self, labels):
        self._pages = {}
        for label in labels:
            self.add_page(_Widget(f"page_{label}"), "icon", label)
        self.switch_to(self._pages["page_Tasks"])

    def add_page(self, widget, icon, text, section=None, bottom=False):
        self._pages[widget.objectName()] = widget
        return widget.objectName()

    def switch_to(self, widget):
        self.current = widget


class _Widget:
    def __init__(self, name):
        self.name = name

    def objectName(self):
        return self.name


class _Daily:
    """The daily page: rows appear on refresh, nothing is picked at start."""

    def __init__(self, ids):
        self.ids = ids
        self.rows = {}
        self.selected_task_id = None

    def refresh_tasks(self):
        self.rows = dict.fromkeys(self.ids)

    def select_task(self, task_id):
        self.selected_task_id = task_id if task_id in self.rows else None


class TestPageRestore(unittest.TestCase):
    LABELS = ["Tasks", "日常任务", "Log"]

    def classes(self, store):
        window = type("W", (_Window,), {})
        window.add_page = tsp.wrap_add_page(window.add_page)
        window.switch_to = tsp.wrap_switch_to(window.switch_to, lambda: store)
        window.__init__ = tsp.wrap_window_init(window.__init__, lambda: store)
        daily = type("D", (_Daily,), {})
        daily.select_task = tsp.wrap_daily_select(daily.select_task, lambda: store)
        daily.refresh_tasks = tsp.wrap_daily_refresh(daily.refresh_tasks, lambda: store)
        return window, daily

    def test_reopens_the_page_and_daily_item_shown_at_close(self):
        store = {tsp.STORE_KEY: {}, tsp.PAGE_KEY: ""}
        window_class, daily_class = self.classes(store)
        window = window_class(self.LABELS)
        self.assertEqual(window.current.objectName(), "page_Tasks")
        self.assertEqual(store[tsp.PAGE_KEY], "")  # the framework's start page is not a pick

        window.switch_to(window._pages["page_日常任务"])
        daily = daily_class(["coffee", "store_purchase"])
        daily.refresh_tasks()
        daily.select_task("store_purchase")

        restarted = window_class(self.LABELS)
        self.assertEqual(restarted.current.objectName(), "page_日常任务")
        daily = daily_class(["coffee", "store_purchase"])
        daily.refresh_tasks()
        self.assertEqual(daily.selected_task_id, "store_purchase")

    def test_unknown_page_or_item_keeps_the_defaults(self):
        store = {tsp.STORE_KEY: {tsp.DAILY_KEY: "gone"}, tsp.PAGE_KEY: "Removed"}
        window_class, daily_class = self.classes(store)
        self.assertEqual(window_class(self.LABELS).current.objectName(), "page_Tasks")
        daily = daily_class(["coffee"])
        daily.refresh_tasks()
        self.assertIsNone(daily.selected_task_id)


if __name__ == "__main__":
    unittest.main()
