import importlib.util
import os
import unittest

PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools", "check_fight.py")
spec = importlib.util.spec_from_file_location("check_fight", PATH)
check_fight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_fight)

BLACKBIRD = {name: part for part, name in check_fight.MOVES.items()}


def fight(moves, lines=(), zankou=(), end=60.0):
    """Blackbird's moves and Zankou's hits as (second, name), the log as (second, text)."""

    result = check_fight.Fight(0.0, end)
    result.hits = sorted(
        [(at, f"GE_Player_BlackBird_{BLACKBIRD[move]}_Damage") for at, move in moves]
        + [(at, f"GE_Player_Zankou_{part}_Damage") for at, part in zankou]
        + [(end - 0.5, "GE_Player_Zankou_DotDamage")]
    )
    result.lines = sorted([(at, text) for at, text in lines] + [(1.0, "BlackbirdSubDps:x")])
    return result


class TestCheckFight(unittest.TestCase):
    def check(self, *args, **kwargs):
        checker = check_fight.Checker(fight(*args, **kwargs))
        checker.check_string(check_fight.blackbird_moves(checker.fight))
        checker.check_overlap()
        checker.check_zankou()
        return checker

    GOOD = [
        (10.0, "A3"), (11.3, "A4"), (12.2, "A5"), (12.8, "强化E"), (13.6, "重击"),
        (14.8, "A3"), (16.1, "A4"), (17.0, "A5"), (17.6, "强化E"), (18.4, "重击"), (22.0, "Q2"),
    ]  # fmt: skip

    def test_a_whole_string_has_no_fault(self):
        self.assertEqual(self.check(self.GOOD).faults, [])

    def test_a_string_that_starts_over_is_one_fault_with_its_cause(self):
        # Live 2026-12-26 21:03:42, which the owner saw and the program did not report.
        moves = [
            (10.0, "A3"), (11.3, "A4"), (12.5, "A1"), (13.0, "A2"), (14.2, "A3"), (15.1, "A4"),
            (15.7, "A5"), (16.3, "强化E"), (17.2, "重击"), (22.0, "Q2"),
        ]  # fmt: skip
        lines = [
            (12.3, "switch_next_char (A4 queued, back for A5) detected by char index"),
            (12.45, "switch_next_char (A4 queued, back for A5) end 0.875s"),
        ]
        faults = self.check(moves, lines).faults
        self.assertEqual(len(faults), 1)
        self.assertIn("A4 之后该接 A5, 实际是 A1", faults[0][1])
        self.assertIn("0.875", faults[0][2])

    def test_an_a4_that_hit_nothing_is_timed_by_its_sound(self):
        # Live 2026-12-26 21:18:04.
        moves = [(10.0, "A3"), (12.4, "A1"), (12.9, "A2"), (13.9, "A3"), (15.2, "Q2")]
        lines = [
            (11.4, "sound_cues:sound cue heard: blackbird_a4 (0.55)"),
            (12.15, "switch_next_char (A4 queued, back for A5) detected by char index"),
        ]
        faults = self.check(moves, lines).faults
        self.assertEqual(len(faults), 1)
        self.assertIn("之后该接 A5, 实际是 A1", faults[0][1])
        self.assertIn("0.90 秒黑羽才上场", faults[0][2])

    def test_a_missing_heavy_is_one_fault(self):
        # Live 2026-12-26 15:32:33: the A3 normals became A1 A2, she left and came back to A1.
        moves = self.GOOD[:4] + [(14.4, "A1"), (14.9, "A2"), (16.6, "A1"), (17.1, "A2")]
        faults = self.check(moves, end=18.0).faults
        self.assertEqual([text for _, text, _ in faults], ["强化E 之后该接 重击, 实际是 A1"])

    def test_a_dodge_is_listed_apart(self):
        moves = self.GOOD[:4] + [(16.0, "A1"), (16.5, "A2"), (17.5, "A3"), (18.5, "Q2")]
        checker = self.check(moves, [(13.2, "SoundListener:Dodge TRIGGERED! score: 0.2")])
        self.assertEqual(checker.faults, [])
        self.assertEqual(len(checker.excused), 1)

    def test_a_restart_after_an_ultimate_and_a_missed_a4_are_no_faults(self):
        moves = self.GOOD[:6] + [(27.0, "A1"), (27.5, "A2"), (28.5, "A3"), (30.5, "A5"), (32, "Q2")]
        checker = self.check(moves, [(26.8, "stand-in 12.5s; string restarts at A1")])
        self.assertEqual(checker.faults, [])
        self.assertEqual(len(checker.notes), 1)

    def test_a_restart_counts_no_fault_when_a_parry_ate_the_heavy(self):
        # Live 2026-12-26 23:53:55: no enhanced E and no heavy in the report, then two ultimates.
        moves = self.GOOD[:3] + [(15.4, "A3"), (16.7, "A4"), (29.5, "A1"), (30.0, "强化E")]
        checker = self.check(moves, [(29.2, "stand-in 12.55s; string restarts at A1")])
        self.assertEqual([at for at, _, _ in checker.faults], [15.4])

    def test_a4_has_to_come_while_she_is_away(self):
        lines = [
            (10.2, "planner switch_next_char (field time) 黑羽 -> 残虹, has_intro False"),
            (11.0, "switch_next_char (A4 queued, back for A5) detected by char index"),
        ]
        faults = self.check(self.GOOD, lines).faults
        self.assertEqual([text for _, text, _ in faults], ["离场后 A4 没在场下打出, 没有合轴"])

    def test_a_dodge_on_leaving_excuses_the_late_return(self):
        # Live 2026-12-27 00:19:57: A4 did play off field; a later line names the switch again.
        moves = self.GOOD[:2] + [(12.8, "A1"), (13.4, "A2"), (14.0, "A3"), (15.0, "Q2")]
        lines = [
            (10.4, "planner switch_next_char (field time) 黑羽 -> 残虹, has_intro False"),
            (10.4, "DodgeCounterTrigger:Dodge sequence: Left Shift"),
            (11.9, "long_press_diag: 上次切人 黑羽 -> 残虹"),
            (12.6, "switch_next_char (A4 queued, back for A5) detected by char index"),
        ]
        checker = self.check(moves, lines)
        self.assertEqual(checker.faults, [])
        self.assertEqual(len(checker.excused), 1)

    def test_zankou_ultimates_outlast_the_string(self):
        # Live 2026-12-27 03:26:00-14: A4 played, then two ultimates took 12 seconds.
        moves = self.GOOD[:2] + [(24.3, "A1"), (24.9, "A2"), (25.5, "A3"), (26.5, "Q2")]
        lines = [
            (10.4, "planner switch_next_char (field time) 黑羽 -> 残虹, has_intro False"),
            (16.3, "ZankouMainDps:click_ultimate end 4.98"),
            (22.4, "ZankouMainDps:click_ultimate end 5.12"),
            (24.0, "switch_next_char (A4 queued, back for A5) detected by char index"),
        ]
        checker = self.check(moves, lines)
        self.assertEqual((checker.faults, len(checker.notes)), ([], 1))
        self.assertTrue(self.check(moves, lines[:1] + lines[3:]).faults)

    def test_zankou_without_his_tail(self):
        done = [(11.0, "zankou coordinated axis complete; handing off to planner")]
        heavy = [(10.0, "Melee1"), (10.5, "Branch1"), (10.6, "Branch2"), (11.3, "Branch3")]
        tail = [(12.0 + index / 5, part) for index, part in enumerate(check_fight.TAIL)]
        self.assertEqual(self.check(self.GOOD, done, heavy + tail).faults, [])
        faults = self.check(self.GOOD, done, heavy + [(10.3, "Melee2")]).faults
        self.assertEqual([text for _, text, _ in faults], ["残虹没打出尾巴"])
        self.assertIn("多打了一下普攻", faults[0][2])
        late = [(10.0, "Melee1"), (10.7, "Branch1"), (10.8, "Branch2"), (11.4, "Branch3")]
        self.assertIn("重击出得晚", self.check(self.GOOD, done, late).faults[0][2])
        # User 2026-12-27: a few hits short is the boss moving, no heavy at all is a fault.
        checker = self.check(self.GOOD, done, heavy + tail[:2])
        self.assertEqual(checker.faults, [])
        self.assertEqual(len(checker.notes), 1)
        faults = self.check(self.GOOD, done, [(10.0, "Melee1"), (10.5, "Melee2")]).faults
        self.assertEqual([text for _, text, _ in faults], ["残虹重击没打出来"])

    def test_zankou_staying_on_after_his_gold_e(self):
        # Live 2026-12-27 00:59:52, after dodges and a gold E.
        done = [(11.0, "zankou coordinated axis complete; handing off to planner")]
        hits = [(10.5, "MagicMelee1"), (10.8, "MagicBranch1"), (12.2, "MagicMelee3")]
        checker = self.check(self.GOOD, done, hits)
        self.assertEqual((checker.faults, len(checker.notes)), ([], 1))
        self.assertEqual(len(self.check(self.GOOD, done, hits[:2]).faults), 1)

    def test_zankou_staying_on_field_covers_his_tail_once(self):
        # Live 2026-12-26 23:54:23-26: the second stint only waits for the first one's tail.
        done = [(at, "zankou coordinated axis complete") for at in (11.0, 12.2, 13.4)]
        hits = [(10.0, "Melee1"), (10.5, "Branch1"), (11.2, "Branch3")]
        hits += [(11.8 + index / 7, part) for index, part in enumerate(check_fight.TAIL)]
        checker = self.check(self.GOOD, done, hits + [(13.0, "Melee1"), (13.5, "Melee2")])
        self.assertEqual([at for at, _, _ in checker.faults], [13.4])
        self.assertIn("连着站场", checker.faults[0][2])


if __name__ == "__main__":
    unittest.main()
