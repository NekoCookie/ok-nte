"""[lw] Exp farming entry: house teleport, Xingchen Bay court, warm-up 01 with Canhong/Mint."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from enum import StrEnum

from ok import Box

from src.Labels import Labels
from src.lw.volleyball_weekly import weekly_text


class ExpPage(StrEnum):
    UNKNOWN = "unknown"
    DIFFICULTY = "difficulty"
    LEVEL = "level"
    PICKER = "picker"


@dataclass(frozen=True)
class ExpScreen:
    page: ExpPage
    # Difficulty badge, unselected level card, or the start button once a level is outlined.
    button: Box | None = None
    start: Box | None = None
    selected: bool = False
    main_role: str | None = None
    teammate_role: str | None = None
    unexpected_role: bool = False
    grid_valid: bool = False


def box_contains(region: Box, text: Box) -> bool:
    x, y = text.x + text.width / 2, text.y + text.height / 2
    return region.x <= x <= region.x + region.width and region.y <= y <= region.y + region.height


class VolleyballExpMixin:
    EXP_MAIN = "残虹"
    EXP_TEAMMATE = "薄荷"
    EXP_TITLE_ROI = (0.05, 0.03, 0.16, 0.09)
    EXP_DIFFICULTY_NAME_ROI = (0.09, 0.56, 0.24, 0.64)
    EXP_DIFFICULTY_BADGE_ROI = (0.115, 0.36, 0.155, 0.44)
    EXP_LEVEL_CARDS_ROI = (0.03, 0.16, 0.26, 0.92)
    EXP_LEVEL_RE = re.compile(r"^热身时间0?[1lI]$")
    # The chosen card gets a pink outline; sample its left edge, which no other card touches.
    EXP_LEVEL_BORDER_ROI = (0.019, 0.145, 0.028, 0.38)
    EXP_LEVEL_BORDER_COLOR = {"r": (200, 255), "g": (0, 140), "b": (90, 200)}
    EXP_LEVEL_BORDER_THRESHOLD = 0.08
    EXP_START_ROI = (0.80, 0.90, 0.97, 0.975)
    # Same seven-player picker as the weekly event, shifted left by 0.2925 of the width.
    EXP_PICKER_ROI = (0.26, 0.095, 0.555, 0.62)
    EXP_MAIN_ROI = (0.4475, 0.32, 0.5375, 0.455)
    EXP_TEAMMATE_ROI = (0.3605, 0.165, 0.4455, 0.301)
    EXP_MAIN_LEVEL_ROI = (0.4475, 0.43, 0.5375, 0.46)
    EXP_TEAMMATE_LEVEL_ROI = (0.3605, 0.275, 0.4455, 0.308)
    EXP_LEVEL_LABEL_RE = re.compile(r"^L[vV][.·]?[0-9]+$", re.IGNORECASE)
    EXP_HOUSE_CARD = (0.079, 0.308)
    EXP_HOUSE_TELEPORT = (0.891, 0.951)
    EXP_ENTRY_TIMEOUT_SECONDS = 90.0
    EXP_PAUSE_GAP_SECONDS = 5.0  # the entry loop turns every 0.5s plus OCR
    EXP_CLICK_INTERVAL_SECONDS = 1.0
    EXP_MAX_ATTEMPTS = 3
    EXP_LOADING_SECONDS = 2.0
    EXP_STATUS = {
        "difficulty": "刷经验: 选择热身时间",
        "level": "刷经验: 选择热身时间01",
        "main": "刷经验: 选择残虹主控",
        "teammate": "刷经验: 选择薄荷队友",
        "start": "刷经验: 开始比赛",
    }

    # The WIN/LOSE title can come up after the restart button (12-17: 4 of 72 matches counted
    # in 已打比赛 but neither won nor lost); read it a few more times before restarting.
    RESULT_TITLE_TRIES = 5
    RESULT_TITLE_RETRY_SECONDS = 0.4

    def lw_read_match_outcome(self):
        """True/False from the result title; None, with a kept screen, if it never reads."""
        for attempt in range(self.RESULT_TITLE_TRIES):
            if attempt:
                self.sleep(self.RESULT_TITLE_RETRY_SECONDS)
                self.next_frame()
            if self.is_match_lost():
                return False
            if self.is_match_won():
                return True
        from src.lw.hunter_treasure import save_diag_frame

        shot = save_diag_frame(self.frame, "volleyball_result_unknown")
        texts = [b.name for b in self.ocr(box=self.box_of_screen(*self.RESULT_TEXT_ROI)) or []]
        self.log_info(
            f"[lw] 结算标题读了 {self.RESULT_TITLE_TRIES} 次都没认出, "
            f"标题区域文字: {texts}, 三星: {self.has_three_stars()}, 现场图: {shot}"
        )
        return self.get_match_outcome()

    def lw_exp_ocr(self, roi) -> list[Box]:
        return self.ocr(box=self.box_of_screen(*roi), threshold=0.75)

    def lw_read_exp_screen(self) -> ExpScreen:
        titles = {weekly_text(b) for b in self.lw_exp_ocr(self.EXP_TITLE_ROI)}
        if "选择难度" in titles:
            names = self.lw_exp_ocr(self.EXP_DIFFICULTY_NAME_ROI)
            if any(weekly_text(b) == "热身时间" for b in names):
                return ExpScreen(
                    ExpPage.DIFFICULTY, button=self.box_of_screen(*self.EXP_DIFFICULTY_BADGE_ROI)
                )
            return ExpScreen(ExpPage.UNKNOWN)
        if "选择关卡" not in titles:
            return ExpScreen(ExpPage.UNKNOWN)
        starts = self.lw_exp_ocr(self.EXP_START_ROI)
        start = next((b for b in starts if weekly_text(b) == "开始比赛"), None)
        picker = self.lw_exp_ocr(self.EXP_PICKER_ROI)
        if any(weekly_text(b) == "选择参赛球员" for b in picker):
            return self.lw_read_exp_picker(picker, start)
        selected = (
            self.calculate_color_percentage(
                self.EXP_LEVEL_BORDER_COLOR, self.box_of_screen(*self.EXP_LEVEL_BORDER_ROI)
            )
            >= self.EXP_LEVEL_BORDER_THRESHOLD
        )
        cards = self.lw_exp_ocr(self.EXP_LEVEL_CARDS_ROI)
        card = next((b for b in cards if self.EXP_LEVEL_RE.match(weekly_text(b))), None)
        return ExpScreen(
            ExpPage.LEVEL, button=start if selected else card, start=start, selected=selected
        )

    def lw_read_exp_picker(self, picker: list[Box], start: Box | None) -> ExpScreen:
        roles = {"主控", "队友"}
        main_box = self.box_of_screen(*self.EXP_MAIN_ROI)
        team_box = self.box_of_screen(*self.EXP_TEAMMATE_ROI)
        tagged = [b for b in picker if weekly_text(b) in roles]
        main_tags = [weekly_text(b) for b in tagged if box_contains(main_box, b)]
        team_tags = [weekly_text(b) for b in tagged if box_contains(team_box, b)]
        unexpected = any(
            not box_contains(main_box, b) and not box_contains(team_box, b) for b in tagged
        )
        levels = [b for b in picker if self.EXP_LEVEL_LABEL_RE.fullmatch(weekly_text(b))]
        main_level = self.box_of_screen(*self.EXP_MAIN_LEVEL_ROI)
        team_level = self.box_of_screen(*self.EXP_TEAMMATE_LEVEL_ROI)
        grid_valid = (
            len(levels) == 7
            and any(box_contains(main_level, b) for b in levels)
            and any(box_contains(team_level, b) for b in levels)
        )
        return ExpScreen(
            ExpPage.PICKER,
            start=start,
            main_role=main_tags[0] if len(main_tags) == 1 else None,
            teammate_role=team_tags[0] if len(team_tags) == 1 else None,
            unexpected_role=unexpected,
            grid_valid=grid_valid,
        )

    def lw_decide_exp_action(self, screen: ExpScreen) -> tuple[str, Box] | None:
        if screen.page == ExpPage.DIFFICULTY:
            return "difficulty", screen.button
        if screen.page == ExpPage.LEVEL:
            if screen.button is None:
                return None
            return ("start" if screen.selected else "level"), screen.button
        if (
            screen.unexpected_role
            or screen.main_role == "队友"
            or screen.teammate_role == "主控"
        ):
            raise RuntimeError("刷经验主控或队友不符合预期, 已停止; 请清空阵容, 先选残虹, 再选薄荷")
        if screen.main_role is None:
            if not screen.grid_valid:
                return None
            return "main", self.box_of_screen(*self.EXP_MAIN_ROI)
        if screen.teammate_role is None:
            if not screen.grid_valid:
                return None
            return "teammate", self.box_of_screen(*self.EXP_TEAMMATE_ROI)
        if screen.start is None:
            return None
        return "start", screen.start

    def lw_select_exp_level(self):
        """Drive difficulty, level card, player picker and start until the match loads."""
        started = time.monotonic()
        last_action, attempts, last_click_at, unknown_since = None, 0, None, None
        last_turn = started
        while True:
            now = time.monotonic()
            # A pause stops this loop; that time must not count toward the timeout.
            if now - last_turn >= self.EXP_PAUSE_GAP_SECONDS:
                started += now - last_turn
                if unknown_since is not None:
                    unknown_since += now - last_turn
            last_turn = now
            if now - started >= self.EXP_ENTRY_TIMEOUT_SECONDS:
                raise RuntimeError("刷经验选关或选人页面识别超时, 已停止; 请检查当前页面后重新启动")
            screen = self.lw_read_exp_screen()
            if screen.page == ExpPage.UNKNOWN:
                if last_action == "start":
                    unknown_since = now if unknown_since is None else unknown_since
                    if now - unknown_since >= self.EXP_LOADING_SECONDS:
                        return
                self.sleep(0.5)
                continue
            unknown_since = None
            decision = self.lw_decide_exp_action(screen)
            if decision is None or (
                last_click_at is not None and now - last_click_at < self.EXP_CLICK_INTERVAL_SECONDS
            ):
                self.sleep(0.3)
                continue
            action, box = decision
            attempts = attempts + 1 if action == last_action else 1
            if attempts > self.EXP_MAX_ATTEMPTS:
                raise RuntimeError("刷经验页面点击后未变化, 已停止; 请检查当前页面后重新启动")
            last_action, last_click_at = action, now
            self.info_set(self.INFO_LEVEL_STATUS, self.EXP_STATUS[action])
            self.operate_click(box, after_sleep=0.5)

    def lw_teleport_to_house(self):
        def action():
            self.openF5panel()
            self.operate_click(*self.pos.panels.f5.house)
            self.sleep(0.5)
            return self.wait_panel(Labels.f5_house_panel)

        if not self.find_one(Labels.f5_house_panel) and not self.retry_on_action(
            action, self.ensure_main
        ):
            raise RuntimeError("刷经验: 无法打开房产面板")
        self.sleep(1)
        self.operate_click(*self.EXP_HOUSE_CARD, after_sleep=0.5)
        self.wait_until(
            lambda: not self.find_one(Labels.f5_house_panel),
            pre_action=lambda: self.operate_click(*self.EXP_HOUSE_TELEPORT, after_sleep=1),
            time_out=10,
            raise_if_not_found=True,
        )
        self.click_traval_button()
        self.wait_in_team(time_out=300, settle_time=1)

    def lw_enter_exp(self) -> bool:
        """From the open world or the court menus, start warm-up 01; no-op inside a match."""
        if self.is_in_team():
            self.info_set(self.INFO_LEVEL_STATUS, "刷经验: 传送到房屋")
            self.lw_teleport_to_house()
            self.info_set(self.INFO_LEVEL_STATUS, "刷经验: 地图传送到星沉湾排球场")
            self._execute_map_teleport(find_func=self.lw_find_weekly_map_icon, zoom="mid")
            self.wait_in_team(time_out=300)
            self.info_set(self.INFO_LEVEL_STATUS, "刷经验: 交互开始比赛")
            self.wait_until(self.lw_find_weekly_entry, time_out=10, raise_if_not_found=True)
            self.wait_until(
                lambda: not self.is_in_team(),
                pre_action=lambda: self.send_key("f", interval=2),
                time_out=10,
                raise_if_not_found=True,
            )
        elif self.lw_read_exp_screen().page == ExpPage.UNKNOWN:
            return False
        self.lw_select_exp_level()
        return True
