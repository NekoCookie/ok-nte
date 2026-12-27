"""[lw] 排球接入日常: 先把经验刷到 0, 经验局没输再打周赛 (用户 2026-12-28 定)。

两个数都在 F5 -> 都市闲趣 页面上:
- 都市活力 "0/700": 刷经验消耗, 每周一 5 点刷新, 剩 0 就是刷完了。
- 大亨计划激励金 "1,150,000/1,150,000": 周赛夺冠一次约 95 万, 14 天刷新, 左边到了右边就是满。
上限都从画面读, 以后涨了不用改。

周赛每周一届, 中途输了不能重来, 所以经验局输过 1 把当天就不打周赛, 记失败让日常发通知;
一开始就没经验可刷时, 先打几把经验关试手。

日常里只显示"每周开始运行日"; 打球参数沿用"排球之星"自己的设置。单独运行时这里都不生效。
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from datetime import date, timedelta

from ok import CannotFindException, Logger

from src.lw.daily_progress import game_day
from src.lw.volleyball_exp import ExpPage
from src.lw.volleyball_weekly import weekly_text

logger = Logger.get_logger(__name__)

CONF_START_DAY = "每周开始运行日"  # 与异象巡礼同名
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
DEFAULT_START_DAY = "周一"
WEEKLY_RECORD_PATH = os.path.join("configs", "lw_volleyball_weekly.json")
CHAMPION = "获得冠军"

# 第一批把数的估计: 用户说 700 约 30 把; 之后按实际消耗算。
FIRST_MATCH_COST = 700 / 30
MAX_EXP_BATCHES = 5
TRIAL_WINS = 3
TRIAL_MAX_MATCHES = 6  # 有没认出胜负的就多打几把, 仍凑不够 3 胜则不打周赛

INCENTIVE_RE = re.compile(r"(\d[\d,.]*)/(\d[\d,.]*)")
VITALITY_RE = re.compile(r"(\d+)[/|lI](\d+)")


def _numbers(pattern: re.Pattern, text: str) -> tuple[int, int] | None:
    text = re.sub(r"\s+", "", text).translate(str.maketrans("／，", "/,"))
    match = pattern.search(text)
    if match is None:
        return None
    value, limit = (int(re.sub(r"\D", "", group)) for group in match.groups())
    return (value, limit) if limit > 0 else None


@dataclass(frozen=True)
class CityFun:
    incentive: int
    incentive_limit: int
    vitality: int
    vitality_limit: int

    @property
    def incentive_full(self) -> bool:
        return self.incentive >= self.incentive_limit


def parse_city_fun(incentive_text: str, vitality_text: str) -> CityFun | None:
    incentive = _numbers(INCENTIVE_RE, incentive_text)
    vitality = _numbers(VITALITY_RE, vitality_text)
    return CityFun(*incentive, *vitality) if incentive and vitality else None


def game_week() -> str:
    """当前游戏周的周一, 周一北京时间 5 点换周。"""
    day = date.fromisoformat(game_day())
    return (day - timedelta(days=day.weekday())).isoformat()


def load_weekly_result(account: str, path: str | None = None) -> str | None:
    """这个账号本周的周赛结果; 本周还没打完一届返回 None。"""
    record = _load_records(path or WEEKLY_RECORD_PATH).get(account)
    if isinstance(record, dict) and record.get("week") == game_week():
        return record.get("result")
    return None


def save_weekly_result(account: str, week: str, result: str, path: str | None = None) -> None:
    path = path or WEEKLY_RECORD_PATH
    records = _load_records(path)
    records[account] = {"week": week, "result": result}
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(f"{path}.tmp", "w", encoding="utf-8") as file:
            json.dump(records, file, ensure_ascii=False, indent=1)
        os.replace(f"{path}.tmp", path)
    except OSError as error:
        # 没存上只会下次多进一次球场, 结算页会说明这届已结束
        logger.warning(f"周赛结果存盘失败: {error}")


def _load_records(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as file:
            records = json.load(file)
    except (OSError, ValueError):
        return {}
    return records if isinstance(records, dict) else {}


class ExpSegment:
    """日常里的一段经验局: 打够就离开球场, 不像单独运行那样一直循环。"""

    STALL_SECONDS = 120.0
    MAX_REPEATED_RESULTS = 20

    def __init__(self, matches: int, wins_needed: int = 0):
        self.max_matches = matches
        self.wins_needed = wins_needed  # 试手: 够这么多胜场或输 1 把就停
        self.matches = self.wins = self.losses = 0
        self.left = False
        self._repeats = 0
        self._unknown_since = None
        self._unknown_for = 0.0
        self._last_check = 0.0

    def record(self, won: bool | None) -> None:
        self.matches += 1
        self.wins += won is True
        self.losses += won is False
        self._repeats = 0

    def repeated_result(self) -> bool:
        """点了重新开始, 同一个结算页还在; 次数太多返回 True。"""
        self._repeats += 1
        return self._repeats > self.MAX_REPEATED_RESULTS

    @property
    def finished(self) -> bool:
        if self.matches >= self.max_matches:
            return True
        return bool(self.wins_needed) and (self.losses > 0 or self.wins >= self.wins_needed)

    def stalled(self, now: float, unknown_since: float | None) -> bool:
        """画面连续认不出太久; 每次最多计 5 秒, 暂停的时间不算进去。"""
        if unknown_since is None or unknown_since != self._unknown_since:
            self._unknown_since, self._unknown_for = unknown_since, 0.0
        else:
            self._unknown_for += min(now - self._last_check, 5.0)
        self._last_check = now
        return self._unknown_for >= self.STALL_SECONDS


class VolleyballDailyMixin:
    INFO_INCENTIVE = "大亨激励"
    INFO_VITALITY = "都市活力"
    CITY_FUN_TITLE_ROI = (0.205, 0.115, 0.350, 0.190)
    CITY_FUN_INCENTIVE_ROI = (0.390, 0.128, 0.655, 0.168)
    CITY_FUN_VITALITY_ROI = (0.712, 0.128, 0.792, 0.168)
    CITY_FUN_UID_ROI = (0.0, 0.970, 0.110, 1.0)
    EXP_LEAVE_SECONDS = 30.0

    _lw_exp_segment: ExpSegment | None = None

    @classmethod
    def setup_config(cls, instance, daily=False):
        """日常设置页只放开始日; 独立任务的设置仍由任务自己声明。"""
        if not daily:
            return
        instance.default_config.update({CONF_START_DAY: DEFAULT_START_DAY})
        instance.config_type.update({CONF_START_DAY: {"type": "drop_down", "options": WEEKDAYS}})
        instance.config_description.update(
            {
                CONF_START_DAY: "仅在所选星期至周日运行, 本周更早的日期会跳过; 凌晨5点前算前一天。\n"
                "先刷经验到都市活力为0, 经验局没输再打周赛; 输过1把当天不打周赛并通知。\n"
                "没有经验可刷时先打3把试手, 全赢才打周赛。\n"
                "大亨激励已满或本周已打过则不打周赛。打球参数沿用排球之星里的设置。"
            }
        )

    def lw_daily_config(self, daily_config) -> dict:
        """日常里实际用的配置; 调用时 self.config 还是任务自己的配置。"""
        return {
            **self.config,
            **daily_config,
            self.CONF_MODE: self.MODE_WEEKLY,
            self.CONF_WEEKLY_THEN_EXP: False,
        }

    def lw_is_daily_run(self) -> bool:
        return self.config.get(CONF_START_DAY) is not None

    def lw_run_daily_volleyball(self) -> bool | None:
        start_day = self.config.get(CONF_START_DAY)
        today = date.fromisoformat(game_day()).weekday()
        if today < WEEKDAYS.index(start_day):
            self.lw_skip_today(f"今天{WEEKDAYS[today]}, 设置为从{start_day}开始")
            return None

        week = game_week()
        status, account = self.lw_read_city_fun()
        weekly_result = load_weekly_result(account)
        if status.vitality == 0 and not self._lw_weekly_wanted(status, weekly_result):
            reason = "大亨激励已满" if status.incentive_full else f"本周周赛已打过({weekly_result})"
            self.lw_skip_today(f"经验已刷完, {reason}")
            return None

        if status.vitality > 0:
            losses, status = self._lw_farm_exp(status, week)
            if game_week() != week:
                self.log_info("刷经验时过了周一5点, 新一周的留到下次日常")
                return True
            if not self._lw_weekly_wanted(status, weekly_result):
                return True
            if losses:
                return self._lw_daily_fail(f"刷经验输了 {losses} 把, 今天没打周赛")
        else:
            self.info_set(self.INFO_LEVEL_STATUS, f"周赛前试手 {TRIAL_WINS} 把")
            trial = self._lw_play_exp(ExpSegment(TRIAL_MAX_MATCHES, wins_needed=TRIAL_WINS))
            if trial.losses:
                return self._lw_daily_fail("周赛前试手输了, 今天没打周赛")
            if trial.wins < TRIAL_WINS:
                return self._lw_daily_fail(
                    f"周赛前试手 {trial.matches} 把只认出 {trial.wins} 胜, 今天没打周赛"
                )
        return self._lw_play_weekly(account)

    @staticmethod
    def _lw_weekly_wanted(status: CityFun, weekly_result: str | None) -> bool:
        return not status.incentive_full and weekly_result is None

    def _lw_daily_fail(self, reason: str) -> bool:
        self.info_set(self.INFO_DAILY_FAILURE_REASON, reason)
        self.log_warning(reason)
        return False

    def lw_read_city_fun(self) -> tuple[CityFun, str]:
        """F5 -> 都市闲趣, 读激励和活力, 以及左下角 UID(分账号记周赛结果用)。"""

        def text(roi) -> str:
            boxes = self.ocr(box=self.box_of_screen(*roi)) or []
            return "".join(weekly_text(b) for b in sorted(boxes, key=lambda b: b.x))

        def open_page():
            self.openF5panel()
            self.operate_click(*self.pos.panels.f5.hobbies)
            return self.wait_until(
                lambda: "都市闲趣" in text(self.CITY_FUN_TITLE_ROI), time_out=5
            )

        if not self.retry_on_action(open_page, self.ensure_main):
            raise CannotFindException("F5 里没能打开都市闲趣")

        last = None

        def read():
            # 连续两次一样才算, 避开打开动画中的数字。
            nonlocal last
            previous = last
            last = parse_city_fun(
                text(self.CITY_FUN_INCENTIVE_ROI), text(self.CITY_FUN_VITALITY_ROI)
            )
            return last if last is not None and last == previous else None

        status = self.wait_until(read, time_out=8)
        if not status:
            from src.lw.hunter_treasure import save_diag_frame

            shot = save_diag_frame(self.frame, "volleyball_city_fun_unread")
            raise CannotFindException(f"都市闲趣里的大亨激励或都市活力没读出来, 现场图: {shot}")
        uid = re.search(r"\d{6,}", text(self.CITY_FUN_UID_ROI))
        self.info_set(self.INFO_INCENTIVE, f"{status.incentive}/{status.incentive_limit}")
        self.info_set(self.INFO_VITALITY, f"{status.vitality}/{status.vitality_limit}")
        self.ensure_main()
        return status, uid.group(0) if uid else "default"

    def _lw_farm_exp(self, status: CityFun, week: str) -> tuple[int, CityFun]:
        """刷到活力为 0, 返回 (输的把数, 最后读到的数); 中途换周也停。"""
        losses = 0
        cost = FIRST_MATCH_COST
        for _ in range(MAX_EXP_BATCHES):
            segment = self._lw_play_exp(ExpSegment(max(1, math.ceil(status.vitality / cost))))
            losses += segment.losses
            before = status.vitality
            status, _ = self.lw_read_city_fun()
            if status.vitality == 0 or game_week() != week:
                return losses, status
            used = before - status.vitality
            if used <= 0:
                raise RuntimeError(f"刷了 {segment.matches} 把经验, 都市活力没有减少, 已停止")
            cost = used / segment.matches
        raise RuntimeError(f"刷了 {MAX_EXP_BATCHES} 批经验, 都市活力还剩 {status.vitality}, 已停止")

    def _lw_play_exp(self, segment: ExpSegment) -> ExpSegment:
        self._lw_mode_override = self.MODE_EXP
        self._lw_exp_segment = segment
        try:
            if not self.lw_enter_exp():
                raise RuntimeError("没能从大世界进入刷经验的球场")
            self.auto_play()
        finally:
            self._lw_exp_segment = None
            self._lw_mode_override = None
        self.log_info(f"经验局 {segment.matches} 把: 赢 {segment.wins}, 输 {segment.losses}")
        return segment

    def _lw_play_weekly(self, account: str) -> bool:
        week = game_week()
        if not self.lw_enter_weekly():
            raise RuntimeError("没能从大世界进入周赛的球场")
        self.auto_play()
        champion = self.lw_weekly_result() == CHAMPION
        result = CHAMPION if champion else (self._lw_weekly_placing or "未夺冠")
        save_weekly_result(account, week, result)
        if champion:
            return True
        return self._lw_daily_fail(f"周赛{result}, 本周不能重打")

    def lw_daily_exp_result(self, won: bool | None) -> bool:
        """经验局结算页: 这一段打够了就离开球场并返回 True; 否则照常重新开始。"""
        segment = self._lw_exp_segment
        if segment is None:
            return False
        if self._match_result_recorded:
            if segment.repeated_result():
                raise RuntimeError("经验局结算页点重新开始没反应, 已停止")
            return False
        segment.record(won)
        if won is False:
            # 输 1 把就不打周赛, 留图核对是真输还是认错
            from src.lw.hunter_treasure import save_diag_frame

            shot = save_diag_frame(self.frame, "volleyball_exp_lost")
            self.log_warning(f"经验局第 {segment.matches} 把输了, 现场图: {shot}")
        if not segment.finished:
            return False
        self._lw_leave_exp_court(won)
        segment.left = True
        return True

    def lw_daily_exp_finished(self) -> bool:
        return self._lw_exp_segment is not None and self._lw_exp_segment.left

    def lw_check_daily_exp_stall(self) -> None:
        """单独刷经验时画面认不出会一直等; 日常里不能卡住后面的项。"""
        segment = self._lw_exp_segment
        if segment is not None and segment.stalled(
            self.clock.now(), self._unknown_state_started_at
        ):
            raise RuntimeError("经验局画面长时间认不出, 已停止")

    def _lw_leave_exp_court(self, won: bool | None) -> None:
        self.reset_match_state()
        self.info_set(self.INFO_LEVEL_STATUS, "刷经验: 离开球场")
        area = self.box_of_screen(*self.RESULT_ACTIONS_ROI)

        def left():
            if self.is_in_team():
                return True
            texts = self.ocr(box=area) or []
            if leave := next(
                (b for b in texts if weekly_text(b) == self.WEEKLY_LEAVE_TEXT), None
            ):
                self.click_match_end_button(leave, won)
                self.sleep(1.5)
            elif self.lw_read_exp_screen().page != ExpPage.UNKNOWN:
                self.send_key("esc", interval=2)  # 退回了选关页
            return False

        if not self.wait_until(left, time_out=self.EXP_LEAVE_SECONDS):
            from src.lw.hunter_treasure import save_diag_frame

            shot = save_diag_frame(self.frame, "volleyball_exp_leave")
            self.log_warning(f"经验局结算页没能点离开, 改用 ESC 退出, 现场图: {shot}")
        self.ensure_main(time_out=60)
