"""[lw] 铺满全城活动: 按界面分步处理.

卡牌商店买卡后点下一关; 选关界面点选择; 出牌界面一键出牌, 手牌变少后点结算.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import cache

import cv2
import numpy as np
from ok import Box

from src.lw.ocr_click_ext import parse_words, rank_matches

# Ratios measured on 2560x1440; OCR boxes are padded so 1080p/4K land inside.
# Fallback when MONEY_DIGITS_ROI cannot be read: detection over a wider strip. A lone digit
# in a tight crop is often missed or misread ("8" as "1"). It starts below the FPS overlay.
MONEY_ROI = (0.0, 0.025, 0.2, 0.12)
# Just the digits right of the coin. Text detection often finds nothing around a lone digit
# (4, 6, 8 were missed on real frames), so this crop goes to the recogniser alone.
MONEY_DIGITS_ROI = (0.055, 0.03, 0.115, 0.105)
MONEY_DIGITS_MIN_CONFIDENCE = 0.8
SHOP_TITLE_ROI = (0.10, 0.15, 0.30, 0.23)
NEXT_LEVEL_ROI = (0.80, 0.87, 0.98, 0.96)
# Price strips under the two card rows; the card art above them also carries numbers.
PRICE_ROW_ROIS = ((0.32, 0.49, 0.72, 0.54), (0.32, 0.76, 0.72, 0.81))
# Card centers: four columns, two rows; the big deck on the left is not one of the 8 cards.
CARD_COLUMN_X = (0.367, 0.469, 0.571, 0.673)
CARD_ROW_Y = (0.378, 0.653)
CARD_HALF_WIDTH = 0.045
# Price text sits right of the card center (coin icon on its left).
PRICE_COLUMN_TOLERANCE = 0.045
# "购买" pops up between the card icon and its price.
BUY_BUTTON_Y = ((0.40, 0.50), (0.67, 0.77))
# Card faces above the prices: building cards carry a name label (烘焙工坊), card packs
# read TYCOON'S DECK, round strategy cards have no text. Strategy cards are limited by the
# slots in the left column; buying one with no slot left shows "策略槽位不足" mid-screen.
CARD_AREA_ROI = (0.32, 0.29, 0.72, 0.75)
CARD_AREA_ROW_SPLIT = 0.52  # y ratio between the two card rows
SLOT_FULL_ROI = (0.25, 0.45, 0.75, 0.55)

# Land expansion (地块扩张): the shop's right panel sells tiles; its top-left one is plain land.
LAND_TILE_PRICE = (0.807, 0.620)  # the 3-coin pill opens the dialog; the tile icon does not
LAND_PRICE_DIGITS_ROI = (0.805, 0.600, 0.832, 0.642)  # recognition only, like the money
LAND_SLOT = 8  # after the 8 card slots, so a building at the same price goes first
# The tile dialog: an isometric grid, one step is (110, 60) px at 2560 wide. A yellow-outlined
# preview tile sits where the next tile goes; clicking a cell moves it there.
LAND_HINT_ROI = (0.35, 0.78, 0.72, 0.84)
LAND_CONFIRM_ROI = (0.79, 0.88, 0.98, 0.97)
LAND_CLOSE = (0.941, 0.192)
LAND_AREA = (0.10, 0.25, 0.90, 0.76)  # where tiles are drawn (above the hint bar)
LAND_STEP = (110, 60)
LAND_BRIGHT = 100  # tile tops are 190+; empty cells and grid lines stay below 70
LAND_LINE = 40  # wireframe lines are about 60 on a background of about 25
# configs/lw_city_tycoon_state.json: whether the strategy slots were last found full.
STATE_NAME = "lw_city_tycoon_state"
STATE_STRATEGY_FULL = "strategy_full"
LAND_HINT_RE = re.compile(r"选择地块位置")
CONFIRM_RE = re.compile(r"^确认$")

# Level choice (小关/大关/底关): 选择/跳过 sit under whichever level is current.
LEVEL_BUTTON_ROI = (0.10, 0.75, 0.97, 0.85)

# Board: 一键出牌 is only clickable while its ALL icon is pink; it greys out once played.
# Text OCR cannot tell the two states apart, so match the icon+button in colour.
PLAY_TEMPLATE = os.path.join("assets", "lw_city_tycoon", "play_all.png")
# Under the mouse the pill turns pink and the ALL icon dark red: still clickable.
PLAY_HOVER_TEMPLATE = os.path.join("assets", "lw_city_tycoon", "play_all_hover.png")
PLAY_TEMPLATE_WIDTH = 2560  # screenshot width the template was cut from
PLAY_SEARCH_ROI = (0.77, 0.61, 0.99, 0.72)
# 2026-12-16 shots: clickable 1.00, greyed 0.78 (TM_CCOEFF_NORMED).
PLAY_MATCH_THRESHOLD = 0.9
# Share of saturated pixels on the ALL icon (left 88 of 445 template px): pink 0.62, grey 0.0.
PLAY_ICON_WIDTH = 88 / 445
PLAY_ICON_MIN_COLOURFUL = 0.3
PLAY_ICON_SATURATION = 80
HAND_ROI = (0.31, 0.905, 0.81, 0.985)  # card names along the bottom of the hand
SETTLE_ROI = (0.84, 0.76, 0.97, 0.86)
# Remaining settles (badge on 结算): drops by one once a settle took.
SETTLE_BADGE_ROI = (0.94, 0.75, 0.98, 0.81)
# "N选M" card pick (e.g. 超级主题建筑箱 3选1): card names under the packs, "已选 a/b" button.
PICK_COUNTER_ROI = (0.80, 0.79, 0.93, 0.88)
PICK_NAME_ROI = (0.25, 0.53, 0.75, 0.61)
PICK_CARD_Y = 0.46  # pack centre, above its name
EARLY_CLEAR_ROI = (0.80, 0.02, 0.95, 0.10)  # 提前通关, top right once the level score is reached

SHOP_TITLE_RE = re.compile(r"卡牌商店")
SETTLE_RE = re.compile(r"^结算$")
EARLY_CLEAR_RE = re.compile(r"提前通关")
PICK_COUNTER_RE = re.compile(r"已选\s*(\d+)\s*/\s*(\d+)")
CARD_NAME_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
LEVEL_SELECT_RE = re.compile(r"^选择$")
NEXT_LEVEL_RE = re.compile(r"下一关")
BUY_RE = re.compile(r"购买")
NUMBER_RE = re.compile(r"^\d{1,3}$")
PACK_RE = re.compile(r"TYCOON|DECK", re.IGNORECASE)
SLOT_FULL_RE = re.compile(r"槽位不足")
# Shop texts that are not card names: the buy popup, sold-out label, the slot-full toast.
NOT_CARD_NAME_RE = re.compile(r"购买|售出|槽位|不足|策略")

BUILDING, STRATEGY, PACK = "建筑", "策略", "卡包"


@dataclass(frozen=True)
class Offer:
    slot: int  # 0-7, row-major
    price: int


def slot_of(x_ratio: float, row: int) -> int | None:
    """Map a price text center to its card slot, or None for text outside the columns."""
    best = min(range(len(CARD_COLUMN_X)), key=lambda i: abs(CARD_COLUMN_X[i] - x_ratio))
    # The price is offset right of the card center by about the coin width.
    if abs(CARD_COLUMN_X[best] + 0.012 - x_ratio) > PRICE_COLUMN_TOLERANCE:
        return None
    return row * len(CARD_COLUMN_X) + best


def parse_offers(rows) -> list[Offer]:
    """rows: per card row, a list of (x_ratio, text). The coin icon can read as "0"."""
    prices: dict[int, int] = {}
    for row, texts in enumerate(rows):
        for x_ratio, text in texts:
            text = str(text).strip()
            if not NUMBER_RE.match(text):
                continue
            price = int(text)
            slot = slot_of(x_ratio, row)
            if slot is None or price <= 0:
                continue
            prices[slot] = max(price, prices.get(slot, 0))
    return [Offer(slot, price) for slot, price in sorted(prices.items())]


def choose_offer(offers, money: int, skipped=()) -> Offer | None:
    """Most expensive card the money still covers; ties go to the earlier slot."""
    affordable = [o for o in offers if o.price <= money and o.slot not in skipped]
    if not affordable:
        return None
    return min(affordable, key=lambda o: (-o.price, o.slot))


def read_money_digits(frame, recognise) -> int | None:
    """Money from the fixed digits crop; recognise(image) -> (text, confidence)."""
    return read_digits(frame, MONEY_DIGITS_ROI, recognise)


def read_digits(frame, roi, recognise) -> int | None:
    """Number in a fixed crop; recognise(image) -> (text, confidence). A lone digit is often
    missed by text detection, so recognise the crop directly."""
    if frame is None:
        return None
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = roi
    crop = frame[round(y1 * height):round(y2 * height), round(x1 * width):round(x2 * width)]
    if crop.size == 0:
        return None
    text, confidence = recognise(crop)
    text = (text or "").strip()
    if confidence < MONEY_DIGITS_MIN_CONFIDENCE or not NUMBER_RE.match(text):
        return None
    return int(text)


@dataclass(frozen=True)
class LandGrid:
    centers: dict  # cell (a, b) -> top-face center (x, y) px: grid cells and tiles in LAND_AREA
    occupied: frozenset  # cells with a tile top (the preview included)
    preview: tuple | None  # cell under the yellow-outlined preview
    step: float = LAND_STEP[0]  # half cell width in px; the view zooms out as the land grows


def _land_step(gray, x0: float, scale: float) -> float | None:
    """Half cell width from the vertical edges (wireframe and tile sides), on x0 + k * step."""
    a = gray.astype(np.int16)
    gap = max(2, round(3 * scale))
    vertical = (a[:, gap:-gap] > a[:, :-2 * gap] + 12) & (a[:, gap:-gap] > a[:, 2 * gap:] + 12)
    profile = vertical.sum(axis=0)
    peaks = profile > max(3, 0.25 * profile.max())
    lines = np.nonzero(peaks)[0] + gap
    if len(lines) < 3:
        return None
    lo, hi = lines.min(), lines.max()
    tolerance = max(2, round(3 * scale))
    near = np.zeros(len(peaks) + 2 * gap, bool)
    for x in lines:
        near[max(0, x - tolerance):x + tolerance + 1] = True
    best = None
    for step in np.arange(40 * scale, 140 * scale, 0.25 * scale):
        ks = np.arange(np.ceil((lo - x0) / step), np.floor((hi - x0) / step) + 1)
        if len(ks) < 3:
            continue
        hits = near[np.clip(np.round(x0 + ks * step).astype(int), 0, len(near) - 1)].mean()
        # Twice the step hits as well; keep the smallest step that hits (almost) all.
        if hits >= 0.9:
            best = step
            break
    if best is None:
        return None
    # Least-squares on the lines that sit on the lattice: the scan step is coarse.
    offsets = lines - x0
    ks = np.round(offsets / best)
    keep = (ks != 0) & (np.abs(offsets - ks * best) <= tolerance)
    if keep.sum() >= 2:
        best = float((ks[keep] * offsets[keep]).sum() / (ks[keep] ** 2).sum())
    return best


def _land_edges_drawn(gray, cx, cy, dx, dy) -> bool:
    """Wireframe or tile edges on all four sides of the cell's top diamond."""
    corners = [(cx, cy - dy), (cx + dx, cy), (cx, cy + dy), (cx - dx, cy)]
    height, width = gray.shape
    r = max(1, round(dx / 40))
    for i in range(4):
        (ax, ay), (bx, by) = corners[i], corners[(i + 1) % 4]
        lit = 0
        for t in (0.25, 0.375, 0.5, 0.625, 0.75):
            x, y = round(ax + (bx - ax) * t), round(ay + (by - ay) * t)
            if not (r <= x < width - r and r <= y < height - r):
                return False
            lit += gray[y - r:y + r + 1, x - r:x + r + 1].max() > LAND_LINE
        if lit < 3:
            return False
    return True


