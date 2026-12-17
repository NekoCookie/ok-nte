import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from ok import TriggerTask

from src.lw.task_preempt import preempt_other_onetime_tasks, trigger_yield_reason


def _onetime(name, enabled=False, running=False, paused=False):
    task = SimpleNamespace(name=name, enabled=enabled, running=running, paused=paused)
    task.disable = Mock(side_effect=lambda: setattr(task, "enabled", False))
    return task


def _executor(onetime_tasks, current=None):
    executor = SimpleNamespace(onetime_tasks=onetime_tasks, current_task=current)
    executor.stop_current_task = Mock()
    return executor


class TestTaskPreempt(unittest.TestCase):
    def test_starting_a_task_stops_the_running_one(self):
        dsd = _onetime("999", enabled=True, running=True)
        daily = _onetime("日常")
        executor = _executor([dsd, daily], current=dsd)

        self.assertEqual(preempt_other_onetime_tasks(executor, daily), [dsd])
        executor.stop_current_task.assert_called_once()

    def test_queued_tasks_are_dropped_so_the_new_task_runs_next(self):
        queued = _onetime("钓鱼", enabled=True)
        daily = _onetime("日常")
        executor = _executor([queued, daily])

        self.assertEqual(preempt_other_onetime_tasks(executor, daily), [queued])
        queued.disable.assert_called_once()
        executor.stop_current_task.assert_not_called()

    def test_resuming_a_paused_task_stops_nothing(self):
        paused = _onetime("999", enabled=True, running=True, paused=True)
        executor = _executor([paused], current=paused)

        self.assertEqual(preempt_other_onetime_tasks(executor, paused), [])
        executor.stop_current_task.assert_not_called()

    def test_running_trigger_task_is_left_enabled(self):
        trigger = Mock(spec=TriggerTask)
        daily = _onetime("日常")
        executor = _executor([daily], current=trigger)

        self.assertEqual(preempt_other_onetime_tasks(executor, daily), [])
        executor.stop_current_task.assert_not_called()
        trigger.disable.assert_not_called()

    def test_start_without_a_task_stops_nothing(self):
        dsd = _onetime("999", enabled=True, running=True)
        executor = _executor([dsd], current=dsd)

        self.assertEqual(preempt_other_onetime_tasks(executor, None), [])
        executor.stop_current_task.assert_not_called()

    def test_trigger_combat_yields_only_while_a_onetime_task_waits(self):
        daily = _onetime("日常")
        trigger = Mock(spec=TriggerTask)
        trigger.executor = _executor([daily])

        self.assertIsNone(trigger_yield_reason(trigger))
        daily.enabled = True
        self.assertIn("日常", trigger_yield_reason(trigger))

    def test_trigger_combat_does_not_yield_to_the_start_game_helper(self):
        # Resuming a pause with the start hotkey queues "Start Game"; the fight goes on.
        launcher = _onetime("Start Game", enabled=True)
        launcher.enable_after_start = True
        trigger = Mock(spec=TriggerTask)
        trigger.executor = _executor([launcher])

        self.assertIsNone(trigger_yield_reason(trigger))

        daily = _onetime("日常", enabled=True)
        trigger.executor = _executor([launcher, daily])
        self.assertIn("日常", trigger_yield_reason(trigger))

    def test_onetime_combat_never_yields(self):
        task = _onetime("999", enabled=True, running=True)
        task.executor = _executor([_onetime("日常", enabled=True)])

        self.assertIsNone(trigger_yield_reason(task))


if __name__ == "__main__":
    unittest.main()
