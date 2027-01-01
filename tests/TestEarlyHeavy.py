import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import mock

from src.char.BaseChar import BaseChar
from src.combat.BaseCombatTask import BaseCombatTask
from src.lw import blackbird_coaxis, early_heavy
from src.lw.blackbird_sub_dps import BlackbirdSubDps
from src.lw.early_heavy import CONFIRM_LIMIT, HOLD_AFTER_KEY, EarlyHeavyMixin, early_heavy_wanted
from src.lw.iroi_support import IroiSupport
from src.lw.requiem_zankou_axis import run_coaxis_heavy_until_sound_dodge
from src.lw.zankou_main_dps import ZankouMainDps

FRAME = 0.016
KEY_DOWN = 0.05


class FakeClock:
    UNSET = 0.0

    def __init__(self):
        self.time = 100.0

    def now(self):
        return self.time


class FakeTask(EarlyHeavyMixin):
    """The inputs and reads of one switch; the target shows ``lands_after`` its first key."""

    def __init__(self, lands_after=0.42, frame=FRAME):
        self.clock = FakeClock()
        self.frame = frame
        self.lands_after = lands_after
        self.key_at = None
        self.events = []
        self.skip = SimpleNamespace(check_combat=False)
        self.on_sleep = None
        self.combat_planner = mock.MagicMock()
        self.scene = mock.MagicMock()

    def __getattr__(self, name):  # everything the switch loop reads that does not matter here
        if name.startswith("__"):
            raise AttributeError(name)
        value = mock.MagicMock(name=name)
        self.__dict__[name] = value
        return value

    def skip_sleep_checks(self):
        return nullcontext(self.skip)

    def next_frame(self):
        self.clock.time += self.frame
        return object()

    def last_dodge_time(self):
        return 0.0

    def lw_switch_begin(self, current_char, switch_to):
        self.lw_early_heavy_arm(current_char, switch_to)

    def is_in_team(self, frame=None):
        return True

    def lw_switch_attack_interval(self, current_char, switch_to):
        return None

    def _switch_detection_reason(self, switch_to, frame, *_args):
        landed = self.key_at is not None and self.clock.time - self.key_at >= self.lands_after
        return ("marker" if landed else None), 0.0

    def _set_current_char(self, current_char, switch_to, has_intro):
        switch_to.is_current_char = True

    def send_key(self, *_args, **_kwargs):
        if self.key_at is None:
            self.key_at = self.clock.time
        self.clock.time += KEY_DOWN

    def sleep(self, duration):
        self.clock.time += duration
        if self.on_sleep is not None:
            self.on_sleep()

    def mouse_down(self):
        self.events.append(("down", self.clock.time))

    def mouse_up(self):
        self.events.append(("up", self.clock.time))

    def names(self):
        return [name for name, _ in self.events]


def zankou_on(task):
    char = SimpleNamespace(
        task=task, index=0, ufn_name="zankou", has_intro=False, is_current_char=False,
        now=lambda: task.clock.now(), sleep=lambda duration: task.sleep(duration),
        logger=mock.MagicMock(),
    )
    return char


