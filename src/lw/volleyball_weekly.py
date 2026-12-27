"""[lw] Weekly volleyball menus, sharing the existing match input loop."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from enum import StrEnum

import cv2
from ok import Box

from src.Labels import Labels


class WeeklyPage(StrEnum):
    UNKNOWN = "unknown"
    INTRO = "intro"
    RESULT = "result"
    PROGRESSION = "progression"
    PROMOTION = "promotion"
    SCHEDULE = "schedule"
    CHAMPIONSHIP = "championship"
    PREPARATION = "preparation"
    PICKER = "picker"
    COMPLETE = "complete"
    LEAVE = "leave"


class WeeklyAction(StrEnum):
    CONTINUE = "continue"
    SKIP_INTRO = "skip_intro"
    ADVANCE = "advance"
    DISMISS_PROMOTION = "dismiss_promotion"
    OPEN = "open"
    MAIN = "main"
    TEAMMATE = "teammate"
    CLOSE = "close"
    START = "start"
    TAP = "tap"
    CLOSE_REWARD = "close_reward"
    LEAVE = "leave"


@dataclass(frozen=True)
class WeeklyScreen:
    page: WeeklyPage
    button: Box | None = None
    # None means unreadable; an empty string is a positively recognized empty slot.
    slots: tuple[str | None, str | None] = (None, None)
    main_role: str | None = None
    teammate_role: str | None = None
    unexpected_role: bool = False
    grid_valid: bool = False
    champion: bool = False


def weekly_text(box: Box) -> str:
    return re.sub(r"\s+", "", box.name or "").translate(
        str.maketrans("殘選擇賽員隊繼續組晉級軍決總獲積獎進離開勵週", "残选择赛员队继续组晋级军决总获积奖进离开励周")
    )


def volleyball_mode(task) -> str | None:
    """The configured mode, unless the weekly run has handed over to exp farming."""
    return getattr(task, "_lw_mode_override", None) or task.config.get(task.CONF_MODE)


def weekly_slot(texts: list[Box]) -> str | None:
    names = {weekly_text(box) for box in texts if weekly_text(box)}
    if len(names) != 1:
        return None
    name = names.pop()
    return "" if name == "选择球员" else name


# The match loop turns every 0.05-0.1s; a gap this long means the task was paused
# (user 2026-11-09: resuming after a pause timed out at once).
WEEKLY_PAUSE_GAP_SECONDS = 5.0


def lw_skip_weekly_pause(task, now: float) -> None:
    """Called once per match-loop turn: a pause must not count toward the page timeout."""
    last = getattr(task, "_lw_weekly_loop_at", None)
    task._lw_weekly_loop_at = now
    if last is None or now - last < WEEKLY_PAUSE_GAP_SECONDS:
        return
    if getattr(task, "_lw_weekly_progress_at", None) is None:
        return
    gap = now - last
    task._lw_weekly_progress_at += gap
    if getattr(task, "_lw_weekly_last_click_at", None) is not None:
        task._lw_weekly_last_click_at += gap
    task.log_info(f"volleyball loop resumed after {gap:.1f}s without a turn; page timeout paused")


class VolleyballWeeklyMixin:
    MODE_WEEKLY = "自动周赛"
    CONF_WEEKLY_THEN_EXP = "周赛结束后刷经验"
    # 关卡状态 moves on within seconds of the reward page (12-22: 获得冠军 shown for 4s, then
    # "已离开" and "转去刷经验"); the outcome stays in its own info row.
    INFO_WEEKLY_RESULT = "周赛结果"
    # Mid-event results show "继续比赛"; a lone "离开" must persist before it ends the event.
    WEEKLY_LEAVE_CONFIRM_SECONDS = 1.0
    WEEKLY_LEAVE_TEXT = "离开"
    WEEKLY_MAIN = "残虹"
    WEEKLY_TEAMMATE = "薄荷"
    WEEKLY_RETRY_SECONDS = 2.0
    WEEKLY_MAX_ATTEMPTS = 3
    WEEKLY_TIMEOUT_SECONDS = 45.0
    WEEKLY_ACTIONS_ROI = (0.02, 0.78, 0.26, 0.96)
    WEEKLY_TITLE_ROI = (0.38, 0.065, 0.62, 0.18)
    WEEKLY_PREPARATION_TITLES = {"小组赛排名", "四分之一决赛", "半决赛", "决赛", "总决赛"}
    WEEKLY_CHAMPIONSHIP_ROI = (0.045, 0.055, 0.195, 0.16)
    WEEKLY_CHAMPIONSHIP_ACTION_ROI = (0.44, 0.885, 0.565, 0.95)
    WEEKLY_PROMOTION_ROI = (0.35, 0.30, 0.575, 0.425)
    # Entering from the court shows a "赛程进度" bracket overview; any screen click dismisses it.
    WEEKLY_SCHEDULE_ROI = (0.11, 0.28, 0.28, 0.39)
    WEEKLY_CLOSE_ROI = (0.94, 0.03, 0.972, 0.087)
    WEEKLY_INTRO_SKIP_ROI = (0.94, 0.02, 1.0, 0.11)
    WEEKLY_START_ROI = (0.44, 0.855, 0.565, 0.95)
    WEEKLY_SLOT_ROIS = ((0.22, 0.723, 0.325, 0.767), (0.33, 0.723, 0.43, 0.767))
    WEEKLY_PICKER_ROI = (0.555, 0.095, 0.842, 0.61)
    # Supplied seven-player layout: Canhong is row 2 / column 3, Mint row 1 / column 2.
    WEEKLY_MAIN_ROI = (0.74, 0.32, 0.83, 0.455)
    WEEKLY_TEAMMATE_ROI = (0.653, 0.165, 0.738, 0.301)
    WEEKLY_SLOT_CLICK_ROIS = ((0.225, 0.558, 0.323, 0.72), (0.33, 0.558, 0.427, 0.72))
    WEEKLY_DISMISS_ROI = (0.46, 0.55, 0.52, 0.61)
    # The first match after "开始比赛" shows a one-time page that any screen click dismisses;
    # it is unreadable here, so a slow neutral tap follows start/skip while nothing is recognized.
    WEEKLY_TAP_ROI = (0.47, 0.42, 0.53, 0.48)
    WEEKLY_TAP_DELAY_SECONDS = 3.0
    WEEKLY_TAP_RETRY_SECONDS = 5.0
    # User 2026-11-24: started again after this week's title, the court interaction opens
    # the champion page directly; taps do nothing there (nine in 45s) and only its X closes
    # it. After a final the first tap always moved on, so two unanswered taps mean the X.
    WEEKLY_CHAMPION_TAPS = 2
    WEEKLY_TAP_AFTER = frozenset({WeeklyAction.START, WeeklyAction.SKIP_INTRO, WeeklyAction.TAP})
    WEEKLY_LEVEL_RE = re.compile(r"^L[vV][.·]?[0-9]+$", re.IGNORECASE)
    WEEKLY_REWARD_ROI = (0.23, 0.28, 0.56, 0.64)
    WEEKLY_REWARD_LABELS = ("方斯奖励", "世界积分", "周赛奖励")
    # Entry: the Headless Rider hunt point shows the Ideal Hall volleyball icon on the map.
    WEEKLY_MAP_ICON_PATH = "assets/images/lw_map_volleyball.png"
    WEEKLY_MAP_ICON_SOURCE_WIDTH = 2000
    WEEKLY_MAP_ICON_THRESHOLD = 0.75
    WEEKLY_ENTRY_TEXT = "开始比赛"
    _lw_weekly_map_icon = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lw_reset_weekly_flow()

    def lw_reset_weekly_flow(self):
        self._lw_weekly_roles_verified = False
        self._lw_weekly_action: WeeklyAction | None = None
        self._lw_weekly_attempts = 0
        self._lw_weekly_last_click_at = None
        self._lw_weekly_progress_at = time.monotonic()
        self._lw_weekly_in_match = False
        self._lw_weekly_completed = False
        self._lw_weekly_champion = False
        self._lw_weekly_settled = False
        self._lw_weekly_leave_seen_at = None
        self._lw_weekly_knockout = False
        self._lw_weekly_placing = None  # 淘汰结算页上的名次, 如"止步四强"

    def lw_weekly_match_running(self):
        knockout = getattr(self, "_lw_weekly_knockout", False)
        self.lw_reset_weekly_flow()
        self._lw_weekly_in_match = True
        # The 冠军赛 page precedes every knockout match (logs 2026-11-17).
        self._lw_weekly_knockout = knockout

    def lw_weekly_menu_active(self) -> bool:
        return not self._lw_weekly_in_match

    def lw_weekly_complete(self) -> bool:
        return self._lw_weekly_completed

    def lw_weekly_result(self) -> str:
        return "获得冠军" if self._lw_weekly_champion else "未夺冠"

    def lw_weekly_continue_exp(self) -> bool:
        """After the event is left in the open world, optionally keep farming exp."""
        if not self.config.get(self.CONF_WEEKLY_THEN_EXP, True):
            return False
        result = self.lw_weekly_result()
        self._lw_mode_override = self.MODE_EXP
        self.lw_reset_weekly_flow()
        self.info_set(self.INFO_LEVEL_STATUS, f"周赛结束({result}), 转去刷经验")
        self.lw_enter_exp()
        return True

    def lw_find_weekly_map_icon(self) -> Box | None:
        cls = type(self)
        if cls._lw_weekly_map_icon is None:
            cls._lw_weekly_map_icon = cv2.imread(self.WEEKLY_MAP_ICON_PATH)
        template, frame = cls._lw_weekly_map_icon, self.frame
        if template is None or frame is None:
            return None
        scale = frame.shape[1] / self.WEEKLY_MAP_ICON_SOURCE_WIDTH
        size = max(1, round(template.shape[1] * scale)), max(1, round(template.shape[0] * scale))
        template = cv2.resize(template, size) if size != template.shape[1::-1] else template
        result = cv2.matchTemplate(frame[:, :, :3], template, cv2.TM_CCOEFF_NORMED)
        _, confidence, _, (x, y) = cv2.minMaxLoc(result)
        if confidence < self.WEEKLY_MAP_ICON_THRESHOLD:
            return None
        return Box(x, y, size[0], size[1], confidence=confidence, name="map_volleyball")

    def lw_find_weekly_entry(self) -> bool:
        if not (interacs := self.find_interac()):
            return False
        interac = interacs[0]  # RU find_interac returns a list (2026-10-14 e7cb9484)
        # The prompt text sits on the F icon's row, to its right.
        box = interac.copy(
            x_offset=interac.width,
            y_offset=-interac.height * 0.3,
            width_offset=self.width_of_screen(0.15),
            height_offset=interac.height * 0.6,
            name="weekly_entry",
        )
        return any(weekly_text(b) == self.WEEKLY_ENTRY_TEXT for b in self.ocr(box=box))

    def lw_enter_weekly(self) -> bool:
        """From the open world: hunt teleport, map volleyball icon, then F on the court."""
        if not self.is_in_team():
            return False
        from src.tasks.onetime.AnomalyHunter import AnomalyHunter

        self.info_set(self.INFO_LEVEL_STATUS, "周赛: 传送到无首铁驭")
        hunter = self.get_task_by_class(AnomalyHunter)
        hunter.open_hunter_page()
        # RU picks hunt targets by their reward item; 无首铁驭's is the spark plug.
        hunter.travel_to_hunter_target(AnomalyHunter.TARGET_CHARGING_KNIGHT_SPARK_PLUG)
        self.info_set(self.INFO_LEVEL_STATUS, "周赛: 地图传送到理想馆排球场")
        self._execute_map_teleport(find_func=self.lw_find_weekly_map_icon, zoom="mid")
        self.wait_in_team(time_out=300)
        self.info_set(self.INFO_LEVEL_STATUS, "周赛: 交互开始比赛")
        self.wait_until(self.lw_find_weekly_entry, time_out=10, raise_if_not_found=True)
        self.wait_until(
            lambda: not self.is_in_team(),
            pre_action=lambda: self.send_key("f", interval=2),
            time_out=10,
            raise_if_not_found=True,
        )
        self.lw_reset_weekly_flow()
        return True

    def lw_weekly_ocr(self, roi) -> list[Box]:
        return self.ocr(box=self.box_of_screen(*roi), threshold=0.75)

    def lw_read_weekly_screen(self) -> WeeklyScreen:
        if skip := self.find_one(
            Labels.skip_dialog,
            box=self.box_of_screen(*self.WEEKLY_INTRO_SKIP_ROI),
            threshold=0.8,
        ):
            return WeeklyScreen(WeeklyPage.INTRO, button=skip)
        # The final reward page, whatever the placing (获得冠军, 止步四强, ...): its fixed
        # labels 方斯奖励 / 世界积分 / 周赛奖励 (user 2026-11-10); two of them are enough.
        # The bracket's champion badge has none of them.
        reward = [weekly_text(b) for b in self.lw_weekly_ocr(self.WEEKLY_REWARD_ROI)]
        joined = "".join(reward)
        if placing := next((t for t in reward if t.startswith("止步") or t == "亚军"), None):
            self._lw_weekly_placing = placing
        if sum(label in joined for label in self.WEEKLY_REWARD_LABELS) >= 2:
            # The champion page moves on with any click (to the court result page that
            # offers "离开"); the elimination page is closed with its top-right X, which
            # sits where the promotion banner's X does (user 2026-11-10 screenshot).
            champion = "获得冠军" in joined
            if not getattr(self, "_lw_weekly_settled", False):
                # User 2026-11-17: a won final was reported as eliminated and nothing said
                # what the page read; keep the text and the page for the next mismatch.
                self.log_info(f"周赛结算页 OCR: {reward}")
                self.screenshot("weekly_complete")
            roi = self.WEEKLY_TAP_ROI if champion else self.WEEKLY_CLOSE_ROI
            return WeeklyScreen(
                WeeklyPage.COMPLETE, button=self.box_of_screen(*roi), champion=champion
            )
        actions = self.lw_weekly_ocr(self.WEEKLY_ACTIONS_ROI)
        if button := next((b for b in actions if weekly_text(b) == "继续比赛"), None):
            return WeeklyScreen(WeeklyPage.RESULT, button=button)
        if button := next(
            (b for b in actions if weekly_text(b) == self.WEEKLY_LEAVE_TEXT), None
        ):
            return WeeklyScreen(WeeklyPage.LEAVE, button=button)

        titles = self.lw_weekly_ocr(self.WEEKLY_TITLE_ROI)
        if not any(weekly_text(b) in self.WEEKLY_PREPARATION_TITLES for b in titles):
            schedule = self.lw_weekly_ocr(self.WEEKLY_SCHEDULE_ROI)
            if any(weekly_text(b) == "赛程进度" for b in schedule):
                return WeeklyScreen(
                    WeeklyPage.SCHEDULE, button=self.box_of_screen(*self.WEEKLY_TAP_ROI)
                )
            promotion = self.lw_weekly_ocr(self.WEEKLY_PROMOTION_ROI)
            if any(weekly_text(b) == "晋级冠军赛" for b in promotion):
                # This banner is dismissed with its top-right X, not a background click.
                return WeeklyScreen(
                    WeeklyPage.PROMOTION, button=self.box_of_screen(*self.WEEKLY_CLOSE_ROI)
                )
            championship = self.lw_weekly_ocr(self.WEEKLY_CHAMPIONSHIP_ROI)
            if any("冠军赛" in weekly_text(b) for b in championship):
                # A round title or player slots mean preparation, never bracket progression.
                slots = [weekly_slot(self.lw_weekly_ocr(roi)) for roi in self.WEEKLY_SLOT_ROIS]
                picker = self.lw_weekly_ocr(self.WEEKLY_PICKER_ROI)
                if (
                    any("决赛" in weekly_text(b) for b in titles)
                    or any(slot is not None for slot in slots)
                    or any(weekly_text(b) == "选择参赛球员" for b in picker)
                ):
                    return WeeklyScreen(WeeklyPage.UNKNOWN)
                buttons = self.lw_weekly_ocr(self.WEEKLY_CHAMPIONSHIP_ACTION_ROI)
                if button := next(
                    (b for b in buttons if weekly_text(b) in {"开始比赛", "继续比赛"}), None
                ):
                    return WeeklyScreen(WeeklyPage.CHAMPIONSHIP, button=button)
            return WeeklyScreen(WeeklyPage.UNKNOWN)
        starts = self.lw_weekly_ocr(self.WEEKLY_START_ROI)
        start = next((b for b in starts if weekly_text(b) in {"开始比赛", "继续比赛"}), None)
        if start is None:
            return WeeklyScreen(WeeklyPage.UNKNOWN)

        picker = self.lw_weekly_ocr(self.WEEKLY_PICKER_ROI)
        levels = [b for b in picker if self.WEEKLY_LEVEL_RE.fullmatch(weekly_text(b))]
        roles = {"主控", "队友"}
        picker_title = any(weekly_text(b) == "选择参赛球员" for b in picker)
        if not picker_title and (levels or any(weekly_text(b) in roles for b in picker)):
            # An unreadable picker header must not expose the start button behind the panel.
            return WeeklyScreen(WeeklyPage.UNKNOWN)
        if weekly_text(start) == "继续比赛":
            # The central ranking action advances the tournament, not the match-result counter.
            if picker_title:
                return WeeklyScreen(WeeklyPage.UNKNOWN)
            return WeeklyScreen(WeeklyPage.PROGRESSION, button=start)

        slots = tuple(weekly_slot(self.lw_weekly_ocr(roi)) for roi in self.WEEKLY_SLOT_ROIS)
        if not picker_title:
            return WeeklyScreen(WeeklyPage.PREPARATION, button=start, slots=slots)

        main_box = self.box_of_screen(*self.WEEKLY_MAIN_ROI)
        team_box = self.box_of_screen(*self.WEEKLY_TEAMMATE_ROI)

        def inside(text: Box, region: Box) -> bool:
            x, y = text.x + text.width / 2, text.y + text.height / 2
            return (
                region.x <= x <= region.x + region.width
                and region.y <= y <= region.y + region.height
            )

        main_tags = [
            weekly_text(b) for b in picker if weekly_text(b) in roles and inside(b, main_box)
        ]
        team_tags = [
            weekly_text(b) for b in picker if weekly_text(b) in roles and inside(b, team_box)
        ]
        unexpected = any(
            weekly_text(b) in roles and not inside(b, main_box) and not inside(b, team_box)
            for b in picker
        )
        # The two target avatars must have readable level labels before coordinate selection.
        main_level = self.box_of_screen(0.74, 0.43, 0.83, 0.46)
        team_level = self.box_of_screen(0.653, 0.275, 0.738, 0.308)
        grid_valid = (
            len(levels) == 7
            and any(inside(b, main_level) for b in levels)
            and any(inside(b, team_level) for b in levels)
        )
        return WeeklyScreen(
            WeeklyPage.PICKER,
            slots=slots,
            main_role=main_tags[0] if len(main_tags) == 1 else None,
            teammate_role=team_tags[0] if len(team_tags) == 1 else None,
            unexpected_role=unexpected,
            grid_valid=grid_valid,
        )

    def lw_weekly_click(self, action: WeeklyAction, box: Box, now: float, won=None) -> bool:
        tap = action == WeeklyAction.TAP
        retry = self.WEEKLY_TAP_RETRY_SECONDS if tap else self.WEEKLY_RETRY_SECONDS
        if self._lw_weekly_last_click_at is not None:
            elapsed = now - self._lw_weekly_last_click_at
            if elapsed < 0.6 or (action == self._lw_weekly_action and elapsed < retry):
                return False
        if action != self._lw_weekly_action:
            self._lw_weekly_action = action
            self._lw_weekly_attempts = 0
            self._lw_weekly_progress_at = now
        # Taps land on loading frames too, so only the page timeout bounds them.
        if not tap and self._lw_weekly_attempts >= self.WEEKLY_MAX_ATTEMPTS:
            raise RuntimeError("周赛页面点击后未变化, 已停止; 请检查当前页面后重新启动")
        self._lw_weekly_attempts += 1
        # Rejected attempts are also limited when the window cannot accept input.
        self._lw_weekly_last_click_at = now
        if action in (WeeklyAction.CONTINUE, WeeklyAction.LEAVE):
            self.click_match_end_button(box, won)
        else:
            self.operate_click(box, after_sleep=0.2)
        return True

    def lw_handle_weekly_flow(self) -> bool:
        screen = self.lw_read_weekly_screen()
        now = time.monotonic()
        if screen.page != WeeklyPage.LEAVE:
            self._lw_weekly_leave_seen_at = None
        if screen.page == WeeklyPage.UNKNOWN and (
            self._lw_weekly_action == WeeklyAction.LEAVE or self._lw_weekly_settled
        ):
            if self.is_in_team():
                self._lw_weekly_completed = True
                self._lw_weekly_in_match = False
                self._lw_weekly_roles_verified = False
                self.reset_match_state()
                result = self.lw_weekly_result()
                self.info_set(self.INFO_WEEKLY_RESULT, result)
                self.log_info(f"周赛结果: {result}")
                self.info_set(self.INFO_LEVEL_STATUS, f"周赛: 已离开, 完成({result})")
                return True
            # Loading into the open world is bounded by the page timeout below.
        if now - self._lw_weekly_progress_at >= self.WEEKLY_TIMEOUT_SECONDS:
            raise RuntimeError(
                "周赛页面或选人结果识别超时, 已停止; 请从小组赛准备页或比赛中启动, "
                "未提供的入口及最终结算页面需后续补充"
            )
        if screen.page == WeeklyPage.UNKNOWN:
            if (
                self._lw_weekly_action in self.WEEKLY_TAP_AFTER
                and now - self._lw_weekly_last_click_at >= self.WEEKLY_TAP_DELAY_SECONDS
                and self.lw_weekly_click(
                    WeeklyAction.TAP, self.box_of_screen(*self.WEEKLY_TAP_ROI), now
                )
            ):
                self.info_set(self.INFO_LEVEL_STATUS, "周赛: 点击屏幕继续")
            return not self._lw_weekly_in_match

        self._lw_weekly_in_match = False
        self.reset_match_state()
        if screen.page == WeeklyPage.INTRO:
            self.info_set(self.INFO_LEVEL_STATUS, "周赛: 跳过赛前展示")
            self.lw_weekly_click(WeeklyAction.SKIP_INTRO, screen.button, now)
            return True
        if screen.page == WeeklyPage.RESULT:
            self._lw_weekly_roles_verified = False
            self.info_set(self.INFO_LEVEL_STATUS, "周赛: 继续比赛")
            self.lw_weekly_click(
                WeeklyAction.CONTINUE, screen.button, now, self.lw_read_match_outcome()
            )
            return True

        if screen.page == WeeklyPage.PROGRESSION:
            self._lw_weekly_roles_verified = False
            self.info_set(self.INFO_LEVEL_STATUS, "周赛: 推进赛程")
            self.lw_weekly_click(WeeklyAction.ADVANCE, screen.button, now)
            return True

        if screen.page == WeeklyPage.COMPLETE:
            self._lw_weekly_champion = self._lw_weekly_champion or screen.champion
            # The event is over: reaching the open world after this page also finishes it.
            self._lw_weekly_settled = True
            self._lw_weekly_roles_verified = False
            if screen.champion and (
                self._lw_weekly_action == WeeklyAction.CLOSE_REWARD
                or self._lw_weekly_action == WeeklyAction.TAP
                and self._lw_weekly_attempts >= self.WEEKLY_CHAMPION_TAPS
            ):
                if self.lw_weekly_click(
                    WeeklyAction.CLOSE_REWARD, self.box_of_screen(*self.WEEKLY_CLOSE_ROI), now
                ):
                    self.info_set(self.INFO_LEVEL_STATUS, "周赛: 本周已获得冠军, 关闭结算页")
                return True
            if self.lw_weekly_click(WeeklyAction.TAP, screen.button, now):
                self.info_set(
                    self.INFO_LEVEL_STATUS,
                    "周赛: 已获得冠军, 点击继续" if screen.champion else "周赛: 已淘汰, 点击继续",
                )
            return True

        if screen.page == WeeklyPage.LEAVE:
            self._lw_weekly_roles_verified = False
            if self._lw_weekly_leave_seen_at is None:
                self._lw_weekly_leave_seen_at = now
            if (
                not self._lw_weekly_champion
                and now - self._lw_weekly_leave_seen_at < self.WEEKLY_LEAVE_CONFIRM_SECONDS
            ):
                return True
            won = self.lw_read_match_outcome()
            # The reward page title is decorative and its OCR can miss "获得冠军". "离开"
            # only follows the last match, and a knockout win always leads to another
            # match except in the final, so a won knockout match here is the title.
            if self._lw_weekly_knockout and won is True:
                self._lw_weekly_champion = True
            self.info_set(
                self.INFO_LEVEL_STATUS,
                "周赛: 已获得冠军, 离开" if self._lw_weekly_champion else "周赛: 已结束, 离开",
            )
            self.lw_weekly_click(WeeklyAction.LEAVE, screen.button, now, won)
            return True

        if screen.page == WeeklyPage.SCHEDULE:
            self._lw_weekly_roles_verified = False
            if self.lw_weekly_click(WeeklyAction.TAP, screen.button, now):
                self.info_set(self.INFO_LEVEL_STATUS, "周赛: 关闭赛程进度")
            return True

        if screen.page == WeeklyPage.PROMOTION:
            self._lw_weekly_roles_verified = False
            self.info_set(self.INFO_LEVEL_STATUS, "周赛: 关闭晋级冠军赛提示")
            self.lw_weekly_click(WeeklyAction.DISMISS_PROMOTION, screen.button, now)
            return True

        if screen.page == WeeklyPage.CHAMPIONSHIP:
            self._lw_weekly_roles_verified = False
            self._lw_weekly_knockout = True
            self.info_set(self.INFO_LEVEL_STATUS, "周赛: 冠军赛")
            action = (
                WeeklyAction.START
                if weekly_text(screen.button) == "开始比赛"
                else WeeklyAction.ADVANCE
            )
            self.lw_weekly_click(action, screen.button, now)
            return True

        if None in screen.slots:
            return True
        occupied = [name for name in screen.slots if name]
        if any(name not in {self.WEEKLY_MAIN, self.WEEKLY_TEAMMATE} for name in occupied):
            raise RuntimeError("周赛球员不符合预期, 已停止; 请清空阵容, 按残虹主控、薄荷队友重新选择")
        if len(occupied) != len(set(occupied)) or occupied == [self.WEEKLY_TEAMMATE]:
            raise RuntimeError("周赛需要先选残虹作为主控, 再选薄荷作为队友; 请清空阵容后重试")

        ready = set(occupied) == {self.WEEKLY_MAIN, self.WEEKLY_TEAMMATE}
        if screen.page == WeeklyPage.PREPARATION:
            # A lineup kept from the last match starts as it is (user 2026-11-09): the picker
            # opened on it showed no 主控/队友 tags, so the role check waited forever.
            if ready:
                self.info_set(self.INFO_LEVEL_STATUS, "周赛: 开始比赛")
                self.lw_weekly_click(WeeklyAction.START, screen.button, now)
            else:
                self._lw_weekly_roles_verified = False
                index = (
                    screen.slots.index("")
                    if "" in screen.slots
                    else screen.slots.index(self.WEEKLY_MAIN)
                )
                self.info_set(self.INFO_LEVEL_STATUS, "周赛: 选择参赛球员")
                self.lw_weekly_click(
                    WeeklyAction.OPEN, self.box_of_screen(*self.WEEKLY_SLOT_CLICK_ROIS[index]), now
                )
            return True

        if (
            screen.unexpected_role
            or screen.main_role == "队友"
            or screen.teammate_role == "主控"
        ):
            raise RuntimeError("周赛主控或队友不符合预期, 已停止; 请先选残虹, 再选薄荷")
        if ready:
            if screen.main_role == "主控" and screen.teammate_role == "队友":
                self._lw_weekly_roles_verified = True
                self.info_set(self.INFO_LEVEL_STATUS, "周赛: 阵容已确认")
                self.lw_weekly_click(
                    WeeklyAction.CLOSE, self.box_of_screen(*self.WEEKLY_DISMISS_ROI), now
                )
        elif screen.grid_valid:
            if not occupied and screen.main_role is None and screen.teammate_role is None:
                self.info_set(self.INFO_LEVEL_STATUS, "周赛: 选择残虹主控")
                self.lw_weekly_click(
                    WeeklyAction.MAIN, self.box_of_screen(*self.WEEKLY_MAIN_ROI), now
                )
            elif occupied == [self.WEEKLY_MAIN] and screen.main_role == "主控":
                self.info_set(self.INFO_LEVEL_STATUS, "周赛: 选择薄荷队友")
                self.lw_weekly_click(
                    WeeklyAction.TEAMMATE, self.box_of_screen(*self.WEEKLY_TEAMMATE_ROI), now
                )
        return True