def read_land_grid(frame) -> LandGrid | None:
    """Cells on the lattice through the topmost tile vertex; None when no tile is visible.

    The cell size comes from the evenly spaced vertical edges, as the view zooms out when the
    land grows. Only cells the wireframe draws (or tiles cover) can take a tile.
    """
    height, width = frame.shape[:2]
    scale = width / 2560
    x1, y1, x2, y2 = (round(r * n) for r, n in zip(LAND_AREA, (width, height, width, height)))
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    bright = gray[y1:y2, x1:x2] > LAND_BRIGHT
    rows = np.nonzero(bright.any(axis=1))[0]
    if not len(rows):
        return None
    top = rows[0]
    xs = np.nonzero(bright[top:top + max(2, round(3 * scale))].any(axis=0))[0]
    # Two cells can share the top row; take the first run so x0 stays on one vertex.
    run_end = np.nonzero(np.diff(xs) > 1)[0]
    xs = xs[:run_end[0] + 1] if len(run_end) else xs
    x0, y0 = x1 + xs.mean(), y1 + top
    dx = _land_step(gray[y1:y2, x1:x2], x0 - x1, scale) or LAND_STEP[0] * scale
    dy = dx * LAND_STEP[1] / LAND_STEP[0]
    half_w, half_h = max(1, round(dx * 15 / 110)), max(1, round(dx * 8 / 110))
    centers, occupied = {}, set()
    for a in range(-12, 13):
        for b in range(-12, 13):
            cx, cy = x0 + dx * (a - b), y0 + dy * (a + b + 1)
            # Sample below the center: the side faces of the tiles behind reach down to it.
            sx, sy = round(cx), round(cy + dy / 2)
            if not (x1 + dx <= cx <= x2 - dx and y1 + dy <= cy and sy + half_h <= y2):
                continue
            tile = gray[sy - half_h:sy + half_h, sx - half_w:sx + half_w].mean() > LAND_BRIGHT
            if tile:
                occupied.add((a, b))
            if tile or _land_edges_drawn(gray, cx, cy, dx, dy):
                centers[(a, b)] = (cx, cy)
    hsv = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
    yellow = (hsv[..., 0] >= 15) & (hsv[..., 0] <= 35) & (hsv[..., 1] > 120) & (hsv[..., 2] > 150)
    preview = None
    ys, xs = np.nonzero(yellow)
    if len(xs) > 100 * scale:
        px, py = x1 + xs.mean(), y1 + ys.mean()
        preview = min(centers, key=lambda c: (centers[c][0] - px) ** 2 + (centers[c][1] - py) ** 2,
                      default=None)
    return LandGrid(centers, frozenset(occupied), preview, dx)