class TestEarlyHeavySwitch(unittest.TestCase):
    def switch(self, task, wanted=True, axis_ended=None, **kwargs):
        zankou = zankou_on(task)
        if axis_ended is not None:
            zankou.lw_axis_played = (task.clock.time - axis_ended, 0.0)
            zankou.lw_entry_started_at = zankou.lw_axis_played[0] - 1.0
        blackbird = SimpleNamespace(
            ufn_name="blackbird", index=1, is_cycle_full=lambda: False, has_intro=False
        )
        decision = SimpleNamespace(target=zankou, has_intro=False, reason="field time")
        with mock.patch.object(early_heavy, "early_heavy_wanted", return_value=wanted):
            BaseCombatTask._switch_to_char(
                task, decision, current_char=blackbird, **kwargs
            )
        return zankou

    def test_the_heavy_is_held_before_the_switch_shows_and_keeps_its_length(self):
        task = FakeTask(lands_after=0.42)
        zankou = self.switch(task)
        self.assertEqual(task.names(), ["down"])
        held_at = task.events[0][1]
        self.assertAlmostEqual(held_at - task.key_at, HOLD_AFTER_KEY, delta=0.03)
        self.assertLess(held_at - task.key_at, 0.4)  # later it follows one more normal

        dodged, _, _ = run_coaxis_heavy_until_sound_dodge(zankou, 0.86, 0.0)

        self.assertFalse(dodged)
        self.assertEqual(task.names(), ["down", "up"])  # one hold, not a second press
        self.assertAlmostEqual(task.events[1][1] - held_at, 0.86, delta=0.02)

    def test_no_hold_in_the_tail_of_his_last_stint(self):
        # Live 2027-01-01 18:55:28: a hold begun in it gave normals, no heavy.
        for axis_ended, names in ((1.0, []), (2.5, ["down"])):
            with self.subTest(axis_ended=axis_ended):
                task = FakeTask(lands_after=0.42)
                self.switch(task, axis_ended=axis_ended)
                self.assertEqual(task.names(), names)

    def test_slow_switch_rounds_do_not_push_the_hold_past_the_limit(self):
        # Battle reports 2026-12-26: from 0.39s on 7 of 53 holds became normals, before 0.38s
        # none of 324; a round of 0.12-0.16s used to run past the point.
        for frame in (0.016, 0.03, 0.05, 0.07, 0.09, 0.11):
            with self.subTest(frame=frame):
                task = FakeTask(lands_after=0.6, frame=frame)
                self.switch(task)
                self.assertEqual(task.names(), ["down"])
                self.assertLessEqual(task.events[0][1] - task.key_at, 0.38)

    def test_a_switch_that_shows_late_keeps_the_heavy_already_playing(self):
        # Live 11:41:59: he was on field and mid-heavy, the switch showed 0.80s after the key.
        for lands_after in (0.7, 0.8, 0.98):
            with self.subTest(lands_after=lands_after):
                task = FakeTask(lands_after=lands_after)
                zankou = self.switch(task)
                self.assertEqual(task.names(), ["down"])
                held_at = task.events[0][1]
                run_coaxis_heavy_until_sound_dodge(zankou, 0.8, 0.0)
                self.assertEqual(task.names(), ["down", "up"])
                self.assertAlmostEqual(task.events[1][1] - held_at, 0.8, delta=0.02)

    def test_a_switch_that_shows_first_leaves_the_hold_to_the_axis(self):
        task = FakeTask(lands_after=0.1)
        zankou = self.switch(task)
        self.assertEqual(task.events, [])
        started = task.clock.time
        run_coaxis_heavy_until_sound_dodge(zankou, 0.86, 0.0)
        self.assertEqual(task.names(), ["down", "up"])
        self.assertAlmostEqual(task.events[1][1] - started, 0.86, delta=0.02)

    def test_a_slow_switch_lets_go_once_and_the_axis_holds_again(self):
        task = FakeTask(lands_after=1.4)
        zankou = self.switch(task)
        self.assertEqual(task.names(), ["down", "up"])
        self.assertAlmostEqual(task.events[1][1] - task.key_at, CONFIRM_LIMIT, delta=0.1)
        run_coaxis_heavy_until_sound_dodge(zankou, 0.86, 0.0)
        self.assertEqual(task.names(), ["down", "up", "down", "up"])

    def test_a_switch_that_ends_in_an_error_is_released_by_the_next_turn(self):
        task = FakeTask(lands_after=9.0)

        def fail():
            if task.names() == ["down"]:
                raise RuntimeError("left combat")

        task.on_sleep = fail
        with self.assertRaises(RuntimeError):
            self.switch(task)
        task.lw_early_heavy_settle(object())  # Blackbird is still on field
        self.assertEqual(task.names(), ["down", "up"])

    def test_his_own_turn_keeps_the_hold(self):
        task = FakeTask()
        zankou = self.switch(task)
        task.lw_early_heavy_settle(zankou)
        self.assertEqual(task.names(), ["down"])

    def test_the_end_of_the_combat_loop_releases_the_hold(self):
        task = FakeTask()
        task.in_combat = mock.Mock(side_effect=[True, RuntimeError("stopped")])
        task._lw_early_heavy = early_heavy._EarlyHeavy(zankou_on(task), 100.0)
        with self.assertRaises(RuntimeError):
            BaseCombatTask.lw_combat_run(task)
        self.assertEqual(task.names(), ["up"])

    def test_a_dodge_during_the_switch_releases_and_does_not_hold_again(self):
        task = FakeTask(lands_after=0.6)

        def dodge():
            if task.names() == ["down"]:
                BaseCombatTask.prepare_current_char_for_sound_dodge(task)

        task.on_sleep = dodge
        self.switch(task)
        self.assertEqual(task.names(), ["down", "up"])
        self.assertFalse(task.lw_early_heavy_held())

    def test_other_switches_get_no_hold(self):
        task = FakeTask()
        self.switch(task, wanted=False)
        self.assertEqual(task.events, [])

    def test_no_attack_click_ends_the_hold(self):
        task = FakeTask()
        self.switch(task)
        interval = BaseCombatTask.lw_switch_attack_interval(
            task, SimpleNamespace(q1_switch_out_pending=True), SimpleNamespace()
        )
        self.assertIsNone(interval)

    def test_his_ultimate_or_leaving_releases_the_hold(self):
        for action, base in (("click_ultimate", "click_ultimate"),
                             ("switch_next_char", "switch_next_char")):
            with self.subTest(action):
                task = FakeTask()
                state_char = ZankouMainDps.__new__(ZankouMainDps)
                state_char.task = task
                state_char.is_current_char = False
                task._lw_early_heavy = early_heavy._EarlyHeavy(state_char, 100.0)
                with mock.patch.object(BaseChar, base):
                    getattr(state_char, action)()
                self.assertEqual(task.names(), ["up"])


