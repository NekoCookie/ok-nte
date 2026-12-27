"""[lw] 商店提醒 (用户 2026-12-28): 异境回收站里还有买得起的东西时发通知, 只看不买。

路线: ESC -> 商城 -> 左侧栏往下滑 -> 玩法商店 -> 异境回收站。
有库存且单价不超过右上角余额的商品, 有一件就提醒; 全部售罄或都买不起则不打扰。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ok import CannotFindException

STOCK_RE = re.compile(r"库存[:：]?(\d+)/(\d+)")
MALL_RE = re.compile(r"^商城$")
SIDEBAR_RE = re.compile(r"玩法商店")
TAB_RE = re.compile(r"回收站")
# 商品名、价格条相对"本月库存"文字中心的位置
NAME_DY = (0.013, 0.045)
PRICE_DY = (0.053, 0.096)
CARD_HALF_W = 0.070


@dataclass(frozen=True)
class RecycleItem:
    name: str
    stock: int
    price: int | None  # None: 没读出来


def _text(box) -> str:
    return re.sub(r"\s+", "", getattr(box, "name", "") or "")


def parse_number(texts: list[str]) -> int | None:
    """一条文字里的数字; 图标偶尔被认成字母, 取最后一个纯数字。"""
    numbers = [t.replace(",", "") for t in texts]
    return next((int(t) for t in reversed(numbers) if t.isdigit()), None)


def affordable(items: list[RecycleItem], balance: int) -> list[RecycleItem]:
    """有库存又买得起的; 价格没读出来的也算上, 宁可多提醒一次。"""
    return [i for i in items if i.stock > 0 and (i.price is None or i.price <= balance)]


def reminder_text(items: list[RecycleItem], balance: int) -> str:
    lines = [
        f"• {i.name}: 剩 {i.stock} 个, " + ("价格没认出" if i.price is None else f"单价 {i.price}")
        for i in items
    ]
    return f"商店提醒: 异境回收站还有东西可买, 现有 {balance}\n" + "\n".join(lines)


class StoreReminderMixin:
    SIDEBAR_ROI = (0.02, 0.13, 0.16, 0.875)
    SIDEBAR_SCROLL_POS = (0.09, 0.55)
    SIDEBAR_SCROLL_STEP = -5
    SIDEBAR_MAX_SCROLLS = 6
    TITLE_ROI = (0.05, 0.03, 0.15, 0.09)
    TABS_ROI = (0.18, 0.13, 0.98, 0.19)
    # 只量文字框内的底色: 选中 0.13~0.29 (其余是字), 没选中为 0 (截图实测)。
    TAB_SELECTED_COLOR = {"r": (200, 255), "g": (0, 140), "b": (100, 200)}
    TAB_SELECTED_THRESHOLD = 0.05
    BALANCE_ROI = (0.862, 0.035, 0.918, 0.080)
    CARDS_ROI = (0.18, 0.20, 0.98, 0.88)

    def do_run(self) -> bool:
        self.lw_open_recycle_shop()
        read = self.lw_wait_recycle_page()
        if read is None:
            from src.lw.hunter_treasure import save_diag_frame

            shot = save_diag_frame(self.frame, "store_reminder_unread")
            raise CannotFindException(f"异境回收站的余额或商品没读出来, 现场图: {shot}")
        balance, items = read
        self.info_set("现有", balance)
        self.info_set("商品", ", ".join(f"{i.name} 剩{i.stock} 单价{i.price}" for i in items))
        available = affordable(items, balance)
        if available:
            self.info_set("提醒", "、".join(i.name for i in available))
            self.log_bot_info(reminder_text(available, balance))
        else:
            self.info_set("提醒", "没有可买的")
        self.ensure_main()
        return True

    def _lw_find_text(self, roi, pattern):
        boxes = self.ocr(box=self.box_of_screen(*roi)) or []
        return next((b for b in boxes if pattern.search(_text(b))), None)

    def lw_open_recycle_shop(self) -> None:
        def open_mall():
            self.openESCpanel()
            if not self.lw_click_phone_menu("商城"):
                return None
            return self.wait_until(
                lambda: self._lw_find_text(self.TITLE_ROI, MALL_RE), time_out=8, settle_time=0.5
            )

        if not self.retry_on_action(open_mall, self.ensure_main):
            raise CannotFindException("没能从 ESC 菜单打开商城")

        for _ in range(self.SIDEBAR_MAX_SCROLLS + 1):
            if entry := self._lw_find_text(self.SIDEBAR_ROI, SIDEBAR_RE):
                self.operate_click(entry, after_sleep=1)
                if self.wait_until(self._lw_find_recycle_tab, time_out=3):
                    break
            x, y = self.SIDEBAR_SCROLL_POS
            self.operate(
                lambda: self.scroll_relative(x, y, self.SIDEBAR_SCROLL_STEP),
                block=True,
                restore_cursor=False,
            )
            self.sleep(0.6)
        else:
            raise CannotFindException("商城左侧栏里没找到玩法商店")

        if not self.wait_until(
            self._lw_recycle_tab_selected,
            pre_action=self._lw_click_recycle_tab,
            time_out=10,
            settle_time=0.5,
        ):
            raise CannotFindException("没能切到异境回收站")

    def _lw_find_recycle_tab(self):
        return self._lw_find_text(self.TABS_ROI, TAB_RE)

    def _lw_click_recycle_tab(self) -> None:
        if tab := self._lw_find_recycle_tab():
            self.operate_click(tab, action_name="recycle_tab", interval=2)

    def _lw_recycle_tab_selected(self) -> bool:
        """选中的页签底色是粉色, 没选中是黑色。"""
        tab = self._lw_find_recycle_tab()
        return bool(tab) and (
            self.calculate_color_percentage(self.TAB_SELECTED_COLOR, tab)
            >= self.TAB_SELECTED_THRESHOLD
        )

    def lw_wait_recycle_page(self) -> tuple[int, list[RecycleItem]] | None:
        """连续两次读到一样才算, 避开切页动画。"""
        last = None

        def read():
            nonlocal last
            previous, last = last, self.lw_read_recycle_page()
            return last if last is not None and last == previous else None

        return self.wait_until(read, time_out=10) or None

    def lw_read_recycle_page(self) -> tuple[int, list[RecycleItem]] | None:
        balance = parse_number(
            [_text(b) for b in self.ocr(box=self.box_of_screen(*self.BALANCE_ROI)) or []]
        )
        texts = self.ocr(box=self.box_of_screen(*self.CARDS_ROI)) or []
        cards = [(b, m) for b in texts if (m := STOCK_RE.search(_text(b)))]
        if balance is None or not cards:
            return None
        return balance, [
            self._lw_read_card(texts, box, int(match.group(1)))
            for box, match in sorted(cards, key=lambda c: (round(c[0].y / self.height, 1), c[0].x))
        ]

    def _lw_read_card(self, texts, stock_box, stock: int) -> RecycleItem:
        x = (stock_box.x + stock_box.width / 2) / self.width
        y = (stock_box.y + stock_box.height / 2) / self.height

        def below(box, dy):
            cx = (box.x + box.width / 2) / self.width
            cy = (box.y + box.height / 2) / self.height
            return abs(cx - x) <= CARD_HALF_W and y + dy[0] <= cy <= y + dy[1]

        name = next((_text(b) for b in texts if below(b, NAME_DY)), "没认出名字的商品")
        price = None
        if stock > 0:
            # 整页识别会漏掉单个数字的价格, 所以每张卡的价格条单独读。
            row = self.box_of_screen(
                x - CARD_HALF_W, y + PRICE_DY[0], x + CARD_HALF_W, y + PRICE_DY[1]
            )
            found = sorted(self.ocr(box=row) or [], key=lambda b: b.x)
            price = parse_number([_text(b) for b in found])
        return RecycleItem(name, stock, price)
