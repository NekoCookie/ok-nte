"""[lw] 铺满全城活动: 按界面分步处理; 卡牌商店买卡后点下一关, 选关界面点选择."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Ratios measured on 2560x1440; OCR boxes are padded so 1080p/4K land inside.
# A lone digit in a tight crop is often missed or misread ("8" as "1"); this wider strip
# read 8 and 16 at 1080p/1440p/4K. It starts below the FPS overlay some players run.
MONEY_ROI = (0.0, 0.025, 0.2, 0.12)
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

# Level choice (小关/大关/底关): 选择/跳过 sit under whichever level is current.
LEVEL_BUTTON_ROI = (0.10, 0.75, 0.97, 0.85)

SHOP_TITLE_RE = re.compile(r"卡牌商店")
LEVEL_SELECT_RE = re.compile(r"^选择$")
NEXT_LEVEL_RE = re.compile(r"下一关")
BUY_RE = re.compile(r"购买")
NUMBER_RE = re.compile(r"^\d{1,3}$")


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


def card_center(slot: int) -> tuple[float, float]:
    row, column = divmod(slot, len(CARD_COLUMN_X))
    return CARD_COLUMN_X[column], CARD_ROW_Y[row]


def buy_button_roi(slot: int) -> tuple[float, float, float, float]:
    row, column = divmod(slot, len(CARD_COLUMN_X))
    x = CARD_COLUMN_X[column]
    top, bottom = BUY_BUTTON_Y[row]
    return x - CARD_HALF_WIDTH, top, x + CARD_HALF_WIDTH, bottom


class CityTycoonTaskMixin:
    """[lw] 主循环按 OCR 识别当前界面, 每种界面一个处理步骤."""

    BUY_BUTTON_TIMEOUT = 2.0
    PURCHASE_TIMEOUT = 3.0
    NEXT_LEVEL_TIMEOUT = 5.0
    NEXT_LEVEL_ATTEMPTS = 3
    MONEY_READ_ATTEMPTS = 5
    CONFIRM_DELAY = 1.0
    POLL_INTERVAL = 0.3
    UNKNOWN_SCENE_TIMEOUT = 60.0

    # ---------- vision ----------

    def _city_ocr(self, roi, match=None):
        return self.ocr(box=self.box_of_screen(*roi), match=match) or []

    def city_in_shop(self) -> bool:
        return bool(self._city_ocr(SHOP_TITLE_ROI, SHOP_TITLE_RE))

    def _city_money_once(self) -> int | None:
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

    def city_read_offers(self) -> list[Offer]:
        width = self.screen_width
        rows = [
            [((b.x + b.width / 2) / width, b.name) for b in self._city_ocr(roi)]
            for roi in PRICE_ROW_ROIS
        ]
        return parse_offers(rows)

    # ---------- shop ----------

    def city_buy(self, offer: Offer, money: int) -> bool:
        """Click the card, then its 购买 button; True once the money drops."""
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
            return False
        self.operate_click(buttons[0], action_name="city_buy")
        timer = self.clock.timer(timeout=self.PURCHASE_TIMEOUT)
        while not timer.expired():
            self.sleep(self.POLL_INTERVAL)
            self.next_frame()
            if not self.city_in_shop():
                return True  # Something opened over the shop; the main loop decides.
            now = self.city_read_money()
            if now is not None and now < money:
                self.log_info(f"铺满全城: 买下卡牌{offer.slot + 1}, 花费{money - now}, 剩余{now}")
                return True
        self.log_info(f"铺满全城: 卡牌{offer.slot + 1}点了购买但金币未减少, 跳过")
        return False

    def city_shop_step(self) -> bool:
        """Buy the most expensive affordable card until none fits, then press 下一关."""
        skipped: set[int] = set()
        bought = 0
        confirmed = False
        while True:
            self.next_frame()
            if not self.city_in_shop():
                return bought > 0
            money = self.city_read_money()
            if money is None:
                self.log_info("铺满全城: 读不到金币, 不再购买")
                break
            offers = self.city_read_offers()
            offer = choose_offer(offers, money, skipped)
            self.info_set("金币", money)
            if offer is None:
                if not confirmed:
                    # Leaving is irreversible: look again once before giving up the money.
                    confirmed = True
                    self.sleep(self.CONFIRM_DELAY)
                    continue
                self.log_info(
                    f"铺满全城: 金币{money}, 在售"
                    f"{[(o.slot + 1, o.price) for o in offers]}, 没有买得起的"
                )
                self.screenshot("city_tycoon_shop_done")
                break
            confirmed = False
            if self.city_buy(offer, money):
                bought += 1
                self.info_incr("已买卡牌")
            else:
                skipped.add(offer.slot)
        return self.city_next_level()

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

    # ---------- main loop ----------

    def city_tycoon_run(self):
        self.info_set("已买卡牌", 0)
        unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
        while True:
            self.next_frame()
            if self.city_in_shop():
                self.info_set("状态", "卡牌商店")
                self.city_shop_step()
                unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
                continue
            buttons = self.city_level_buttons()
            if buttons:
                self.info_set("状态", "选择关卡")
                self.city_level_step(buttons)
                unknown = self.clock.timer(timeout=self.UNKNOWN_SCENE_TIMEOUT)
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
