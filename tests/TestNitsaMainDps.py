"""[lw] Nitsa main-DPS template: the display, her inputs and the order of the round."""

import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from src.char.core.CharRegistry import char_registry
from src.char.Nitsa import Nitsa
from src.char.Requiem import Requiem
from src.lw import nitsa_gauge as ng
from src.lw.combat_templates import BuffSupport, SakiriBuffSupport
from src.lw.nitsa_main_dps import (
    NitsaMainDps,
    Step,
    nitsa_allows_switch_in,
    nitsa_holds_ultimate,
    nitsa_only_borrows_requiem,
    nitsa_skips_requiem_normals,
    nitsa_wants_field,
    nitsa_wants_skill_first,
)


def draw(points=0.0, full=False, hyper=False, flames=0, heart=False, scale=1.0):
    """Her display on a dark screen, as the game shows it."""

    frame = np.full((ng.HEIGHT, ng.WIDTH, 3), 20, np.uint8)
    end = ng.BAR_SPAN[1] if full else round(ng.BAR_ZERO + points * ng.BAR_POINT)
    if points or full:
        frame[ng.BAR_ROWS[0] : ng.BAR_ROWS[1], ng.BAR_ZERO : end] = 215
    if full or hyper:
        frame[ng.WING[2] : ng.WING[3], ng.WING[0] : ng.WING[1]] = 140
    for x1, x2 in ng.FLAMES[:flames]:
        frame[ng.FLAME_ROWS[0] : ng.FLAME_ROWS[1], x1:x2] = 140
    if heart:
        frame[ng.HEART[2] : ng.HEART[3], ng.HEART[0] : ng.HEART[1]] = 139
    if scale != 1.0:
        import cv2

        frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return frame


class TestGauge(unittest.TestCase):
    def test_reads_each_stage_at_both_resolutions(self):
        for scale in (1.0, 0.75):
            with self.subTest(scale=scale):
                gauge = ng.read_nitsa_gauge(draw(points=49, scale=scale))
                self.assertAlmostEqual(gauge.points, 49, delta=1.5)
                self.assertFalse(gauge.full or gauge.hyper)
                self.assertTrue(ng.read_nitsa_gauge(draw(full=True, scale=scale)).full)
                gauge = ng.read_nitsa_gauge(draw(hyper=True, flames=2, heart=True, scale=scale))
                self.assertEqual((gauge.hyper, gauge.flames, gauge.heart), (True, 2, True))

    def test_a_nearly_full_bar_is_not_full(self):
        gauge = ng.read_nitsa_gauge(draw(points=97))
        self.assertFalse(gauge.full)
        self.assertFalse(gauge.hyper)

    def test_a_covered_or_missing_display_is_not_read(self):
        self.assertIsNone(ng.read_nitsa_gauge(None))
        self.assertIsNone(ng.read_nitsa_gauge(np.full((1440, 2560, 3), 100, np.uint8)))


class _Game:
    """Enough of the game to play her turn: thoughts, Hyperempathy, Checkmate, dodges."""

    NORMALS = (4, 6, 8, 12, 10)

    def __init__(self, points=0.0, dodge_at=()):
        self.now = 100.0
        self.points = points
        self.hyper = False
        self.flames = 0
        self.layers = 0
        self.heart = False
        self.skill_ready_at = 0.0
        self.busy_until = 0.0
        self.chain = 0
        self.held_since = None
        self.lost_presses = 0
        self.dodge_at = list(dodge_at)
        self.last_dodge = 0.0
        self.pressed = []
        self.checkmates = 0

    @property
    def full(self):
        return self.points >= 100 and not self.hyper

    def advance(self, seconds):
        self.now += seconds
        if self.dodge_at and self.now >= self.dodge_at[0]:
            self.last_dodge = self.dodge_at.pop(0)
            self.held_since = None  # the dodge lets go of the attack button
            self.chain = 0
        if self.held_since is not None and self.flames:
            held = self.now - max(self.held_since, self.busy_until)
            self.heart = self.heart or held > 0.5
            if held > 2.3:
                self.checkmates = 1
            if held > 2.6:
                self.flames = 0

    def press(self):
        if self.lost_presses:
            self.lost_presses -= 1
        else:
            self.held_since = self.now

    def skill(self):
        self.pressed.append(("E", round(self.now, 2), self.hyper, self.full))
        if self.now < self.busy_until:
            return
        if self.full:
            self.points, self.hyper = 0, True
            self.busy_until = self.now + 1.2
        elif self.hyper and self.flames < 3:
            self.flames += 1
            self.layers = max(self.layers, self.flames)
            self.busy_until = self.now + 0.9
        elif self.now >= self.skill_ready_at:
            if not self.hyper:
                self.points = min(100, self.points + 30)
            self.skill_ready_at = self.now + 16
            self.busy_until = self.now + 1.3

    def normal(self):
        if self.now < self.busy_until or self.hyper:
            return
        self.points = min(100, self.points + self.NORMALS[self.chain])
        self.chain += 1
        if self.chain == len(self.NORMALS):
            self.chain = 0
            self.skill_ready_at -= 11.75
        self.busy_until = self.now + 0.85

    def frame(self):
        return draw(
            min(self.points, 99), self.full, self.hyper, self.flames, self.heart
        )


