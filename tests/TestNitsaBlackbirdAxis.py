"""[lw] Nitsa's thoughts come from the gaps of Blackbird's Witch form."""

import unittest
from types import SimpleNamespace
from unittest import mock

from src.combat.planner import ActionIntent, CombatPlan, CombatPlanner
from src.lw import blackbird_coaxis, gap_fill
from src.lw import nitsa_blackbird_axis as axis
from src.lw.blackbird_sub_dps import BlackbirdSubDps
from src.lw.combat_templates import BuffSupport, SakiriBuffSupport
from tests.TestBuffSupportPlan import make_buff
from tests.TestCombatPlanner import FakeTask, PublicApiChar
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
    black.witch_q2_goes_next = lambda: False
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
        played = any(entry[0] == "stint" for entry in team.entries[:-1])
        if played and char.witch_axis_stage == blackbird_coaxis.STAGE_SECOND:
            char.witch_axis_stage = blackbird_coaxis.STAGE_FIRST  # A5 to the heavy is done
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
        mock.patch.object(blackbird_coaxis, "low_health", return_value=False),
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
        self.assertTrue(back[2])  # normals through the switch queue her third (3 of 76 without)
        self.assertEqual(first, ("stint", blackbird_coaxis.STAGE_SECOND))

    def test_a_ready_requiem_goes_before_nitsas_normals(self):
        def requiem_ready(team):
            team.requiem.skill_available = lambda *_a: True

        def ring_full(team):
            requiem_ready(team)
            team.black.is_cycle_full = lambda: True

        def nearly_full(team):
            requiem_ready(team)
            team.nitsa.gap_points = axis.NEARLY_FULL

        self.assertFalse(self._came_in(run_gap(requiem_ready, skill_in=9)))
        self.assertTrue(self._came_in(run_gap(requiem_ready, skill_in=0)))
        # User 2027-01-02: a ring entry never came back in time for A5; it waits for the heavy.
        for prepare in (ring_full, nearly_full):
            with self.subTest(prepare=prepare.__name__):
                self.assertTrue(self._came_in(run_gap(prepare, skill_in=9)))

    def test_the_gap_after_the_heavy_is_hers_too(self):
        def after_heavy(team):
            team.black.witch_axis_stage = blackbird_coaxis.STAGE_A3_QUEUED
            team.requiem.skill_available = lambda *_a: True  # her turn after this one

        team = run_gap(after_heavy, skill_in=9)
        first, nitsa, back, second = team.entries
        self.assertEqual((first[0], second[0]), ("stint", "stint"))
        self.assertIs(nitsa[0], team.nitsa)
        self.assertIs(back[0], team.black)
        # Blackbird's queued A3 goes on for a stand-in of 1.35s.
        self.assertLessEqual(back[1] - nitsa[1], blackbird_coaxis.HEAVY_STAND_IN_LEAVES + 0.1)
        self.assertIsNone(team.black.gap_leaves_after)

        def ring_full(team):
            team.black.is_cycle_full = lambda: True

        def q2_due(team):
            team.black.witch_q2_goes_next = lambda: True

        def witch_form_ends(team):
            team.black.witch_field_time = lambda: 12.5

        for change in (ring_full, q2_due, witch_form_ends):
            with self.subTest(change=change.__name__):

                def prepare(team, change=change):
                    after_heavy(team)
                    change(team)

                self.assertFalse(self._came_in(run_gap(prepare)))

    def test_both_gaps_of_a_round_then_the_planner(self):
        def prepare(team, requiem_ready=True):
            # E ready: the A4 gap is Nitsa's only because she is nearly full.
            team.nitsa.gap_points = axis.NEARLY_FULL
            team.requiem.skill_available = lambda *_a: requiem_ready
            stints = []

            def stint(char, _context):
                stints.append(char.witch_axis_stage)
                if len(stints) > 1:
                    char.witch_axis_stage = blackbird_coaxis.STAGE_A3_QUEUED
                return True

            blackbird_coaxis.perform_blackbird_axis.side_effect = stint
            team.stints = stints

        team = run_gap(prepare, skill_in=9)
        self.assertEqual([entry[0] for entry in team.entries].count(team.nitsa), 2)
        self.assertEqual(len(team.stints), 3)

        # Live 2027-01-02 01:21:09: nobody had anything to do and Requiem came for normals.
        team = run_gap(lambda team: prepare(team, False), skill_in=9)
        came = [entry[0] for entry in team.entries].count(team.nitsa)
        self.assertEqual(came, axis.GAPS_LIMIT)

    def test_a_string_broken_by_a_dodge_is_hers_unless_a_mate_is_ready(self):
        # Live 2027-01-02 01:20:16 and 01:20:20: 2.6s of Requiem each, without E or ultimate.
        def prepare(team, change=lambda _team: None):
            team.black.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
            stints = []

            def stint(_char, _context):
                stints.append(team.game.now)
                return len(stints) > 1  # the first one was broken

            blackbird_coaxis.perform_blackbird_axis.side_effect = stint
            change(team)

        team = run_gap(prepare, skill_in=9)
        nitsa, back = team.entries
        self.assertEqual((nitsa[0], back[0]), (team.nitsa, team.black))
        self.assertAlmostEqual(back[1] - nitsa[1], blackbird_coaxis.STAND_IN_LEAVES, delta=0.12)
        self.assertTrue(back[2])  # normals through the switch queue her third
        self.assertTrue(team.done)
        self.assertIsNone(team.black.gap_leaves_after)

        def requiem_skill(team):
            team.requiem.skill_available = lambda *_a: True

        def requiem_ultimate(team):
            team.requiem.ultimate_available = lambda *_a: True

        def haniel_ultimate(team):
            haniel = mock.Mock(ultimate_buff_pending=lambda: True)
            team.nitsa.team_haniel = lambda: haniel

        def ring_full(team):
            team.black.is_cycle_full = lambda: True

        def q2_due(team):
            team.black.witch_q2_goes_next = lambda: True

        for change in (requiem_skill, requiem_ultimate, haniel_ultimate, ring_full, q2_due):
            with self.subTest(change=change.__name__):
                team = run_gap(lambda team, change=change: prepare(team, change), skill_in=9)
                self.assertFalse(self._came_in(team))
                self.assertFalse(team.done)

    def test_a_broken_string_gets_her_again_and_not_the_ring(self):
        # Live 2027-01-02 00:45:17: Requiem's ring entry took the second A4 gap and broke it too.
        for broken, came in ((1, 2), (9, axis.GAPS_LIMIT)):
            with self.subTest(broken=broken):

                def prepare(team, broken=broken):
                    team.black.is_cycle_full = lambda: True
                    left = [broken]

                    def stint(char, _context):
                        left[0] -= 1
                        if left[0] < -1:
                            char.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
                        return True

                    blackbird_coaxis.perform_blackbird_axis.side_effect = stint

                team = run_gap(prepare, skill_in=9)
                self.assertEqual([e[0] for e in team.entries].count(team.nitsa), came)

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

    def test_a_lost_e_is_pressed_again_while_blackbird_can_wait(self):
        # Live 2027-01-01 20:37:20: hit at 0.67s, E never went out and nobody pressed it again.
        for lost, cast in ((1, True), (99, False)):
            with self.subTest(lost=lost):
                presses = []

                def prepare(team, lost=lost, presses=presses):
                    press = team.nitsa.send_skill_key

                    def key(**kwargs):
                        presses.append(team.game.now)
                        if len(presses) > lost:
                            press(**kwargs)
                        else:
                            team.game.advance(0.05)

                    team.nitsa.send_skill_key = key

                team = run_gap(prepare)
                self.assertGreater(len(presses), 1)
                self.assertEqual(bool(team.game.pressed), cast)
                self.assertLessEqual(self._stay(team), blackbird_coaxis.STAND_IN_LEAVES + 0.1)
                # Not cast: still ready for her next gap.
                self.assertEqual(axis._skill_ready(team.nitsa), not cast)

    def test_a_dodge_puts_the_normal_and_e_back_together(self):
        team = run_gap(dodge_at=(100.5,))
        self.assertLessEqual(self._stay(team), 1.25)
        self.assertGreaterEqual(team.game.pressed[0][1], 100.84)

    def test_without_e_she_leaves_with_the_third_normal_queued(self):
        team = run_gap(skill_in=9)
        self.assertAlmostEqual(self._stay(team), blackbird_coaxis.STAND_IN_LEAVES, delta=0.12)
        self.assertEqual(team.game.pressed, [])
        self.assertTrue(team.entries[1][2])  # the switch click is her first normal

    def test_an_early_a4_heard_sends_her_back_at_once(self):
        # Live 2027-01-01 21:24:16: A4 landed 0.84s after the switch, she stayed 1.33s, A5 lost.
        def prepare(team):
            team.task.lw_sound_cue_heard_at = lambda name: (
                100.9 if name == blackbird_coaxis.BLACKBIRD_A4 and team.game.now >= 100.9 else 0.0
            )

        team = run_gap(prepare, skill_in=9)
        self.assertLessEqual(self._stay(team), 1.05)

    def test_full_on_field_bursts_and_the_string_starts_over(self):
        for state in ({"points": 100}, {"points": 80}, {"points": 97, "skill_in": 9}):
            with self.subTest(state=state):
                team = run_gap(**state)
                team.nitsa._burst.assert_called_once()
                self.assertEqual(team.black.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)
                self.assertEqual(team.nitsa.gap_points, 0)

    def test_after_the_burst_blackbird_only_comes_back_for_her_ring_or_q2(self):
        # Live 2027-01-02 01:06:26 and 01:09:37: she came in and left for Requiem at once.
        for ring, q2 in ((False, False), (True, False), (False, True)):
            with self.subTest(ring=ring, q2=q2):

                def prepare(team, ring=ring, q2=q2):
                    team.black.is_cycle_full = lambda: ring
                    team.black.witch_q2_goes_next = lambda: q2

                team = run_gap(prepare, points=100)
                back = ring or q2
                self.assertIs(team.entries[-1][0], team.black if back else team.nitsa)
                self.assertEqual(team.finish.called, back)
                if not back:
                    team.nitsa.switch_next_char = mock.Mock()
                    team.task.get_current_char = lambda: team.nitsa
                    team.black.switch_next_char()
                    team.nitsa.switch_next_char.assert_called_once()

    def test_full_she_bursts_right_after_the_heavy(self):
        # Live 2027-01-02 00:25:57: full, and Q2, the ring and Q1 went first. She waited 22s.
        def prepare(team, stage=blackbird_coaxis.STAGE_A3_QUEUED):
            team.black.witch_axis_stage = stage
            team.black.is_cycle_full = lambda: True
            team.black.witch_q2_goes_next = lambda: True
            team.black.witch_field_time = lambda: 14.0
            team.nitsa.gap_points = axis.FULL

        for stage in (blackbird_coaxis.STAGE_A3_QUEUED, blackbird_coaxis.STAGE_FIRST):
            with self.subTest(stage=stage):
                team = run_gap(lambda team, stage=stage: prepare(team, stage), points=100)
                team.nitsa._burst.assert_called_once()
                self.assertEqual(team.nitsa.gap_points, 0)
                self.assertTrue(team.black.is_current_char)
                self.assertEqual(team.black.witch_axis_stage, blackbird_coaxis.STAGE_FIRST)

        def not_full(team):
            prepare(team)
            team.nitsa.gap_points = axis.FULL - 1

        self.assertFalse(any(e[0] is team.nitsa for e in run_gap(not_full).entries))

        # Less than expected arrived after she left: no burst, and Blackbird is back.
        team = run_gap(prepare, points=60, skill_in=9)
        team.nitsa._burst.assert_not_called()
        self.assertAlmostEqual(team.nitsa.gap_points, team.game.points, delta=1)
        self.assertTrue(team.black.is_current_char)

    def test_haniels_ready_ultimate_goes_before_the_burst(self):
        # User 2027-01-01; simulated about 4% faster.
        for ready in (True, False):
            with self.subTest(ready=ready):
                order = []

                def prepare(team, ready=ready, order=order):
                    haniel = mock.Mock(ultimate_buff_pending=lambda: ready)
                    haniel.click_ultimate.side_effect = lambda: order.append("haniel") or True
                    team.nitsa.team_haniel = lambda: haniel
                    team.nitsa._burst.side_effect = lambda: order.append("burst") or True

                team = run_gap(prepare, points=100)
                self.assertEqual(order, ["haniel", "burst"] if ready else ["burst"])
                self.assertEqual(team.entries[-1][0], team.nitsa)

    def test_no_burst_when_nitsa_does_not_come_back_from_haniels_buff(self):
        nitsa = mock.Mock()
        with mock.patch.object(axis, "_switch", side_effect=[True, False]):
            self.assertFalse(axis._buff_before_burst(nitsa))

    def test_her_ultimate_gets_a_second_look_after_checkmate(self):
        def kept(team):
            team.nitsa._heart_kept = True
            team.nitsa.click_ultimate.side_effect = [False, True]  # refused right after it

        team = run_gap(kept, points=100)
        self.assertEqual(team.nitsa.click_ultimate.call_count, 2)
        self.assertFalse(team.nitsa._heart_kept)


