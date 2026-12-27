"""[lw] tools/check_nitsa.py: what counts as a fault in Nitsa's burst."""

import unittest

from tools import check_nitsa as cn

GOOD = [
    (0.0, "Sup_Skill_2"), (1.0, "Sup_Skill_3"), (1.8, "Sup_Skill1_1"), (3.1, "Sup_Skill2_1"),
    (5.2, "Sup_Skill3_2"), (6.4, "SuperSkill_End_1"), (7.7, "SuperSkill_End_4"),
    (13.2, "UltraSkill"), (14.0, "UltraSkill1"),
]  # fmt: skip


def hits(moves, buffs=None):
    buffs = {cn.SAKIRI_BUFF: 1, cn.RESOLVE: 3} if buffs is None else buffs
    return [cn.Hit(100 + at, move, 1.0, buffs) for at, move in moves]


class TestCheckNitsa(unittest.TestCase):
    def test_a_full_burst_has_no_fault_and_ends_with_the_ultimate(self):
        after = [(15.0, "Melee1_1"), (16.0, "Skill1_1")]
        bursts = cn.split_bursts(hits([(-5, "Skill1_1"), *GOOD, *after]))
        self.assertEqual(len(bursts), 1)
        self.assertEqual(bursts[0].hits[-1].move, "UltraSkill1")
        self.assertEqual(cn.faults(bursts[0]), [])

    def test_missing_parts_and_a_wasted_skill_are_reported(self):
        moves = [m for m in GOOD if m[1] not in ("Sup_Skill3_2", "SuperSkill_End_4")]
        moves.insert(4, (5.5, "Skill1_1"))
        found = " ".join(cn.faults(cn.split_bursts(hits(moves))[0]))
        for text in ("第三段", "将军最后一下", "普通E"):
            self.assertIn(text, found)

    def test_an_ultimate_without_buff_or_layers_is_reported(self):
        found = " ".join(cn.faults(cn.split_bursts(hits(GOOD, {cn.RESOLVE: 1}))[0]))
        self.assertIn("1 层决心", found)
        self.assertIn("没吃到早雾", found)

    def test_a_burst_without_ultimate_is_only_a_fault_under_the_buff(self):
        moves = GOOD[:-2]
        self.assertEqual(cn.faults(cn.split_bursts(hits(moves, {}))[0]), [])
        self.assertIn("没放大招", cn.faults(cn.split_bursts(hits(moves))[0])[0])

    def test_a_kept_ultimate_is_only_pointed_out(self):
        for moves, buffs, kept in ((GOOD[:-2], {}, True), (GOOD, {}, False), (GOOD[:-2], None, False)):
            self.assertEqual(cn.kept_ultimate(cn.split_bursts(hits(moves, buffs))[0]), kept)

    def test_an_ultimate_that_hit_nothing_is_reported(self):
        line = "2026-12-27 21:25:08,921 INFO TaskExecutor NitsaMainDps:click_ultimate end 4.5"
        ends = cn.ultimate_ends([line, line, "other"], 0, 4e9)
        self.assertEqual(len(ends), 1)
        self.assertEqual(cn.empty_ultimates(ends, []), ends)
        self.assertEqual(cn.empty_ultimates(ends, [cn.Hit(ends[0] - 1, "UltraSkill1", 1, {})]), [])

    def test_two_rounds_are_split(self):
        second = [(at + 40, move) for at, move in GOOD]
        self.assertEqual(len(cn.split_bursts(hits(GOOD + second))), 2)


if __name__ == "__main__":
    unittest.main()