def _team(game, chars=()):
    """Nitsa on a fake screen with Sakiri, Requiem and Haniel."""

    ready = {}
    task = SimpleNamespace(
        chars=[],
        frame=None,
        in_animation=False,
        is_in_team=lambda: True,
        time_elapsed_accounting_for_freeze=lambda start: (
            10000 if start < 0 else game.now - start
        ),
        ultimate_available=lambda index: ready.get(type(task.chars[index]).__name__, False),
        last_dodge_time=lambda: game.last_dodge,
        mouse_down=game.press,
        mouse_up=lambda: setattr(game, "held_since", None),
    )

    def next_frame():
        task.frame = game.frame()

    task.next_frame = next_frame
    task.available = lambda *_a, **_k: ready.get(
        type(next(c for c in task.chars if c.is_current_char)).__name__, False
    )
    for cls in (SakiriBuffSupport, Requiem, BuffSupport, NitsaMainDps):
        char = cls.__new__(cls)
        char.task = task
        char.logger = mock.Mock()
        char.index = len(task.chars)
        char.is_dead = False
        char.is_current_char = False
        char.last_ultimate_time = -1.0
        char.lw_skills_disabled_for_test = lambda *_a: False
        task.chars.append(char)
    sakiri, requiem, haniel, nitsa = task.chars
    requiem.real_skill_return_locked = lambda: False
    haniel.recently_used_resource = lambda: False
    haniel.has_skill_resource = lambda: False
    nitsa.is_cycle_full = lambda: False
    nitsa._reset_round()
    nitsa.now = lambda: game.now
    nitsa.sleep = lambda seconds, *_a, **_k: game.advance(seconds)
    nitsa.check_combat = lambda: None
    nitsa.skill_available = lambda *_a: (
        game.full or game.hyper or game.now >= game.skill_ready_at
    )
    nitsa.ultimate_available = mock.Mock(return_value=True)
    nitsa.click_ultimate = mock.Mock(return_value=True)
    nitsa._sync_blackbird_ult = mock.Mock()

    def send_skill_key(**_kwargs):
        game.skill()
        game.advance(0.05)

    def normals(seconds, **_kwargs):
        game.normal()
        game.advance(seconds)

    nitsa.send_skill_key = send_skill_key
    nitsa.continues_normal_attack = normals

    def on_field(char):
        for mate in task.chars:
            mate.is_current_char = mate is char
        task.frame = object()

    return SimpleNamespace(
        task=task, ready=ready, sakiri=sakiri, requiem=requiem, haniel=haniel, nitsa=nitsa,
        on_field=on_field, new_frame=lambda: setattr(task, "frame", object()),
    )


