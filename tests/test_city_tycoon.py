"""[lw] 铺满全城: 卡牌商店价格解析, 按价格从高到低购买, 买不起后点下一关."""

import unittest
from unittest.mock import MagicMock

from ok import Box

from src.lw import city_tycoon as ct
from src.lw.city_tycoon import CityTycoonTaskMixin, Offer, choose_offer, parse_offers

W, H = 2560, 1440


class TestParsing(unittest.TestCase):
    def test_prices_map_to_slots(self):
        # Price text centers measured on a 2560x1440 shop screenshot; bottom row has 2 empties.
        rows = [
            [(965 / W, "5"), (1225 / W, "5"), (1487 / W, "4"), (1745 / W, "8")],
            [(904 / W, "0"), (962 / W, "9"), (1482 / W, "4")],
        ]
        self.assertEqual(
            parse_offers(rows),
            [Offer(0, 5), Offer(1, 5), Offer(2, 4), Offer(3, 8), Offer(4, 9), Offer(6, 4)],
        )

    def test_text_outside_columns_and_words_are_ignored(self):
        self.assertEqual(parse_offers([[(0.22, "10"), (0.80, "3"), (0.38, "购买")], []]), [])

    def test_choose_most_expensive_affordable(self):
        offers = [Offer(0, 5), Offer(3, 8), Offer(4, 9), Offer(6, 4)]
        self.assertEqual(choose_offer(offers, 16), Offer(4, 9))
        self.assertEqual(choose_offer(offers, 7), Offer(0, 5))
        self.assertEqual(choose_offer(offers, 16, skipped={4}), Offer(3, 8))
        self.assertIsNone(choose_offer(offers, 3))

    def test_ties_go_to_earlier_slot(self):
        self.assertEqual(choose_offer([Offer(2, 5), Offer(1, 5)], 5), Offer(1, 5))


class _FakeShop(CityTycoonTaskMixin):
    """Shop state: money and slot prices; clicking a card then 购买 pays for it."""

    def __init__(self, money, prices, broken=(), glitches=()):
        self.money = money
        # Money texts shown before the real amount, as while the counter animates.
        self.glitches = list(glitches)
        self.prices = dict(prices)
        self.broken = set(broken)
        self.in_shop = True
        self.selected = None
        self.bought = []
        self.next_clicks = 0
        self.screen_width = W
        self.info = {}
        self.sleep = self.next_frame = self.log_info = self.screenshot = MagicMock()
        self.clock = MagicMock()
        self.clock.timer.side_effect = lambda timeout: _Ticks(3)

    def info_set(self, key, value):
        self.info[key] = value

    def info_incr(self, key, inc=1):
        self.info[key] = self.info.get(key, 0) + inc

    def box_of_screen(self, *roi):
        return roi

    def ocr(self, box, match=None):
        if box == ct.SHOP_TITLE_ROI:
            return [Box(0, 0, 1, 1, name="卡牌商店")] if self.in_shop else []
        if box == ct.MONEY_ROI:
            text = self.glitches.pop(0) if self.glitches else str(self.money)
            return [Box(180, 70, 40, 40, name=text)]
        if box == ct.NEXT_LEVEL_ROI:
            return [Box(2230, 1290, 100, 50, name="下一关")]
        if box in ct.PRICE_ROW_ROIS:
            row = ct.PRICE_ROW_ROIS.index(box)
            result = []
            for slot, price in self.prices.items():
                if slot // 4 == row:
                    x, _ = ct.card_center(slot)
                    result.append(Box(round((x + 0.012) * W) - 10, 0, 20, 30, name=str(price)))
            return result
        if self.selected is not None and box == ct.buy_button_roi(self.selected):
            return [Box(0, 0, 1, 1, name="购买")]
        return []

    def operate_click(self, x, y=-1, action_name=None, **_kwargs):
        if action_name == "city_card":
            self.selected = next(s for s in self.prices if ct.card_center(s) == (x, y))
        elif action_name == "city_buy" and self.selected not in self.broken:
            self.money -= self.prices.pop(self.selected)
            self.bought.append(self.selected)
        elif action_name == "city_next_level":
            self.next_clicks += 1
            self.in_shop = False


class _Ticks:
    """Timer that expires after n checks."""

    def __init__(self, n):
        self.n = n

    def expired(self):
        self.n -= 1
        return self.n < 0


class TestShopStep(unittest.TestCase):
    def test_buys_expensive_first_then_next_level(self):
        shop = _FakeShop(16, {0: 5, 1: 5, 2: 4, 3: 8, 4: 9, 6: 4})
        self.assertTrue(shop.city_shop_step())
        # 16 -> 9 (7 left) -> 5 (2 left) -> nothing fits.
        self.assertEqual(shop.bought, [4, 0])
        self.assertEqual(shop.money, 2)
        self.assertEqual(shop.next_clicks, 1)
        self.assertEqual(shop.info["已买卡牌"], 2)

    def test_card_that_cannot_be_bought_is_skipped(self):
        shop = _FakeShop(10, {4: 9, 2: 4}, broken={4})
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [2])
        self.assertEqual(shop.next_clicks, 1)

    def test_money_misread_on_one_frame_is_not_trusted(self):
        shop = _FakeShop(8, {0: 5, 2: 4}, glitches=["1", "1"])
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [0])
        self.assertEqual(shop.next_clicks, 1)

    def test_no_money_goes_straight_to_next_level(self):
        shop = _FakeShop(3, {0: 5})
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [])
        self.assertEqual(shop.next_clicks, 1)


if __name__ == "__main__":
    unittest.main()


class _FakeLevel(_FakeShop):
    def __init__(self):
        super().__init__(8, {})
        self.in_shop = False
        self.level_shown = True
        self.clicked = []

    def ocr(self, box, match=None):
        if box == ct.LEVEL_BUTTON_ROI:
            return [Box(310, 1110, 280, 80, name="选择")] if self.level_shown else []
        return super().ocr(box, match)

    def operate_click(self, x, y=-1, action_name=None, **_kwargs):
        self.clicked.append(action_name)
        if action_name == "city_level_select":
            self.level_shown = False


class TestLevelStep(unittest.TestCase):
    def test_select_pressed_until_screen_changes(self):
        task = _FakeLevel()
        self.assertTrue(task.city_level_step(task.city_level_buttons()))
        self.assertEqual(task.clicked, ["city_level_select"])
        self.assertIsNotNone(ct.LEVEL_SELECT_RE.match("选择"))
        self.assertIsNone(ct.LEVEL_SELECT_RE.match("选择关卡"))
