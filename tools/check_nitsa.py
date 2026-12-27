"""[lw] 打完一把后自动核对妮夏主C的爆发: 层数, 将军, 大招, 早雾 buff, 有没有白按普通 E。

用法 (仓库根目录):
    .venv/Scripts/python.exe tools/check_nitsa.py            # 最近一把
    .venv/Scripts/python.exe tools/check_nitsa.py --last 3

只看战报里打中的; 退出码: 0 没有失误, 1 有失误, 2 没法核对。
"""

import argparse
import glob
import json
import os
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.check_fight import LOGS, REPORTS, clock, read_fights

NITSA = "GE_Player_Nitsa_"
SAKIRI_BUFF = "Buff_Sagiri003_QDamUp_C"
HANIEL_BUFF = "Buff_Haniel_UltraSkill_Atkup_C"
RESOLVE = "Buff_Nitsa078_Xinling_C"
BURST_GAP = 12.0  # 进超共感后这么久没有下一段就算断了


@dataclass
class Hit:
    at: float
    move: str
    damage: float
    buffs: dict


@dataclass
class Burst:
    start: float
    hits: list = field(default_factory=list)

    def has(self, prefix: str) -> list:
        return [hit for hit in self.hits if hit.move.startswith(prefix)]


def read_nitsa(fight, folder: str) -> list[Hit]:
    query = (
        "select timestamp_unix_us / 1e6, gameplay_effect_name, total_damage, raw_hit_json "
        "from battle_hit_evidence where direction = 'outgoing' "
        "and timestamp_unix_us between ? and ? order by 1"
    )
    best = []
    for path in glob.glob(os.path.join(folder, "*", "user_data.sqlite3")):
        base = sqlite3.connect(f"file:{path.replace(os.sep, '/')}?mode=ro", uri=True)
        try:
            span = (int((fight.start - 3) * 1e6), int((fight.end + 1) * 1e6))
            rows = base.execute(query, span).fetchall()
        except sqlite3.Error as error:
            print(f"战报读不了: {error}")
            continue
        finally:
            base.close()
        best = max(best, rows, key=len)
    hits = []
    for at, name, damage, raw in best:
        if not (name or "").startswith(NITSA):
            continue
        native = (json.loads(raw or "{}").get("native_capture") or {}).get("rawHit") or {}
        effects = (native.get("attackerEffects") or {}).get("effects") or []
        move = name.removeprefix(NITSA).removesuffix("_Damage")
        hits.append(Hit(at, move, damage, {e["name"]: e["stacks"] for e in effects}))
    return hits


def split_bursts(hits: list[Hit]) -> list[Burst]:
    """从进超共感到大招 (没放大招就到将军) 算一轮。"""

    bursts, current = [], None
    for hit in hits:
        if hit.move == "Sup_Skill_2" and (current is None or hit.at - current.start > 3):
            current = Burst(hit.at)
            bursts.append(current)
        if current is None or hit.move.startswith("Passive"):
            continue
        ended = current.has("UltraSkill") and not hit.move.startswith("UltraSkill")
        if ended or (current.hits and hit.at - current.hits[-1].at > BURST_GAP):
            current = None
            continue
        current.hits.append(hit)
    return bursts


def faults(burst: Burst) -> list[str]:
    found = []
    checkmate, ultimate = burst.has("SuperSkill_End_4"), burst.has("UltraSkill")
    if not burst.has("Sup_Skill3"):
        found.append("强化E第三段没打中")
    if not checkmate:
        found.append("将军最后一下没打出来")
    done = checkmate[0].at if checkmate else burst.hits[-1].at
    if any(hit.at < done for hit in burst.has("Skill1_1")):
        found.append("爆发中间白放了一次普通E (不加点数)")
    if not ultimate:
        if SAKIRI_BUFF in burst.hits[-1].buffs:
            found.append("早雾 buff 在, 但没放大招")
        return found
    buffs = ultimate[0].buffs
    if buffs.get(RESOLVE, 0) < 3:
        found.append(f"大招只带了 {buffs.get(RESOLVE, 0)} 层决心")
    if SAKIRI_BUFF not in buffs:
        found.append("大招没吃到早雾 buff")
    return found


def kept_ultimate(burst: Burst) -> bool:
    """没有早雾 buff 就爆发, 大招留着: 是设计, 只提示。"""

    return (
        bool(burst.has("SuperSkill_End_4"))
        and not burst.has("UltraSkill")
        and SAKIRI_BUFF not in burst.hits[-1].buffs
    )


def ultimate_ends(lines, start: float, end: float) -> list[float]:
    """程序日志里妮夏每次放完大招的时刻。"""

    found = set()
    for line in lines:
        if "NitsaMainDps:click_ultimate end" in line:
            at = datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f")
            at = at.replace(tzinfo=timezone(timedelta(hours=8))).timestamp()
            if start <= at <= end + 5:
                found.add(at)
    return sorted(found)


def empty_ultimates(ends: list[float], hits: list[Hit]) -> list[float]:
    """放了却一下都没打中的大招, 多半是放晚了, boss 已经死了。"""

    landed = [hit.at for hit in hits if hit.move.startswith("UltraSkill")]
    return [end for end in ends if not any(-9 < at - end < 4 for at in landed)]


def read_ultimate_ends(fight) -> list[float]:
    lines = []
    for path in glob.glob(os.path.join(LOGS, "ok-script*.log")):
        with open(path, encoding="utf-8", errors="replace") as log:
            lines += [line for line in log if "NitsaMainDps:click_ultimate end" in line]
    return ultimate_ends(lines, fight.start, fight.end)


def show(fight, folder: str = REPORTS) -> int:
    hits = read_nitsa(fight, folder)
    if not hits:
        print("  战报里没有妮夏的命中, 没法核对")
        return 2
    bursts = split_bursts(hits)
    bad = 0
    for number, burst in enumerate(bursts, 1):
        found = faults(burst)
        if number == len(bursts) and fight.end - burst.start < 12:
            print(f"  第 {number} 轮 {clock(burst.start)}: 打到一半战斗就结束了, 不算")
            continue
        bad += len(found)
        ultimate = burst.has("UltraSkill")
        haniel = ultimate and HANIEL_BUFF in ultimate[0].buffs
        total = sum(hit.damage for hit in burst.hits) / 1e4
        extra = f"{total:.0f} 万" + (", 大招也吃到哈尼娅" if haniel else "")
        print(f"  第 {number} 轮 {clock(burst.start)}: {'; '.join(found) or '没有失误'} ({extra})")
        if kept_ultimate(burst):
            print("    提示: 这轮没有早雾 buff, 大招留着没放; 看后面多久放出来")
    for at in empty_ultimates(read_ultimate_ends(fight), hits):
        bad += 1
        print(f"  {clock(at)} 妮夏大招放完了, 但一下都没打中 (放晚了, 或者 boss 已经死了)")
    if not bursts:
        print("  整把没进过超共感")
        return 1
    return 1 if bad else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="核对最近一把妮夏的爆发")
    parser.add_argument("--last", type=int, default=1, help="最近几把")
    parser.add_argument("--reports", default=REPORTS, help="战报计算器的 accounts 目录")
    args = parser.parse_args()
    fights = [fight for fight in read_fights() if fight.end - fight.start > 5]
    codes = []
    for fight in fights[-args.last :]:
        print(f"{clock(fight.start)} ~ {clock(fight.end)}")
        codes.append(show(fight, args.reports))
    return max(codes, default=2)


if __name__ == "__main__":
    sys.exit(main())
