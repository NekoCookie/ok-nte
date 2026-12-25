import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from src.lw import boss_break
from src.lw.boss_break import BossBars, BossBreakMixin, BossBreakState, read_boss_bars
from src.lw.combat_ext import CombatExtMixin
from src.lw.requiem_zankou_axis import perform_zankou_combat_axis
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask as Conf
from tests.TestRequiemZankouAxis import FakeCombatChar, make_config_task

RED_BGR = (60, 60, 200)


def screen(red=0.9, white=0.9, scale=1.0):
    """The two bars as drawn at 2560x1440."""

    height, width = round(1440 * scale), round(2560 * scale)
    frame = np.full((height, width, 3), (90, 50, 20), np.uint8)

    def fill(x0, x1, y0, y1, color):
        frame[round(y0 * scale) : round(y1 * scale), round(x0 * scale) : round(x1 * scale)] = color

    fill(845, 1684, 82, 92, (30, 15, 15))
    fill(862, 1621, 109, 115, (30, 15, 15))
    fill(845, 845 + 839 * red, 82, 92, RED_BGR)
    fill(862, 862 + 759 * white, 109, 115, (250, 250, 250))
    return frame


class TestReadBossBars(unittest.TestCase):
    def test_lengths_at_two_resolutions(self):
        for scale in (1.0, 0.75):
            bars = read_boss_bars(screen(red=0.62, white=0.31, scale=scale))
            self.assertAlmostEqual(bars.red, 0.62, delta=0.02)
            self.assertAlmostEqual(bars.white, 0.31, delta=0.02)

    def test_no_boss_bar_and_a_red_cutscene_read_nothing(self):
        self.assertIsNone(read_boss_bars(None))
        self.assertIsNone(read_boss_bars(screen(red=0.0)))
        self.assertIsNone(read_boss_bars(np.full((1440, 2560, 3), RED_BGR, np.uint8)))

    def test_damage_numbers_over_the_bar_do_not_shorten_it(self):
        frame = screen(red=0.9)
        frame[82:92, 1200:1270] = (250, 250, 250)
        self.assertAlmostEqual(read_boss_bars(frame).red, 0.9, delta=0.02)


class TestBossBreakState(unittest.TestCase):
    def follow(self, state, reads, start=100.0, step=0.1):
        now = start
        for bars in reads:
            state.update(now, bars)
            now += step
        return now

    def cast(self, state, white=0.9, red=0.8):
        state.note_gold_skill(100.0, BossBars(red, white))

    def rise(self, low=0.1, steps=20):
        return [BossBars(0.8, low + 0.01 * step) for step in range(steps)]

    def test_an_emptied_white_bar_marks_the_health_bar_as_done(self):
        state = BossBreakState()
        self.cast(state)
        self.follow(state, [BossBars(0.8, 0.9)] * 6 + [BossBars(0.8, 0.04)])
        self.assertTrue(state.spent)

    def test_a_bar_that_rises_after_sakiris_ultimate_covered_the_break(self):
        for start in (105.0, 118.0):
            with self.subTest(start):
                state = BossBreakState()
                self.cast(state)
                self.follow(state, [None] * 40, 100.1)
                self.follow(state, self.rise(0.2), start)
                self.assertTrue(state.spent)

    def test_a_rise_that_began_before_the_gold_skill_proves_nothing(self):
        state = BossBreakState()
        self.follow(state, self.rise(0.2), 98.0)
        self.cast(state, white=0.39)
        self.follow(state, self.rise(0.4), 100.1)
        self.assertFalse(state.spent)

    def test_hits_that_lower_the_bar_are_no_break(self):
        state = BossBreakState()
        self.cast(state, white=0.45)
        self.follow(state, [BossBars(0.8, 0.45 - 0.003 * step) for step in range(130)])
        self.assertFalse(state.spent)

    def test_a_gold_skill_that_missed_is_known_soon(self):
        state = BossBreakState()
        self.cast(state)
        self.follow(state, [BossBars(0.8, 0.85)] * 50)
        self.assertFalse(state.spent)
        self.assertIsNone(state.pending)

    def test_nearly_broken_is_a_bar_hit_down_to_its_last_bit(self):
        def after(*whites, late=0.0):
            state = BossBreakState()
            now = self.follow(state, [BossBars(0.8, w) for w in whites], step=0.5)
            return state.nearly_broken(now - 0.5 + late)

        self.assertTrue(after(0.5, 0.4, 0.28))
        self.assertTrue(after(0.4, 0.2, 0.08))  # live 05:55:17
        self.assertFalse(after(0.6, 0.5, 0.4))
        self.assertTrue(after(0.4, 0.2, 0.03))  # her Q breaks it herself
        self.assertFalse(after(0.4, 0.01, 0.10, 0.12))  # refilling after the break
        self.assertFalse(after(0.4, 0.2, 0.12, late=6.0))  # too old
        self.assertFalse(BossBreakState().nearly_broken(100.0))

    def test_a_break_mark_is_kept_while_the_white_bar_refills(self):
        def useful(*whites, spent=True):
            state = BossBreakState(spent=spent)
            now = self.follow(state, [BossBars(0.8, w) for w in whites], step=0.5)
            return state.mark_is_useful(now - 0.5)

        self.assertTrue(useful(0.7, 0.6, 0.5))
        self.assertTrue(useful(0.4, 0.2, 0.02))
        self.assertFalse(useful(0.2, 0.01, 0.10, 0.30, 0.60))
        self.assertTrue(useful(0.01, 0.10, 0.60, 0.78, 0.70))  # hit down again
        self.assertTrue(useful(1.0, 1.0, spent=False))  # Zankou's gold E breaks it
        self.assertTrue(BossBreakState().mark_is_useful(100.0))  # no white bar to go by

    def test_a_rise_without_a_gold_skill_is_someone_elses_break(self):
        state = BossBreakState()
        self.follow(state, self.rise())
        self.assertFalse(state.spent)

    def test_a_covered_white_bar_is_no_break(self):
        state = BossBreakState()
        self.cast(state)
        state.update(101.0, BossBars(0.8, 0.0))
        self.assertFalse(state.spent)

    def test_a_full_health_bar_after_a_drained_one_allows_a_new_gold_skill(self):
        state = BossBreakState()
        state.spent = True
        now = self.follow(state, [BossBars(0.05, 0.5)] * 4)
        now = self.follow(state, [None] * 20, now)  # the phase change hides the bars
        self.follow(state, [BossBars(1.0, 1.0)] * 6, now)
        self.assertFalse(state.spent)

    def test_the_same_bar_and_a_single_odd_read_change_nothing(self):
        state = BossBreakState()
        state.spent = True
        low = BossBars(0.3, 0.5)
        self.follow(state, [BossBars(0.98, 1.0)] * 5 + [low] * 5)
        self.follow(state, [BossBars(1.0, 1.0)] + [low] * 5, 110.0)
        self.assertTrue(state.spent)


