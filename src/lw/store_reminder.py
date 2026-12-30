"""[lw] 商店提醒: 商城里有值得买的东西时发通知, 只看不买。

ESC -> 商城, 依次看三页, 一页出错不影响其他页:
1. 集市兑换 -> 迷迭兑换 (用户 2026-12-31): 骰子和钥匙到货就提醒, 不管买不买得起。
   售罄的排在列表最后, 到货后排到最前面, 所以只看第一屏, 不下滑。
2. 猎人交易所 (用户 2026-12-31): 钥匙、环石到货就提醒, 同样只看第一屏。这页没有页签。
3. 玩法商店 -> 异境回收站 (用户 2026-12-28): 有库存且单价不超过右上角余额的商品,
   有一件就提醒; 全部售罄或都买不起则不打扰。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import partial

from ok import CannotFindException

STOCK_RE = re.compile(r"库存[:：]?(\d+)/(\d+)")
MALL_RE = re.compile(r"^商城$")
RECYCLE_PAGE = ("玩法商店", "异境回收站", re.compile(r"回收站"))
MARKET_PAGE = ("集市兑换", "迷迭兑换", re.compile(r"迷.兑换"))
HUNTER_PAGE = ("猎人交易所", "猎人交易所", None)
# 页面 -> 名称里含这些字的商品到货就提醒
WATCHED_GOODS = {
    MARKET_PAGE: ("质实骰子", "捏造骰子", "三重钥匙"),
    HUNTER_PAGE: ("钥匙", "环石"),
}
# 猎人交易所顶部横幅的大字, 用来确认已经切到这页
HUNTER_BANNER_RE = re.compile(r"TYCOON|LEVEL", re.IGNORECASE)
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
    HUNTER_BANNER_ROI = (0.31, 0.14, 0.55, 0.23)
    BALANCE_ROI = (0.862, 0.035, 0.918, 0.080)
    CARDS_ROI = (0.18, 0.20, 0.98, 0.88)

    def do_run(self) -> bool:
        self.lw_open_mall()
        errors = []
        checks = [partial(self.lw_check_restock, *item) for item in WATCHED_GOODS.items()]
        for check in (*checks, self.lw_check_recycle):
            try:
                check()
            except CannotFindException as error:
                self.log_warning(f"商店提醒: {error}")
                errors.append(str(error))
        self.ensure_main()
        if errors:
            raise CannotFindException("; ".join(errors))
        return True

    def lw_check_restock(self, page: tuple, goods: tuple[str, ...]) -> None:
        self.lw_open_shop_page(*page)
        page_name = page[1]
        stocks = self.lw_wait_page(self.lw_read_first_screen, page_name)
        self.log_info(f"{page_name}第一屏: {stocks}")
        restocked = {n: s for n, s in stocks.items() if s > 0 and any(g in n for g in goods)}
        self.info_set(page_name, "、".join(restocked) or "没到货")
        if restocked:
            lines = [f"• {name}: 剩 {stock} 个" for name, stock in restocked.items()]
            self.log_bot_info(f"商店提醒: {page_name}到货了\n" + "\n".join(lines))

    def lw_check_recycle(self) -> None:
        self.lw_open_shop_page(*RECYCLE_PAGE)
        balance, items = self.lw_wait_page(self.lw_read_recycle_page, RECYCLE_PAGE[1])
        self.info_set("现有", balance)
        self.info_set("商品", ", ".join(f"{i.name} 剩{i.stock} 单价{i.price}" for i in items))
        available = affordable(items, balance)
        if available:
            self.info_set("提醒", "、".join(i.name for i in available))
            self.log_bot_info(reminder_text(available, balance))
        else:
            self.info_set("提醒", "没有可买的")

    def _lw_find_text(self, roi, pattern):
        boxes = self.ocr(box=self.box_of_screen(*roi)) or []
        return next((b for b in boxes if pattern.search(_text(b))), None)

    def lw_open_mall(self) -> None:
        def open_mall():
            self.openESCpanel()
            if not self.lw_click_phone_menu("商城"):
                return None
            return self.wait_until(
                lambda: self._lw_find_text(self.TITLE_ROI, MALL_RE), time_out=8, settle_time=0.5
            )

        if not self.retry_on_action(open_mall, self.ensure_main):
            raise CannotFindException("没能从 ESC 菜单打开商城")

    def lw_open_shop_page(self, sidebar: str, page_name: str, tab_re: re.Pattern | None) -> None:
        """商城里点左侧栏的分类, 再点上方页签 (tab_re 为 None: 这页没有页签)。"""

        def opened():
            if tab_re is None:
                return self._lw_find_text(self.HUNTER_BANNER_ROI, HUNTER_BANNER_RE)
            return self._lw_find_text(self.TABS_ROI, tab_re)

        for _ in range(self.SIDEBAR_MAX_SCROLLS + 1):
            if entry := self._lw_find_text(self.SIDEBAR_ROI, re.compile(sidebar)):
                self.operate_click(entry, after_sleep=1)
                if self.wait_until(opened, time_out=3):
                    break
            x, y = self.SIDEBAR_SCROLL_POS
            self.operate(
                lambda: self.scroll_relative(x, y, self.SIDEBAR_SCROLL_STEP),
                block=True,
                restore_cursor=False,
            )
            self.sleep(0.6)
        else:
            raise CannotFindException(f"商城左侧栏里没找到{sidebar}")

        if tab_re is not None and not self.wait_until(
            lambda: self._lw_tab_selected(tab_re),
            pre_action=lambda: self._lw_click_tab(tab_re),
            time_out=10,
            settle_time=0.5,
        ):
            raise CannotFindException(f"没能切到{page_name}")

    def _lw_click_tab(self, tab_re: re.Pattern) -> None:
        if tab := self._lw_find_text(self.TABS_ROI, tab_re):
            self.operate_click(tab, action_name=f"shop_tab_{tab_re.pattern}", interval=2)

    def _lw_tab_selected(self, tab_re: re.Pattern) -> bool:
        """选中的页签底色是粉色, 没选中是黑色。"""
        tab = self._lw_find_text(self.TABS_ROI, tab_re)
        return bool(tab) and (
            self.calculate_color_percentage(self.TAB_SELECTED_COLOR, tab)
            >= self.TAB_SELECTED_THRESHOLD
        )

    def lw_wait_page(self, read_page, page_name: str):
        """连续两次读到一样才算, 避开切页动画; 一直读不出来就存现场图并报错。"""
        last = None

        def read():
            nonlocal last
            previous, last = last, read_page()
            return last if last is not None and last == previous else None

        result = self.wait_until(read, time_out=10)
        if not result:
            from src.lw.hunter_treasure import save_diag_frame

            shot = save_diag_frame(self.frame, "store_reminder_unread")
            raise CannotFindException(f"{page_name}的余额或商品没读出来, 现场图: {shot}")
        return result

    def _lw_read_stock_cards(self) -> tuple[list, list]:
        """商品区的全部文字, 以及其中每张卡的"库存 x/y"文字 (按行、列排好) 和库存数。"""
        texts = self.ocr(box=self.box_of_screen(*self.CARDS_ROI)) or []
        cards = [(b, int(m.group(1))) for b in texts if (m := STOCK_RE.search(_text(b)))]
        return texts, sorted(cards, key=lambda c: (round(c[0].y / self.height, 1), c[0].x))

    def lw_read_first_screen(self) -> dict[str, int] | None:
        """第一屏的 {商品名: 库存}, 同名的取库存多的; 一件商品都没读到返回 None。"""
        texts, cards = self._lw_read_stock_cards()
        stocks: dict[str, int] = {}
        for box, stock in cards:
            name = self._lw_card_name(texts, box)
            stocks[name] = max(stock, stocks.get(name, 0))
        return stocks or None

    def lw_read_recycle_page(self) -> tuple[int, list[RecycleItem]] | None:
        balance = parse_number(
            [_text(b) for b in self.ocr(box=self.box_of_screen(*self.BALANCE_ROI)) or []]
        )
        texts, cards = self._lw_read_stock_cards()
        if balance is None or not cards:
            return None
        return balance, [self._lw_read_card(texts, box, stock) for box, stock in cards]

    def _lw_card_name(self, texts, stock_box) -> str:
        x, y = self._lw_center(stock_box)
        for box in texts:
            cx, cy = self._lw_center(box)
            if abs(cx - x) <= CARD_HALF_W and y + NAME_DY[0] <= cy <= y + NAME_DY[1]:
                return _text(box)
        return "没认出名字的商品"

    def _lw_center(self, box) -> tuple[float, float]:
        return (box.x + box.width / 2) / self.width, (box.y + box.height / 2) / self.height

    def _lw_read_card(self, texts, stock_box, stock: int) -> RecycleItem:
        x, y = self._lw_center(stock_box)
        price = None
        if stock > 0:
            # 整页识别会漏掉单个数字的价格, 所以每张卡的价格条单独读。
            row = self.box_of_screen(
                x - CARD_HALF_W, y + PRICE_DY[0], x + CARD_HALF_W, y + PRICE_DY[1]
            )
            found = sorted(self.ocr(box=row) or [], key=lambda b: b.x)
            price = parse_number([_text(b) for b in found])
        return RecycleItem(self._lw_card_name(texts, stock_box), stock, price)
