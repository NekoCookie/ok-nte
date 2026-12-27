"""[lw] Off-Track Realm (abyss) screen parsing and station workflow helpers."""

import re
from dataclasses import dataclass, field

import numpy as np
from src.lw.abyss_door import find_door_marker
from src.lw.abyss_lines import (
    HALF_LOWER,
    HALF_MIDDLE,
    HALF_UPPER,
    HALVES,
    AbyssLinesMixin,
)
from src.lw.abyss_preset import AbyssPresetMixin
from src.lw.hunter_treasure import turn_key
from src.lw.red_badge import has_red_badge
from src.utils import clock

FULL_STARS = 3
# The last station is labelled "终点站" instead of "第十二站"; sort it after every number.
TERMINAL_STATION = 99

EXIT_REPLAY = "replay"
EXIT_NEXT = "next"
EXIT_END = "end"

STATION_RE = re.compile(r"第\s*([0-9一二两三四五六七八九十]+)\s*站|终点站")
SEAL_RE = re.compile(r"印鉴[^0-9]*([0-9/|lI]+)")
FRACTION_RE = re.compile(r"^[0-9/|lI]+$")
# OCR often reads the spaced "27 / 36" slash as "1", "l", "I" or "|", or drops it.
_SLASH_LOOKALIKES = "/1lI|"
WAVE_RE = re.compile(r"波次[:：]?([0-9OoIl|]{1,2})\s*/\s*([0-9OoIl|]{1,2})")
WAVE_NO_SLASH_RE = re.compile(r"波次[:：]?([0-9Oo])([0-9Il|])(?![0-9])")
GO_RE = re.compile(r"前往")
TAB_RE = re.compile(r"轨外之境")
START_RE = re.compile(r"开始挑战")
POPUP_RE = re.compile(r"点击空白区域关闭")
RESTART_HALF_RE = re.compile(r"重启当前")  # not "重置本关进度", which drops every half
FAILURE_RE = re.compile(r"挑战失败")
WIN_BANNER_RE = re.compile(r"挑战成功|挑战完成|挑战胜利|战斗胜利")
CONTINUE_RE = re.compile(r"继续挑战")
TRAVEL_RE = re.compile(r"^传送$")
NPC_RE = re.compile(r"浮游小姐")
# A far NPC shows only its waypoint distance, e.g. "25m", until the name fades in.
DISTANCE_MARKER_RE = re.compile(r"^\d{1,3}m$")
RECORD_TITLE_RE = re.compile(r"确认记录|是否覆盖")
RECORD_CONFIRM_RE = re.compile(r"^确认$")
RECORD_CANCEL_RE = re.compile(r"^取消$")
ROUTE_NAME_RE = re.compile(r"^(?!全日路线|特别路线).{2,8}线$")
SPECIAL_ROUTE_RE = re.compile(r"特别路线")
REWARD_PANEL_RE = re.compile(r"累计获得")
CLAIM_RE = re.compile(r"^领取$")
OPTION_RES = {
    EXIT_NEXT: re.compile(r"去下一站"),
    EXIT_REPLAY: re.compile(r"再次游览"),
    EXIT_END: re.compile(r"结束行程"),
}

_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_OCR_DIGITS = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1"})


def parse_cn_number(text: str) -> int | None:
    """Parse 1-99 written as Arabic digits or simple Chinese numerals."""
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CN_DIGITS.get(left) if left else 1
        ones = _CN_DIGITS.get(right) if right else 0
        if tens is None or ones is None:
            return None
        return tens * 10 + ones
    if len(text) == 1:
        return _CN_DIGITS.get(text)
    return None


def station_number(match) -> int | None:
    """Map a STATION_RE match to its number, with "终点站" as TERMINAL_STATION."""
    if match is None:
        return None
    return TERMINAL_STATION if match.group(1) is None else parse_cn_number(match.group(1))


def station_label(station: int | None) -> str:
    return "终点站" if station == TERMINAL_STATION else f"第{station}站"


def _compact(text) -> str:
    return re.sub(r"\s+", "", getattr(text, "name", text) or "")


def _center_y(box) -> float:
    return box.y + box.height / 2


@dataclass(frozen=True)
class AbyssHud:
    station: int | None
    half: str | None
    wave: tuple[int, int] | None
    # Center of the "第X站 下行线" line as a frame ratio; the objectives hang below it.
    title_y: float | None = field(default=None, compare=False)


def parse_hud(texts, frame_height=None) -> AbyssHud | None:
    """Parse the top-left stage HUD, e.g. "第八站 下行线" and "怪物波次 1/1"."""
    joined = "".join(_compact(text) for text in texts or [])
    station = station_number(STATION_RE.search(joined))
    half = next((h for h in HALVES if h[:2] in joined), None)
    if station is None and half is None:
        return None
    wave = None
    wave_match = WAVE_RE.search(joined) or WAVE_NO_SLASH_RE.search(joined)
    if wave_match:
        done = int(wave_match.group(1).translate(_OCR_DIGITS))
        total = int(wave_match.group(2).translate(_OCR_DIGITS))
        wave = (done, total)
    title_y = None
    if frame_height:
        title = next((
            text for text in texts
            if STATION_RE.search(_compact(text)) or "行线" in _compact(text)
        ), None)
        if title is not None:
            title_y = _center_y(title) / frame_height
    return AbyssHud(station, half, wave, title_y)


@dataclass(frozen=True)
class AbyssRoute:
    seals: int
    total: int
    go_button: object

    @property
    def finished(self) -> bool:
        return self.seals >= self.total

    @property
    def station_count(self) -> int:
        return self.total // FULL_STARS


def parse_seal_fraction(text: str) -> tuple[int, int] | None:
    """Parse "a/b" seals where b is a multiple of 3 and a <= b, tolerating a misread slash."""
    text = re.sub(r"\s+", "", text or "")
    if "/" in text:
        done, _, total = text.partition("/")
        if done.isdigit() and total.isdigit():
            candidates = [(int(done), int(total))]
        else:
            candidates = []
    else:
        candidates = []
        for i in range(1, len(text) - 1):
            if text[i] in _SLASH_LOOKALIKES and text[:i].isdigit() and text[i + 1:].isdigit():
                candidates.append((int(text[:i]), int(text[i + 1:])))
        for i in range(1, len(text)):
            if text.isdigit():
                candidates.append((int(text[:i]), int(text[i:])))
    valid = [(a, b) for a, b in candidates if 0 < b <= 99 and b % FULL_STARS == 0 and a <= b]
    return valid[0] if valid else None