class TestTurn(unittest.TestCase):
    def test_template_is_registered(self):
        entry = char_registry.get("builtin:nitsa_main_dps")
        self.assertIs(entry.char_cls, NitsaMainDps)
        self.assertTrue(issubclass(NitsaMainDps, Nitsa))

    def test_fills_up_in_one_stay_and_keeps_the_burst_for_the_buffs(self):
        game = _Game()
        team = _team(game)
        team.on_field(team.nitsa)

        team.nitsa._turn()

        self.assertTrue(team.nitsa.charged)
        self.assertTrue(game.full)
        self.assertFalse(game.hyper)
        self.assertLess(game.now - 100, team.nitsa.CHARGE_LIMIT)
        team.nitsa.click_ultimate.assert_not_called()

    def test_bursts_under_sakiris_buff_without_the_ordinary_skill(self):
        game = _Game(points=100)
        team = _team(game)
        team.on_field(team.nitsa)
        team.sakiri.last_ultimate_time = game.now - 5

        team.nitsa._turn()

        self.assertEqual(game.layers, 3)
        self.assertEqual(game.checkmates, 1)
        team.nitsa.click_ultimate.assert_called_once()
        self.assertFalse(team.nitsa.charged)
        self.assertEqual(game.skill_ready_at, 0.0)  # the ordinary E was never cast
        self.assertLess(game.now - 100, 9.0)
        self.assertIsNone(game.held_since)

    def test_a_dodge_during_the_hold_presses_again(self):
        game = _Game(points=100, dodge_at=(105.5,))
        team = _team(game)
        team.on_field(team.nitsa)
        team.sakiri.last_ultimate_time = game.now

        team.nitsa._turn()

        self.assertEqual(game.checkmates, 1)
        self.assertIsNone(game.held_since)

    def test_only_the_third_stage_blocks_the_automatic_dodge(self):
        game = _Game(points=100)
        team = _team(game)
        nitsa = team.nitsa
        team.on_field(nitsa)
        team.sakiri.last_ultimate_time = game.now
        self.assertIsNone(nitsa.lw_sound_dodge_block_reason())
        blocked = []
        advance = game.advance

        def watched(seconds):
            advance(seconds)
            if nitsa.lw_sound_dodge_block_reason():
                blocked.append((game.now, game.flames))

        game.advance = watched
        nitsa._turn()

        self.assertTrue(blocked)
        self.assertLess(blocked[-1][0] - blocked[0][0], 1.5)
        self.assertTrue(all(flames >= 2 for _, flames in blocked))
        self.assertIsNone(nitsa.lw_sound_dodge_block_reason())

    def test_a_lost_press_is_repeated(self):
        game = _Game(points=100)
        game.lost_presses = 1
        team = _team(game)
        team.on_field(team.nitsa)
        team.sakiri.last_ultimate_time = game.now

        team.nitsa._turn()

        self.assertEqual(game.checkmates, 1)
        self.assertIsNone(game.held_since)

    def test_an_unbuffed_burst_keeps_her_ultimate(self):
        game = _Game(points=100)
        team = _team(game)
        team.on_field(team.nitsa)
        team.nitsa._turn()
        self.assertEqual(game.layers, 0)

        game.now += team.nitsa.WAIT_LIMIT
        team.nitsa._turn()

        self.assertEqual(game.checkmates, 1)
        team.nitsa.click_ultimate.assert_not_called()

    def test_a_burst_already_running_is_finished(self):
        game = _Game()
        game.hyper, game.flames = True, 1
        team = _team(game)
        team.on_field(team.nitsa)

        team.nitsa._turn()

        self.assertEqual(game.checkmates, 1)

    def test_an_unreadable_display_ends_the_turn(self):
        game = _Game()
        team = _team(game)
        team.on_field(team.nitsa)
        game.frame = lambda: np.full((1440, 2560, 3), 100, np.uint8)

        team.nitsa._turn()

        self.assertLess(game.now - 100, team.nitsa.CHARGE_LIMIT + 1)
        self.assertFalse(team.nitsa.charged)


