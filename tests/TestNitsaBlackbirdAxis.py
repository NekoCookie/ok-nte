"""[lw] Nitsa's thoughts come from the gaps of Blackbird's Witch form."""

import unittest
from types import SimpleNamespace
from unittest import mock

from src.lw import blackbird_coaxis, gap_fill
from src.lw import nitsa_blackbird_axis as axis
from src.lw.blackbird_sub_dps import BlackbirdSubDps
from tests.TestNitsaMainDps import _Game, _team


def _gap(points=0.0, skill_in=0.0, dodge_at=()):
    """Blackbird just queued A4 and nobody has come in yet."""

    game = _Game(points=points, dodge_at=dodge_at)
    game.skill_ready_at = game.now + skill_in
    team = _team(game)
    black = BlackbirdSubDps.__new__(BlackbirdSubDps)
    black.task, black.logger = team.task, mock.Mock()
    black.index, black.is_dead = len(team.task.chars), False
    black.has_intro = team.nitsa.has_intro = team.requiem.has_intro = False
    black.last_ultimate_time = -1.0
    black.lw_skills_disabled_for_test = lambda: False
    black._reset_dark_star_state()
    black.now = black._stamp = lambda: game.now
    black.is_cycle_full = lambda: False
    black.witch_field_time = lambda: 5.0
    black.witch_axis_stage = blackbird_coaxis.STAGE_SECOND
    team.task.chars.append(black)
    team.task.is_cycle_full = lambda: False
    team.black, team.game = black, game
    team.entries = []
    team.on_field(black)

    def switch(_task, target, attack=False):
        team.entries.append((target, round(game.now - 100, 2), attack))
        game.advance(0.37)
        target.switch_in_key_at = game.now - 0.37
        team.on_field(target)
        return True

    def stint(char, _context):
        team.entries.append(("stint", char.witch_axis_stage))
        return True

    advance, arriving = game.advance, []

    def advance_with_thoughts(seconds):
        advance(seconds)
        if arriving and game.now >= arriving[0]:
            arriving.clear()
            game.points = min(100, game.points + 30)

    def queued_skill(**_kwargs):
        if game.now >= game.skill_ready_at:  # goes out behind the normal, pays out later
            game.pressed.append(("E", game.now))
            game.skill_ready_at = game.now + 16
            arriving.append(game.now + 0.6)
        game.advance(0.05)

    game.advance = advance_with_thoughts
    team.nitsa.send_skill_key = queued_skill
    team.nitsa._burst = mock.Mock(return_value=True)
    with (
        mock.patch.object(axis, "_switch", side_effect=switch),
        mock.patch.object(blackbird_coaxis, "perform_blackbird_axis", side_effect=stint),
        mock.patch.object(axis, "finish_axis_turn") as finish,
        mock.patch.object(axis, "clear_coaxis_handoff"),
    ):
        yield team
        team.finish = finish
        team.done = axis.perform_axis(black, None)
    yield team


def run_gap(prepare=lambda _team: None, **state):
    steps = _gap(**state)
    prepare(next(steps))
    return next(steps)


class TestWhoTakesTheGap(unittest.TestCase):
    def _came_in(self, team):
        return any(entry[0] is team.nitsa for entry in team.entries)

    def test_nitsa_fills_and_blackbird_goes_on(self):
        team = run_gap()
        first, nitsa, back, second = team.entries
        self.assertIs(nitsa[0], team.nitsa)
        self.assertIs(back[0], team.black)
        self.assertEqual(first, second)
        self.assertEqual(first, ("stint", blackbird_coaxis.STAGE_SECOND))

    def test_a_ready_requiem_goes_before_nitsas_normals(self):
        def requiem_ready(team):
            team.requiem.skill_available = lambda *_a: True

        def ring_full(team):
            team.black.is_cycle_full = lambda: True

        for prepare in (requiem_ready, ring_full):
            with self.subTest(prepare=prepare.__name__):
                self.assertFalse(self._came_in(run_gap(prepare, skill_in=9)))
                self.assertTrue(self._came_in(run_gap(prepare, skill_in=0)))

    def test_other_teams_keep_their_axis(self):
        def zankou(team):
            team.black.team_zankou = lambda: object()

        def dead(team):
            team.nitsa.is_dead = True

        def no_a4(team):
            team.black.witch_axis_stage = blackbird_coaxis.STAGE_FIRST

        def left(team):
            team.on_field(team.requiem)

        for prepare in (zankou, dead, no_a4, left):
            with self.subTest(prepare=prepare.__name__):
                team = run_gap(prepare)
                self.assertEqual(len(team.entries), 1)
                self.assertTrue(team.done)

    def test_the_witch_form_is_closed_in_time(self):
        def late(team):
            team.black.witch_field_time = lambda: 12.5

        team = run_gap(late)
        self.assertEqual([entry[0] for entry in team.entries].count("stint"), 1)
        self.assertEqual(team.black.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)
        team.finish.assert_called_once()


