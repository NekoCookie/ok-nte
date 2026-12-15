from contextlib import contextmanager
import unittest
from types import SimpleNamespace

from src.Labels import Labels
from src.char.Zankou import Zankou
from src.combat.BaseCombatTask import SleepCheckSkip
from src.combat.planner import Planner
from tests.lw_planner_context import bind_plan  # [lw] bind the context like a planner cycle


class _SkillProbe:
    def __init__(self, feature, clock):
        self.feature = feature
        self.seen = []
        self.mouse_events = []
        self._clock = clock

    def find_one(self, feature):
        self.seen.append(feature)
        return feature == self.feature

    def mouse_down(self):
        self.mouse_events.append("down")
        self._clock[0] = 11.0

    def mouse_up(self):
        self.mouse_events.append("up")

    @contextmanager
    def skip_sleep_checks(self):
        yield SleepCheckSkip()


class _ListClock:
    """RU's clock API over the test's clock list."""

    def __init__(self, clock):
        self._clock = clock

    def now(self):
        return self._clock[0]

    def timer(self, timeout, precise=False):
        start = self._clock[0]
        return SimpleNamespace(expired=lambda: self._clock[0] - start >= timeout)


def _make_char(feature):
    char = object.__new__(Zankou)
    clock = [0.0]
    char.task = _SkillProbe(feature, clock)
    sleeps = []
    skill_clicks = []

    char.now = lambda: clock[0]
    char.clock = _ListClock(clock)

    def sleep(duration):
        sleeps.append(duration)
        clock[0] += duration

    char.sleep = sleep
    # RU attacks through the combo waits (1s gold, 2s purple) instead of a plain sleep.
    char.continues_normal_attack = sleep
    char.click_skill = lambda: skill_clicks.append(True) or True
    char.find_ult_purple = lambda: False
    return char, sleeps, skill_clicks


class TestZankou(unittest.TestCase):
    def test_gold_skill_charges_heavy_and_always_releases_the_mouse(self):
        char, sleeps, skill_clicks = _make_char(Labels.zankou_skill_gold)

        result = char.perform_skill_combo()

        self.assertTrue(result)
        self.assertEqual(skill_clicks, [True])
        self.assertEqual(char.task.mouse_events, ["down", "up"])
        self.assertIn(0.1, sleeps)
        self.assertNotIn(2, sleeps)

    def test_purple_skill_waits_two_seconds_and_finishes_combo(self):
        char, sleeps, skill_clicks = _make_char(Labels.zankou_skill_purple)

        result = char.perform_skill_combo()

        self.assertTrue(result)
        self.assertEqual(skill_clicks, [True])
        self.assertEqual(sleeps, [2])
        self.assertEqual(char.task.mouse_events, [])

    def test_plan_uses_current_combo_action_name_and_main_dps_role(self):
        char = object.__new__(Zankou)
        char.index = 0  # RU registers bound methods of a team member

        plan = bind_plan(char, None)

        self.assertEqual(plan.actions[0].name, "zankou_skill_combo")
        self.assertEqual(char.describe_role().role, Planner.Role.MAIN_DPS)
        self.assertEqual(char.describe_role().field_preference, Planner.FieldPreference.MAIN_DPS)


if __name__ == "__main__":
    unittest.main()