def parse_routes(texts) -> list[AbyssRoute]:
    """Pair each "印鉴收集 a/b" row with the nearest "前往" button below it."""
    texts = list(texts or [])
    seals = []
    for text in texts:
        name = _compact(text)
        if "印鉴" not in name:
            continue
        match = SEAL_RE.search(name)
        fraction = parse_seal_fraction(match.group(1)) if match else None
        if fraction is None:
            same_row = [
                other for other in texts
                if other is not text and other.x > text.x
                and abs(_center_y(other) - _center_y(text)) <= text.height
                and FRACTION_RE.match(_compact(other))
            ]
            if same_row:
                fraction = parse_seal_fraction(_compact(min(same_row, key=lambda b: b.x)))
        if fraction is not None:
            seals.append((text, *fraction))

    buttons = [text for text in texts if GO_RE.search(_compact(text))]
    routes = []
    for seal, done, total in sorted(seals, key=lambda item: item[0].y):
        below = [b for b in buttons if _center_y(b) >= _center_y(seal) - seal.height]
        if not below or total <= 0:
            continue
        button = min(below, key=lambda b: abs(_center_y(b) - _center_y(seal)))
        buttons.remove(button)
        routes.append(AbyssRoute(done, total, button))
    return routes


def select_route(routes) -> AbyssRoute | None:
    return next((route for route in routes if not route.finished), None)


@dataclass(frozen=True)
class StationCard:
    number: int
    box: object
    stars: int | None


# Medal centers relative to the "第X站" label center, as ratios of the frame size.
STAR_SLOT_DX = (-0.0295, 0.0, 0.0295)
STAR_SLOT_DY = 0.039
STAR_SLOT_HALF_W = 0.009
STAR_SLOT_HALF_H = 0.016
STAR_GOLD_THRESHOLD = 0.08


def gold_ratio(patch_bgr) -> float:
    if patch_bgr is None or patch_bgr.size == 0:
        return 0.0
    b = patch_bgr[..., 0].astype(np.int16)
    g = patch_bgr[..., 1].astype(np.int16)
    r = patch_bgr[..., 2].astype(np.int16)
    return float(((r >= 200) & (g >= 140) & (b <= 110)).mean())


def count_card_stars(frame, label_box, bottom_limit: float = 0.86) -> int | None:
    """Count gold medals under a station label, or None when the medals are cut off."""
    height, width = frame.shape[:2]
    cx = label_box.x + label_box.width / 2
    cy = _center_y(label_box) + STAR_SLOT_DY * height
    half_w, half_h = STAR_SLOT_HALF_W * width, STAR_SLOT_HALF_H * height
    if cy + half_h > bottom_limit * height:
        return None
    stars = 0
    for dx in STAR_SLOT_DX:
        x = cx + dx * width
        patch = frame[int(cy - half_h):int(cy + half_h), int(x - half_w):int(x + half_w)]
        if gold_ratio(patch) >= STAR_GOLD_THRESHOLD:
            stars += 1
    return stars


def parse_station_cards(texts, frame) -> list[StationCard]:
    cards = {}
    for text in texts or []:
        number = station_number(STATION_RE.search(_compact(text)))
        if number is None or number in cards:
            continue
        cards[number] = StationCard(number, text, count_card_stars(frame, text))
    return [cards[number] for number in sorted(cards)]


def select_station(cards) -> StationCard | None:
    return next(
        (card for card in cards if card.stars is not None and card.stars < FULL_STARS), None
    )


# Pink check marks after the three HUD objectives, as frame ratios. The rows are measured from
# the station title: the game moved the whole block down by one row (seen 2026-12-25), and fixed
# rows then read the wave line, so a won lower half was restarted.
HUD_TITLE_Y = 0.292
HUD_CHECK_ROW_OFFSETS = (0.104, 0.151, 0.198)
HUD_CHECK_ROWS = tuple(HUD_TITLE_Y + offset for offset in HUD_CHECK_ROW_OFFSETS)
# The marks follow the text: "三关剩余时间均大于150秒" ends 0.04 right of the two-half wording.
HUD_CHECK_X = (0.135, 0.250)
HUD_CHECK_HALF_H = 0.018
HUD_CHECK_THRESHOLD = 0.009  # the same mark size as 0.015 of the former 0.070 wide row


def pink_ratio(patch_bgr) -> float:
    if patch_bgr is None or patch_bgr.size == 0:
        return 0.0
    b = patch_bgr[..., 0].astype(np.int16)
    g = patch_bgr[..., 1].astype(np.int16)
    r = patch_bgr[..., 2].astype(np.int16)
    return float(((r >= 200) & (g <= 130) & (b >= 90) & (b <= 210) & (r - g >= 90)).mean())


def hud_check_marks(frame, title_y: float | None = None) -> list[bool]:
    height, width = frame.shape[:2]
    x0, x1 = int(HUD_CHECK_X[0] * width), int(HUD_CHECK_X[1] * width)
    marks = []
    title_y = HUD_TITLE_Y if title_y is None else title_y
    for row in (title_y + offset for offset in HUD_CHECK_ROW_OFFSETS):
        y0 = int((row - HUD_CHECK_HALF_H) * height)
        y1 = int((row + HUD_CHECK_HALF_H) * height)
        marks.append(pink_ratio(frame[y0:y1, x0:x1]) >= HUD_CHECK_THRESHOLD)
    return marks


def count_hud_checks(frame, title_y: float | None = None) -> int:
    return sum(hud_check_marks(frame, title_y))


def station_cleared(hud: AbyssHud | None, frame) -> bool:
    """Only the checked defeat-all objective proves completion of the lower half.

    The wave counter is the current wave, so 1/1 can still have living enemies.
    """
    if hud is None or hud.half != HALF_LOWER:
        return False
    return hud_check_marks(frame, hud.title_y)[0]


# Seal medals on the "确认记录" overwrite prompt: old record left, new record right.
RECORD_OLD_STARS_X = (0.352, 0.380, 0.408)
RECORD_NEW_STARS_X = (0.854, 0.882, 0.910)
RECORD_STARS_Y = 0.357


def count_record_stars(frame, xs) -> int:
    height, width = frame.shape[:2]
    y0 = int((RECORD_STARS_Y - STAR_SLOT_HALF_H) * height)
    y1 = int((RECORD_STARS_Y + STAR_SLOT_HALF_H) * height)
    stars = 0
    for x in xs:
        x0, x1 = int((x - STAR_SLOT_HALF_W) * width), int((x + STAR_SLOT_HALF_W) * width)
        if gold_ratio(frame[y0:y1, x0:x1]) >= STAR_GOLD_THRESHOLD:
            stars += 1
    return stars


