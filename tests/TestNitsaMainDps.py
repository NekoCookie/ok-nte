"""[lw] Nitsa main-DPS template: the display, her inputs and the order of the round."""

import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from src.char.BaseChar import BaseChar
from src.char.core.CharRegistry import char_registry
from src.char.Nitsa import Nitsa
from src.char.Requiem import Requiem
from src.combat.planner import Planner
from src.lw import nitsa_gauge as ng
from src.lw import nitsa_requiem_axis as axis
from src.lw.combat_templates import BuffSupport, SakiriBuffSupport
from src.combat.planner import ActionSlot
from src.lw import gap_fill
from src.lw.game_clock import GameClock
from src.lw.gap_fill import gap_fill_plan
from src.lw.nitsa_main_dps import (
    NitsaMainDps,
    Step,
    nitsa_allows_switch_in,
    nitsa_holds_ultimate,
    nitsa_keeps_requiem_for_buff,
    nitsa_wants_field,
    requiem_overlap_claims,
    zankou_overlap_claims,
)
from src.lw.nitsa_requiem_axis import nitsa_overlap_partner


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
        elif self.checkmates and self.hyper:
            self.flames, self.hyper = 0, False  # Checkmate ends it; the ordinary E is back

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
        lw_game_seconds_since=lambda start: 10000 if start < 0 else game.now - start,
        lw_game_clock=lambda clock=GameClock(): clock,
        ultimate_available=lambda index: ready.get(type(task.chars[index]).__name__, False),
        last_dodge_time=lambda: game.last_dodge,
        can_element_react=lambda _a, _b: True,
        box_highlighted=lambda _name: 1,
        get_cd=lambda _name: max(0.0, game.skill_ready_at - game.now),
        note_skill_on_cd=mock.Mock(),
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
    requiem.skill_available = requiem.ultimate_available = lambda *_a: False
    requiem.cast_at, requiem.last_perform = -1.0, -1.0
    requiem.real_skill_cast_at = lambda: requiem.cast_at
    sakiri.skill_available = haniel.skill_available = lambda *_a: True
    sakiri.ultimate_available = haniel.ultimate_available = lambda *_a: False
    sakiri.last_perform = haniel.last_perform = 0.0
    sakiri.casts = [game.now - 60]
    sakiri.lw_ultimate_times = lambda: sakiri.casts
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

    nitsa.normal_attack = game.normal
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

    def _overlap(self, game, away=None):
        team = _team(game)
        team.nitsa.unheard_strings = axis.UNHEARD_STRINGS  # the listener is off
        team.on_field(team.nitsa)
        team.nitsa.switch_in_key_at = game.now - 0.35
        if away is not None:
            team.nitsa.string_left_at = team.nitsa.switch_in_key_at - away
        team.nitsa._turn()
        return team.nitsa

    def test_overlap_leaves_with_the_fourth_normal_queued(self):
        game = _Game()
        game.skill_ready_at = 999
        nitsa = self._overlap(game)
        third = axis.NITSA_THIRD - 0.35
        self.assertAlmostEqual(game.now - 100, third + axis.NITSA_LEAVES, delta=0.1)
        self.assertEqual(nitsa.string_left_at, game.now)
        nitsa.click_ultimate.assert_not_called()

    def test_overlap_goes_on_with_the_fifth_normal_before_her_skill(self):
        for away, first in ((1.2, axis.NITSA_FIFTH_DONE - 0.35), (1.6, 0.0)):
            with self.subTest(away=away):
                game = _Game()
                self._overlap(game, away=away)
                pressed = game.pressed[0][1] - 100
                self.assertAlmostEqual(pressed, first, delta=0.1)
                cast = game.pressed[-1][1] - 100  # a key during a normal is repeated
                leaves = cast + axis.NITSA_THIRD_AFTER_SKILL + axis.NITSA_LEAVES
                self.assertAlmostEqual(game.now - 100, leaves, delta=0.15)

    def test_a_dodge_starts_the_string_over(self):
        game = _Game(dodge_at=(101.0,))
        game.skill_ready_at = 999
        self._overlap(game)
        leaves = 1.0 + axis.NITSA_THIRD_AFTER_DODGE + axis.NITSA_LEAVES
        self.assertAlmostEqual(game.now - 100, leaves, delta=0.15)

    def test_with_a_full_ring_she_plays_the_fifth_normal_herself(self):
        # The entry of a ring reaction takes a second: in the gap it cost the fifth normal.
        game = _Game()
        game.skill_ready_at = 999
        team = _team(game)
        team.nitsa.unheard_strings = axis.UNHEARD_STRINGS
        team.on_field(team.nitsa)
        team.nitsa.switch_in_key_at = game.now - 0.35
        team.nitsa.is_cycle_full = lambda: True
        team.task.find_element_reaction_target = lambda _: team.requiem
        team.nitsa._turn()
        leaves = axis.NITSA_THIRD - 0.35 + axis.NITSA_LEAVES + axis.NITSA_FIFTH_ALONE
        self.assertAlmostEqual(game.now - 100, leaves, delta=0.1)
        self.assertFalse(team.nitsa.lw_gap_open())  # an ordinary entry, no gap

    def test_with_a_full_ring_somebody_who_does_not_react_fills_the_gap(self):
        # User 2026-12-27: the ring stays for Requiem, after the fifth normal.
        game = _Game()
        game.skill_ready_at = 999
        team = _team(game)
        nitsa, sakiri, requiem = team.nitsa, team.sakiri, team.requiem
        nitsa.unheard_strings = axis.UNHEARD_STRINGS
        team.on_field(nitsa)
        nitsa.switch_in_key_at = game.now - 0.35
        nitsa.is_cycle_full = lambda: True
        # As in the game task: a mate who may not come in is no target. Live 2026-12-27 22:36:13
        # the two questions asked each other for 1.3s and nobody came in.
        asked = []

        def reaction_target(_):
            asked.append(1)
            self.assertLess(len(asked), 20)
            return requiem if nitsa_allows_switch_in(requiem) else None

        team.task.find_element_reaction_target = reaction_target
        team.task.can_element_react = lambda a, b: requiem in (a, b)
        nitsa._turn()
        leaves = axis.NITSA_THIRD - 0.35 + axis.NITSA_LEAVES
        self.assertAlmostEqual(game.now - 100, leaves, delta=0.1)
        self.assertTrue(nitsa.lw_gap_open())
        self.assertIs(nitsa.gap_taker(), sakiri)
        self.assertTrue(nitsa_allows_switch_in(sakiri))
        self.assertFalse(nitsa_allows_switch_in(requiem))
        team.on_field(sakiri)
        self.assertIs(nitsa.gap_taker(), sakiri)
        self.assertEqual(nitsa.combat_plan().claims[0].level.value, "strict")
        # Back for the fifth, then the reaction.
        game.advance(0.8)
        team.on_field(nitsa)
        nitsa.switch_in_key_at = game.now - 0.35
        nitsa.string_left_at = nitsa.switch_in_key_at - 1.2
        nitsa._turn()
        self.assertFalse(nitsa.lw_gap_open())
        self.assertTrue(nitsa_allows_switch_in(requiem))

    def test_overlap_leaves_by_the_sound_of_the_third_normal(self):
        for dodges, sounds, leaves in (
            ((), (102.0,), 2.0 + axis.THIRD_HEARD_LEAVES),
            ((102.1,), (102.0, 104.0), 4.0 + axis.THIRD_HEARD_LEAVES),  # cut off, plays again
        ):
            with self.subTest(dodges=dodges):
                game = _Game(dodge_at=dodges)
                game.skill_ready_at = 999
                team = _team(game)
                team.on_field(team.nitsa)
                team.task.lw_sound_cue_heard_at = lambda name, game=game, sounds=sounds: max(
                    [at for at in sounds if at <= game.now], default=99.0
                )
                team.nitsa._turn()
                self.assertAlmostEqual(game.now - 100, leaves, delta=0.06)

    def test_requiem_leaves_once_her_skill_icon_is_dark(self):
        for waiting, leaves in ((True, axis.REQUIEM_LEAVES - 0.35), (False, None)):
            with self.subTest(waiting=waiting):
                game = _Game()
                team = _team(game)
                requiem = team.requiem
                requiem.now = lambda game=game: game.now
                requiem.sleep = game.advance
                keys = []
                requiem.send_skill_key = lambda game=game, keys=keys, **_k: keys.append(game.now)
                # the first key is lost
                requiem.skill_available = lambda *_a, keys=keys: len(keys) < 2
                requiem.switch_in_key_at = game.now - 0.35
                if waiting:
                    team.nitsa.string_left_at = requiem.switch_in_key_at
                self.assertTrue(axis.requiem_quick_skill(requiem))
                self.assertEqual(len(keys), 2)
                if leaves is None:
                    leaves = keys[1] - 100 + axis.SKILL_LEAVE
                self.assertAlmostEqual(game.now - 100, leaves, delta=0.06)

                requiem.skill_available = lambda *_a: True
                self.assertFalse(axis.requiem_quick_skill(requiem))

    def test_requiem_hurries_only_for_a_waiting_fifth_normal(self):
        for left, leaves in ((0.05, axis.REQUIEM_LEAVES), (None, axis.REQUIEM_LEAVES_LATE)):
            with self.subTest(left=left):
                game = _Game()
                team = _team(game)
                requiem = team.requiem
                requiem.now = lambda game=game: game.now
                requiem.sleep = game.advance
                requiem.normal_attack = mock.Mock()
                requiem.has_intro = False
                requiem.switch_in_key_at = game.now - 0.35
                if left is not None:
                    team.nitsa.string_left_at = requiem.switch_in_key_at - left
                press_g = "src.lw.requiem_g_skill.press_g_once"
                with mock.patch(press_g, return_value=False) as g:
                    axis.requiem_overlap_turn(requiem)
                self.assertEqual(g.called, left is None)
                self.assertAlmostEqual(game.now - 100, leaves - 0.35, delta=0.05)
                self.assertGreaterEqual(requiem.normal_attack.call_count, 7)

    def test_a_dodge_does_not_keep_requiem_on_field_in_nitsas_team(self):
        """Live 2026-12-27: back within 1.35s after a mate's dodge the fifth went on 6 of 7 times,
        later 0 of 11; her counter string (1s) and her combo after a plain dodge made her late."""

        for hook in ("on_dodge_counter", "on_ordinary_dodge"):
            for with_nitsa in (True, False):
                with self.subTest(hook=hook, with_nitsa=with_nitsa):
                    team = _team(_Game())
                    requiem = team.requiem
                    if not with_nitsa:
                        team.task.chars.remove(team.nitsa)
                    requiem.logger = mock.Mock()
                    requiem._jump_task = lambda: object()
                    requiem._dodge_double_4a_inside = mock.Mock()
                    requiem.combo_attack = mock.Mock()
                    getattr(requiem, hook)()
                    long_string = (
                        requiem._dodge_double_4a_inside.called or requiem.combo_attack.called
                    )
                    self.assertEqual(long_string, not with_nitsa)

    def test_haniel_presses_her_skill_without_normals(self):
        team = _team(_Game())
        for char, normals in ((team.haniel, False), (team.sakiri, True)):
            with mock.patch.object(BaseChar, "click_skill", return_value=True) as press:
                char.click_skill(down_time=0.05)
            self.assertEqual(press.call_args.kwargs["send_click"], normals)

    def test_a_plain_dodge_in_the_gap_waits_no_longer_than_the_gap(self):
        game = _Game()
        team = _team(game)
        nitsa = team.nitsa
        for left, wait in ((0.6, 1.32 - 0.6 - 0.18), (0.3, 0.6), (1.2, 0.2), (2.0, 0.6)):
            with self.subTest(left=left):
                nitsa.string_left_at = game.now - left
                self.assertAlmostEqual(gap_fill.dodge_wait(team.task, 0.6), wait, delta=0.01)
        nitsa.string_left_at = -1.0
        self.assertEqual(gap_fill.dodge_wait(team.task, 0.6), 0.6)
        self.assertEqual(gap_fill.dodge_wait(SimpleNamespace(), 0.6), 0.6)

    def test_overlap_ends_once_she_is_full(self):
        game = _Game(points=90)
        team = _team(game)
        team.on_field(team.nitsa)

        team.nitsa._turn()

        self.assertTrue(team.nitsa.charged)
        self.assertFalse(game.hyper)  # the lit E waits for the buffs
        self.assertLess(game.now - 100, 3.0)

    def test_skill_and_normals_until_requiem_can_return(self):
        game = _Game()
        team = _team(game)
        team.on_field(team.nitsa)
        team.requiem.cast_at = game.now
        team.sakiri.casts = [game.now - 1]

        team.nitsa._turn()

        team.nitsa.click_ultimate.assert_not_called()  # her Q waits for the layers
        self.assertEqual(team.nitsa.round_step(), Step.FREE)
        self.assertAlmostEqual(game.now - 100, axis.FREE_REACTION_FROM, delta=0.3)
        self.assertGreaterEqual(game.points, 30)

    def test_fills_up_in_one_stay_and_keeps_the_burst_for_the_buffs(self):
        game = _Game()
        team = _team(game)
        team.task.chars.remove(team.requiem)
        team.nitsa.lw_gap_filler = lambda: None  # nobody to come in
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
        self.assertTrue(team.nitsa.buff_waits_for_burst())

        team.nitsa._turn()

        self.assertEqual(game.layers, 3)
        self.assertEqual(game.checkmates, 1)
        team.nitsa.click_ultimate.assert_called_once()
        self.assertFalse(team.nitsa.buff_waits_for_burst())
        self.assertFalse(team.nitsa.charged)
        # User 2026-12-27: her own E waits for the end of the burst, then goes before she leaves.
        self.assertGreater(game.skill_ready_at - 16, 100 + 5)
        self.assertEqual(sum(at > game.now - 1.5 for _, at, *_ in game.pressed), 1)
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

    @mock.patch("src.lw.nitsa_main_dps.low_health", return_value=False)
    def test_only_the_third_stage_blocks_the_automatic_dodge(self, low_health):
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

    def test_nearly_dead_she_dodges_in_the_third_stage_too(self):
        # Live 2026-12-27 18:23:00: 355 health left, the dodge was skipped and she died.
        game = _Game()
        team = _team(game)
        team.nitsa._third_layer_at = game.now
        bar = np.zeros((1440, 2560, 3), np.uint8)
        for filled, reason in ((0.5, "nitsa third stage"), (0.2, None)):
            with self.subTest(filled=filled):
                team.task.frame = bar.copy()
                team.task.frame[1350:1359, 1087 : 1087 + int(387 * filled)] = 255
                self.assertEqual(team.nitsa.lw_sound_dodge_block_reason(), reason)

    def test_full_and_waiting_she_keeps_attacking(self):
        # Live 2026-12-27 18:22:51: no dodge went out and she lost half her health.
        game = _Game(points=100)
        team = _team(game)
        team.on_field(team.nitsa)
        team.nitsa._look()
        self.assertEqual(team.nitsa.round_step(), Step.WAIT)
        team.nitsa.continues_normal_attack = mock.Mock()
        team.nitsa._turn()
        team.nitsa.continues_normal_attack.assert_called_once()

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
        self.assertTrue(team.nitsa._heart_kept)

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
        team.task.chars.remove(team.requiem)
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

    def test_a_kept_ultimate_goes_out_as_soon_as_sakiri_is_ready(self):
        # Live 2026-12-27 21:24:35: held for a second Checkmate it came after the boss was dead.
        team, game, nitsa = self.team, self.game, self.team.nitsa
        nitsa._heart_kept = True
        team.ready["NitsaMainDps"] = True
        self.assertEqual(nitsa.round_step(), Step.IDLE)  # Sakiri is not ready: she fills up

        team.ready["SakiriBuffSupport"] = True
        self.allowed()
        nitsa.string_left_at = game.now - 0.5  # her fifth normal first
        self.assertEqual(nitsa.round_step(), Step.CHARGE)
        nitsa.string_left_at = -1.0
        self.assertEqual(nitsa.round_step(), Step.SAKIRI)
        self.assertFalse(nitsa_holds_ultimate(team.sakiri))
        self.assertTrue(nitsa_holds_ultimate(team.requiem))

        team.on_field(team.sakiri)
        team.ready["SakiriBuffSupport"] = False
        team.sakiri.last_ultimate_time = game.now
        self.assertEqual(self.allowed(), ["sakiri", "nitsa"])  # sakiri is on field
        self.assertEqual(nitsa.combat_plan().claims[0].level.value, "strict")
        team.on_field(nitsa)
        nitsa._turn()
        nitsa.click_ultimate.assert_called_once()
        self.assertEqual(game.pressed, [])
        self.assertIsNot(nitsa.round_step(), Step.ULTIMATE)

    def test_full_before_sakiri_is_ready_she_bursts_again_first(self):
        team, nitsa = self.team, self.team.nitsa
        nitsa._heart_kept = True
        team.ready["NitsaMainDps"] = True
        self.charge()
        self.assertEqual(nitsa.round_step(), Step.WAIT)
        team.ready["SakiriBuffSupport"] = True
        self.allowed()
        self.assertEqual(nitsa.round_step(), Step.SAKIRI)
        team.sakiri.last_ultimate_time = self.game.now
        team.ready["SakiriBuffSupport"] = False
        self.allowed()
        self.assertEqual(nitsa.round_step(), Step.BURST)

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
        team.nitsa.last_burst_at = self.game.now - 8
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

    def test_an_overlap_team_keeps_requiems_own_play(self):
        team = self.team
        self.assertIs(nitsa_overlap_partner(team.requiem), team.nitsa)
        with mock.patch(
            "src.lw.nitsa_requiem_axis.coordinated_axis_partners", return_value=(team.haniel,)
        ):
            self.assertIsNone(nitsa_overlap_partner(team.requiem))
        with mock.patch("src.lw.blackbird_sub_dps.team_blackbird", return_value=team.haniel):
            self.assertIsNone(nitsa_overlap_partner(team.requiem))
        self._drop("nitsa")
        self.assertIsNone(nitsa_overlap_partner(team.requiem))

    def test_with_blackbird_she_rides_along(self):
        # Live 2026-12-27 07:48:18: a 17s stay kept Blackbird's Witch form off the field.
        team = self.team
        nitsa = team.nitsa
        del nitsa.click_ultimate  # the plan takes the bound method
        team.on_field(team.haniel)
        self.assertTrue(nitsa.combat_plan().claims)
        self.assertGreater(nitsa.describe_role().max_field_time, 0)
        self.assertTrue(nitsa_wants_field(team.haniel))
        blackbird = team.haniel
        blackbird.in_ult, blackbird.round_start = True, -1.0
        blackbird.zankou_ultimate_ready = lambda: False
        with mock.patch("src.lw.blackbird_sub_dps.team_blackbird", return_value=blackbird):
            plan = nitsa.combat_plan()
            self.assertFalse(plan.claims)
            self.assertEqual([a.slot for a in plan.actions], [Planner.ActionSlot.ULTIMATE])
            self.assertFalse(plan.actions[0].is_allowed())
            self.assertFalse(nitsa_wants_field(team.haniel))
            role = nitsa.describe_role()
            self.assertEqual(role.max_field_time, 0)
            self.assertEqual(role.field_preference, Planner.FieldPreference.SETUP_ONLY)
            team.on_field(nitsa)
            self.assertTrue(plan.actions[0].is_allowed())
        nitsa._sync_blackbird_ult.assert_not_called()

    def test_with_blackbird_she_fills_in_while_nobody_has_an_ultimate(self):
        # User 2026-12-27: outside the Abyss a fight can start without any ultimate.
        team, game = self.team, self.game
        nitsa, blackbird = team.nitsa, team.haniel
        blackbird.in_ult, blackbird.round_start = False, -1.0
        zankou_ready = [False]
        blackbird.zankou_ultimate_ready = lambda: zankou_ready[0]
        blackbird.team_zankou = lambda: None
        with mock.patch("src.lw.blackbird_sub_dps.team_blackbird", return_value=blackbird):
            self.assertTrue(nitsa.rides_along())  # not on the first reading
            game.now += 1.1
            self.assertFalse(nitsa.rides_along())
            self.assertTrue(nitsa.combat_plan().claims)
            self.assertTrue(nitsa_wants_field(blackbird))

            team.on_field(nitsa)
            nitsa._turn()
            self.assertEqual(game.layers, 3)
            self.assertEqual(game.checkmates, 1)
            self.assertFalse(nitsa.overlaps_with_zankou())  # nobody to overlap with

            for busy in ("zankou", "witch", "setup"):
                with self.subTest(busy=busy):
                    zankou_ready[0] = busy == "zankou"
                    blackbird.in_ult = busy == "witch"
                    blackbird.round_start = game.now if busy == "setup" else -1.0
                    team.new_frame()
                    self.assertTrue(nitsa.rides_along())
                    zankou_ready[0], blackbird.in_ult, blackbird.round_start = False, False, -1.0
                    game.now += 1.1
                    team.new_frame()
                    self.assertFalse(nitsa.rides_along())

    def test_without_ultimates_she_and_zankou_take_turns(self):
        # User 2026-12-27: Blackbird cannot overlap outside her Witch form, so Zankou and Nitsa do.
        team, game = self.team, self.game
        nitsa, blackbird, zankou = team.nitsa, team.haniel, team.sakiri
        blackbird.in_ult, blackbird.round_start = False, -1.0
        ready = [False]
        blackbird.zankou_ultimate_ready = lambda: ready[0]
        blackbird.team_zankou = lambda: zankou
        module = "src.lw.nitsa_main_dps"
        with (
            mock.patch("src.lw.blackbird_sub_dps.team_blackbird", return_value=blackbird),
            mock.patch(f"{module}.coordinated_axis_partners", return_value=(blackbird,)) as pair,
            mock.patch(f"{module}.cue_heard_at", return_value=-1.0, create=True),
        ):
            nitsa.rides_along()
            game.now += 1.1
            team.on_field(nitsa)
            self.assertTrue(zankou_overlap_claims(zankou))
            start, stints = game.now, 0
            while not game.layers and stints < 9:
                stints += 1
                nitsa.switch_in_key_at = game.now
                nitsa._turn()
                game.now += 1.4  # his heavy
            self.assertGreater(stints, 1)  # she never stays for the whole bar
            self.assertEqual(game.layers, 3)
            self.assertLess(game.now - start, 30)

            pair.return_value = ()
            self.assertFalse(zankou_overlap_claims(zankou))
            pair.return_value = (blackbird,)
            ready[0] = True
            team.new_frame()
            self.assertFalse(zankou_overlap_claims(zankou))

    def test_her_waiting_fifth_normal_beats_a_mates_skill(self):
        # Live 2026-12-27 17:54:14: Sakiri's E came in between and the string was lost.
        team, nitsa = self.team, self.team.nitsa
        team.on_field(team.requiem)
        self.assertEqual(nitsa.round_step(), Step.IDLE)
        nitsa.string_left_at = self.game.now - 1.2
        self.assertEqual(nitsa.combat_plan().claims[0].level.value, "strict")
        nitsa.string_left_at = self.game.now - 1.5
        self.assertEqual(nitsa.combat_plan().claims[0].level.value, "normal")

    def test_any_mate_fills_the_gap_unless_requiem_does(self):
        # User 2026-12-27: not only one partner; whoever comes in steals damage and energy.
        for requiem_dead, sakiri_skill, sakiri_ultimate, expected in (
            (False, True, False, None),  # Requiem overlaps with her
            (True, True, False, "sakiri"),  # her E is ready and quick
            (True, False, False, "haniel"),  # normals: the longest off field
            (True, False, True, "sakiri"),  # full: free damage all the same
        ):
            with self.subTest(dead=requiem_dead, skill=sakiri_skill, q=sakiri_ultimate):
                team = _team(_Game())
                nitsa = team.nitsa
                team.requiem.is_dead = requiem_dead
                team.sakiri.skill_available = lambda ready=sakiri_skill: ready
                team.haniel.skill_available = lambda: False
                team.sakiri.last_perform, team.haniel.last_perform = 90.0, 80.0
                if sakiri_ultimate:
                    team.task.chars.remove(team.haniel)
                team.ready["SakiriBuffSupport"] = sakiri_ultimate
                team.on_field(nitsa)
                filler = nitsa.lw_gap_filler()
                self.assertIs(filler, getattr(team, expected) if expected else None)
                if filler is None:
                    continue
                for mate in (team.sakiri, team.haniel):
                    if mate is not filler:
                        self.assertIsNone(gap_fill_plan(mate))
                self.assertEqual(gap_fill_plan(filler).claims, [])  # her third is not out yet
                nitsa.string_left_at = team.nitsa.now() - 0.05
                self.assertEqual(gap_fill_plan(filler).claims[0].level.value, "normal")
                self.assertTrue(nitsa_allows_switch_in(filler))
                team.on_field(filler)
                filler.skill_available = lambda: False  # cast: still her gap
                self.assertIsNotNone(gap_fill_plan(filler))
                self.assertEqual(nitsa.combat_plan().claims[0].level.value, "strict")
                nitsa.string_left_at = nitsa.now() - axis.STRING_KEPT - 0.1
                self.assertIsNone(gap_fill_plan(filler))

    def test_others_fill_the_gap_while_the_game_refuses_requiem(self):
        # User 2026-12-27: for 3.2s after her real skill Requiem cannot come back.
        team = _team(_Game())
        team.on_field(team.nitsa)
        self.assertIsNone(team.nitsa.lw_gap_filler())
        team.requiem.real_skill_return_locked = lambda: True
        self.assertIs(team.nitsa.lw_gap_filler(), team.sakiri)

    def test_an_ultimate_waits_for_the_fifth_normal(self):
        # User 2026-12-27: the gap is for stealing damage, an ultimate in it breaks the string.
        for requiem_dead in (True, False):
            with self.subTest(requiem_dead=requiem_dead):
                game = _Game()
                team = _team(game)
                nitsa, haniel = team.nitsa, team.haniel
                team.requiem.is_dead = requiem_dead
                team.requiem.ultimate_available = lambda: False
                haniel.ultimate_available = lambda: True
                haniel.lw_can_switch_in = lambda h=haniel: nitsa_allows_switch_in(h)
                team.on_field(nitsa)
                nitsa.string_left_at = game.now - 0.05
                taker = team.sakiri if requiem_dead else team.requiem
                self.assertIs(nitsa.gap_taker(), taker)
                self.assertTrue(nitsa_allows_switch_in(taker))
                self.assertFalse(nitsa_allows_switch_in(haniel))
                # Back for the fifth: she plays it, her ready E follows, then Haniel's turn.
                nitsa.switch_in_key_at = game.now - 0.35
                nitsa.string_left_at = nitsa.switch_in_key_at - 1.2
                nitsa._overlap_stint()
                self.assertGreaterEqual(game.now - nitsa.switch_in_key_at, axis.NITSA_FIFTH_DONE)
                self.assertLess(game.now - nitsa.switch_in_key_at, 3.0)
                self.assertFalse(nitsa.lw_gap_open())
                self.assertTrue(nitsa_allows_switch_in(haniel))
                self.assertIsNone(gap_fill_plan(haniel))  # her own plan, with the ultimate

    def test_a_filler_with_her_ultimate_ready_only_attacks(self):
        team = _team(_Game())
        nitsa, haniel = team.nitsa, team.haniel
        team.requiem.is_dead = team.sakiri.is_dead = True
        haniel.ultimate_available = lambda: True
        team.on_field(nitsa)
        nitsa.string_left_at = nitsa.now() - 0.05
        self.assertIs(nitsa.lw_gap_filler(), haniel)
        plan = gap_fill_plan(haniel)
        self.assertEqual([a.slot for a in plan._prepare(haniel)[0]], [ActionSlot.LEGACY_COMBO])

    def test_a_filler_is_back_in_time_however_slow_her_switch_was(self):
        # Live 2026-12-27 18:39:51: normals are free to stop, a fixed stay still lost the string.
        for skill, entered in ((False, 0.35), (False, 0.8), (True, 0.35)):
            with self.subTest(skill=skill, entered=entered):
                game = _Game()
                team = _team(game)
                sakiri, nitsa = team.sakiri, team.nitsa
                nitsa.string_left_at = game.now - entered
                sakiri.now = lambda game=game: game.now
                sakiri.sleep = game.advance
                sakiri.normal_attack = mock.Mock()
                sakiri.skill_available = lambda skill=skill: skill
                sakiri.lw_gap_skill = mock.Mock(
                    side_effect=lambda until, g=game: g.advance(until - g.now) or True
                )
                gap_fill._fill(sakiri, nitsa)
                self.assertEqual(sakiri.lw_gap_skill.call_count, int(skill))
                self.assertLess(game.now - nitsa.string_left_at, axis.STRING_KEPT - 0.05)
                self.assertTrue(nitsa.lw_gap_open())

    def test_she_goes_on_with_her_string_after_sakiris_skill(self):
        game = _Game()
        team = _team(game)
        team.requiem.is_dead = True
        team.nitsa.lw_gap_filler = lambda: None  # nobody to come in again
        team.on_field(team.nitsa)
        team.nitsa.switch_in_key_at = game.now - 0.35
        team.nitsa.string_left_at = team.nitsa.switch_in_key_at - 1.2
        with mock.patch.object(team.nitsa, "_charge") as charge:
            team.nitsa._turn()
        charge.assert_not_called()
        self.assertAlmostEqual(game.pressed[0][1] - 100, axis.NITSA_FIFTH_DONE - 0.35, delta=0.1)
        with mock.patch.object(team.nitsa, "_charge") as charge:
            team.nitsa._turn()  # nobody came in: no second string
        charge.assert_called_once()

    def test_a_frame_she_keeps_does_not_break_her_plan(self):
        # Live 2026-12-27 08:12:46: registering her Q compared the kept frame with a method.
        team = self.team
        nitsa, blackbird = team.nitsa, team.haniel
        del nitsa.click_ultimate
        blackbird.in_ult, blackbird.round_start = False, -1.0
        blackbird.zankou_ultimate_ready = lambda: False
        team.on_field(blackbird)
        team.task.frame = np.zeros((8, 8, 3), np.uint8)
        with mock.patch("src.lw.blackbird_sub_dps.team_blackbird", return_value=blackbird):
            self.assertTrue(nitsa.rides_along())
            self.assertEqual(len(nitsa.combat_plan().actions), 1)

    def test_an_ultimate_coming_back_ends_her_filling(self):
        team, game = self.team, self.game
        nitsa, blackbird = team.nitsa, team.haniel
        blackbird.in_ult, blackbird.round_start = False, -1.0
        start = game.now + 1.1
        blackbird.zankou_ultimate_ready = lambda: game.now >= start + 3
        blackbird.team_zankou = lambda: None
        team.on_field(nitsa)
        with mock.patch("src.lw.blackbird_sub_dps.team_blackbird", return_value=blackbird):
            nitsa.rides_along()
            game.now = start
            nitsa._turn()
        self.assertLess(game.now - start, 4.5)
        self.assertEqual(game.layers, 0)
        self.assertGreater(game.points, 0)

    def test_haniel_stays_out_of_the_buff_until_the_burst(self):
        team = self.team
        team.ready["BuffSupport"] = True
        team.on_field(team.nitsa)
        team.sakiri.last_ultimate_time = self.game.now - 8
        self.assertEqual(team.nitsa.round_step(), Step.IDLE)
        self.assertTrue(nitsa_holds_ultimate(team.haniel))
        self.assertNotIn("haniel", self.allowed())

        team.nitsa.last_burst_at = self.game.now - 1
        self.assertFalse(nitsa_holds_ultimate(team.haniel))
        self.assertIn("haniel", self.allowed())

        # A burst that never came: she waits no longer than the buff.
        team.nitsa.last_burst_at = -1.0
        self.game.now += 12
        self.assertFalse(nitsa_holds_ultimate(team.haniel))
        self.assertIn("haniel", self.allowed())

    def test_the_opening_fills_up_before_sakiri_and_requiem(self):
        team = self.team
        team.sakiri.casts = []
        team.on_field(team.nitsa)
        team.ready.update(SakiriBuffSupport=True, BuffSupport=True, Requiem=True)
        self.assertEqual(team.nitsa.round_step(), Step.CHARGE)
        self.assertEqual(self.allowed(), ["requiem", "nitsa"])  # the two overlap
        self.assertTrue(requiem_overlap_claims(team.requiem))
        for mate in (team.sakiri, team.requiem, team.haniel):
            self.assertTrue(nitsa_holds_ultimate(mate))
        self.assertTrue(nitsa_keeps_requiem_for_buff(team.requiem))

        self.charge()
        self.assertEqual(team.nitsa.round_step(), Step.SAKIRI)
        self.assertFalse(nitsa_holds_ultimate(team.sakiri))
        self.assertFalse(nitsa_keeps_requiem_for_buff(team.requiem))
        self.assertEqual(self.allowed(), ["sakiri", "nitsa"])  # nitsa is on field

        team.on_field(team.sakiri)
        team.ready["SakiriBuffSupport"] = False
        team.sakiri.casts = [self.game.now]
        team.sakiri.last_ultimate_time = self.game.now
        self.assertEqual(team.nitsa.round_step(), Step.REQUIEM)
        self.assertTrue(requiem_overlap_claims(team.requiem))

    def test_requiem_comes_back_for_the_free_reaction(self):
        team = self.team
        team.requiem.last_perform = self.game.now - 1
        team.requiem.cast_at = self.game.now
        team.on_field(team.requiem)  # nobody slips in between her skill and Nitsa
        self.assertEqual(team.nitsa.round_step(), Step.FILL)
        self.assertEqual(self.allowed(), ["requiem", "nitsa"])

        team.on_field(team.nitsa)
        self.assertEqual(team.nitsa.round_step(), Step.FILL)
        self.assertEqual(self.allowed(), ["nitsa"])
        self.game.now += 3.3
        self.assertEqual(team.nitsa.round_step(), Step.FREE)
        self.assertEqual(self.allowed(), ["requiem", "nitsa"])
        with mock.patch("src.char.BaseChar.BaseChar.switch_next_char") as leave:
            team.nitsa.switch_next_char()
        self.assertTrue(leave.call_args.kwargs["free_intro"])

        team.requiem.last_perform = self.game.now
        self.assertNotEqual(team.nitsa.round_step(), Step.FREE)
        team.requiem.last_perform = self.game.now - 10
        self.game.now += 2  # too late for it
        self.assertNotEqual(team.nitsa.round_step(), Step.FREE)

    def test_the_opening_takes_the_free_reaction(self):
        team, game = self.team, self.game
        team.requiem.last_perform = game.now - 1
        team.requiem.skill_available = lambda: team.requiem.cast_at < 0
        team.ready["SakiriBuffSupport"] = True
        team.on_field(team.nitsa)
        self.assertEqual(self.allowed(), ["requiem", "nitsa"])
        self.assertEqual(team.nitsa.round_step(), Step.REQUIEM)

        team.on_field(team.requiem)
        team.requiem.cast_at = game.now
        self.assertEqual(self.allowed(), ["sakiri", "requiem"])
        self.assertFalse(nitsa_holds_ultimate(team.sakiri))

        team.on_field(team.sakiri)
        game.now += 0.6
        self.assertFalse(SakiriBuffSupport.skill_available(team.sakiri))  # only her Q
        team.sakiri.last_ultimate_time = game.now
        team.ready["SakiriBuffSupport"] = False
        self.assertEqual(self.allowed(), ["sakiri", "nitsa"])
        team.on_field(team.nitsa)
        self.assertEqual(team.nitsa.round_step(), Step.FILL)
        game.now += 2.8
        self.assertEqual(team.nitsa.round_step(), Step.FREE)
        team.requiem.last_perform = game.now
        self.assertEqual(team.nitsa.round_step(), Step.IDLE)

    def test_no_opening_without_sakiris_ultimate_or_requiems_skill(self):
        for ultimate, skill in ((False, True), (True, False)):
            with self.subTest(ultimate=ultimate, skill=skill):
                team = _team(_Game())
                team.on_field(team.nitsa)
                team.requiem.skill_available = lambda skill=skill: skill
                team.ready["SakiriBuffSupport"] = ultimate
                step = team.nitsa.round_step()
                self.assertEqual(step, Step.CHARGE if ultimate else Step.IDLE)
                team.ready["SakiriBuffSupport"] = True  # ready later: not an opening any more
                team.requiem.skill_available = lambda: True
                team.new_frame()
                self.assertEqual(team.nitsa.round_step(), Step.CHARGE)
                self.assertFalse(team.nitsa.opening_runs())

    def test_the_opening_gives_up_after_its_time(self):
        team = self.team
        team.requiem.skill_available = lambda: True
        team.ready["SakiriBuffSupport"] = True
        team.on_field(team.nitsa)
        self.assertEqual(team.nitsa.round_step(), Step.REQUIEM)
        self.game.now += 8.1
        self.assertEqual(team.nitsa.round_step(), Step.CHARGE)

    def test_waiting_for_the_free_reaction_is_no_gap(self):
        # Requiem comes back with her Q as well, only a gap would hold it back.
        nitsa, game = self.team.nitsa, self.game
        self.team.on_field(nitsa)

        def left(*_a, **_k):
            nitsa.string_left_at = game.now
            return "heard"

        nitsa.round_step = lambda: Step.FREE
        with mock.patch("src.lw.nitsa_main_dps.nitsa_string", side_effect=left):
            nitsa._fill()
        self.assertFalse(nitsa.lw_gap_open())

    def test_the_fill_logs_why_her_skill_may_stay_away(self):
        nitsa = self.team.nitsa
        self.team.on_field(nitsa)
        nitsa.round_step = lambda: Step.FREE
        nitsa.task.box_highlighted = lambda name: 1
        nitsa.task.get_cd = lambda name: 2.44
        with mock.patch("src.lw.nitsa_main_dps.nitsa_string", return_value="full"):
            nitsa._fill()
        lines = [call.args[0] for call in nitsa.logger.info.call_args_list]
        state = f"E lit True, cooldown 2.4s, full {nitsa.charged}"
        self.assertIn(f"nitsa fill starts: {state}", lines)
        self.assertIn(f"nitsa fill ends: {state}", lines)

    def test_no_free_reaction_when_full_or_without_her_passive(self):
        team = self.team
        team.requiem.last_perform = self.game.now - 1
        team.requiem.cast_at = self.game.now
        team.on_field(team.nitsa)
        team.nitsa.lw_on_element_reaction(team.requiem)
        self.game.now += 10
        team.requiem.cast_at = self.game.now
        self.assertNotEqual(team.nitsa.round_step(), Step.FILL)
        self.game.now += 5
        team.requiem.cast_at = self.game.now
        self.assertEqual(team.nitsa.round_step(), Step.FILL)  # ready again when she is back
        self.charge()
        self.assertNotEqual(team.nitsa.round_step(), Step.FILL)

    def test_full_long_before_sakiris_next_ultimate_bursts_at_once(self):
        team = self.team
        team.on_field(team.nitsa)
        self.charge()
        for age, step in ((16, Step.BURST), (23, Step.WAIT)):
            team.sakiri.last_ultimate_time = self.game.now - age
            self.assertEqual(team.nitsa.round_step(), step)

    def test_the_two_take_turns_until_nitsa_is_full(self):
        team = self.team
        team.on_field(team.nitsa)
        self.assertTrue(requiem_overlap_claims(team.requiem))
        self.charge()
        self.assertEqual(team.nitsa.round_step(), Step.WAIT)
        self.assertFalse(requiem_overlap_claims(team.requiem))

    def test_haniel_leads_with_her_skill_in_every_team(self):
        # User 2027-01-01: it is about her own Q and E, not about the teammates.
        team, haniel = self.team, self.team.haniel
        team.task.chars.remove(team.nitsa)
        team.ready["BuffSupport"] = True
        team.on_field(haniel)
        self.assertFalse(team.sakiri.SKILL_BEFORE_ULTIMATE)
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
