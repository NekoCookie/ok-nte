"""[lw] 点停止必须停下来: 战斗里的闪避不吞停止信号, 别处吞了也会重发 (用户 2026-12-28)。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import TaskDisabledException
from ok.task.TaskExecutor import TaskExecutor

from src.lw import stop_signal
from src.lw.stop_signal import RESEND_AFTER, StopSignal, wrap_check_enabled
from src.sound_trigger.DodgeCounterTrigger import DodgeCounterTrigger
from src.sound_trigger.SoundCombatContext import SoundCombatContext

ORIGINAL = getattr(TaskExecutor.check_enabled, "__wrapped__", TaskExecutor.check_enabled)


def stop(*_args):
    raise TaskDisabledException()


class TestResend(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.enterContext(
            patch.object(stop_signal, "clock", SimpleNamespace(now=lambda: self.now))
        )
        self.signal = StopSignal()
        self.task = SimpleNamespace(_enabled=True, running=True)
        self.on_executor = True
        self.executor = SimpleNamespace(
            current_task=self.task,
            current_job=None,
            _exclusive_owner=None,
            blocked_by_pause=lambda: False,
            is_executor_thread=lambda: self.on_executor,
        )
        self.check = wrap_check_enabled(ORIGINAL, self.signal)

    def stop_and_swallow(self):
        self.task._enabled = False
        with self.assertRaises(TaskDisabledException):
            self.check(self.executor)

    def test_running_task_is_left_alone(self):
        self.check(self.executor)

    def test_exit_steps_run_undisturbed_then_the_stop_is_sent_again(self):
        self.stop_and_swallow()
        self.now += RESEND_AFTER - 1
        self.check(self.executor)
        self.now += 1
        with self.assertRaises(TaskDisabledException):
            self.check(self.executor)

    def test_second_press_stops_at_once(self):
        self.stop_and_swallow()
        self.check(self.executor)
        self.signal.stop_pressed(self.task)
        with self.assertRaises(TaskDisabledException):
            self.check(self.executor)

    def test_stop_raised_in_a_helper_thread_still_reaches_the_task(self):
        self.on_executor = False
        self.stop_and_swallow()
        self.on_executor = True
        with self.assertRaises(TaskDisabledException):
            self.check(self.executor)

    def test_ended_or_restarted_task_is_not_stopped_again(self):
        for state in ({"running": False}, {"_enabled": True}):
            with self.subTest(state=state):
                self.task._enabled, self.task.running = True, True
                self.executor.current_task = self.task
                self.stop_and_swallow()
                vars(self.task).update(state)
                self.signal.stop_pressed(self.task)
                self.check(self.executor)


class TestSoundActionsPassTheStopOn(unittest.TestCase):
    def test_dodge_and_counter(self):
        trigger = DodgeCounterTrigger(SimpleNamespace(), stop, stop)
        with self.assertRaises(TaskDisabledException):
            trigger.execute_dodge()
        with self.assertRaises(TaskDisabledException):
            trigger.execute_counter_attack()
        self.assertFalse(trigger._is_executing)

    def test_sound_context_releases_the_fight_and_passes_it_on(self):
        for action in ("dodge", "counter"):
            with self.subTest(action=action):
                context = object.__new__(SoundCombatContext)
                context.__init__()
                task = SimpleNamespace(executor=SimpleNamespace(paused=False))
                context._trigger = DodgeCounterTrigger(task, stop, stop)
                context._pending_action = action
                context._can_sound_trigger = lambda _task: True
                context.exit_priority = Mock()
                with self.assertRaises(TaskDisabledException):
                    context.execute_pending_action()
                context.exit_priority.assert_called_once()


if __name__ == "__main__":
    unittest.main()