class TestHerPart(unittest.TestCase):
    def _stay(self, team):
        came, back = (e[1] for e in team.entries if e[0] in (team.nitsa, team.black))
        return back - came

    def test_e_is_queued_behind_one_normal(self):
        team = run_gap()
        self.assertAlmostEqual(self._stay(team), 0.75, delta=0.12)
        self.assertAlmostEqual(team.game.pressed[0][1], 100.65, delta=0.05)
        self.assertGreaterEqual(team.nitsa.gap_points, axis.SKILL_GIVES)

    def test_the_queued_e_is_not_taken_for_ready_again(self):
        team = run_gap()
        team.nitsa.skill_available = lambda *_a: True
        self.assertFalse(axis._skill_ready(team.nitsa))
        team.game.advance(axis.SKILL_REMEMBERED + 0.1)
        self.assertTrue(axis._skill_ready(team.nitsa))

    def test_a_dodge_puts_the_normal_and_e_back_together(self):
        team = run_gap(dodge_at=(100.5,))
        self.assertLessEqual(self._stay(team), 1.25)
        self.assertGreaterEqual(team.game.pressed[0][1], 100.84)

    def test_without_e_she_leaves_with_the_third_normal_queued(self):
        team = run_gap(skill_in=9)
        self.assertAlmostEqual(self._stay(team), axis.NORMALS_LEAVE, delta=0.12)
        self.assertEqual(team.game.pressed, [])
        self.assertTrue(team.entries[1][2])  # the switch click is her first normal

    def test_full_on_field_bursts_and_the_string_starts_over(self):
        for state in ({"points": 100}, {"points": 80}, {"points": 97, "skill_in": 9}):
            with self.subTest(state=state):
                team = run_gap(**state)
                team.nitsa._burst.assert_called_once()
                self.assertEqual(team.entries[-1][0], team.black)
                self.assertEqual(team.black.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)
                self.assertEqual(team.nitsa.gap_points, 0)

    def test_her_ultimate_gets_a_second_look_after_checkmate(self):
        def kept(team):
            team.nitsa._heart_kept = True
            team.nitsa.click_ultimate.side_effect = [False, True]  # refused right after it

        team = run_gap(kept, points=100)
        self.assertEqual(team.nitsa.click_ultimate.call_count, 2)
        self.assertFalse(team.nitsa._heart_kept)


class TestDodgeInTheGap(unittest.TestCase):
    def test_nobody_waits_for_the_sound_of_a_perfect_dodge(self):
        team = next(_gap())
        self.assertEqual(gap_fill.dodge_wait(team.task, 0.6), 0.6)  # she is on field herself
        team.on_field(team.requiem)
        self.assertEqual(gap_fill.dodge_wait(team.task, 0.6), 0.0)
        team.black.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
        self.assertEqual(gap_fill.dodge_wait(team.task, 0.6), 0.6)


class TestSakiriDoesNotCharge(unittest.TestCase):
    def test_only_a_ready_ultimate_is_waited_for_after_the_opening(self):
        team = next(_gap())
        ready = {"q": False}
        team.sakiri.ultimate_available = lambda *_a: ready["q"]
        black = team.black
        self.assertTrue(black._sakiri_buff_short())  # the opening keeps its order
        black.opening_turn_complete = True
        self.assertFalse(black._sakiri_buff_short())
        ready["q"] = True
        self.assertTrue(black._sakiri_buff_short())
        ready["q"] = False
        black.team_zankou = lambda: SimpleNamespace()
        self.assertTrue(black._sakiri_buff_short())


if __name__ == "__main__":
    unittest.main()
