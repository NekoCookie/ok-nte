"""[lw] 养成: 算材料缺口, 选最缺的副本 (用户 2026-12-30 定)。

目标: 任意新角色能立刻拉满 (角色 80 级, 4 个技能 10 级, 一把五星弧盘 80 级)。
周本材料, 怪物材料和各种自选箱都不算。缺口按体力比大小, 同样缺时留在当前副本。

库存每次开刷前和换副本时直接读背包 (cultivation_bag.py), 不存盘: 重启后重读就是最新的。
同一个副本里连着领的几次按掉落表估算, 世界 BOSS 的掉落数是社区平均值。
"""

from __future__ import annotations

from dataclasses import dataclass, field

KIND_EXP = "exp"
KIND_ABILITY = "ability"
KIND_ARC = "arc"
KIND_BOSS = "boss"
GOLD = "Gold"
MAX_RUNS = 9999


@dataclass(frozen=True)
class Target:
    """一个副本选项。need 按材料件数, 低档 3 合 1 往上折; exp_need 按经验值, 各档按面额相加。"""

    key: str
    label: str
    kind: str
    index: int  # 同类副本里的序号, 从 1 开始
    cost: int  # 一份奖励的体力
    drops: dict[str, int] = field(hash=False)
    need: tuple[tuple[str, int], ...] = ()  # 从低档到高档
    exp_need: int = 0
    exp_values: tuple[tuple[str, int], ...] = ()


def _tiers(prefix: str) -> list[str]:
    return [f"{prefix}_lv{level}" for level in (1, 2, 3)]


def _tiered(kind, prefix, index, label, amounts):
    ids = _tiers(f"{prefix}_{index:02d}")
    # 鉴别 7 的掉落
    drops = dict(zip(ids, (2, 3, 1))) | {GOLD: 8500}
    return Target(f"{kind}_{index}", label, kind, index, 40, drops, tuple(zip(ids, amounts)))


def _exp(index, prefix, label, drops, exp_need, values):
    ids = _tiers(prefix)
    return Target(
        f"{KIND_EXP}_{index}", label, KIND_EXP, index, 40, dict(zip(ids, drops)) | {GOLD: 8000},
        exp_need=exp_need, exp_values=tuple(zip(ids, values)),
    )  # fmt: skip


def _boss(index, label):
    item = f"Worldboss_material_{index:02d}"
    return Target(
        f"{KIND_BOSS}_{index}", label, KIND_BOSS, index, 60, {item: 9, GOLD: 13125}, ((item, 86),)
    )


TARGETS: tuple[Target, ...] = (
    *(
        _tiered(KIND_ABILITY, "SkillUpMaterial", i, label, (40, 40, 64))
        for i, label in enumerate(("橄榄枝", "白蔷薇", "黑帽子", "心跳夜", "第二人"), 1)
    ),
    *(
        _tiered(KIND_ARC, "WeaponBreakMaterial", i, label, (14, 18, 18))
        for i, label in enumerate(("苹果核", "螺旋乐", "液态梦", "冷点心", "戏剧芯"), 1)
    ),
    *(
        _boss(i, label)
        for i, label in enumerate(
            (
                "倾诉花种",
                "上膛骑士火花塞",
                "妄想彼端的一页",
                "水月色拨片",
                "护巢残片",
                "斑斓的票根",
                "海之泪",
            ),
            1,
        )
    ),
    _exp(1, "CharacterUpMaterial", "角色经验", (5, 4, 10), 6_180_000, (1000, 5000, 20000)),
    _exp(2, "WeaponUpMaterial", "弧盘经验", (10, 8, 10), 3_640_330, (500, 2500, 10000)),
    Target(f"{KIND_EXP}_3", "甲硬币", KIND_EXP, 3, 40, {GOLD: 120_000}, ((GOLD, 5_328_150),)),
)
TARGETS_BY_KEY = {target.key: target for target in TARGETS}
TRACKED_ITEMS = frozenset(
    item for target in TARGETS for item, _ in (*target.need, *target.exp_values)
)


def _satisfied(target: Target, owned: dict[str, int], runs: int) -> bool:
    def amount(item):
        return owned.get(item, 0) + runs * target.drops.get(item, 0)

    if target.exp_need:
        return sum(amount(item) * value for item, value in target.exp_values) >= target.exp_need
    crafted = 0
    for item, need in target.need:
        left = amount(item) + crafted - need
        if left < 0:
            return False
        crafted = left // 3
    return True


def runs_needed(target: Target, owned: dict[str, int]) -> int:
    """还要领几份奖励才够; 多刷一份只会更接近, 所以可以二分。"""
    if _satisfied(target, owned, 0):
        return 0
    low, high = 0, MAX_RUNS
    while high - low > 1:
        middle = (low + high) // 2
        if _satisfied(target, owned, middle):
            high = middle
        else:
            low = middle
    return high


def stamina_gap(target: Target, owned: dict[str, int]) -> int:
    return runs_needed(target, owned) * target.cost


def gap_table(owned: dict[str, int]) -> list[tuple[Target, int]]:
    """还缺的项目和体力, 从大到小; 体力相同按 TARGETS 的顺序。"""
    gaps = [(target, stamina_gap(target, owned)) for target in TARGETS]
    return sorted((gap for gap in gaps if gap[1] > 0), key=lambda gap: -gap[1])


def next_target(
    owned: dict[str, int], current: Target | None = None, stamina: int | None = None
) -> Target | None:
    """最缺的项目, 全都够了返回 None; 当前项目仍并列最缺时不换, 省一次传送。

    给了 stamina 就只看这点体力打得起的 (世界 BOSS 一份要 60)。
    """
    gaps = [gap for gap in gap_table(owned) if stamina is None or gap[0].cost <= stamina]
    if not gaps:
        return None
    if current is not None and (current, gaps[0][1]) in gaps:
        return current
    return gaps[0][0]


def plan_batch(
    owned: dict[str, int], stamina: int, budget: int | None = None, current: Target | None = None
) -> tuple[Target, int] | None:
    """下一个副本和在里面连着领几份, 打到它不再最缺, 体力不够或到目标消耗为止。

    异象界域一把能领两份 (双倍), 缺两份以上就按一把两份算, 打完一把再比。
    """
    target = next_target(owned, current, stamina)
    if target is None or (budget is not None and budget <= 0):
        return None
    units = 0
    while True:
        fight = 1
        if target.kind != KIND_BOSS and runs_needed(target, owned) >= 2:
            fight = 2 if stamina >= 2 * target.cost else 1
            if budget is not None and budget <= target.cost:
                fight = 1
        units += fight
        stamina -= fight * target.cost
        owned = add_claim(owned, target, fight)
        if budget is not None:
            budget -= fight * target.cost
            if budget <= 0:
                break
        if next_target(owned, target, stamina) is not target:
            break
    return target, units


def add_claim(owned: dict[str, int], target: Target, units: int = 1) -> dict[str, int]:
    """领到奖励后的库存估算, 双倍奖励 units=2; 下次读背包时换成真实数量。"""
    owned = dict(owned)
    for item, amount in target.drops.items():
        owned[item] = owned.get(item, 0) + amount * units
    return owned
