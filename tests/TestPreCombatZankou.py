import unittest
from types import SimpleNamespace

from ok import TaskDisabledException

from src.char.Zankou import Zankou
from src.lw.pre_combat_zankou import PreCombatZankouMixin


def _zankou(index):
    char = Zankou.__new__(Zankou)
    char.index = index
    char.is_dead = False
    char.is_current_char = False
    return char


def _mate(index):
    return SimpleNamespace(index=index, is_dead=False, is_current_char=False)


class FakeTask(PreCombatZankouMixin):
    def __init__(self, chars, current=0, *, marker_follows_key=True):
        self.chars = chars
        self.current = current
        self.marker_follows_key = marker_follows_key
        self._in_combat = False
        self.team_on_screen = True
        self.keys = []
        self.loads = 0
        self.logs = []
        self.loaded_team = chars

    def is_in_team(self):
        return self.team_on_screen

    def in_team(self):
        return self.team_on_screen, self.current, len(self.chars)

    def load_chars(self):
        self.loads += 1
        self.chars = self.loaded_team
        return bool(self.chars)

    def send_key(self, key, down_time=0.02):
        self.keys.append(key)
        if self.marker_follows_key:
            self.current = key - 1

    def wait_until(self, condition, time_out=0, raise_if_not_found=True):
        return condition()

    def log_info(self, message):
        self.logs.append(message)


class AnomalyTask(FakeTask):
    """Named like a fight task the task-start hook covers."""


class CakeGuardTask(FakeTask):
    """Named like a one-time task on the combat base that keeps its character."""


class TestPreCombatZankou(unittest.TestCase):
    def test_switches_to_zankou_and_marks_him_on_field(self):
        zankou = _zankou(2)
        task = FakeTask([_mate(0), _mate(1), zankou], current=0)

        self.assertTrue(task.lw_switch_to_zankou_before_combat("after the fight"))

        self.assertEqual(task.keys, [3])
        self.assertTrue(zankou.is_current_char)
        self.assertFalse(task.chars[0].is_current_char)
        self.assertEqual(task.loads, 0)  # the last fight's team

    def test_zankou_already_on_field_sends_nothing(self):
        task = FakeTask([_zankou(0), _mate(1)], current=0)

        self.assertTrue(task.lw_switch_to_zankou_before_combat("after the fight"))
        self.assertEqual(task.keys, [])

    def test_team_without_zankou_is_left_alone(self):
        task = FakeTask([_mate(0), _mate(1)], current=0)

        self.assertFalse(task.lw_switch_to_zankou_before_combat("after the fight"))
        self.assertEqual(task.keys, [])

    def test_dead_zankou_is_not_switched_to(self):
        zankou = _zankou(1)
        zankou.is_dead = True
        task = FakeTask([_mate(0), zankou], current=0)

        self.assertFalse(task.lw_switch_to_zankou_before_combat("after the fight"))
        self.assertEqual(task.keys, [])

    def test_nothing_happens_in_combat_or_off_the_team_screen(self):
        task = FakeTask([_mate(0), _zankou(1)], current=0)
        task._in_combat = True
        self.assertFalse(task.lw_switch_to_zankou_before_combat("after the fight"))
        task._in_combat = False
        task.team_on_screen = False
        self.assertFalse(task.lw_switch_to_zankou_before_combat("after the fight"))
        self.assertEqual(task.keys, [])

    def test_reload_reads_the_team_bar_first(self):
        task = FakeTask([], current=0)
        task.loaded_team = [_mate(0), _zankou(1)]

        self.assertTrue(task.lw_switch_to_zankou_before_combat("task start", reload_team=True))
        self.assertEqual(task.loads, 1)
        self.assertEqual(task.keys, [2])

    def test_unknown_team_is_loaded_even_without_reload(self):
        task = FakeTask([], current=0)
        task.loaded_team = [_mate(0), _zankou(1)]

        self.assertTrue(task.lw_switch_to_zankou_before_combat("after the fight"))
        self.assertEqual(task.loads, 1)

    def test_unconfirmed_switch_retries_once_then_gives_up(self):
        task = FakeTask([_mate(0), _zankou(1)], current=0, marker_follows_key=False)

        self.assertFalse(task.lw_switch_to_zankou_before_combat("after the fight"))
        self.assertEqual(task.keys, [2, 2])

    def test_errors_do_not_fail_the_task_but_a_stop_does(self):
        task = FakeTask([_mate(0), _zankou(1)], current=0)

        def broken():
            raise RuntimeError("no frame")

        task.is_in_team = broken
        self.assertFalse(task.lw_switch_to_zankou_before_combat("after the fight"))

        def stopped():
            raise TaskDisabledException()

        task.is_in_team = stopped
        with self.assertRaises(TaskDisabledException):
            task.lw_switch_to_zankou_before_combat("after the fight")

    def test_task_start_only_switches_in_fight_tasks(self):
        fight = AnomalyTask([_mate(0), _zankou(1)], current=0)
        self.assertTrue(fight.lw_switch_to_zankou_at_task_start())
        self.assertEqual(fight.keys, [2])
        self.assertEqual(fight.loads, 1)

        other = CakeGuardTask([_mate(0), _zankou(1)], current=0)
        self.assertFalse(other.lw_switch_to_zankou_at_task_start())
        self.assertEqual(other.keys, [])
        self.assertEqual(other.loads, 0)


if __name__ == "__main__":
    unittest.main()