def land_click_point(grid: LandGrid, cell) -> tuple[float, float]:
    """Lower half of the cell's top: its upper half is under the side faces of the tiles behind."""
    x, y = grid.centers[cell]
    return x, y + grid.step * LAND_STEP[1] / LAND_STEP[0] / 2


def choose_land_cell(grid: LandGrid, avoid=()) -> tuple | None:
    """An empty grid cell next to the land (the preview is not land), most land neighbours first.

    avoid: pixel positions already tried; cell indices shift when the preview moves.
    """
    land = grid.occupied - {grid.preview}

    def tried(cell):
        x, y = grid.centers[cell]
        return any(abs(x - ax) + abs(y - ay) < grid.step / 2 for ax, ay in avoid)

    def neighbours(cell):
        a, b = cell
        return sum((n in land) for n in ((a - 1, b), (a + 1, b), (a, b - 1), (a, b + 1)))

    candidates = [
        c for c in grid.centers if c not in grid.occupied and neighbours(c) and not tried(c)
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda c: (-neighbours(c), c))


def _elapsed(timer) -> str:
    elapsed = getattr(timer, "elapsed", None)
    return f"{elapsed():.1f}秒" if callable(elapsed) else ""


def card_slot(x_ratio: float, y_ratio: float) -> int | None:
    """Card slot under a text center on the card face, or None outside the columns."""
    column = min(range(len(CARD_COLUMN_X)), key=lambda i: abs(CARD_COLUMN_X[i] - x_ratio))
    if abs(CARD_COLUMN_X[column] - x_ratio) > CARD_HALF_WIDTH:
        return None
    return (y_ratio >= CARD_AREA_ROW_SPLIT) * len(CARD_COLUMN_X) + column


def classify_cards(texts) -> dict[int, str]:
    """texts: (x_ratio, y_ratio, text) read on the card faces. Slots without text are strategy."""
    kinds: dict[int, str] = {}
    for x_ratio, y_ratio, text in texts:
        slot = card_slot(x_ratio, y_ratio)
        if slot is None:
            continue
        text = str(text).strip()
        if PACK_RE.search(text):
            kinds[slot] = PACK
        elif CARD_NAME_RE.search(text) and not NOT_CARD_NAME_RE.search(text):
            kinds.setdefault(slot, BUILDING)
    return {slot: kinds.get(slot, STRATEGY) for slot in range(2 * len(CARD_COLUMN_X))}


def card_center(slot: int) -> tuple[float, float]:
    row, column = divmod(slot, len(CARD_COLUMN_X))
    return CARD_COLUMN_X[column], CARD_ROW_Y[row]