class TestEarlyHeavyWanted(unittest.TestCase):
    def wanted(self, stage, *, has_intro=False, ultimate=False, opening=False, partner=True,
               source=BlackbirdSubDps, target=ZankouMainDps, scripted=False):
        blackbird = source.__new__(source)
        blackbird.witch_axis_stage = stage
        zankou = target.__new__(target)
        zankou.ultimate_available = lambda: ultimate
        zankou.leaves_to_opening_q1 = lambda: opening
        zankou.has_intro = has_intro
        zankou.task = SimpleNamespace(chars=[], _lw_scripted_opening_switch=scripted)
        with mock.patch(
            "src.lw.requiem_zankou_axis.coordinated_axis_partner",
            return_value=blackbird if partner else None,
        ):
            return early_heavy_wanted(blackbird, zankou)

    def test_blackbird_leaving_with_her_string_queued(self):
        self.assertTrue(self.wanted(blackbird_coaxis.STAGE_SECOND))
        self.assertTrue(self.wanted(blackbird_coaxis.STAGE_SECOND, ultimate=True))  # reserved
        self.assertTrue(self.wanted(blackbird_coaxis.STAGE_A3_QUEUED))

    def test_anything_before_his_heavy_waits_for_the_switch(self):
        self.assertFalse(self.wanted(blackbird_coaxis.STAGE_A3_QUEUED, ultimate=True))
        self.assertFalse(self.wanted(blackbird_coaxis.STAGE_SECOND, has_intro=True))
        self.assertFalse(self.wanted(blackbird_coaxis.STAGE_SECOND, opening=True))
        self.assertFalse(self.wanted(blackbird_coaxis.STAGE_SECOND, partner=False))
        self.assertFalse(self.wanted(None, ultimate=True))

    def test_a_broken_string_or_no_witch_form_needs_it_too(self):
        # Live 2026-12-26 21:04:07 (after a dodge) and 21:05:00 (no Witch form): the clicks of
        # the switch became A1 A2 before the heavy and his tail was lost.
        self.assertTrue(self.wanted(blackbird_coaxis.STAGE_FIRST))
        self.assertTrue(self.wanted(None))

    def test_from_any_mate_but_only_to_zankou(self):
        # Live 2027-01-01 19:06:30: from Iroi the clicks of a slow switch became A1 A2, no heavy.
        self.assertFalse(self.wanted(blackbird_coaxis.STAGE_SECOND, target=BlackbirdSubDps))
        self.assertTrue(self.wanted(None, source=IroiSupport))
        self.assertFalse(self.wanted(None, source=IroiSupport, ultimate=True))

    def test_a_scripted_opening_may_want_his_gold_e_first(self):
        self.assertFalse(self.wanted(None, source=IroiSupport, scripted=True))
        self.assertTrue(self.wanted(None, scripted=True))  # from Blackbird as before


if __name__ == "__main__":
    unittest.main()
