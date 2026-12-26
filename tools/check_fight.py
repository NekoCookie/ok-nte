"""[lw] 打完一把后自动核对: 程序日志 + 战报逐段对黑羽/残虹合轴, 列出每一处失误和原因。

用法 (仓库根目录):
    .venv/Scripts/python.exe tools/check_fight.py            # 最近一把
    .venv/Scripts/python.exe tools/check_fight.py --last 5   # 最近 5 把
    .venv/Scripts/python.exe tools/check_fight.py --at 21:03 # 那个时间在打的那把 (-v 看全部出招)

不预设失误种类: 战报里黑羽打出的每一段按顺序跟正确顺序比, 对不上就列出来。
退出码: 0 没有失误, 1 有失误, 2 没法核对 (没有战报时只查日志, 结论不完整)。
"""

import argparse
import glob
import os
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))
REPORTS = "G:/0game/NTE Drive Calc/accounts"  # 战报计算器的数据目录, 只读
LOGS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")

BLACKBIRD = "GE_Player_BlackBird_"
ZANKOU = "GE_Player_Zankou_"
MOVES = {
    "Evolve_Melee1": "A1", "Evolve_Melee2": "A2", "Evolve_Melee3": "A3",
    "Evolve_Melee4": "A4", "Evolve_Melee5": "A5", "Evolve_Skill": "强化E",
    "Evolve_Branch2": "重击", "Evolve_UltraSkill": "Q2", "UltraSkill": "Q1",
}  # fmt: skip
NEXT = {
    "Q1": "A3", "A1": "A2", "A2": "A3", "A3": "A4", "A4": "A5", "A5": "强化E",
    "强化E": "重击", "重击": "A3",
}  # fmt: skip
TAIL = ("Melee5", "Melee5_1", "Melee5_2", "Melee6")
SLOW_SWITCH = 0.8  # 平时 0.5-0.6 秒
A4_HEARD_AFTER = 0.15  # 打中后这么久才听到
A4_AFTER_LEAVING = 1.3
LATE_RETURN = 0.8  # A4 打中到黑羽上场, 平时 0.7 秒左右
LATE_HEAVY = 0.36  # 残虹重击第一下平时在收工前约 0.5 秒打中
TAIL_COVERED = 1.6  # 上一套收工后 1.5-2.0 秒尾巴才打完
LOG_BREAK = 15.0  # 战斗里日志不会断这么久
STALL = 2.0  # 这么久谁都没打出伤害 (大招演出除外)


@dataclass
class Fight:
    start: float
    end: float
    lines: list = field(default_factory=list)  # (时刻, 文本)
    hits: list = field(default_factory=list)  # (时刻, 效果名)


def clock(t: float) -> str:
    return datetime.fromtimestamp(t, BEIJING).strftime("%H:%M:%S.%f")[:-5]


def read_fights() -> list[Fight]:
    seen, lines = set(), []
    for path in glob.glob(os.path.join(LOGS, "ok-script*.log")):
        with open(path, encoding="utf-8", errors="replace") as file:
            for line in file:
                if re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} ", line) and line not in seen:
                    seen.add(line)
                    at = datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f")
                    lines.append((at.replace(tzinfo=BEIJING).timestamp(), line[24:].rstrip()))
    lines.sort(key=lambda item: item[0])
    fights, current = [], None
    for at, text in lines:
        if current is not None and at - current.end > LOG_BREAK:
            fights.append(current)  # ok 被手动停过, 日志里没有脱战那一行
            current = None
        if current is None and "load_chars count" in text:
            current = Fight(at, at)
        if current is not None:
            current.lines.append((at, text))
            current.end = at
            if "out_of_combat" in text:
                fights.append(current)
                current = None
    if current is not None:
        fights.append(current)
    return fights


def read_hits(fight: Fight, folder: str) -> None:
    query = (
        "select timestamp_unix_us / 1e6, gameplay_effect_name from battle_hit_evidence "
        "where direction = 'outgoing' and timestamp_unix_us between ? and ? order by 1"
    )
    for path in glob.glob(os.path.join(folder, "*", "user_data.sqlite3")):
        base = sqlite3.connect(f"file:{path.replace(os.sep, '/')}?mode=ro", uri=True)
        try:
            span = (int((fight.start - 3) * 1e6), int((fight.end + 1) * 1e6))
            hits = [(at, name or "") for at, name in base.execute(query, span)]
        except sqlite3.Error as error:
            print(f"战报读不了: {error}")
            continue
        finally:
            base.close()
        if len(hits) > len(fight.hits):
            fight.hits = hits


