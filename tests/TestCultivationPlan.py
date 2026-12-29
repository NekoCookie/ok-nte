import unittest

from src.lw.cultivation_plan import (
    TARGETS,
    TARGETS_BY_KEY,
    TRACKED_ITEMS,
    add_claim,
    gap_table,
    next_target,
    plan_batch,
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
            owned = add_claim(owned, target)
            current = target
            stamina += target.cost
        self.assertEqual(stamina, sum(EXPECTED.values()))
        self.assertTrue(all(stamina_gap(target, owned) == 0 for target in TARGETS))

    def test_experience_and_coins_are_managed_too(self):
        gaps = {target.key: gap for target, gap in gap_table({**OWNED, "Gold": 5_200_000})}
        self.assertEqual(gaps["exp_3"], 80)
        used = {**OWNED, **tiers("CharacterUpMaterial", 0, 0, 0)}
        self.assertGreater(stamina_gap(TARGETS_BY_KEY["exp_1"], used), 0)

    def test_batch_stays_until_another_material_is_shorter(self):
        # 橄榄枝 1120, 黑帽子 1000: 双倍打一把剩 1040 仍最缺, 第二把后 960 才换
        target, units = plan_batch(OWNED, stamina=9999)
        self.assertEqual((target.key, units), ("ability_1", 4))
        owned = add_claim(OWNED, target, units)
        self.assertEqual(next_target(owned, target).key, "ability_3")

    def test_batch_respects_stamina_and_daily_target(self):
        self.assertEqual(plan_batch(OWNED, 100)[1], 2)
        self.assertEqual(plan_batch(OWNED, 79)[1], 1)
        self.assertIsNone(plan_batch(OWNED, 39))
        self.assertEqual(plan_batch(OWNED, 306, budget=20)[1], 1)
        self.assertIsNone(plan_batch(OWNED, 306, budget=0))

    def test_boss_is_skipped_when_only_a_domain_is_affordable(self):
        full = {item: 9999 for item in TRACKED_ITEMS} | {"Gold": 99_999_999}
        owned = full | {"Worldboss_material_05": 0, "WeaponBreakMaterial_03_lv3": 17,
                        "WeaponBreakMaterial_03_lv2": 18, "WeaponBreakMaterial_03_lv1": 14}  # fmt: skip
        self.assertEqual(plan_batch(owned, 60)[0].key, "boss_5")
        self.assertEqual(plan_batch(owned, 59)[0].key, "arc_3")
        self.assertIsNone(plan_batch(full, 306))


if __name__ == "__main__":
    unittest.main()
