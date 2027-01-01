import unittest
from types import SimpleNamespace
from unittest import mock

from src.char.BaseChar import BaseChar, _AvailableActionResult
from src.combat.BaseCombatTask import BaseCombatTask
from src.lw import game_clock
from src.lw.blackbird_sub_dps import BlackbirdSubDps
from src.lw.combat_templates import BuffSupport, SakiriBuffSupport
from src.lw.game_clock import GameClock
from src.lw.iroi_support import IroiSupport
from src.lw.zankou_main_dps import ZankouMainDps


def at(now):
    return mock.patch("src.utils.clock.now", return_value=now)


class TestGameClock(unittest.TestCase):
    def test_a_stop_is_taken_off_wherever_start_and_now_lie(self):
        game = GameClock()
        game.add_stop(100.0, 4.0)
        for start, now, passed in (
            (90.0, 99.0, 9.0),
            (90.0, 102.0, 10.0),  # still stopped
            (90.0, 110.0, 16.0),
            (101.0, 110.0, 6.0),  # the number was read inside the stop
            (105.0, 110.0, 5.0),
        ):
            with self.subTest(start=start, now=now), at(now):
                self.assertAlmostEqual(game.since(start), passed)

    def test_stops_do_not_count_twice(self):
        game = GameClock()
        game.add_stop(100.0, 4.0)
        game.add_stop(103.0, 4.0)
        with at(110.0):
            self.assertAlmostEqual(game.since(100.0), 3.0)
            self.assertEqual(game.since(-1.0), 10000)


class TestStopLengths(unittest.TestCase):
    def test_zankou_has_three(self):
        zankou = ZankouMainDps.__new__(ZankouMainDps)
        for seen_at, measured, stop in (
            (-1.0, 4.95, game_clock.ZANKOU_STOP),
            (95.2, 5.12, game_clock.ZANKOU_SECOND_STOP),
            (-1.0, 4.45, game_clock.ZANKOU_LAST_STOP),
            (70.0, 4.95, game_clock.ZANKOU_STOP),  # an earlier pair's
        ):
            zankou._second_ultimate_seen_at = seen_at
            with self.subTest(stop=stop), at(100.0):
                self.assertEqual(zankou.lw_ultimate_stop(measured), stop)

    def test_a_q_that_never_went_out_stops_nothing(self):
        sakiri = SakiriBuffSupport.__new__(SakiriBuffSupport)
        for measured, passed in ((1.11, 10.0), (3.62, 10.0 - game_clock.SAKIRI_STOP)):
            game = GameClock()
            sakiri.task = SimpleNamespace(lw_game_clock=lambda game=game: game)
            sakiri.lw_note_ultimate_stop(100.0, measured)
            with self.subTest(measured=measured), at(110.0):
                self.assertAlmostEqual(game.since(100.0), passed)

    def test_blackbird_has_one_for_each_q(self):
        blackbird = BlackbirdSubDps.__new__(BlackbirdSubDps)
        blackbird.in_ult = True
        self.assertEqual(blackbird.lw_ultimate_stop(2.5), game_clock.BLACKBIRD_Q2_STOP)
        self.assertIsNone(blackbird.lw_skill_cooldown_hint())
        blackbird.in_ult = False
        self.assertEqual(blackbird.lw_ultimate_stop(6.0), game_clock.BLACKBIRD_Q1_STOP)
        self.assertEqual(blackbird.lw_skill_cooldown_hint(), 16.0)

    def test_others_on_the_buff_template_keep_the_measured_one(self):
        support = BuffSupport.__new__(BuffSupport)
        self.assertEqual(support.lw_ultimate_stop(4.36), game_clock.HANIEL_STOP)
        self.assertAlmostEqual(support.lw_ultimate_stop(6.0), 5.9)
        sakiri = SakiriBuffSupport.__new__(SakiriBuffSupport)
        self.assertEqual(sakiri.lw_ultimate_stop(3.62), game_clock.SAKIRI_STOP)


class TestSkillCooldownStarts(unittest.TestCase):
    """One place for every character's E; the number on screen can come after she left."""

    def _cast(self, cls, *, number=None, lit=0, sent=True):
        char = cls.__new__(cls)
        char.index = 2
        char.settle_skill_after_cast = mock.Mock()
        char.task = SimpleNamespace(
            skill_ocr_raw=lambda _index: number,
            box_highlighted=lambda _name: lit,
            note_skill_on_cd=mock.Mock(),
        )
        result = _AvailableActionResult(sent=sent, action_time=100.0)
        char.lw_after_skill_action(result, sent, False, 0.05)
        return char.task.note_skill_on_cd

    def test_without_a_number_it_runs_from_the_cast(self):
        self._cast(IroiSupport).assert_called_once_with(2, cd=12.0)
        self._cast(BuffSupport).assert_called_once_with(2, cd=16.0)

    def test_a_number_a_lit_icon_or_no_press_leave_it_alone(self):
        for case in ({"number": 11.9}, {"lit": 1}, {"sent": False}):
            with self.subTest(case):
                self._cast(IroiSupport, **case).assert_not_called()

    def test_an_unknown_cooldown_is_not_made_up(self):
        self._cast(BaseChar).assert_not_called()


class TestUltimateWithoutEnergy(unittest.TestCase):
    def test_a_number_just_gone_is_no_ready_q_when_the_portrait_was_empty(self):
        for confidence, read_at, empty in (
            (0.0, 99.9, True),
            (0.25, 99.9, True),
            (0.45, 99.9, False),  # full, only cooling
            (0.0, 99.0, False),  # the number is long gone: the icon itself counts
        ):
            task = BaseCombatTask.__new__(BaseCombatTask)
            task.cds = {1: {"ultimate_reads": ((0.1, read_at),)}}
            with self.subTest(confidence=confidence, read_at=read_at):
                with at(99.5):
                    task.lw_note_portrait_ultimate(1, confidence)
                with at(100.0):
                    self.assertEqual(task.lw_cooled_without_energy(1), empty)
                    self.assertFalse(task.lw_cooled_without_energy(2))


if __name__ == "__main__":
    unittest.main()
