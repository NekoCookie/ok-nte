import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from src.lw import blackbird_coaxis
from src.lw.boss_break import BossBars, BossBreakState
from src.lw.combat_ext import CombatExtMixin
from src.lw.sound_cues import BLACKBIRD_HEAVY, BOSS_BREAK, CUES, cue_heard_at
from src.lw.sound_ext import SoundContextExtMixin
from src.sound_trigger.SoundListener import SoundListener
from src.utils import clock

SR = SoundListener.used_sr


class TestSoundCues(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.listener = SoundListener("assets/sounds/dodge.wav", "assets/sounds/counter.wav")

    def setUp(self):
        self.listener._lw_cue_samples = None

    def window(self, name=None, volume=1.0, noise=0.1):
        stream = np.random.default_rng(1).normal(0, noise, int(SR * 0.2)).astype(np.float32)
        if name is not None:
            clip = self.listener._load_and_cache(f"assets/sounds/{CUES[name].clips[0].file}")
            stream[2400 : 2400 + len(clip)] += volume * clip / np.std(clip) * 0.1
        return self.listener._prepare_stream_waveform(stream)

    def test_each_cue_is_heard_and_only_itself(self):
        for name in CUES:
            with self.subTest(name=name):
                self.listener._lw_cue_samples = None
                self.listener.lw_match_cues(self.window(name, noise=0.05))
                heard = [cue for cue in CUES if self.listener.lw_cue_heard_at(cue) > 0]
                self.assertEqual(heard, [name])

    def test_noise_is_no_cue(self):
        self.listener.lw_match_cues(self.window())
        self.listener.lw_match_cues(None)
        self.assertEqual([self.listener.lw_cue_heard_at(name) for name in CUES], [0.0] * len(CUES))

    def test_one_sound_in_several_windows_keeps_its_first_time(self):
        window = self.window(BOSS_BREAK, noise=0.05)
        with mock.patch.object(clock, "now", side_effect=lambda: self.now):
            for self.now, expected in ((50.0, 50.0), (50.2, 50.0), (55.0, 55.0)):
                self.listener.lw_match_cues(window)
                self.assertEqual(self.listener.lw_cue_heard_at(BOSS_BREAK), expected)

    def test_cues_are_heard_in_a_cutscene_only_while_a_fight_goes_on(self):
        # Live 2026-12-26 12:51:26: the listener stood still in Zankou's ultimate.
        stream = np.random.default_rng(1).normal(0, 0.01, int(SR * 0.2)).astype(np.float32)
        clip = self.listener._load_and_cache(f"assets/sounds/{CUES[BOSS_BREAK].clips[0].file}")
        stream[2400 : 2400 + len(clip)] += clip
        for wanted, heard in ((None, False), (lambda: False, False), (lambda: True, True)):
            self.listener._lw_cue_samples = None
            self.listener._lw_cue_heard_at = {}
            self.listener.lw_cues_wanted = wanted
            self.listener.lw_match_cues_while_idle(stream)
            self.assertEqual(self.listener.lw_cue_heard_at(BOSS_BREAK) > 0, heard)

    def test_the_context_wants_cues_in_a_running_fight(self):
        context = SimpleNamespace(_enable_sound_trigger=True, _trigger=None)
        wanted = SoundContextExtMixin._lw_cues_wanted
        self.assertFalse(wanted(context))
        for in_combat, paused, expected in (
            (True, False, True),
            (False, False, False),
            (True, True, False),
        ):
            executor = SimpleNamespace(paused=paused)
            task = SimpleNamespace(_in_combat=in_combat, in_animation=True, executor=executor)
            context._trigger = SimpleNamespace(task=task)
            self.assertEqual(wanted(context), expected)

    def test_a_missing_clip_leaves_the_listener_working(self):
        window = self.window(BOSS_BREAK)
        with mock.patch.object(self.listener, "_load_and_cache", side_effect=FileNotFoundError):
            self.listener.lw_match_cues(window)
        self.assertEqual(self.listener.lw_cue_heard_at(BOSS_BREAK), 0.0)

    def test_without_a_listener_nothing_was_heard(self):
        self.assertEqual(cue_heard_at(SimpleNamespace(), BLACKBIRD_HEAVY), 0.0)
        self.assertEqual(cue_heard_at(mock.MagicMock(), BLACKBIRD_HEAVY), 0.0)


class TestBreakHeard(unittest.TestCase):
    def test_the_gold_skill_is_settled_by_the_sound_while_a_cutscene_hides_the_bars(self):
        state = BossBreakState()
        state.note_gold_skill(100.0, BossBars(0.8, 0.9))
        state.hear_break(101.2, 101.15)
        state.update(101.2, None)
        self.assertTrue(state.spent)
        self.assertIsNone(state.pending)

    def test_a_break_by_someone_else_leaves_the_gold_skill_but_ends_nearly_broken(self):
        state = BossBreakState()
        state.update(99.0, BossBars(0.8, 0.5))
        state.update(100.0, BossBars(0.8, 0.1))
        self.assertTrue(state.nearly_broken(100.0))
        state.hear_break(100.5, 100.45)
        self.assertFalse(state.spent)
        self.assertFalse(state.nearly_broken(100.5))
        self.assertFalse(state.mark_is_useful(100.5) and state.white > 0)

    def test_the_same_sound_and_one_from_the_fight_before_do_nothing(self):
        state = BossBreakState()
        state.hear_break(100.0, 80.0)
        self.assertIsNone(state.white)
        state.hear_break(100.0, 99.9)
        state.note_gold_skill(100.0, BossBars(0.8, 0.9))
        state.hear_break(101.0, 99.9)
        self.assertFalse(state.spent)

    def test_the_log_tells_where_the_queued_a4_played(self):
        for heard_at, text in ((98.9, "off field"), (100.6, "on her return"), (90.0, "not heard")):
            char = mock.MagicMock()
            char.task.lw_sound_cue_heard_at = lambda _name, at=heard_at: at
            blackbird_coaxis._log_queued_a4(char, 100.0)
            self.assertIn(text, char.logger.info.call_args[0][0])

    def test_the_combat_task_reads_the_cue(self):
        task = SimpleNamespace(
            combat_session=object(), _lw_boss_break=None,
            lw_sound_cue_heard_at=lambda name: clock.now() if name == BOSS_BREAK else 0.0,
        )
        task._lw_boss_break_state = lambda: CombatExtMixin._lw_boss_break_state(task)
        CombatExtMixin.lw_boss_break_tick(task, np.zeros((144, 256, 3), np.uint8))
        self.assertGreater(task._lw_boss_break.break_heard_at, 0)