class TestRound(unittest.TestCase):
    def setUp(self):
        self.game = _Game()
        self.team = _team(self.game)
        self.team.on_field(self.team.requiem)

    def allowed(self):
        self.team.new_frame()
        return [
            name for name in ("sakiri", "requiem", "haniel", "nitsa")
            if nitsa_allows_switch_in(getattr(self.team, name))
        ]

    def charge(self):
        self.team.nitsa.charged = True
        self.team.nitsa.charged_at = self.game.now

    def test_sakiris_ultimate_waits_until_nitsa_is_full(self):
        team = self.team
        team.ready["SakiriBuffSupport"] = True
        self.assertEqual(team.nitsa.round_step(), Step.CHARGE)
        self.assertTrue(nitsa_holds_ultimate(team.sakiri))
        self.assertTrue(nitsa_holds_ultimate(team.haniel))
        self.assertTrue(nitsa_wants_field(team.requiem))
        self.assertEqual(self.allowed(), ["requiem", "nitsa"])  # requiem is on field

        self.charge()
        self.assertEqual(team.nitsa.round_step(), Step.SAKIRI)
        self.assertFalse(nitsa_holds_ultimate(team.sakiri))
        self.assertTrue(nitsa_holds_ultimate(team.haniel))

    def test_order_is_sakiri_requiem_nitsa(self):
        team = self.team
        self.charge()
        team.ready.update(SakiriBuffSupport=True, Requiem=True, BuffSupport=True)
        team.on_field(team.nitsa)
        self.assertEqual(self.allowed(), ["sakiri", "nitsa"])

        team.on_field(team.sakiri)
        team.ready["SakiriBuffSupport"] = False
        team.sakiri.last_ultimate_time = self.game.now
        self.game.now += 1.2
        self.assertEqual(self.allowed(), ["sakiri", "requiem"])

        team.on_field(team.requiem)
        team.ready["Requiem"] = False
        self.game.now += 4
        self.assertEqual(self.allowed(), ["requiem", "nitsa"])
        self.assertTrue(nitsa_holds_ultimate(team.haniel))
        self.assertEqual(team.nitsa.round_step(), Step.BURST)

    def test_haniel_comes_after_the_burst_but_not_before_the_reaction(self):
        team = self.team
        team.sakiri.last_ultimate_time = self.game.now - 12
        team.ready["BuffSupport"] = True
        team.on_field(team.nitsa)
        team.nitsa.is_cycle_full = lambda: True
        self.assertEqual(team.nitsa.round_step(), Step.IDLE)
        self.assertEqual(self.allowed(), ["sakiri", "requiem", "nitsa"])
        self.assertTrue(nitsa_holds_ultimate(team.haniel))

        team.on_field(team.requiem)
        self.assertIn("haniel", self.allowed())
        self.assertFalse(nitsa_holds_ultimate(team.haniel))

        # No reaction coming: she does not wait for one.
        team.on_field(team.nitsa)
        team.nitsa.is_cycle_full = lambda: False
        self.assertFalse(nitsa_holds_ultimate(team.haniel))
        team.nitsa.is_cycle_full = lambda: True
        self._drop("requiem")
        team.new_frame()
        self.assertFalse(nitsa_holds_ultimate(team.haniel))

    def test_requiem_on_field_still_gets_her_ultimate_out(self):
        # Live 2026-12-27 04:05:56: her G and two dodges took the turn, her Q stayed unused.
        team = self.team
        self.charge()
        team.ready["Requiem"] = True
        team.sakiri.last_ultimate_time = self.game.now - 5
        self.assertIs(team.nitsa.round_step(), Step.REQUIEM)
        team.on_field(team.sakiri)
        self.assertIsNot(team.nitsa.round_step(), Step.REQUIEM)

    def test_requiem_attacks_only_while_nitsa_waits_for_the_buff(self):
        team = self.team
        team.on_field(team.requiem)
        self.assertEqual(team.nitsa.round_step(), Step.IDLE)
        self.assertTrue(nitsa_skips_requiem_normals(team.requiem))

        self.charge()
        self.assertEqual(team.nitsa.round_step(), Step.WAIT)
        self.assertFalse(nitsa_skips_requiem_normals(team.requiem))
        self.assertTrue(nitsa_only_borrows_requiem(team.requiem))

    def test_an_overlap_team_keeps_requiems_own_play(self):
        team = self.team
        team.on_field(team.requiem)
        with mock.patch("src.lw.coaxis.coordinated_axis_partners", return_value=(team.haniel,)):
            self.assertFalse(nitsa_only_borrows_requiem(team.requiem))
        with mock.patch("src.lw.blackbird_sub_dps.team_blackbird", return_value=team.haniel):
            self.assertFalse(nitsa_only_borrows_requiem(team.requiem))
        self._drop("nitsa")
        self.assertFalse(nitsa_only_borrows_requiem(team.requiem))
        self.assertFalse(nitsa_skips_requiem_normals(team.requiem))

    def test_haniel_leads_with_her_skill(self):
        team, haniel = self.team, self.team.haniel
        self.charge()
        team.ready["BuffSupport"] = True
        team.sakiri.last_ultimate_time = self.game.now - 12
        team.on_field(haniel)
        self.assertFalse(nitsa_wants_skill_first(team.sakiri))
        order, cast = [], {"skill": False}
        haniel.skill_available = lambda *_a, **_k: not cast["skill"]
        haniel._execute_support_skill = lambda: (order.append("E"), cast.update(skill=True))
        base = "src.char.BaseChar.BaseChar.click_ultimate"
        with mock.patch(base, side_effect=lambda *_a: order.append("Q") or True):
            self.assertTrue(haniel.click_ultimate())
            self.assertEqual(order, ["E", "Q"])

            order.clear()  # her E is on cooldown: just the Q
            haniel.click_ultimate()
            self.assertEqual(order, ["Q"])

    def test_late_mates_are_skipped_so_the_buff_covers_her_ultimate(self):
        team = self.team
        self.charge()
        team.ready.update(Requiem=True, BuffSupport=True)
        team.sakiri.last_ultimate_time = self.game.now - 9
        self.assertEqual(team.nitsa.round_step(), Step.BURST)

    def test_a_mate_ready_late_does_not_take_her_off_the_field(self):
        # Live 2026-12-27 04:13:26: Requiem's Q lit 0.4s after Nitsa came in.
        team = self.team
        self.charge()
        team.sakiri.last_ultimate_time = self.game.now - 2
        team.on_field(team.nitsa)
        team.ready.update(Requiem=True, BuffSupport=True)
        self.assertEqual(team.nitsa.round_step(), Step.BURST)

    def test_full_without_sakiris_ultimate_leaves_the_field_to_the_others(self):
        team = self.team
        self.charge()
        self.assertEqual(team.nitsa.round_step(), Step.WAIT)
        self.assertEqual(self.allowed(), ["sakiri", "requiem", "haniel"])
        self.assertFalse(nitsa_wants_field(team.requiem))
        self.game.now += team.nitsa.WAIT_LIMIT
        self.assertEqual(team.nitsa.round_step(), Step.BURST)

    def test_sakiris_ultimate_does_not_wait_forever(self):
        team = self.team
        team.ready["SakiriBuffSupport"] = True
        self.assertEqual(team.nitsa.round_step(), Step.CHARGE)
        self.game.now += team.nitsa.CHARGE_GUARD
        self.team.new_frame()
        self.assertEqual(team.nitsa.round_step(), Step.OFF)
        self.assertFalse(nitsa_holds_ultimate(team.sakiri))

    def _drop(self, *mates):
        chars = self.team.task.chars
        for mate in mates:
            chars.remove(getattr(self.team, mate))
        for index, char in enumerate(chars):
            char.index = index

    def test_the_round_skips_a_missing_support(self):
        for missing, follows in (("haniel", Step.REQUIEM), ("requiem", Step.BURST)):
            with self.subTest(missing=missing):
                self.setUp()
                team = self.team
                self._drop(missing)
                self.charge()
                team.ready.update(SakiriBuffSupport=True, Requiem=True, BuffSupport=True)
                self.assertEqual(team.nitsa.round_step(), Step.SAKIRI)
                team.ready["SakiriBuffSupport"] = False
                team.sakiri.last_ultimate_time = self.game.now
                team.new_frame()
                self.assertEqual(team.nitsa.round_step(), follows)
                team.ready.update(Requiem=False, BuffSupport=False)
                team.new_frame()
                self.assertEqual(team.nitsa.round_step(), Step.BURST)

    def test_without_sakiri_nobody_waits_for_a_round(self):
        team = self.team
        self._drop("sakiri")
        self.charge()
        team.ready.update(Requiem=True, BuffSupport=True)
        self.assertEqual(team.nitsa.round_step(), Step.OFF)
        self.assertFalse(nitsa_holds_ultimate(team.haniel))
        self.assertTrue(nitsa_allows_switch_in(team.nitsa))
        self.assertTrue(nitsa_allows_switch_in(team.haniel))

    def test_a_dead_nitsa_restricts_nobody(self):
        team = self.team
        team.ready["SakiriBuffSupport"] = True
        team.nitsa.is_dead = True
        self.assertFalse(nitsa_holds_ultimate(team.sakiri))
        self.assertEqual(self.allowed()[:3], ["sakiri", "requiem", "haniel"])

    def test_teams_without_nitsa_are_untouched(self):
        team = self.team
        team.task.chars.remove(team.nitsa)
        team.ready["SakiriBuffSupport"] = True
        self.assertFalse(nitsa_holds_ultimate(team.sakiri))
        self.assertTrue(nitsa_allows_switch_in(team.haniel))
        self.assertFalse(nitsa_wants_field(team.requiem))


if __name__ == "__main__":
    unittest.main()