def parse_dialog_options(texts) -> dict:
    options = {}
    for text in texts or []:
        name = _compact(text)
        for key, pattern in OPTION_RES.items():
            if key not in options and pattern.search(name):
                options[key] = text
    return options


def choose_station_exit(stars, replays_used, max_replays, station, station_count, options):
    """Replay an unfinished station within budget, otherwise continue or end the trip."""
    if stars < FULL_STARS and replays_used < max_replays and EXIT_REPLAY in options:
        return EXIT_REPLAY
    is_last = station == TERMINAL_STATION or (
        station is not None and bool(station_count) and station >= station_count
    )
    if EXIT_NEXT in options and not is_last:
        return EXIT_NEXT
    return EXIT_END if is_last and EXIT_END in options else None


class AbyssAbort(Exception):
    """The abyss run cannot recover automatically and must stop."""


class AbyssTaskMixin(AbyssLinesMixin, AbyssPresetMixin):
    """[lw] Screen-driven Off-Track Realm workflow built on RU navigation and combat."""

    # Halves can swap the team without leaving combat: watch for it here only.
    LW_TEAM_RELOAD_DURING_COMBAT = True

    CONF_COMBAT_WAIT = "未进战斗重启等待(秒)"
    CONF_MAX_RESTARTS = "单个半场最多重启次数"
    CONF_MAX_REPLAYS = "不满星重打次数"
    CONF_USE_ULT = "使用终结技"

    TAB_ROI = (0.10, 0.12, 0.98, 0.19)
    TAB_FALLBACK = (0.79, 0.15)
    ROUTE_ROI = (0.10, 0.20, 0.98, 0.95)
    STATION_LIST_ROI = (0.83, 0.20, 0.97, 0.90)
    STATION_SCROLL_POS = (0.89, 0.55)
    STATION_SCROLL_STEP = 3
    STATION_MAX_SCROLLS = 8
    START_ROI = (0.60, 0.87, 0.98, 0.97)
    HUD_ROI = (0.02, 0.22, 0.22, 0.37)
    POPUP_ROI = (0.30, 0.78, 0.70, 0.90)
    ESC_MENU_ROI = (0.15, 0.55, 0.85, 0.65)
    FAILURE_TITLE_ROI = (0.35, 0.16, 0.65, 0.28)
    FAILURE_BUTTON_ROI = (0.39, 0.70, 0.60, 0.79)
    NPC_ROI = (0.22, 0.05, 0.90, 0.85)
    DIALOG_ROI = (0.60, 0.50, 0.98, 0.85)
    TRAVEL_ROI = (0.72, 0.84, 0.99, 0.96)
    RECORD_TITLE_ROI = (0.30, 0.08, 0.70, 0.27)
    RECORD_BUTTON_ROI = (0.30, 0.74, 0.70, 0.86)
    # Station page: route cards on the left, seal count with the reward book above it.
    ROUTE_LIST_ROI = (0.01, 0.11, 0.20, 0.47)
    SEAL_COUNT_ROI = (0.83, 0.10, 0.97, 0.23)
    REWARD_ICON_DY = 0.052
    REWARD_ICON_FALLBACK = (0.902, 0.147)
    # Around the book icon's upper right corner, relative to the icon center.
    REWARD_BADGE_AREA = (-0.005, -0.050, 0.032, 0.015)
    REWARD_BADGE_TIMEOUT = 1.5
    REWARD_PANEL_ROI = (0.15, 0.18, 0.90, 0.88)
    REWARD_CLOSE = (0.8735, 0.137)
    REWARD_OVERLAY_DISMISS = (0.5, 0.95)
    MAX_REWARD_CLAIMS = 12
    # ESC stage-menu captions are not clickable; the round icon sits above the caption.
    ESC_MENU_ICON_DY = 0.143

    UPPER_TRANSITION_TIMEOUT = 15
    STATION_LIST_TIMEOUT = 90
    WALK_POLL_INTERVAL = 0.3
    NO_TEAM_TIMEOUT = 60
    LEAVE_TIMEOUT = 60
    NPC_ATTEMPTS = 3
    # Where the banner of a won fight can show; its exact place in this mode is unmeasured.
    WIN_BANNER_ROI = (0.25, 0.10, 0.75, 0.45)
    WIN_SIGN_TIMEOUT = 4
    DOOR_TURN_LIMIT = 4
    # Seconds between station title reads in an upper-half fight; faster once a new team shows.
    HALF_CHECK_INTERVAL = 2.0
    HALF_CHECK_CANDIDATE_INTERVAL = 0.3
    HALF_UNREAD_TIMEOUT = 60

    # The half being fought, the ones already played, and the one just entered from another.
    _abyss_half = None
    _abyss_played_halves = ()
    _abyss_next_half = None
    _abyss_last_half_check = 0.0
    _abyss_special_route_only = False

    def configure_abyss(self):
        self.default_config.update({
            self.CONF_COMBAT_WAIT: 8.0,
            self.CONF_MAX_RESTARTS: 3,
            self.CONF_MAX_REPLAYS: 2,
            self.CONF_USE_ULT: True,
        })
        self.config_description.update({
            self.CONF_COMBAT_WAIT: "每个半场往前走超过该秒数仍未进入战斗, 按ESC重启当前半场",
            self.CONF_MAX_RESTARTS: "同一半场连续重启超过该次数后停止任务并通知",
            self.CONF_MAX_REPLAYS: "站点通关但不满3星时, 找乘务员选择再次游览的最多次数",
        })
        self.configure_abyss_preset()

    def _abyss_int(self, key, default, low, high):
        try:
            value = int(self.config.get(key, default))
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))

    def _abyss_combat_wait(self) -> float:
        try:
            value = float(self.config.get(self.CONF_COMBAT_WAIT, 8.0))
        except (TypeError, ValueError):
            value = 8.0
        return max(3.0, min(60.0, value))

    def _abyss_ocr(self, roi, match=None, frame=None):
        return self.ocr(box=self.box_of_screen(*roi), match=match, frame=frame) or []

    # ---------- entry ----------

    def abyss_run(self):
        self._abyss_station_count = 0
        self._abyss_cleared = 0
        self._abyss_reset_lines()
        self.info_set("完成站点", 0)
        self.abyss_prepare_start()
        if not self.abyss_in_stage() and not self.abyss_failure_visible():
            if not self.abyss_read_station_cards():
                route = self.abyss_open_route()
                if route is None:
                    return
            if not self.abyss_enter_first_unfinished_station():
                return
        replays = 0
        while True:
            hud = self.abyss_play_station()
            if hud is None:  # the last station's page has no line left to start
                self._abyss_cleared += 1
                self.info_set("完成站点", self._abyss_cleared)
                self.ensure_main()
                break
            stars = self.abyss_read_stars()
            self.log_info(f"{station_label(hud.station)}通关, 星数 {stars}/{FULL_STARS}")
            choice = self.abyss_leave_station(hud, stars, replays)
            self._abyss_reset_lines()
            if choice == EXIT_REPLAY:
                replays += 1
                continue
            self._abyss_cleared += 1
            self.info_set("完成站点", self._abyss_cleared)
            replays = 0
            if choice != EXIT_NEXT:
                break
        self.log_info(f"轨外之境结束, 本次完成 {self._abyss_cleared} 个站点", notify=True)

    def abyss_prepare_start(self):
        """Preserve station selection and recover recognized stage overlays.

        The stage ESC menu is resumed with "继续挑战" so a mid-stage start keeps its
        progress; other panels are closed by RU ``ensure_main``.
        """
        if self.abyss_failure_visible() or self.abyss_read_station_cards():
            return
        if self._abyss_ocr(self.START_ROI, START_RE):
            self.abyss_start_challenge()
            return
        if self._abyss_ocr(self.ESC_MENU_ROI, CONTINUE_RE):
            self.log_info("启动时处于关卡ESC菜单, 继续挑战")
            self._abyss_click_menu_entry(CONTINUE_RE)
            self.wait_in_team(time_out=10, raise_if_not_found=False)
            return
        self.ensure_main()

    def abyss_in_stage(self) -> bool:
        return bool(self.is_in_team()) and self.abyss_read_hud() is not None

    # ---------- navigation ----------

    def abyss_open_route_list(self) -> tuple[list[AbyssRoute], int]:
        """F1 -> 轨外之境: the routes from top to bottom and the number of unread rows."""
        self.ensure_main()
        self.open_f1_domain()
        tabs = self._abyss_ocr(self.TAB_ROI, TAB_RE)
        if tabs:
            self.operate_click(tabs[0])
        else:
            self.operate_click(*self.TAB_FALLBACK)
        self._abyss_last_route_read = None
        read = self.wait_until(self._abyss_read_routes, time_out=8, settle_time=0.5)
        read = read or self._abyss_last_route_read
        if not read:
            raise AbyssAbort("未识别到轨外之境路线列表")
        return read

    def abyss_open_route(self) -> AbyssRoute | None:
        routes, unread_rows = self.abyss_open_route_list()
        if self._abyss_special_route_only:  # the daily routine ignores the one-off route
            from src.lw.abyss_daily import special_route

            routes, unread_rows = [special_route(routes, unread_rows)], 0
        if unread_rows and select_route(routes) is None:
            # An unreadable seal row must never be treated as a finished route.
            raise AbyssAbort(f"有 {unread_rows} 条路线的印鉴数未识别, 请截图反馈")
        for route in routes:
            self.log_info(f"路线印鉴 {route.seals}/{route.total}")
        route = select_route(routes)
        if route is None:
            # Full seals can still have unclaimed milestone rewards.
            self.log_info("所有路线印鉴已满, 检查未领取的印鉴奖励")
            self.operate_click(routes[-1].go_button)  # the special route, below the one-off one
            if self._abyss_wait_station_page():
                self.abyss_claim_special_route_rewards()
            self.ensure_main()
            self.log_info("所有路线印鉴已满, 无需挑战", notify=True)
            return None
        self._abyss_station_count = route.station_count
        self.operate_click(route.go_button)
        return route

    def _abyss_read_routes(self):
        """Return (routes, unread rows) once every "前往" row has been read, else None.

        While the page is still settling an incomplete read returns None so the wait
        continues; after the timeout the caller receives the last partial read.
        """
        texts = self._abyss_ocr(self.ROUTE_ROI)
        routes = parse_routes(texts)
        buttons = len([t for t in texts if GO_RE.search(_compact(t))])
        if not routes:
            return None
        unread = max(0, buttons - len(routes))
        self._abyss_last_route_read = (routes, unread)
        return None if unread else (routes, 0)

    def abyss_read_station_cards(self) -> list[StationCard]:
        frame = self.frame
        texts = self._abyss_ocr(self.STATION_LIST_ROI, STATION_RE, frame=frame)
        return parse_station_cards(texts, frame)

    def _abyss_advance_to_station_list(self):
        """Handle the map teleport or entrance interaction that can precede the list."""
        if travel := self._abyss_ocr(self.TRAVEL_ROI, TRAVEL_RE):
            self.log_info("点击传送前往轨外之境")
            self.operate_click(travel[0], action_name="abyss_travel", interval=3)
        elif self.is_in_team() and self.find_interac():
            self.send_key("f", action_name="abyss_entry", interval=3)

    def _abyss_wait_station_page(self) -> bool:
        return bool(self.wait_until(
            self.abyss_read_station_cards,
            pre_action=self._abyss_advance_to_station_list,
            time_out=self.STATION_LIST_TIMEOUT,
            settle_time=0.5,
        ))

    def abyss_abort(self, reason: str):
        raise AbyssAbort(reason)

    def abyss_enter_first_unfinished_station(self, number: int | None = None) -> bool:
        """Start the first station short of full stars, or the given one."""
        if not self._abyss_wait_station_page():
            raise AbyssAbort("未识别到站点列表")
        self.abyss_claim_seal_rewards()
        snap_box = self.box_of_screen(*self.STATION_LIST_ROI)
        x, y = self.STATION_SCROLL_POS
        for step in (-self.STATION_SCROLL_STEP, self.STATION_SCROLL_STEP):
            for _ in range(self.STATION_MAX_SCROLLS + 1):
                cards = self.abyss_read_station_cards()
                self.log_info(
                    "站点星数: " + ", ".join(f"{station_label(c.number)}:{c.stars}" for c in cards)
                )
                card = select_station(cards) if number is None else next(
                    (card for card in cards if card.number == number), None
                )
                if card:
                    self.log_info(f"选择{station_label(card.number)}, 当前星数 {card.stars}")
                    self.operate_click(card.box)
                    return self.abyss_start_challenge()
                if self.scroll_and_is_end(x, y, step, snap_box, after_sleep=0.6):
                    break
        self.log_info("当前路线没有未满星的站点", notify=True)
        return False

    def abyss_start_challenge(self) -> bool:
        buttons = self.wait_until(
            lambda: self._abyss_ocr(self.START_ROI, START_RE), time_out=8, settle_time=0.3
        )
        if not buttons:
            raise AbyssAbort("未识别到开始挑战按钮")
        if self.abyss_read_lines():
            if self.config.get(self.CONF_PRESET_ENABLE, False):
                self.log_warning("终点站有三队, 预设编队只支持两队, 沿用游戏里已配好的队伍")
        elif not self.abyss_apply_preset_team():
            raise AbyssAbort("预设编队套用或头像核对失败")
        buttons = self._abyss_ocr(self.START_ROI, START_RE) or buttons
        self.wait_until(
            lambda: not self._abyss_ocr(self.START_ROI, START_RE),
            pre_action=lambda: self.abyss_press_start(buttons[0]),
            time_out=15,
        )
        self.wait_in_team(time_out=60)
        return True

    # ---------- stage ----------

    def abyss_read_hud(self, frame=None) -> AbyssHud | None:
        return parse_hud(self._abyss_ocr(self.HUD_ROI, frame=frame), self.height)

    def abyss_close_popup(self) -> bool:
        popup = self._abyss_ocr(self.POPUP_ROI, POPUP_RE)
        if not popup:
            return False
        self.log_info("关闭站点增益说明")
        self.operate_click(popup[0], after_sleep=0.8)
        return True

    def abyss_fight(self):
        with self.retarget_turn_policy(enable=True):
            self.lw_combat_run()
        self.wait_until(
            lambda: self.is_in_team() or self.abyss_failure_visible(), time_out=10
        )
        if self._abyss_check_next_half():
            return  # restarting this half; the loaded team is still the previous one
        # The next half or station starts with Zankou (user 2026-12-19).
        switch = getattr(self, "lw_switch_to_zankou_before_combat", None)
        if callable(switch):
            switch("after the fight")

    def _abyss_set_half(self, half: str):
        self._abyss_half = half
        self._abyss_played_halves = (*self._abyss_played_halves, half)

    def _abyss_check_next_half(self, hud=None) -> bool:
        """Note that a half ended and the game moved on to one not played yet.

        The lower half is the last one. The order of the other two is not assumed: the first
        recorded entry of the last station started in the middle half.
        """
        if self._abyss_half in (HALF_UPPER, HALF_MIDDLE) and not self._abyss_next_half:
            hud = hud or self.abyss_read_hud()
            if hud and hud.half and hud.half not in (self._abyss_half, *self._abyss_played_halves):
                self._abyss_next_half = hud.half
        return self._abyss_next_half is not None

    def lw_combat_abort_reason(self) -> str | None:
        """Leave a fight once the next half is up, instead of fighting on there."""
        if reason := super().lw_combat_abort_reason():
            return reason
        if self._abyss_half not in (HALF_UPPER, HALF_MIDDLE):
            return None
        interval = (
            self.HALF_CHECK_CANDIDATE_INTERVAL
            if self._roster_monitor().has_signature_candidate
            else self.HALF_CHECK_INTERVAL
        )
        now = clock.now()
        if now - self._abyss_last_half_check < interval:
            return None
        self._abyss_last_half_check = now
        return f"已进入{self._abyss_next_half}" if self._abyss_check_next_half() else None

    def abyss_reset_half(self):
        """Restart a half right after entering it (user 2026-12-25): the camera and
        position are the fixed start ones again, and the new team is loaded from scratch."""
        self.log_info(f"进入{self._abyss_half}, 重开这一层复位站位和朝向")
        self.wait_in_team(time_out=10, raise_if_not_found=False)  # ESC is dead mid-transition
        try:
            self.abyss_restart_half()
        except AbyssAbort as e:
            self.log_warning(f"{self._abyss_half}复位失败, 直接开打: {e}")

    def lw_retarget_interrupt(self) -> bool:
        # Lost target plus a checked defeat-all objective means the half is won; skip turning.
        frame = self.frame
        if frame is None:
            return False
        hud = self.abyss_read_hud(frame)
        if hud is None:
            return False
        if self._abyss_check_next_half(hud):
            self.log_info(f"已进入{self._abyss_next_half}, 跳过转身索敌")
            return True
        if not hud_check_marks(frame, hud.title_y)[0]:
            return False
        self.log_info("击败目标已勾选, 跳过转身索敌")
        return True

    def abyss_failure_visible(self) -> bool:
        return bool(self._abyss_ocr(self.FAILURE_TITLE_ROI, FAILURE_RE))

    def _abyss_open_stage_menu(self):
        # ESC toggles the stage menu, so never press it while the menu is already open.
        if not self._abyss_ocr(self.ESC_MENU_ROI, RESTART_HALF_RE):
            self.send_key("esc", action_name="abyss_esc", interval=2)

    def abyss_restart_half(self):
        self.log_info("重启当前半场")
        if self.abyss_failure_visible():
            # Failure-screen buttons are clickable text, unlike ESC-menu icons.
            if not self.wait_until(
                lambda: not self.abyss_failure_visible(),
                pre_action=lambda: self._abyss_click_text(
                    self.FAILURE_BUTTON_ROI, RESTART_HALF_RE
                ),
                time_out=8,
                settle_time=0.3,
            ):
                raise AbyssAbort("点击失败画面的重启当前半场后画面未关闭")
            self.wait_in_team(time_out=60)
            return
        button = self.wait_until(
            lambda: self._abyss_ocr(self.ESC_MENU_ROI, RESTART_HALF_RE),
            pre_action=self._abyss_open_stage_menu,
            time_out=8,
            settle_time=0.3,
        )
        if not button:
            raise AbyssAbort("未打开ESC菜单中的重启当前半场")
        if not self._abyss_click_menu_entry(RESTART_HALF_RE):
            raise AbyssAbort("点击重启当前半场后菜单未关闭")
        self.wait_click_confirm(time_out=2, raise_if_not_found=False)
        self.wait_in_team(time_out=60)

    def _abyss_menu_icon_point(self, caption) -> tuple[float, float]:
        x = (caption.x + caption.width / 2) / self.width
        y = (caption.y + caption.height / 2) / self.height - self.ESC_MENU_ICON_DY
        return x, y

    def _abyss_click_menu_entry(self, pattern) -> bool:
        """Click a stage-menu icon until its caption disappears."""

        def click_icon():
            if captions := self._abyss_ocr(self.ESC_MENU_ROI, pattern):
                self.operate_click(
                    *self._abyss_menu_icon_point(captions[0]),
                    action_name="abyss_menu_icon",
                    interval=1.5,
                )

        return bool(self.wait_until(
            lambda: not self._abyss_ocr(self.ESC_MENU_ROI, pattern),
            pre_action=click_icon,
            time_out=8,
            settle_time=0.3,
        ))

    def _abyss_begin_stage(self):
        self._abyss_half = None
        self._abyss_played_halves = ()
        self._abyss_next_half = None

    def _abyss_line_won(self, hud: AbyssHud, fought: bool) -> bool:
        """Whether this line of the last station is won although its objective is unchecked.

        "三关均击败所有敌人" waits for all three lines. The attendant's door icon shows only in
        a won stage and stays there; the banner right after the fight is gone in seconds.
        """
        if hud.station != TERMINAL_STATION or not hud.wave or hud.wave[0] != hud.wave[1]:
            return False
        seen = set()

        def won():
            if find_door_marker(self.frame):
                self.log_info("看到乘务员的门图标, 本条线已打赢")
                return True
            if not fought:
                return False
            names = [_compact(text) for text in self._abyss_ocr(self.WIN_BANNER_ROI)]
            seen.update(names)
            if banner := next((name for name in names if WIN_BANNER_RE.search(name)), None):
                self.log_info(f"看到结算横幅: {banner}")
                return True
            return False

        if not fought:
            return won()
        result = False
        deadline = clock.now() + self.WIN_SIGN_TIMEOUT
        while not (result := won()) and clock.now() < deadline:
            if self.lw_enemy_in_sight():  # combat only seemed over
                return False
            self.sleep(0.2)
            self.next_frame()
        self.log_info(f"战斗结束后画面中上部的文字: {sorted(seen)}")
        return result

    def _abyss_finish_line(self, hud: AbyssHud) -> bool:
        """After a won half: True when the station is done, else the next line is running."""
        if self._abyss_line_done(hud.half) or not self._abyss_lines_left:
            return True
        self.abyss_next_line(hud)
        self._abyss_begin_stage()
        return False

    def abyss_next_line(self, hud: AbyssHud):
        """Leave a won line of the last station and start the next one."""
        self.log_info(f"{station_label(hud.station)}{hud.half}已打赢, 去打下一条线")
        self.screenshot("abyss_line_won")
        options = self.abyss_talk_to_npc()
        # Ending the trip always works: the station is entered again from the entrance.
        choice = next(key for key in (EXIT_NEXT, EXIT_END, EXIT_REPLAY) if key in options)
        self.log_info(f"乘务员选项: {choice} (可选 {', '.join(options)})")
        self.wait_until(
            lambda: not self.abyss_read_dialog_options(),
            pre_action=lambda: self.operate_click(options[choice], interval=2),
            time_out=10,
        )
        if choice == EXIT_END:
            self.wait_in_team(time_out=60, raise_if_not_found=False)
            if not self.abyss_enter_first_unfinished_station(TERMINAL_STATION):
                raise AbyssAbort("没有回到终点站")
        elif not self.wait_until(
            lambda: self._abyss_left_line(hud.half),
            pre_action=self.abyss_handle_record_prompt,
            time_out=self.LEAVE_TIMEOUT,
            settle_time=0.5,
        ):
            raise AbyssAbort("选择乘务员选项后未进入下一条线")

    def _abyss_left_line(self, old_half: str) -> bool:
        if self._abyss_ocr(self.START_ROI, START_RE):
            return True
        hud = self.abyss_read_hud() if self.is_in_team() else None
        return bool(hud and hud.half and hud.half != old_half)

    def abyss_play_station(self) -> AbyssHud | None:
        """Fight every half until the lower one reports all waves cleared.

        None when the last station's detail page is back with every line played.
        """
        max_restarts = self._abyss_int(self.CONF_MAX_RESTARTS, 3, 0, 20)
        combat_wait = self._abyss_combat_wait()
        restarts = 0
        current_half = None
        upper_done_since = None
        no_team_since = None
        record_shown = False
        self._abyss_record_stars = 0
        unread_since = None
        start_since = None
        fought = False
        self._abyss_begin_stage()
        while True:
            if self.abyss_failure_visible():
                no_team_since = None
                upper_done_since = None
                restarts = self._abyss_count_restart(restarts, max_restarts)
                self.abyss_restart_half()
                continue
            self.abyss_close_popup()
            if self._abyss_next_half:
                self._abyss_line_done(self._abyss_half)
                fought = False
                current_half = self._abyss_next_half
                self._abyss_next_half = None
                self._abyss_set_half(current_half)
                restarts = 0
                upper_done_since = None
                self.info_set("当前站点", current_half)
                self.abyss_reset_half()
                continue
            if self.in_combat():
                if self._abyss_half is None and (hud := self.abyss_read_hud()) and hud.half:
                    self._abyss_set_half(hud.half)
                self.abyss_fight()
                fought = True
                start_since = None
                upper_done_since = None
                unread_since = None
                continue
            if not self.is_in_team():
                if self.abyss_handle_record_prompt():
                    # The prompt only follows a won station.
                    record_shown = True
                    no_team_since = None
                    continue
                # "去下一站" opens the next station's detail page instead of loading it.
                if start := self._abyss_ocr(self.START_ROI, START_RE):
                    self.log_info("站点详情页, 点击开始挑战")
                    if fought and self._abyss_half:
                        self._abyss_line_done(self._abyss_half)  # back on the page after a win
                    current_half, fought, record_shown = None, False, False
                    self._abyss_begin_stage()
                    if not self.abyss_press_start(start[0]):
                        return None
                    start_since = start_since or clock.now()
                    if clock.now() - start_since > self.START_PAGE_TIMEOUT:
                        raise AbyssAbort("一直停在站点详情页, 请检查队伍是否配齐")
                    no_team_since = None
                    self.sleep(0.5)
                    continue
                no_team_since = no_team_since or clock.now()
                if clock.now() - no_team_since > self.NO_TEAM_TIMEOUT:
                    self.log_warning("长时间未回到队伍画面, 尝试重启当前半场")
                    no_team_since = None
                    restarts = self._abyss_count_restart(restarts, max_restarts)
                    self.abyss_restart_half()
                else:
                    self.sleep(0.5)
                continue
            no_team_since = None
            start_since = None
            frame = self.frame
            hud = self.abyss_read_hud(frame)
            if hud is None or hud.half is None:
                # Never idle silently: an unknown half name left the task standing for 3 minutes.
                unread_since = unread_since or clock.now()
                if clock.now() - unread_since > self.HALF_UNREAD_TIMEOUT:
                    raise AbyssAbort("左上角没读出上行线/中行线/下行线")
                self.sleep(0.5)
                continue
            unread_since = None
            if self._abyss_check_next_half(hud):
                continue
            if hud.half != current_half:
                current_half = hud.half
                self._abyss_set_half(current_half)
                restarts = 0
                self.info_set("当前站点", f"{station_label(hud.station)} {hud.half}")
            if station_cleared(hud, frame) or record_shown:
                if self._abyss_finish_line(hud):
                    return hud
                current_half, fought, record_shown = None, False, False
                continue
            if hud_check_marks(frame, hud.title_y)[0]:
                upper_done_since = upper_done_since or clock.now()
                if clock.now() - upper_done_since < self.UPPER_TRANSITION_TIMEOUT:
                    self.sleep(0.3)
                    continue
                self.log_warning(f"{hud.half}已完成但未进入下一层")
                if hud.station == TERMINAL_STATION:
                    # "三关均击败所有敌人" is checked: whichever half came last
                    if self._abyss_finish_line(hud):
                        return hud
                    current_half, fought, upper_done_since = None, False, None
                    continue
            upper_done_since = None
            if self._abyss_line_won(hud, fought):
                if self._abyss_lines_left is None:  # started inside a line: the page knows
                    self._abyss_lines_left = set(HALVES)
                if self._abyss_finish_line(hud):
                    return hud
                current_half, fought = None, False
                continue
            if self.abyss_walk_until_combat(combat_wait):
                self.abyss_fight()
                fought = True
                continue
            if self.abyss_failure_visible():
                continue
            # Completion or a half transition can happen during the forward walk.
            frame = self.frame
            latest_hud = self.abyss_read_hud(frame)
            if latest_hud and (
                latest_hud.half != current_half
                or hud_check_marks(frame, latest_hud.title_y)[0]
            ):
                continue
            if latest_hud and self._abyss_line_won(latest_hud, False):
                continue  # the door icon came late: the next round leaves by it
            fought = False
            self.log_warning(f"{hud.half} {combat_wait:.0f}s 内未进入战斗")
            restarts = self._abyss_count_restart(restarts, max_restarts)
            self.abyss_restart_half()

    def abyss_walk_until_combat(self, time_out: float) -> bool:
        """Run forward until combat; a buff popup pauses the walk and restarts the timer."""
        self.middle_click(after_sleep=0.2)
        deadline = clock.now() + time_out
        held = False
        try:
            while clock.now() < deadline:
                # In sight, W goes up before in_combat() locks on (up to 3s) and reads the team:
                # a held W sprinted into the pack meanwhile. A failed lock-on walks on.
                if held and self.lw_enemy_in_sight():
                    self.send_key_up("w")
                    held = False
                if self.in_combat():
                    return True
                if self.abyss_failure_visible():
                    return False
                if self.abyss_close_popup():
                    if held:
                        self.send_key_up("w")
                        held = False
                    deadline = clock.now() + time_out
                    continue
                if not held:
                    self.send_key_down("w")
                    self.sleep(0.1)
                    self.send_key("lshift")
                    held = True
                self.sleep(self.WALK_POLL_INTERVAL)
            return bool(self.in_combat())
        finally:
            if held:
                self.send_key_up("w")

    def _abyss_count_restart(self, restarts, max_restarts) -> int:
        restarts += 1
        self.info_set("本半场重启次数", restarts)
        if restarts > max_restarts:
            raise AbyssAbort(f"同一半场已重启 {max_restarts} 次仍未完成")
        return restarts

    def abyss_read_stars(self) -> int:
        stars = getattr(self, "_abyss_record_stars", 0)
        for _ in range(3):
            self.sleep(0.4)
            frame = self.frame
            hud = self.abyss_read_hud(frame)
            stars = max(stars, count_hud_checks(frame, hud.title_y if hud else None))
        return stars

    # ---------- station exit ----------

    def abyss_find_npc(self):
        """The attendant's name up close, else her door icon, else her distance marker."""
        texts = self._abyss_ocr(self.NPC_ROI)
        if found := next((t for t in texts if NPC_RE.search(_compact(t))), None):
            return found
        if door := find_door_marker(self.frame):
            return door
        return next((t for t in texts if DISTANCE_MARKER_RE.search(_compact(t))), None)

    def abyss_face_door(self) -> bool:
        """Turn by the triangle beside the door icon until the attendant is in view."""
        for _ in range(self.DOOR_TURN_LIMIT):
            door = find_door_marker(self.frame)
            if door is None:
                return False
            key = None if door.direction is None else turn_key(door.direction)
            if key in (None, "w"):
                return True
            self.log_info(f"乘务员在画面外(箭头 {door.direction:.0f}°), 按 {key} 转身")
            self.send_key(key, down_time=0.1)
            self.sleep(0.3)
            self.middle_click()
            self.sleep(1)
            self.next_frame()
        # Walking works too: the icon at the edge keeps showing the side to go to.
        return find_door_marker(self.frame) is not None

    def abyss_read_dialog_options(self) -> dict:
        return parse_dialog_options(self._abyss_ocr(self.DIALOG_ROI))

    def abyss_talk_to_npc(self) -> dict:
        for attempt in range(self.NPC_ATTEMPTS):
            if not self.find_interac():
                if not self.abyss_face_door():
                    self.rotate_and_find(self.abyss_find_npc, self.find_interac)
                self.walk_to_box(
                    self.abyss_find_npc,
                    time_out=20,
                    end_condition=self.find_interac,
                    y_offset=0.1,
                    x_threshold=0.15,
                )
            if self.find_interac():
                self.send_key("f", after_sleep=1)
                options = self.wait_until(self.abyss_read_dialog_options, time_out=5)
                if options:
                    # The options fade in one by one, so a first read can miss some.
                    self.sleep(0.6)
                    texts = self._abyss_ocr(self.DIALOG_ROI)
                    self.log_info(f"乘务员对话文字: {[_compact(text) for text in texts]}")
                    return {**options, **parse_dialog_options(texts)}
            self.log_warning(f"第{attempt + 1}次寻找乘务员失败")
        raise AbyssAbort("未能与乘务员对话")

    def abyss_leave_station(self, hud: AbyssHud, stars: int, replays: int) -> str:
        options = self.abyss_talk_to_npc()
        max_replays = self._abyss_int(self.CONF_MAX_REPLAYS, 2, 0, 20)
        choice = choose_station_exit(
            stars, replays, max_replays, hud.station, self._abyss_station_count, options
        )
        if choice is None:
            self.log_warning("乘务员选项识别不完整, 重新读取")

            def read_choice():
                found = self.abyss_read_dialog_options()
                selected = choose_station_exit(
                    stars, replays, max_replays, hud.station, self._abyss_station_count, found
                )
                return (found, selected) if selected is not None else None

            read = self.wait_until(read_choice, time_out=5, settle_time=0.5)
            if not read:
                raise AbyssAbort("乘务员对话中未识别到重打或下一站选项")
            options, choice = read
        self.log_info(f"乘务员选项: {choice}")
        self.wait_until(
            lambda: not self.abyss_read_dialog_options(),
            pre_action=lambda: self.operate_click(options[choice], interval=2),
            time_out=10,
        )
        if choice == EXIT_END:
            self.wait_in_team(time_out=60, raise_if_not_found=False)
            self.abyss_claim_after_trip()
        elif not self.wait_until(
            lambda: self._abyss_left_station(choice, hud.station),
            pre_action=self.abyss_handle_record_prompt,
            time_out=self.LEAVE_TIMEOUT,
            settle_time=0.5,
        ):
            raise AbyssAbort("选择乘务员选项后未进入新的挑战")
        return choice

    def _abyss_left_station(self, choice: str, old_station: int | None) -> bool:
        """The old stage stays on screen for seconds after the choice while its HUD
        objectives disappear, so only a new stage counts as having left it."""
        if self._abyss_ocr(self.START_ROI, START_RE):
            return True
        if not self.is_in_team():
            return False
        hud = self.abyss_read_hud()
        if hud is None or hud.half not in (HALF_UPPER, HALF_MIDDLE):
            return False
        if choice == EXIT_NEXT:
            return old_station is None or hud.station != old_station
        return True

    def abyss_handle_record_prompt(self) -> bool:
        """Answer "确认记录": overwrite only when the new run earned more seals."""
        if not self._abyss_ocr(self.RECORD_TITLE_ROI, RECORD_TITLE_RE):
            return False
        frame = self.frame
        old = count_record_stars(frame, RECORD_OLD_STARS_X)
        new = count_record_stars(frame, RECORD_NEW_STARS_X)
        self._abyss_record_stars = new
        pattern = RECORD_CONFIRM_RE if new > old else RECORD_CANCEL_RE
        self.log_info(f"确认记录: 原纪录 {old} 星, 新纪录 {new} 星, 选择 {pattern.pattern}")
        self.wait_until(
            lambda: not self._abyss_ocr(self.RECORD_TITLE_ROI, RECORD_TITLE_RE),
            pre_action=lambda: self._abyss_click_text(self.RECORD_BUTTON_ROI, pattern),
            time_out=10,
            settle_time=0.3,
        )
        return True

    def _abyss_click_text(self, roi, pattern):
        if texts := self._abyss_ocr(roi, pattern):
            self.operate_click(texts[0], action_name="abyss_text_click", interval=1.5)

    # ---------- seal milestone rewards ----------

    def abyss_claim_after_trip(self):
        """After "结束行程", reopen the station page from the entrance and claim rewards."""
        opened = False
        if self.wait_until(self.find_interac, time_out=8):
            self.send_key("f", after_sleep=1)
            opened = bool(self.wait_until(self.abyss_read_station_cards, time_out=20))
        if not opened:
            self.log_warning("未在入口处打开轨外之境, 跳过领取印鉴奖励")
            return
        if not self.abyss_claim_special_route_rewards():
            self.screenshot("abyss_no_reward")  # shows whether a badge was overlooked
        self.ensure_main()

    def abyss_claim_special_route_rewards(self) -> int:
        """Claim the rewards of the cards under "特别路线", the only ones that refresh.

        "全日路线" above them is played once per account and never has new rewards.
        """
        texts = self._abyss_ocr(self.ROUTE_LIST_ROI)
        names = sorted(
            (t for t in texts if ROUTE_NAME_RE.search(_compact(t))), key=lambda t: t.y
        )
        header = next((t for t in texts if SPECIAL_ROUTE_RE.search(_compact(t))), None)
        names = [t for t in names if t.y > header.y] if header else names[-1:]
        if not names:
            return self.abyss_claim_seal_rewards()
        claimed = 0
        for name in names:
            self.log_info(f"检查特别路线印鉴奖励: {_compact(name)}")
            self.operate_click(name, after_sleep=1.5)
            claimed += self.abyss_claim_seal_rewards()
        return claimed

    def _abyss_reward_panel_open(self) -> bool:
        return bool(self._abyss_ocr(self.REWARD_PANEL_ROI, REWARD_PANEL_RE))

    def _abyss_reward_icon_pos(self) -> tuple[float, float]:
        counts = [
            t for t in self._abyss_ocr(self.SEAL_COUNT_ROI) if parse_seal_fraction(_compact(t))
        ]
        if counts:
            x = (counts[0].x + counts[0].width / 2) / self.width
            y = (counts[0].y + counts[0].height / 2) / self.height - self.REWARD_ICON_DY
        else:
            x, y = self.REWARD_ICON_FALLBACK
        return x, y

    def _abyss_click_reward_icon(self):
        self.operate_click(
            *self._abyss_reward_icon_pos(), action_name="abyss_reward_icon", interval=2
        )

    def _abyss_reward_badge_visible(self) -> bool:
        x, y = self._abyss_reward_icon_pos()
        dx0, dy0, dx1, dy1 = self.REWARD_BADGE_AREA
        return has_red_badge(self.frame, (x + dx0, y + dy0, x + dx1, y + dy1))

    def abyss_claim_seal_rewards(self) -> int:
        """Claim every available seal milestone of the current route; never fatal.

        The book icon carries a red badge while a reward is waiting; without it stay out.
        """
        if not self.wait_until(
            self._abyss_reward_badge_visible, time_out=self.REWARD_BADGE_TIMEOUT
        ):
            self.log_info("印鉴奖励图标没有感叹号, 没有可领的奖励")
            return 0
        if not self.wait_until(
            self._abyss_reward_panel_open,
            pre_action=self._abyss_click_reward_icon,
            time_out=6,
            settle_time=0.3,
        ):
            self.log_warning("未打开印鉴奖励面板, 跳过领取")
            return 0
        claimed = 0
        for _ in range(self.MAX_REWARD_CLAIMS):
            if not self._abyss_reward_panel_open():
                # A "rewards obtained" overlay can cover the list after a claim.
                self.operate_click(*self.REWARD_OVERLAY_DISMISS, after_sleep=1)
                if not self._abyss_reward_panel_open():
                    break
                continue
            buttons = self._abyss_ocr(self.REWARD_PANEL_ROI, CLAIM_RE)
            if not buttons:
                break
            self.operate_click(buttons[0], after_sleep=1.5)
            claimed += 1
        self.wait_until(
            lambda: not self._abyss_reward_panel_open(),
            pre_action=lambda: self.operate_click(
                *self.REWARD_CLOSE, action_name="abyss_reward_close", interval=1.5
            ),
            time_out=6,
        )
        if claimed:
            self.log_info(f"领取印鉴奖励 {claimed} 项")
        return claimed
