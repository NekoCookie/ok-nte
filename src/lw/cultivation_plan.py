"""[lw] 养成: 算材料缺口, 选最缺的副本, 记账存盘 (用户 2026-12-30 定)。

目标: 任意新角色能立刻拉满 (角色 80 级, 4 个技能 10 级, 一把五星弧盘 80 级)。
周本材料, 怪物材料和各种自选箱都不算。缺口按体力比大小, 同样缺时留在当前副本。

库存来自背包识别; 两次识别之间每领一次奖励按掉落表记账并立刻存盘, 重启后接着刷。
世界 BOSS 的掉落数是社区平均值, 下次识别背包时整份覆盖, 误差不会累积。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from ok import Logger

logger = Logger.get_logger(__name__)

STATE_PATH = os.path.join("configs", "lw_cultivation.json")
_BEIJING = timezone(timedelta(hours=8))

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


def next_target(owned: dict[str, int], current: Target | None = None) -> Target | None:
    """最缺的项目, 全都够了返回 None; 当前项目仍并列最缺时不换, 省一次传送。"""
    gaps = gap_table(owned)
    if not gaps:
        return None
    if current is not None and stamina_gap(current, owned) == gaps[0][1]:
        return current
    return gaps[0][0]


class CultivationStore:
    """按游戏账号存库存; 没识别过背包的账号没有库存, 不能当成全是 0 去刷。"""

    def __init__(self, path: str = STATE_PATH):
        self.path = path

    def _load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as file:
                state = json.load(file)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            logger.warning(f"养成库存文件读不了, 需要重新同步: {error}")
            return {}
        return state if isinstance(state, dict) else {}

    def _save(self, state: dict) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as file:
            json.dump(state, file, ensure_ascii=False, indent=1)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, self.path)

    def account(self, uid: str) -> dict | None:
        record = self._load().get(uid)
        if not isinstance(record, dict) or not isinstance(record.get("owned"), dict):
            return None
        return record

    def owned(self, uid: str) -> dict[str, int] | None:
        record = self.account(uid)
        return None if record is None else dict(record["owned"])

    def sync(self, uid: str, amounts: dict[str, int], now: datetime | None = None) -> None:
        """整份覆盖为背包识别结果; 识别完整个背包后没见到的材料就是 0。"""
        now = now.astimezone(_BEIJING) if now else datetime.now(_BEIJING)
        state = self._load()
        state[uid] = {
            "synced_at": now.isoformat(timespec="seconds"),
            "owned": {item: int(amounts.get(item, 0)) for item in sorted(TRACKED_ITEMS)},
            "claims": {},
        }
        self._save(state)

    def record_claim(self, uid: str, target: Target, units: int = 1) -> dict[str, int]:
        """领到奖励后立刻记账存盘, 返回新库存; 双倍奖励 units=2。"""
        state = self._load()
        record = state.get(uid)
        if not isinstance(record, dict) or not isinstance(record.get("owned"), dict):
            raise ValueError("还没有同步过背包库存")
        owned = record["owned"]
        for item, amount in target.drops.items():
            owned[item] = owned.get(item, 0) + amount * units
        claims = record.setdefault("claims", {})
        claims[target.key] = claims.get(target.key, 0) + units
        self._save(state)
        return dict(owned)