def blackbird_moves(fight: Fight) -> list[list]:
    """[首中时刻, 段名, 末中时刻]; 时停会把几下记成同一时刻, 按段名合并。"""

    moves, last = [], {}
    for at, name in fight.hits:
        if not name.startswith(BLACKBIRD) or "_Extra" in name:
            continue
        move = MOVES.get(re.sub(r"(_\d)?_Damage.*", "", name[len(BLACKBIRD) :]))
        if move is None:
            continue
        previous = last.get(move)
        # 一段的几下会和下一段的头几下交错, 1 秒内的同名算同一段
        if previous is not None and at - previous[2] < 1.0:
            previous[2] = at
            continue
        last[move] = [at, move, at]
        moves.append(last[move])
    return moves


class Checker:
    def __init__(self, fight: Fight):
        self.fight = fight
        self.faults: list[tuple[float, str, str]] = []  # 时刻, 失误, 原因
        self.excused: list[tuple[float, str, str]] = []  # 被闪避打断的, 单列
        self.notes: list[tuple[float, str]] = []
        self.rounds = self.tails = 0
        # 打完以后的菜单时间不算
        self.over = min(fight.end, fight.hits[-1][0] + 0.5) if fight.hits else fight.end

    def logged(self, pattern: str, start: float, end: float):
        for at, text in self.fight.lines:
            if start <= at <= end and (found := re.search(pattern, text)):
                yield at, found

    def happened(self, pattern: str, start: float, end: float) -> bool:
        return next(self.logged(pattern, start, end), None) is not None

    def hit(self, part: str, start: float, end: float) -> list[float]:
        return [at for at, name in self.fight.hits if start <= at <= end and part in name]

    def causes(self, start: float, end: float) -> str:
        found = []
        for _, match in self.logged(r"back for A5\) end ([\d.]+)s", start, end + 0.5):
            if float(match[1]) >= SLOW_SWITCH:
                found.append(f"切回黑羽慢, {match[1]} 秒 (平时约 0.6)")
        if self.hit("Parry", start - 0.5, end):
            found.append("格挡")
        if self.hit("Tenacity", start - 0.5, end):
            found.append("倾陷")
        if self.happened("heavy not heard", start, end + 0.5):
            found.append("没听到重击")
        if self.happened("still locked", start, end):
            found.append("强化E一直没亮")
        return ", ".join(found) or "日志里没有现成原因, 要细查"

    def add(self, at: float, start: float, end: float, text: str, cause: str = "") -> None:
        if self.happened(r"Dodge (TRIGGERED|sequence)", start - 0.3, end):
            self.excused.append((at, text, "闪避"))
        else:
            self.faults.append((at, text, cause or self.causes(start, end)))

    def check_string(self, moves: list[list]) -> None:
        """黑羽每一段后面接的是不是该接的那段。"""

        broken_at = -9.0
        for index, (at, move, _) in enumerate(moves):
            following = moves[index + 1] if index + 1 < len(moves) else None
            expected = NEXT.get(move)
            if move == "A4":
                self.rounds += 1
            if expected is None or (following is None and self.over - at < 4.0):
                continue
            end, actual = (following[0], following[1]) if following else (self.over, "没有了")
            # 强化E 亮着时随时能放; Q1/Q2 从头来
            if actual in (expected, "强化E", "Q1", "Q2"):
                continue
            restarts = actual in ("A1", "A2")  # A2: A1 没打中
            # 残虹放大招等离场太久, 本来就从 A1 起; 重击被格挡吃掉时战报里没有重击, 只看日志
            if restarts and self.happened("string restarts at A1", at, end + 0.5):
                continue
            if restarts and self.happened(r"ZankouMainDps:click_ultimate end", at, end):
                self.notes.append((end, "残虹放大招占了场, 黑羽连段过期, 从 A1 重打"))
                continue
            back = self.happened("planner action Blackbird", at + 0.3, self.over)
            if following is None and not back:
                continue  # 之后没再轮到她
            if NEXT.get(expected) == actual:
                self.notes.append((at, f"{move} 之后的 {expected} 没打中, 连段没断"))
                continue
            if self.happened("witch form overlap start", at, end):
                continue
            if move in ("A1", "A2") and restarts and at - broken_at < 1.5:
                continue  # 上一处断了以后离场, 回来又从 A1 起, 不重复算
            broken_at = end
            a4_at = at if move == "A4" else None
            if move == "A3":  # A4 没打中 boss 时战报里没有, 用声音定时间
                heard = self.logged("sound cue heard: blackbird_a4", at, end)
                a4_at = next((heard_at - A4_HEARD_AFTER for heard_at, _ in heard), None)
                if a4_at is not None:
                    move, expected = "A4 (没打中 boss)", "A5"
            cause = self.late_return(a4_at, end) if a4_at is not None else ""
            # 离场那一下的闪避也会拖慢残虹上场, 她就回来晚了
            since = at - A4_AFTER_LEAVING if move == "A4" else at
            self.add(end, since, end, f"{move} 之后该接 {expected}, 实际是 {actual}", cause)

    def late_return(self, a4_at: float, end: float) -> str:
        """A4 打中以后隔多久她才上场, 太久 A5 就接不上。"""

        for back, _ in self.logged(r"back for A5\) detected", a4_at - 1, end + 0.5):
            if back - a4_at >= LATE_RETURN:
                known = self.causes(a4_at, end)
                text = f"A4 打中后 {back - a4_at:.2f} 秒黑羽才上场, 晚了 (平时约 0.7)"
                return text if known.startswith("日志里没有") else f"{text}; {known}"
        return ""

    def check_overlap(self) -> None:
        """排好 A4 离场, A4 要在她回场之前自己打出来。"""

        for back, _ in self.logged(r"back for A5\) detected", 0, 9e12):
            # 离场的写法有好几种 (大招起手, A1 起手, 接着上次), 从回场往前找
            # 残虹连放两个大招要占 12 秒以上
            leaves = self.logged(r"switch_next_char.* 黑羽 -> ", back - 25, back)
            left = max((at for at, _ in leaves), default=back - 1.5)
            if self.hit("Evolve_Melee4", left - 0.3, back):
                continue
            if self.happened("sound cue heard: blackbird_a4", left, back + 0.2):
                self.notes.append((left, "A4 场下打出但没打中"))
                continue
            due = min(back, left + A4_AFTER_LEAVING)
            self.add(left, left - 0.5, due, "离场后 A4 没在场下打出, 没有合轴")

    def check_zankou(self) -> None:
        """残虹 aza: 普攻一下 -> 重击 -> 尾巴 6 下。

        重击或整条尾巴没打出来是失误; 只少几下多半是 boss 移动打空, 只提示 (用户 2026-12-27)。"""

        played = None  # 上一套正经打的收工时刻
        for done, _ in self.logged("zankou coordinated axis complete", 0, 9e12):
            stayed = played is not None and done - played < 4.5
            stayed = stayed and not self.happened("switch_next_char", played, done - 0.01)
            if stayed and done - played < TAIL_COVERED:
                continue  # 留在场上等上一套的尾巴打完, 这一套本来就打不出东西
            begun = done - 1.5 if not stayed else max(done - 1.5, played + 1.0)
            played = done
            if self.over - done < 2.5:
                continue
            self.tails += 1
            entered = max(self.hit(ZANKOU + "Melee1_D", done - 2.5, done), default=begun)
            later = done + 12.0  # 尾巴可能在大招演出里才打完
            following = min(
                self.hit(ZANKOU + "Melee1_D", done + 0.3, later)
                + self.hit(ZANKOU + "MagicUltra", done, later)
                + [later]
            )
            heavy = self.hit(ZANKOU + "Branch", begun, min(following, done + 1.2))
            if self.hit(ZANKOU + "MagicBranch", begun, done + 1.2) and self.hit(
                ZANKOU + "MagicMelee3", done, done + 3.0
            ):
                # 重击和尾巴都打出来了, 但合轴本来不进这个状态 (用户 2026-12-27)
                self.notes.append((done, "残虹放完黄E没换人, 用黄E后的状态打了一套"))
                continue
            since = heavy[0] if heavy else done
            tail = [name for name in TAIL if self.hit(f"{ZANKOU}{name}_D", since, following)]
            if heavy and len(tail) == len(TAIL):
                if not self.hit(ZANKOU + "Branch3", begun, following):
                    self.notes.append((done, "残虹重击最后一下没打中, 尾巴正常"))
                continue
            if heavy and tail:
                missed = len(TAIL) - len(tail)
                self.notes.append((done, f"残虹尾巴有 {missed} 段没伤害, 多半是 boss 移动打空 (推断)"))
                continue
            if not tail and self.hit(ZANKOU + "MagicUltra", following, following + 0.1):
                continue  # 接着就是她自己的大招
            if self.hit("Parry", entered, done + 1.5):
                # 重击刚打完时格挡, 反击占掉的是接尾巴的那下普攻 (战报 2026-12-26/27)
                cause = "重击打完后格挡, 尾巴没接上" if heavy else "格挡反击顶掉了重击"
            elif not heavy and stayed:
                cause = "连着站场, 上一套尾巴还没打完就按了重击"
            elif heavy and self.hit(ZANKOU + "Melee2_D", entered, done):
                cause = "重击前多打了一下普攻 (A1 A2 重击)"
            elif heavy and done - heavy[0] < LATE_HEAVY:
                cause = "重击出得晚, 可能是后面那下普攻按早了没收下 (推断)"
            else:
                cause = ""
            text = "残虹没打出尾巴" if heavy else "残虹重击没打出来"
            self.add(done, min(entered, begun), min(following, done + 2.5), text, cause)

    def check_stalls(self) -> None:
        cutscenes = [
            (at - float(found[1]) - 0.5, at + 0.5)
            for at, found in self.logged(r"ult-timing .*总计 ([\d.]+)s", 0, 9e12)
        ]
        direct = [at for at, name in self.fight.hits if "Dot" not in name]
        for before, after in zip(direct, direct[1:]):
            if after - before < STALL or before < self.fight.start or after > self.over:
                continue
            if any(start < after and before < end for start, end in cutscenes):
                continue
            self.add(before, before, after, f"{after - before:.1f} 秒谁都没打出伤害")

    def check_log_only(self) -> None:
        for pattern, text in (
            (r"queued A4 only came on her return", "离场后 A4 没在场下打出, 没有合轴"),
            (r"heavy not heard", "没听到重击, 可能没打出"),
            (r"enhanced skill still locked", "强化E一直没亮"),
            (r"blackbird A3 not heard", "没听到 A3"),
        ):
            for at, _ in self.logged(pattern, 0, 9e12):
                self.add(at, at - 3, at, text)


