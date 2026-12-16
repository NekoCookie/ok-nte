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


if __name__ == "__main__":
    unittest.main()