class TestBlackbirdSetsTheTime(unittest.TestCase):
    def test_every_stand_in_gets_the_same_time_from_her(self):
        # User 2027-01-01: the gap is Blackbird's, so its end is not written once per teammate.
        for stage, waits in (
            (blackbird_coaxis.STAGE_SECOND, True),
            (blackbird_coaxis.STAGE_FIRST, False),
        ):
            black = BlackbirdSubDps.__new__(BlackbirdSubDps)
            black.is_dead, black.witch_axis_stage = False, stage
            for name in ("nitsa", "requiem"):
                with self.subTest(stage=stage, name=name):
                    mate = SimpleNamespace(switch_in_key_at=100.0)
                    mate.task = SimpleNamespace(chars=[mate, black])
                    until = 100.0 + blackbird_coaxis.STAND_IN_LEAVES if waits else None
                    self.assertEqual(blackbird_coaxis.stand_in_until(mate), until)
                    # Her A4 heard ends it; one from before the switch is an older one.
                    for heard_at, expected in ((100.9, 100.9), (99.0, until), (101.9, until)):
                        mate.task.lw_sound_cue_heard_at = lambda _name, at=heard_at: at
                        self.assertEqual(
                            blackbird_coaxis.stand_in_until(mate), expected if waits else None
                        )