def buy_button_roi(slot: int) -> tuple[float, float, float, float]:
    row, column = divmod(slot, len(CARD_COLUMN_X))
    x = CARD_COLUMN_X[column]
    top, bottom = BUY_BUTTON_Y[row]
    return x - CARD_HALF_WIDTH, top, x + CARD_HALF_WIDTH, bottom


@cache
def _play_template(path: str = PLAY_TEMPLATE) -> np.ndarray | None:
    return cv2.imread(path, cv2.IMREAD_COLOR)


def find_play_button(frame, roi) -> tuple[Box | None, float, float]:
    """Clickable 一键出牌, normal or under the mouse: (box, best match, icon colour share)."""
    best = (None, 0.0, 0.0)
    for path in (PLAY_TEMPLATE, PLAY_HOVER_TEMPLATE):
        found = _find_play_template(frame, roi, _play_template(path))
        if found[0] is not None:
            return found
        if found[1] > best[1]:
            best = found
    return best


def _find_play_template(frame, roi, template) -> tuple[Box | None, float, float]:
    if frame is None or template is None:
        return None, 0.0, 0.0
    scale = frame.shape[1] / PLAY_TEMPLATE_WIDTH
    if abs(scale - 1) > 1e-3:
        template = cv2.resize(template, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    x1, y1, x2, y2 = roi
    region = frame[y1:y2, x1:x2, :3]
    th, tw = template.shape[:2]
    if region.shape[0] < th or region.shape[1] < tw:
        return None, 0.0, 0.0
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED))
    icon = region[y:y + th, x:x + max(1, round(tw * PLAY_ICON_WIDTH))]
    saturation = cv2.cvtColor(icon, cv2.COLOR_BGR2HSV)[..., 1]
    colourful = float((saturation > PLAY_ICON_SATURATION).mean())
    if score < PLAY_MATCH_THRESHOLD or colourful < PLAY_ICON_MIN_COLOURFUL:
        return None, float(score), colourful
    return Box(x1 + x, y1 + y, tw, th, confidence=float(score), name="一键出牌"), float(score), colourful