def show(checker: Checker, verbose: bool) -> int:
    fight = checker.fight
    print(f"== {clock(fight.start)} ~ {clock(fight.end)}  {fight.end - fight.start:.0f} 秒", end="")
    if not any("BlackbirdSubDps" in text for _, text in fight.lines):
        print("  没有黑羽, 不核对")
        return 2
    moves = blackbird_moves(fight)
    if moves:
        checker.check_string(moves)
        checker.check_overlap()
        checker.check_zankou()
        checker.check_stalls()
        print(f"  黑羽 A4 打出 {checker.rounds} 次, 残虹合轴 {checker.tails} 次")
    else:
        checker.check_log_only()
        print("  没有战报, 只查了日志, 结论不完整")
    if verbose:
        print("  " + " ".join(f"{move}@{at - fight.start:.1f}" for at, move, _ in moves))
    print(f"  失误 {len(checker.faults)} 处")
    for at, text, cause in sorted(checker.faults):
        print(f"    {clock(at)}  {text}  <- {cause}")
    if checker.excused:
        print(f"  闪避打断 {len(checker.excused)} 处 (不算失误)")
        for at, text, _ in sorted(checker.excused):
            print(f"    {clock(at)}  {text}")
    for at, text in sorted(checker.notes):
        print(f"  提示 {clock(at)}  {text}")
    return 1 if checker.faults else 0 if moves else 2


def main() -> int:
    parser = argparse.ArgumentParser(description="核对最近一把的合轴失误")
    parser.add_argument("--last", type=int, default=1, help="最近几把")
    parser.add_argument("--at", help="HH:MM, 那个时间在打的那把")
    parser.add_argument("--reports", default=REPORTS, help="战报计算器的 accounts 目录")
    parser.add_argument("-v", "--verbose", action="store_true", help="列出黑羽全部出招")
    args = parser.parse_args()
    fights = [fight for fight in read_fights() if fight.end - fight.start > 5]
    if args.at:
        fights = [f for f in fights if clock(f.start)[:5] <= args.at <= clock(f.end)[:5]]
    codes = []
    for fight in fights[-args.last :]:
        read_hits(fight, args.reports)
        codes.append(show(Checker(fight), args.verbose))
    if not codes:
        print("日志里没找到这样的一把")
        return 2
    return 1 if 1 in codes else max(codes)


if __name__ == "__main__":
    sys.exit(main())
