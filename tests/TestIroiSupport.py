"""[lw] Iroi support template: buff timing and the held shooting."""

import unittest
from types import SimpleNamespace
from unittest import mock

from src.char.Support import Support
from src.char.core.CharRegistry import char_registry
from src.lw.blackbird_sub_dps import BlackbirdSubDps, preferred_reaction_target
from src.lw.daffodill_sub_dps import DaffodillSubDps
from src.lw.iroi_support import IroiSupport
from src.lw.requiem_zankou_axis import _opening_iroi_skill
from src.lw.zankou_main_dps import ZankouMainDps


class _Clock:
    def __init__(self):
        self.now = 100.0


def _team(*mates):
    """Iroi with the given templates; nobody on field."""

    clock = _Clock()
    task = SimpleNamespace(
        chars=[],
        combat_session=object(),
        time_elapsed_accounting_for_freeze=lambda start: clock.now - start,
        lw_game_seconds_since=lambda start: clock.now - start,
        last_dodge_time=lambda: clock.dodge,
        mouse_down=mock.Mock(),
        mouse_up=mock.Mock(),
    )
    clock.dodge = 0.0
    team = SimpleNamespace(task=task, clock=clock)
    for cls in (*mates, IroiSupport):
        char = cls.__new__(cls)
        char.task = task
        char.index = len(task.chars)
        char.is_current_char = False
        char.is_dead = False
        char.logger = mock.Mock()
        char.stint_opens_dark_star = False
        char.is_cycle_full = lambda: False
        task.chars.append(char)
        setattr(team, cls.__name__, char)
    iroi = team.iroi = team.IroiSupport
    iroi._session, iroi._buff_at = None, None
    iroi._mouse_pressed = False
    iroi.now = lambda: clock.now
    iroi.sleep = lambda seconds: setattr(clock, "now", clock.now + seconds)
    iroi.lw_skills_disabled_for_test = lambda *_: False
    iroi.skill_available = lambda *_a, **_k: True
    iroi.ultimate_available = lambda *_a, **_k: True

    def press(self, *_a, **_k):
        self.last_skill_time = clock.now
        return True

    team.skill = mock.patch.object(Support, "click_skill", press, create=True)
    return team


ZANKOU_TEAM = (ZankouMainDps, DaffodillSubDps, BlackbirdSubDps)