class CityTycoonTaskMixin:
    """[lw] 主循环按 OCR 识别当前界面, 每种界面一个处理步骤."""

    CONF_EXTRA_WORDS = "其他界面点击文字"
    EXTRA_OCR_THRESHOLD = 0.8
    EXTRA_CLICK_INTERVAL = 1.5

    BUY_BUTTON_TIMEOUT = 2.0
    PURCHASE_TIMEOUT = 6.0
    MONEY_RETRY_TIMEOUT = 5.0
    NEXT_LEVEL_TIMEOUT = 5.0
    NEXT_LEVEL_ATTEMPTS = 3
    MONEY_READ_ATTEMPTS = 5
    CONFIRM_DELAY = 1.0
    POLL_INTERVAL = 0.3
    UNKNOWN_SCENE_TIMEOUT = 60.0
    TOAST_TIMEOUT = 5.0
    PLAY_TIMEOUT = 5.0
    SETTLE_TIMEOUT = 5.0
    # Cards leave the hand one by one; 5->4 can be read while the rest are still flying.
    HAND_STABLE_DELAY = 0.3
    # A 结算 click 0.1s after the hand emptied was ignored; ~2.5s was later than needed.
    SETTLE_DELAY = 0.4
    # Retry only once the remaining-settles badge stayed put this long, so one is never spent twice.
    SETTLE_VERIFY_TIMEOUT = 1.5
    # Board left with nothing to play and 结算 not taken (a missed click): settle after this long.
    # A real settle's scoring and the next deal finish well inside it.
    IDLE_BOARD_SETTLE_DELAY = 8.0
    SETTLE_ATTEMPTS = 5
    # The first click right as 提前通关 appears is sometimes ignored: retry quickly, it is harmless.
    EARLY_CLEAR_VERIFY_TIMEOUT = 1.0
    EARLY_CLEAR_ATTEMPTS = 5
    LEAVE_BOARD_TIMEOUT = 5.0
    PICK_VERIFY_TIMEOUT = 1.5
    PICK_CONFIRM_ATTEMPTS = 3
    LAND_DIALOG_TIMEOUT = 3.0
    LAND_OPEN_ATTEMPTS = 3
    LAND_MOVE_TIMEOUT = 1.5
    LAND_CELL_ATTEMPTS = 5
    LAND_CLOSE_TIMEOUT = 3.0

    def configure_city_tycoon(self):
        self.default_config.update({self.CONF_EXTRA_WORDS: ""})
        self.config_description.update({
            self.CONF_EXTRA_WORDS: "不在已支持的界面(商店/选关/出牌)时全屏OCR, 按文字从左到右优先点击, "
                                   "支持/、逗号和换行, 如 确认/继续/点击空白处; 每项至少2个字",
        })

    # ---------- vision ----------

    def _city_ocr(self, roi, match=None):
        return self.ocr(box=self.box_of_screen(*roi), match=match) or []

    def city_in_shop(self) -> bool:
        return bool(self._city_ocr(SHOP_TITLE_ROI, SHOP_TITLE_RE))

    def _city_recognise(self, image):
        text, confidence = self.executor.ocr_lib("default").ocr(image, det=False)[0][0]
        return text, float(confidence)

    def _city_money_once(self) -> int | None:
        try:
            money = read_money_digits(self.frame, self._city_recognise)
        except Exception:  # Another OCR lib without recognition-only mode: detect instead.
            money = None
        if money is not None:
            return money
        numbers = [b for b in self._city_ocr(MONEY_ROI) if NUMBER_RE.match(b.name.strip())]
        if not numbers:
            return None
        # The coin icon can read as an extra "0" to the left of the amount.
        return int(max(numbers, key=lambda b: b.x).name.strip())

    def city_read_money(self) -> int | None:
        """Money that reads the same on two frames: it counts up/down after a purchase."""
        last = self._city_money_once()
        for _ in range(self.MONEY_READ_ATTEMPTS):
            self.sleep(self.POLL_INTERVAL)
            self.next_frame()
            value = self._city_money_once()
            if value is not None and value == last:
                return value
            last = value
        return None

    def city_read_money_patiently(self) -> int | None:
        """Something (an animation, a popup) can hide the money for a while after a purchase."""
        timer = self.clock.timer(timeout=self.MONEY_RETRY_TIMEOUT)
        while True:
            money = self.city_read_money()
            if money is not None or timer.expired() or not self.city_in_shop():
                if money is None:
                    texts = [b.name for b in self._city_ocr(MONEY_ROI)]
                    self.log_info(f"铺满全城: 金币区域识别到 {texts}")
                return money
            self.sleep(self.POLL_INTERVAL)
            self.next_frame()

    def city_read_card_kinds(self) -> dict[int, str]:
        width, height = self.screen_width, self.screen_height
        texts = [
            ((b.x + b.width / 2) / width, (b.y + b.height / 2) / height, b.name)
            for b in self._city_ocr(CARD_AREA_ROI)
        ]
        return classify_cards(texts)

    def city_slot_full_shown(self) -> bool:
        return bool(self._city_ocr(SLOT_FULL_ROI, SLOT_FULL_RE))

    def _city_state(self):
        from ok.util.config import Config

        state = getattr(self, "_city_state_store", None)
        if state is None:
            state = self._city_state_store = Config(STATE_NAME, {STATE_STRATEGY_FULL: False})
        return state

    def city_strategy_full(self) -> bool:
        return bool(self._city_state().get(STATE_STRATEGY_FULL, False))

    def city_set_strategy_full(self, full: bool):
        if self.city_strategy_full() != full:
            self.log_info(f"铺满全城: 记录策略槽位{'已满' if full else '未满'}")
            self._city_state()[STATE_STRATEGY_FULL] = full  # Config saves on top-level set.

    def city_land_price(self) -> int | None:
        try:
            return read_digits(self.frame, LAND_PRICE_DIGITS_ROI, self._city_recognise)
        except Exception:
            return None

    def city_read_offers(self) -> list[Offer]:
        width = self.screen_width
        rows = [
            [((b.x + b.width / 2) / width, b.name) for b in self._city_ocr(roi)]
            for roi in PRICE_ROW_ROIS
        ]
        return parse_offers(rows)

    # ---------- shop ----------

    def city_buy(self, offer: Offer, money: int) -> str:
        """Click the card, then its 购买 button: "bought", "full" (策略槽位不足) or "failed"."""
        x, y = card_center(offer.slot)
        self.operate_click(x, y, action_name="city_card")
        roi = buy_button_roi(offer.slot)
        buttons = []
        timer = self.clock.timer(timeout=self.BUY_BUTTON_TIMEOUT)
        while not buttons and not timer.expired():
            self.sleep(self.POLL_INTERVAL)
            self.next_frame()
            buttons = self._city_ocr(roi, BUY_RE)
        if not buttons:
            self.log_info(f"铺满全城: 卡牌{offer.slot + 1}未出现购买按钮, 跳过")
            return "failed"
        self.operate_click(buttons[0], action_name="city_buy")
        timer = self.clock.timer(timeout=self.PURCHASE_TIMEOUT)
        while not timer.expired():
            self.sleep(self.POLL_INTERVAL)
            self.next_frame()
            if self.city_slot_full_shown():
                self.log_info(f"铺满全城: 卡牌{offer.slot + 1}提示策略槽位不足")
                self.city_wait_toast_gone()
                return "full"
            if not self.city_in_shop():
                return "bought"  # Something opened over the shop; the main loop decides.
            now = self.city_read_money()
            if now is not None and now < money:
                self.log_info(f"铺满全城: 买下卡牌{offer.slot + 1}, 花费{money - now}, 剩余{now}")
                return "bought"
        self.log_info(f"铺满全城: 卡牌{offer.slot + 1}点了购买但金币未减少, 跳过")
        return "failed"

    def city_wait_toast_gone(self):
        """The toast covers the top row's prices; read them only once it has faded."""
        timer = self.clock.timer(timeout=self.TOAST_TIMEOUT)
        while self.city_slot_full_shown() and not timer.expired():
            self.sleep(self.POLL_INTERVAL)
            self.next_frame()

    def city_shop_step(self) -> bool:
        """Buy the most expensive affordable card until none fits, then press 下一关.

        Card packs come last: only the money no card fits goes to them (opening one leads to a
        card-pick screen). The dearest affordable strategy card is tried first: the 槽位不足 toast
        means the slots are full (saved across restarts, cleared when one is bought), and then one
        plain land tile is bought per visit before any other card.
        """
        self.next_frame()
        kinds = self.city_read_card_kinds()
        self.log_info(f"铺满全城: 卡牌类型 {[f'{s + 1}{k}' for s, k in kinds.items()]}")
        packs = {s for s, kind in kinds.items() if kind == PACK}
        skipped: set[int] = set(packs)
        packs_open = False
        probed = False
        bought = 0
        confirmed = False
        while True:
            self.next_frame()
            if not self.city_in_shop():
                return bought > 0
            money = self.city_read_money_patiently()
            if money is None:
                self.log_info("铺满全城: 读不到金币, 不再购买", notify=True)
                self.screenshot("city_tycoon_money_unreadable")
                break
            offers = self.city_read_offers()
            offer = None
            if not probed:
                # A strategy card first: it tells whether the slots are full (the toast).
                strategy = [o for o in offers if kinds.get(o.slot) == STRATEGY]
                offer = choose_offer(strategy, money, skipped)
                probed = offer is not None
            if offer is None and self.city_strategy_full() and LAND_SLOT not in skipped:
                # Slots full: the land tile goes before every other card, whatever its price.
                land_price = self.city_land_price()
                if land_price and land_price <= money:
                    offer = Offer(LAND_SLOT, land_price)
            offer = offer or choose_offer(offers, money, skipped)
            self.info_set("金币", money)
            if offer is None:
                if not confirmed:
                    # Leaving is irreversible: look again once before giving up the money.
                    confirmed = True
                    self.sleep(self.CONFIRM_DELAY)
                    continue
                if packs and not packs_open:
                    packs_open = True
                    skipped -= packs
                    self.log_info(f"铺满全城: 金币{money}买不起其他卡, 改买卡包")
                    continue
                self.log_info(
                    f"铺满全城: 金币{money}, 在售"
                    f"{[(o.slot + 1, o.price) for o in offers]}, 没有买得起的"
                )
                self.screenshot("city_tycoon_shop_done")
                break
            confirmed = False
            if offer.slot == LAND_SLOT:
                skipped.add(LAND_SLOT)  # One tile a visit.
                if self.city_buy_land(money):
                    self.info_incr("已买地块")
                    continue
                # The money is meant for the land: keep it and let the user look.
                self.log_info("铺满全城: 地块没买成, 停止任务, 不再买别的卡", notify=True)
                self.screenshot("city_tycoon_land_failed")
                self._city_stop = True
                return bought > 0
            result = self.city_buy(offer, money)
            if result == "bought":
                bought += 1
                self.info_incr("已买卡牌")
                if kinds.get(offer.slot) == STRATEGY:
                    self.city_set_strategy_full(False)  # A slot was free after all.
            elif result == "full" or kinds.get(offer.slot) == STRATEGY:
                # No money drop on a strategy card means the same thing as the toast.
                # Saved across restarts: from then on one land tile is bought per shop visit,
                # even in a shop whose strategy cards are too dear to try.
                self.city_set_strategy_full(True)
                skipped |= {s for s, kind in kinds.items() if kind == STRATEGY}
            else:
                skipped.add(offer.slot)
        return self.city_next_level()

    # ---------- land ----------

    def city_land_dialog(self) -> bool:
        return bool(self._city_ocr(LAND_HINT_ROI, LAND_HINT_RE))

    def city_open_land(self) -> bool:
        for attempt in range(1, self.LAND_OPEN_ATTEMPTS + 1):
            self.operate_click(*LAND_TILE_PRICE, action_name="city_land_tile")
            timer = self.clock.timer(timeout=self.LAND_DIALOG_TIMEOUT)
            while not timer.expired():
                self.sleep(self.POLL_INTERVAL)
                self.next_frame()
                if self.city_land_dialog():
                    return True
            self.log_info(f"铺满全城: 第{attempt}次点地块价格后未出现地块扩张界面")
        return False

    def city_buy_land(self, money: int) -> bool:
        """Open the plain land tile from the shop and place it next to the land."""
        if not self.city_open_land():
            return False
        if not self.city_land_place():
            return False
        now = self.city_read_money_patiently()
        self.log_info(f"铺满全城: 买下地块, 金币{money}->{now}")
        return True

    def _city_land_grid(self) -> LandGrid | None:
        return read_land_grid(self.frame) if self.frame is not None else None

    def city_land_place(self) -> bool:
        """Move the preview to an empty cell next to the land, then 确认; close on failure."""
        tried = []
        for _ in range(self.LAND_CELL_ATTEMPTS):
            self.next_frame()
            grid = self._city_land_grid()
            cell = choose_land_cell(grid, tried) if grid is not None else None
            if cell is None:
                break
            width = self.screen_width
            x, y = grid.centers[cell]
            tried.append((x, y))
            cx, cy = land_click_point(grid, cell)
            self.operate_click(cx / width, cy / self.screen_height, action_name="city_land_cell")
            # The preview moves to the clicked cell; its lattice index may shift with it, so
            # compare pixel positions.
            moved = False
            timer = self.clock.timer(timeout=self.LAND_MOVE_TIMEOUT)
            while not moved and not timer.expired():
                self.sleep(self.POLL_INTERVAL)
                self.next_frame()
                after = self._city_land_grid()
                if after is not None and after.preview is not None:
                    px, py = after.centers[after.preview]
                    moved = abs(px - x) + abs(py - y) < grid.step / 2
            if moved:
                return self.city_land_confirm()
            self.log_info(f"铺满全城: 点了地块格子{cell}但预览没有移过去")
        self.log_info("铺满全城: 找不到可以扩张的地块位置, 关闭地块扩张", notify=True)
        self.screenshot("city_tycoon_land_failed")
        self.operate_click(*LAND_CLOSE, action_name="city_land_close")
        self.city_wait_land_closed()
        return False

    def city_land_confirm(self) -> bool:
        buttons = self._city_ocr(LAND_CONFIRM_ROI, CONFIRM_RE)
        if not buttons:
            self.log_info("铺满全城: 地块扩张界面没找到确认", notify=True)
            self.screenshot("city_tycoon_land_failed")
            self.operate_click(*LAND_CLOSE, action_name="city_land_close")
            self.city_wait_land_closed()
            return False
        self.operate_click(buttons[0], action_name="city_land_confirm")
        return self.city_wait_land_closed()

    def city_wait_land_closed(self) -> bool:
        timer = self.clock.timer(timeout=self.LAND_CLOSE_TIMEOUT)
        while not timer.expired():
            self.sleep(self.POLL_INTERVAL)
            self.next_frame()
            if not self.city_land_dialog():
                return True
        return False

    def city_next_level(self) -> bool:
        for _ in range(self.NEXT_LEVEL_ATTEMPTS):
            self.next_frame()
            buttons = self._city_ocr(NEXT_LEVEL_ROI, NEXT_LEVEL_RE)
            if not buttons:
                self.sleep(self.POLL_INTERVAL)
                continue
            self.operate_click(buttons[0], action_name="city_next_level")
            timer = self.clock.timer(timeout=self.NEXT_LEVEL_TIMEOUT)
            while not timer.expired():
                self.sleep(self.POLL_INTERVAL)
                self.next_frame()
                if not self.city_in_shop():
                    self.log_info("铺满全城: 已点下一关")
                    return True
        self.log_info("铺满全城: 点下一关后仍在卡牌商店")
        return False

    # ---------- level choice ----------

    def city_level_buttons(self):
        return self._city_ocr(LEVEL_BUTTON_ROI, LEVEL_SELECT_RE)

    def city_level_step(self, buttons) -> bool:
        """Press 选择 under the current level and wait for the screen to change."""
        self.operate_click(buttons[0], action_name="city_level_select")
        timer = self.clock.timer(timeout=self.NEXT_LEVEL_TIMEOUT)
        while not timer.expired():
            self.sleep(self.POLL_INTERVAL)
            self.next_frame()
            if not self.city_level_buttons():
                self.log_info("铺满全城: 已选择关卡")
                return True
        self.log_info("铺满全城: 点选择后仍在选关界面")
        return False

    # ---------- board ----------

    def city_play_button(self) -> Box | None:
        roi = self.box_of_screen(*PLAY_SEARCH_ROI)
        box, _, _ = find_play_button(
            self.frame, (roi.x, roi.y, roi.x + roi.width, roi.y + roi.height)
        )
        return box

    def city_hand_count(self) -> int:
        return sum(1 for b in self._city_ocr(HAND_ROI) if CARD_NAME_RE.search(b.name))

    def city_stable_hand_count(self) -> int:
        """Hand size that reads the same twice: cards are still flying in while being dealt."""
        last = self.city_hand_count()
        while True:
            self.sleep(self.HAND_STABLE_DELAY)
            self.next_frame()
            now = self.city_hand_count()
            if now == last:
                return now
            last = now

    def city_board_step(self, button: Box) -> bool:
        """一键出牌, wait until the hand shrinks (not every card may be playable), then 结算."""
        before = self.city_stable_hand_count()
        if before <= 0:
            return False  # Not dealt yet: the button can look ready before the cards arrive.
        # The pill part of the template, right of the ALL icon.
        target = Box(
            button.x + round(button.width * PLAY_ICON_WIDTH), button.y,
            button.width - round(button.width * PLAY_ICON_WIDTH), button.height, name="一键出牌",
        )
        self.operate_click(target, action_name="city_play_all")
        timer = self.clock.timer(timeout=self.PLAY_TIMEOUT)
        after = before
        while after >= before and not timer.expired():
            self.sleep(self.POLL_INTERVAL)
            self.next_frame()
            after = self.city_hand_count()
        if after >= before:
            self.log_info(f"铺满全城: 一键出牌后手牌未减少({before}张)")
            return False
        after = self.city_stable_hand_count()
        self.log_info(f"铺满全城: 一键出牌, 手牌{before}->{after}, 结算")
        # The played cards are still landing on the board; 结算 ignores clicks until they are down.
        self.sleep(self.SETTLE_DELAY)
        return self.city_settle()

    def city_settles_left(self) -> int | None:
        """The badge on 结算. The score is no proof of a settle: it also rises as played cards land."""
        digits = re.findall(r"\d", "".join(b.name for b in self._city_ocr(SETTLE_BADGE_ROI)))
        return int(digits[0]) if len(digits) == 1 else None

    def city_settle(self) -> bool:
        """Click 结算 until the remaining count or the score changes: an early click is ignored."""
        for attempt in range(self.SETTLE_ATTEMPTS):
            self.next_frame()
            buttons = []
            timer = self.clock.timer(timeout=self.SETTLE_TIMEOUT)
            while not buttons and not timer.expired():
                buttons = self._city_ocr(SETTLE_ROI, SETTLE_RE)
                if not buttons:
                    self.sleep(self.POLL_INTERVAL)
                    self.next_frame()
            if not buttons:
                if attempt == 0:
                    self.log_info("铺满全城: 未找到结算按钮")
                    return False
                return True  # The board moved on after an earlier click.
            before = self.city_settles_left()
            self.operate_click(buttons[0], action_name="city_settle")
            timer = self.clock.timer(timeout=self.SETTLE_VERIFY_TIMEOUT)
            while not timer.expired():
                self.sleep(self.POLL_INTERVAL)
                self.next_frame()
                now = self.city_settles_left()
                taken = before is not None and now is not None and now < before
                if taken or not self._city_ocr(SETTLE_ROI, SETTLE_RE):
                    self.info_incr("结算次数")
                    self.log_info(f"铺满全城: 第{attempt + 1}次点结算生效, {_elapsed(timer)}")
                    return True
            if before is None:
                # Without the count a second click could spend another settle: leave it to the
                # idle-board check in the main loop.
                self.log_info("铺满全城: 读不到结算剩余次数, 不重点")
                return False
            self.log_info(f"铺满全城: 点结算后剩余次数没变({before}), 重试")
        self.log_info("铺满全城: 结算多次未生效", notify=True)
        self.screenshot("city_tycoon_settle_failed")
        return False

    def city_early_clear_button(self):
        buttons = self._city_ocr(EARLY_CLEAR_ROI, EARLY_CLEAR_RE)
        return buttons[0] if buttons else None

    def city_early_clear_step(self, button: Box) -> bool:
        """The level score is reached: leave now instead of playing the remaining hands."""
        for attempt in range(self.EARLY_CLEAR_ATTEMPTS):
            self.operate_click(button, action_name="city_early_clear")
            timer = self.clock.timer(timeout=self.EARLY_CLEAR_VERIFY_TIMEOUT)
            while not timer.expired():
                self.sleep(self.POLL_INTERVAL)
                self.next_frame()
                latest = self.city_early_clear_button()
                if latest is None:
                    self.log_info(f"铺满全城: 第{attempt + 1}次点提前通关生效")
                    self.info_incr("提前通关次数")
                    self.city_wait_board_gone()
                    return True
                button = latest
        self.log_info(f"铺满全城: 点了{self.EARLY_CLEAR_ATTEMPTS}次提前通关按钮仍在")
        return False

    def city_wait_board_gone(self):
        """The board stays a moment after 提前通关; 一键出牌 there would only waste time."""
        timer = self.clock.timer(timeout=self.LEAVE_BOARD_TIMEOUT)
        while self.city_play_button() is not None and not timer.expired():
            self.sleep(self.POLL_INTERVAL)
            self.next_frame()

    def city_pick_counter(self):
        """("已选" button, picked, needed) on a card-pick screen, else None."""
        for button in self._city_ocr(PICK_COUNTER_ROI, PICK_COUNTER_RE):
            match = PICK_COUNTER_RE.search(button.name)
            if match:
                return button, int(match.group(1)), int(match.group(2))
        return None

    def city_pick_names(self) -> list[Box]:
        """Card names, nearest the screen centre first: the middle card is the default pick."""
        names = [b for b in self._city_ocr(PICK_NAME_ROI) if CARD_NAME_RE.search(b.name)]
        centre = self.screen_width / 2
        return sorted(names, key=lambda b: abs(b.x + b.width / 2 - centre))

    def city_pick_step(self, counter) -> bool:
        """Pick cards from the middle outwards until "已选 a/b" is full, then press it."""
        button, picked, needed = counter
        tried = 0
        names = self.city_pick_names()
        while picked < needed and tried < len(names):
            name = names[tried]
            tried += 1
            self.operate_click((name.x + name.width / 2) / self.screen_width, PICK_CARD_Y,
                               action_name="city_pick_card")
            timer = self.clock.timer(timeout=self.PICK_VERIFY_TIMEOUT)
            while not timer.expired():
                self.sleep(self.POLL_INTERVAL)
                self.next_frame()
                latest = self.city_pick_counter()
                if latest is not None and latest[1] > picked:
                    button, picked, needed = latest
                    self.log_info(f"铺满全城: 选了 {name.name} ({picked}/{needed})")
                    break
        if picked < needed:
            self.log_info(f"铺满全城: 选牌未满 {picked}/{needed}, 卡牌 {[n.name for n in names]}")
            return False
        for _ in range(self.PICK_CONFIRM_ATTEMPTS):
            self.operate_click(button, action_name="city_pick_confirm")
            timer = self.clock.timer(timeout=self.PICK_VERIFY_TIMEOUT)
            while not timer.expired():
                self.sleep(self.POLL_INTERVAL)
                self.next_frame()
                latest = self.city_pick_counter()
                if latest is None:
                    self.info_incr("选牌次数")
                    return True
                button = latest[0]
        self.log_info("铺满全城: 点已选后选牌界面仍在")
        return False

    def city_idle_board(self) -> bool:
        """Board with 一键出牌 greyed, an empty hand and 结算 still offered."""
        return bool(self._city_ocr(SETTLE_ROI, SETTLE_RE)) and self.city_hand_count() == 0

    # ---------- other screens ----------

    def city_click_extra_text(self) -> bool:
        """Scenes without a dedicated step: click the first configured word OCR finds."""
        words = parse_words(self.config.get(self.CONF_EXTRA_WORDS, ""))
        if not words:
            return False
        ranked = rank_matches(self.ocr(threshold=self.EXTRA_OCR_THRESHOLD) or [], words)
        if not ranked:
            return False
        word, box = ranked[0]
        clicked = self.operate_click(
            box, action_name="city_extra_text", interval=self.EXTRA_CLICK_INTERVAL
        )
        if clicked is False:
            return False
        self.info_set("状态", f"点击文字: {word}")
        self.log_info(f"铺满全城: 点击文字 {word}")
        return True

    # ---------- main loop ----------

    def city_tycoon_run(self):
        self.info_set("已买卡牌", 0)
        self._city_stop = False
        unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
        idle = None
        while True:
            self.next_frame()
            if idle is not None and not self.city_idle_board():
                idle = None
            if self.city_in_shop():
                self.info_set("状态", "卡牌商店")
                self.city_shop_step()
                if self._city_stop:
                    return
                unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
                continue
            if self.city_land_dialog():
                self.info_set("状态", "地块扩张")
                self.city_land_place()
                unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
                continue
            early = self.city_early_clear_button()
            if early is not None:
                self.info_set("状态", "提前通关")
                self.city_early_clear_step(early)
                unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
                continue
            counter = self.city_pick_counter()
            if counter is not None:
                self.info_set("状态", "选牌")
                self.city_pick_step(counter)
                unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
                continue
            play = self.city_play_button()
            if play is not None:
                self.info_set("状态", "出牌")
                self.city_board_step(play)
                unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
                continue
            if self.city_idle_board():
                if idle is None:
                    idle = self.clock.timer(timeout=self.IDLE_BOARD_SETTLE_DELAY)
                elif idle.expired():
                    self.info_set("状态", "补点结算")
                    self.log_info("铺满全城: 手牌已出完但一直没结算, 补点结算")
                    self.city_settle()
                    idle = None
                    unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
                    continue
                self.info_set("状态", "等待结算")
                unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
                self.sleep(self.POLL_INTERVAL * 2)
                continue
            buttons = self.city_level_buttons()
            if buttons:
                self.info_set("状态", "选择关卡")
                self.city_level_step(buttons)
                unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
                continue
            if self.city_click_extra_text():
                unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
                self.sleep(self.POLL_INTERVAL * 2)
                continue
            self.info_set("状态", "等待已支持的界面")
            if unknown.expired():
                self.screenshot("city_tycoon_unknown_scene")
                self.log_info(
                    f"铺满全城: {self.UNKNOWN_SCENE_TIMEOUT:.0f}秒未识别到已支持的界面, 停止",
                    notify=True,
                )
                return
            self.sleep(self.POLL_INTERVAL * 2)