class TestBossBreakTask(unittest.TestCase):
    def test_a_new_combat_starts_over_and_reads_are_spaced(self):
        task = type("Task", (BossBreakMixin,), {})()
        task.combat_session = object()
        now = [100.0]
        with mock.patch.object(boss_break.clock, "now", lambda: now[0]), mock.patch.object(
            boss_break, "read_boss_bars", return_value=BossBars(0.8, 0.9)
        ) as read:
            task.lw_boss_break_tick(object())
            task.lw_boss_break_tick(object())
            self.assertEqual(read.call_count, 1)
            now[0] += 1.0
            task.lw_boss_break_tick(object())
            self.assertEqual(read.call_count, 2)
            task._lw_boss_break.spent = True
            self.assertTrue(task.lw_gold_skill_spent())
            task.combat_session = object()
            self.assertFalse(task.lw_gold_skill_spent())


class TestGoldSkillOncePerBar(unittest.TestCase):
    def run_axis(self, spent, once=True, sakiri_due=False):
        config_task = make_config_task(**{
            Conf.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: True,
            Conf.CONF_COAXIS_ZANKOU_GOLD_SKILL_ONCE_PER_BAR: once,
        })
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.85,))
        zankou.task.lw_gold_skill_spent = lambda: spent
        zankou.task.executor = SimpleNamespace(nullable_frame=lambda: "frame")
        zankou.task.lw_note_gold_skill = mock.Mock()
        with mock.patch(
            "src.lw.requiem_zankou_axis.gold_skill_due_after_sakiri", return_value=sakiri_due
        ):
            perform_zankou_combat_axis(zankou, SimpleNamespace(), FakeCombatChar(config_task))
        cast = any(event[0] == "gold_skill" for event in zankou.events)
        return cast, zankou

    def test_cast_until_it_broke_the_boss_and_watched(self):
        cast, zankou = self.run_axis(spent=False)
        self.assertTrue(cast)
        zankou.task.lw_note_gold_skill.assert_called_once_with("frame")

    def test_kept_afterwards_and_the_normals_after_the_heavy_go_on(self):
        cast, zankou = self.run_axis(spent=True)
        self.assertFalse(cast)
        self.assertGreater(sum(event[0] == "tap" for event in zankou.events), 2)

    def test_only_the_switch_off_casts_it_again(self):
        self.assertTrue(self.run_axis(spent=True, once=False)[0])
        self.assertFalse(self.run_axis(spent=True, sakiri_due=True)[0])  # live 06:40:53
        self.assertTrue(self.run_axis(spent=False, sakiri_due=True)[0])


class TestGoldIconWhileCooling(unittest.TestCase):
    def run_axis(self, left):
        config_task = make_config_task(**{
            Conf.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT: True,
            Conf.CONF_COAXIS_ZANKOU_GOLD_SKILL_ONCE_PER_BAR: True,
        })
        zankou = FakeCombatChar(config_task, gold_skill_times=(1.85,))
        zankou.index = 0
        zankou.task.lw_skill_cd_from_number = lambda index, longest: (
            None if left is None else left - zankou.now()
        )
        perform_zankou_combat_axis(zankou, SimpleNamespace(), FakeCombatChar(config_task))
        return any(event[0] == "gold_skill" for event in zankou.events), zankou

    def test_a_gold_icon_over_a_running_cooldown_is_not_pressed(self):
        cast, zankou = self.run_axis(left=30.0)
        self.assertFalse(cast)
        self.assertGreater(sum(event[0] == "tap" for event in zankou.events), 2)

    def test_pressed_once_ready_or_without_a_number(self):
        self.assertTrue(self.run_axis(left=1.0)[0])
        self.assertTrue(self.run_axis(left=None)[0])

    def test_the_last_plausible_number_counts_down(self):
        task = SimpleNamespace(
            cds={0: {"skill_reads": ((2.6, 100.0), (8.0, 100.6))}},
            time_elapsed_accounting_for_freeze=lambda start: 100.7 - start,
        )
        read = CombatExtMixin.lw_skill_cd_from_number
        self.assertAlmostEqual(read(task, 0, 5.5), 1.9)
        self.assertIsNone(read(task, 1, 5.5))


if __name__ == "__main__":
    unittest.main()