class TestIroiSupport(unittest.TestCase):
    def setUp(self):
        self.team = _team(*ZANKOU_TEAM)
        self.iroi, self.clock = self.team.iroi, self.team.clock
        self.team.skill.start()
        self.addCleanup(self.team.skill.stop)
        self.ultimate = mock.patch.object(Support, "click_ultimate", return_value=True).start()
        self.addCleanup(mock.patch.stopall)

    def test_template_is_registered(self):
        entry = char_registry.get("builtin:iroi_support")
        self.assertIs(entry.char_cls, IroiSupport)
        self.assertEqual(entry.cn_name, "伊洛伊辅助")

    def test_a_visit_casts_the_skill_and_then_the_ultimate(self):
        start = self.clock.now
        self.iroi.perform_entry()
        self.ultimate.assert_called_once()
        self.assertGreater(self.iroi.buff_left(), 0.0)
        self.assertGreaterEqual(
            self.clock.now - start, IroiSupport.SKILL_TO_ULTIMATE + IroiSupport.SHOOTING_HOLD
        )

    def test_the_opening_turn_is_the_skill_alone(self):
        self.assertTrue(self.iroi.perform_opening_skill())
        self.ultimate.assert_not_called()

    def test_a_failed_skill_gives_no_buff(self):
        with mock.patch.object(Support, "click_skill", return_value=False, create=True):
            self.assertFalse(self.iroi.perform_opening_skill())
        self.assertEqual(self.iroi.buff_left(), 0.0)

    def test_a_new_combat_starts_without_the_buff(self):
        self.iroi.click_skill()
        self.team.task.combat_session = object()
        self.assertEqual(self.iroi.buff_left(), 0.0)

    def test_in_zankous_team_she_comes_back_when_the_buff_runs_out(self):
        self.assertTrue(self.iroi.lw_can_switch_in())
        self.iroi.click_skill()
        for after, allowed in ((12.0, False), (18.9, False), (19.1, True), (30.0, True)):
            with self.subTest(after=after):
                self.iroi._buff_at = self.clock.now - after
                self.assertIs(self.iroi.lw_can_switch_in(), allowed)

    def test_other_teams_keep_calling_her_whenever_a_skill_is_ready(self):
        for mates in ((), (ZankouMainDps, BlackbirdSubDps), (ZankouMainDps, DaffodillSubDps)):
            with self.subTest(mates=[cls.__name__ for cls in mates]):
                iroi = _team(*mates).iroi
                iroi.click_skill()
                self.assertTrue(iroi.lw_can_switch_in())

    def test_zankous_full_ring_goes_to_daffodill(self):
        zankou = self.team.ZankouMainDps
        self.assertIs(preferred_reaction_target(zankou), self.team.DaffodillSubDps)
        zankou.is_current_char = True
        self.assertTrue(self.iroi.lw_can_switch_in())
        zankou.is_cycle_full = lambda: True
        self.assertFalse(self.iroi.lw_can_switch_in())
        self.iroi.is_dead = True
        self.assertIsNone(preferred_reaction_target(zankou))

    def test_holds_until_the_shooting_is_on_its_way(self):
        start = self.clock.now
        self.iroi._mouse_pressed = True
        self.assertTrue(self.iroi.click_ultimate())
        self.assertAlmostEqual(self.clock.now - start, IroiSupport.SHOOTING_HOLD, delta=0.05)
        self.team.task.mouse_down.assert_not_called()
        self.team.task.mouse_up.assert_called_once_with()

    def test_leaves_at_once_when_a_dodge_ended_the_hold(self):
        start = self.clock.now
        sleep = self.iroi.sleep

        def dodge_at(seconds):
            sleep(seconds)
            if self.clock.now - start >= 0.3 and not self.clock.dodge:
                self.clock.dodge = self.clock.now

        self.iroi.sleep = dodge_at
        self.iroi._mouse_pressed = True
        self.assertTrue(self.iroi.click_ultimate())
        self.assertLess(self.clock.now - start, 0.4)
        self.team.task.mouse_down.assert_not_called()
        self.team.task.mouse_up.assert_called_once_with()

    def test_takes_the_hit_while_holding_unless_she_is_low(self):
        self.team.task.frame = object()
        with mock.patch("src.lw.iroi_support.low_health", return_value=False) as low:
            self.assertIsNone(self.iroi.lw_sound_dodge_block_reason())
            self.iroi._mouse_pressed = True
            self.assertTrue(self.iroi.lw_sound_dodge_block_reason())
            low.return_value = True
            self.assertIsNone(self.iroi.lw_sound_dodge_block_reason())
            low.return_value = False
            self.iroi.click_ultimate()
            self.assertIsNone(self.iroi.lw_sound_dodge_block_reason())

    def test_an_ultimate_that_did_not_go_is_not_held(self):
        start = self.clock.now
        self.ultimate.return_value = False
        self.assertFalse(self.iroi.click_ultimate())
        self.assertEqual(self.clock.now, start)


class TestOpeningSkill(unittest.TestCase):
    def setUp(self):
        self.team = _team(*ZANKOU_TEAM)
        self.current = self.team.DaffodillSubDps
        self.switches = []
        self.team.iroi.perform_opening_skill = mock.Mock(return_value=True)

    def run_opening(self, arrives=True):
        def switch(target, *, current_char, has_intro, **_kwargs):
            self.switches.append((current_char, target, has_intro))
            if arrives:
                self.current = target

        return _opening_iroi_skill(
            self.team.DaffodillSubDps, switch, lambda raise_exception=False: self.current
        )

    def test_she_buffs_between_daffodill_and_the_dark_star(self):
        self.assertIs(self.run_opening(), self.team.iroi)
        self.assertEqual(self.switches, [(self.team.DaffodillSubDps, self.team.iroi, False)])
        self.team.iroi.perform_opening_skill.assert_called_once_with()

    def test_nothing_changes_without_her_or_her_skill(self):
        self.team.iroi.skill_available = lambda: False
        self.assertIs(self.run_opening(), self.team.DaffodillSubDps)
        self.team.iroi.is_dead = True
        self.assertIs(self.run_opening(), self.team.DaffodillSubDps)
        self.assertEqual(self.switches, [])

    def test_a_failed_switch_ends_the_scripted_opening(self):
        self.assertIsNone(self.run_opening(arrives=False))
        self.team.iroi.perform_opening_skill.assert_not_called()


if __name__ == "__main__":
    unittest.main()
