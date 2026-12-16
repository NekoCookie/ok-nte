"""[lw] 任务页重启后选中上次选的任务."""

import unittest

from src.lw.task_selection_patch import STATE_KEY, wrap_refresh_tasks, wrap_select_task


class FishCatchingTask:
    pass


class CityTycoonTask:
    pass


class _Page:
    """The parts of ok's TasksPage the patch touches: the first task wins unless one is kept."""

    def __init__(self, tasks, state):
        self.tasks = tasks
        self.state = state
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
    select_task = wrap_select_task(_Page.select_task)
    refresh_tasks = wrap_refresh_tasks(_Page.refresh_tasks)


class TestTaskSelectionPatch(unittest.TestCase):
    def setUp(self):
        self.fish, self.city = FishCatchingTask(), CityTycoonTask()

    def test_restores_the_remembered_task(self):
        page = _Patched([self.fish, self.city], {STATE_KEY: "CityTycoonTask"})
        page.refresh_tasks()
        self.assertIs(page.selected_task, self.city)

    def test_picking_a_task_is_remembered(self):
        state = {}
        page = _Patched([self.fish, self.city], state)
        page.refresh_tasks()
        page.select_task(self.city)
        self.assertEqual(state[STATE_KEY], "CityTycoonTask")
        restarted = _Patched([FishCatchingTask(), CityTycoonTask()], state)
        restarted.refresh_tasks()
        self.assertIsInstance(restarted.selected_task, CityTycoonTask)

    def test_missing_task_falls_back_to_the_first(self):
        page = _Patched([self.fish, self.city], {STATE_KEY: "GoneTask"})
        page.refresh_tasks()
        self.assertIs(page.selected_task, self.fish)

    def test_rebuild_keeps_the_current_selection(self):
        state = {STATE_KEY: "FishCatchingTask"}
        page = _Patched([self.fish, self.city], state)
        page.refresh_tasks()
        page.select_task(self.city)
        page.refresh_tasks()
        self.assertIs(page.selected_task, self.city)


if __name__ == "__main__":
    unittest.main()