class TestUltimatesInTheGap(unittest.TestCase):
    """While A4 waits for A5 the teammates' ultimates are reserved."""

    def test_the_reservation_ends_before_nitsa_bursts(self):
        # Live 2026-12-31 to 2027-01-01: her Q went out in 2 of 30 fights with Blackbird.
        waiting = []

        def burst(team):
            team.nitsa._burst.side_effect = lambda: waiting.append(
                blackbird_coaxis.a5_stint_pending(team.black)
            )

        run_gap(burst, points=100)
        self.assertEqual(waiting, [False])

    def test_an_ultimate_goes_out_as_soon_as_the_stage_is_left(self):
        task, results = FakeTask(), []
        task.is_cycle_full = lambda: False

        def press(_context):
            blackbird_coaxis.reserve_team_ultimates(black, black.combat_context)
            results.append(bool(mate.click_ultimate()))
            black.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
            results.append(bool(mate.click_ultimate()))
            return True

        def plan(char, _context):
            registered = char.plan()
            char.register_ultimate(registered)  # as Nitsa does beside Blackbird
            return registered

        gap = ActionIntent(name="gap", tags=set(), execute=press)
        black = PublicApiChar(task, 0, "black", lambda *_a: CombatPlan([gap]))
        mate = PublicApiChar(task, 1, "mate", plan)
        black.witch_axis_stage = blackbird_coaxis.STAGE_SECOND
        task.chars = [black, mate]
        planner = CombatPlanner(task)
        planner.reset(task.chars)
        planner.decide_switch(black)  # her plan is known, as in every fight
        planner.perform_current_char(black)
        self.assertEqual(results, [False, True])
        self.assertEqual(mate.ultimate_clicked, 1)

    def support(self, template, stage, ult_ready):
        black = BlackbirdSubDps.__new__(BlackbirdSubDps)
        black.is_dead, black.witch_axis_stage = False, stage
        support = make_buff(ult_ready=ult_ready, buff_pending=ult_ready)
        support.__class__ = template
        support.is_current_char = False
        support._support_setting_enabled = lambda _key: True
        support.task = SimpleNamespace(chars=[support, black])
        return support

    def test_haniel_is_not_called_in_while_a5_waits(self):
        # Live 2027-01-01 20:09:11: called for her reserved Q she stood 3s and A5 was lost.
        for stage, called in (
            (blackbird_coaxis.STAGE_SECOND, False),
            (blackbird_coaxis.STAGE_FIRST, True),
        ):
            for ult_ready in (True, False):
                with self.subTest(stage=stage, ult_ready=ult_ready):
                    haniel = self.support(BuffSupport, stage, ult_ready)
                    self.assertEqual(bool(haniel.resource_field_claims(False)), called)
                    self.assertEqual(haniel.skill_priority_ready(), called)

    def test_haniel_comes_in_for_e_only_with_her_ultimate_beside_nitsa(self):
        # User 2027-01-02: E alone is not worth her time on field.
        for nitsa in (object(), None):
            for ult_ready in (True, False):
                with self.subTest(nitsa=bool(nitsa), ult_ready=ult_ready):
                    haniel = self.support(BuffSupport, blackbird_coaxis.STAGE_FIRST, ult_ready)
                    with mock.patch.object(axis, "gap_nitsa", return_value=nitsa):
                        called = ult_ready or nitsa is None
                        self.assertEqual(haniel.skill_priority_ready(), called)
                        self.assertEqual(bool(haniel.resource_field_claims(False)), called)

    def test_sakiri_only_keeps_her_reserved_ultimate_back(self):
        sakiri = self.support(SakiriBuffSupport, blackbird_coaxis.STAGE_SECOND, True)
        reasons = [c.reason for c in BuffSupport.resource_field_claims(sakiri, False)]
        self.assertEqual(reasons, ["support skill resource ready"])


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
