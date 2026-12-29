import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.lw.cultivation_plan import (
    TARGETS,
    TARGETS_BY_KEY,
    TRACKED_ITEMS,
    CultivationStore,
    gap_table,
    next_target,
    stamina_gap,
)


def tiers(prefix, *amounts):
    return {f"{prefix}_lv{level}": amount for level, amount in enumerate(amounts, 1)}


# 2026-12-29 的真实库存; 期望体力是 NTE Drive Calc 求解器对同一份库存的结果。
OWNED = {
    **tiers("SkillUpMaterial_01", 26, 30, 7),
    **tiers("SkillUpMaterial_02", 57, 79, 4),
    **tiers("SkillUpMaterial_03", 34, 42, 10),
    **tiers("SkillUpMaterial_04", 67, 82, 0),
    **tiers("SkillUpMaterial_05", 70, 39, 13),
    **tiers("WeaponBreakMaterial_01", 37, 30, 9),
    **tiers("WeaponBreakMaterial_02", 20, 6, 0),
    **tiers("WeaponBreakMaterial_03", 22, 33, 11),
    **tiers("WeaponBreakMaterial_05", 28, 18, 6),
    **tiers("CharacterUpMaterial", 3, 241, 671),
    **tiers("WeaponUpMaterial", 3, 122, 574),
    **{f"Worldboss_material_{i:02d}": n for i, n in enumerate((80, 89, 83, 94, 73, 82, 82), 1)},
    "Gold": 6825624,
}
EXPECTED = {
    "ability_1": 1120, "ability_2": 840, "ability_3": 1000, "ability_4": 880, "ability_5": 880,
    "arc_1": 80, "arc_2": 400, "arc_3": 40, "arc_4": 480, "arc_5": 200,
    "boss_1": 60, "boss_3": 60, "boss_5": 120, "boss_6": 60, "boss_7": 60,
}  # fmt: skip


class TestCultivationPlan(unittest.TestCase):
    def test_gaps_match_the_calculator_solver(self):
        gaps = {target.key: gap for target, gap in gap_table(OWNED)}
        self.assertEqual(gaps, EXPECTED)

    def test_order_is_by_stamina_and_a_tie_keeps_the_current_target(self):
        self.assertEqual(next_target(OWNED).key, "ability_1")
        values = [gap for _, gap in gap_table(OWNED)]
        self.assertEqual(values, sorted(values, reverse=True))

        tied = {**OWNED, "SkillUpMaterial_01_lv1": 999, "SkillUpMaterial_01_lv2": 999,
                "SkillUpMaterial_01_lv3": 999, "SkillUpMaterial_03_lv3": 999}  # fmt: skip
        self.assertEqual(next_target(tied).key, "ability_4")
        self.assertEqual(next_target(tied, TARGETS_BY_KEY["ability_5"]).key, "ability_5")
        self.assertEqual(next_target(tied, TARGETS_BY_KEY["arc_2"]).key, "ability_4")

    def test_farming_always_the_largest_gap_fills_everything(self):
        owned, current, stamina = dict(OWNED), None, 0
        while (target := next_target(owned, current)) is not None:
            for item, amount in target.drops.items():
                owned[item] = owned.get(item, 0) + amount
            current = target
            stamina += target.cost
        self.assertEqual(stamina, sum(EXPECTED.values()))
        self.assertTrue(all(stamina_gap(target, owned) == 0 for target in TARGETS))

    def test_experience_and_coins_are_managed_too(self):
        gaps = {target.key: gap for target, gap in gap_table({**OWNED, "Gold": 5_200_000})}
        self.assertEqual(gaps["exp_3"], 80)
        used = {**OWNED, **tiers("CharacterUpMaterial", 0, 0, 0)}
        self.assertGreater(stamina_gap(TARGETS_BY_KEY["exp_1"], used), 0)


class TestCultivationStore(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "state.json")

    def test_claims_survive_a_restart_and_stay_with_their_account(self):
        CultivationStore(self.path).sync("a", OWNED)
        CultivationStore(self.path).sync("b", {})
        CultivationStore(self.path).record_claim("a", TARGETS_BY_KEY["ability_1"], units=2)

        reopened = CultivationStore(self.path)
        self.assertEqual(reopened.owned("a")["SkillUpMaterial_01_lv3"], 9)
        self.assertEqual(reopened.account("a")["claims"], {"ability_1": 2})
        self.assertEqual(reopened.owned("b")["SkillUpMaterial_01_lv3"], 0)

    def test_new_sync_replaces_the_estimates(self):
        store = CultivationStore(self.path)
        store.sync("a", OWNED)
        store.record_claim("a", TARGETS_BY_KEY["boss_5"])
        store.sync("a", {"Worldboss_material_05": 80, "SkillUpMaterial_Selectbox": 213})
        self.assertEqual(store.owned("a")["Worldboss_material_05"], 80)
        self.assertEqual(store.account("a")["claims"], {})
        self.assertEqual(set(store.owned("a")), TRACKED_ITEMS)

    def test_never_synced_or_damaged_file_is_not_an_empty_bag(self):
        store = CultivationStore(self.path)
        self.assertIsNone(store.owned("a"))
        with self.assertRaises(ValueError):
            store.record_claim("a", TARGETS[0])
        Path(self.path).write_text("{broken", encoding="utf-8")
        self.assertIsNone(store.owned("a"))


if __name__ == "__main__":
    unittest.main()
