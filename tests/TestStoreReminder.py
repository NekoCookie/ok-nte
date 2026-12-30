"""[lw] 商店提醒: 迷迭兑换和猎人交易所到货就通知, 异境回收站有库存又买得起才通知。"""

import unittest
from unittest.mock import Mock

from ok import Box, CannotFindException

from src.config import config
from src.lw.store_reminder import (
    HUNTER_PAGE,
    MARKET_PAGE,
    RECYCLE_PAGE,
    RecycleItem,
    affordable,
    parse_number,
)
from src.tasks.daily.DailyRoutineTask import DAILY_ROUTINE_ENTRIES
from src.tasks.StoreReminderTask import StoreReminderTask

W, H = 2560, 1440
CARDS = ((656, "特级猎人攻略", 35, 12), (1063, "混沌染剂", 35, 12), (1469, "方斯x2500", 72, 9))
HUNTER_FIRST_SCREEN = (("特级猎人攻略", "50/50"), ("甲硬币x1000", "1005000/1005000"))
MARKET_FIRST_SCREEN = (("无梦果核", "10/10"), ("甲硬币x2000", "200/200"))


def text(name, cx, cy, width=120, height=30):
    return Box(int(cx - width / 2), int(cy - height / 2), width, height, name=name)


class Shop(StoreReminderTask):
    """The page as measured on the user's 2560x1440 screenshot; stock is per card."""

    frame = None
    width, height = W, H

    def __init__(self, balance="880", stocks=(0, 0, 0), prices=True, market=(), hunter=()):
        self.balance, self.stocks, self.prices = balance, stocks, prices
        self.first_screens = {
            MARKET_PAGE: (*market, *MARKET_FIRST_SCREEN),
            HUNTER_PAGE: (*hunter, *HUNTER_FIRST_SCREEN),
        }
        self.page = None
        self.info = {}
        self.log_bot_info = Mock()
        self.ensure_main = Mock()
        self.log_info = Mock()
        self.log_warning = Mock()
        self.lw_open_mall = Mock()

    def lw_open_shop_page(self, *page):
        self.page = page

    def info_set(self, key, value):
        self.info[key] = value

    def box_of_screen(self, *roi, **_kwargs):
        return roi

    def wait_until(self, condition, **_kwargs):
        return next((found for _ in range(3) if (found := condition())), None)

    def ocr(self, box=None, **_kwargs):
        if box == self.BALANCE_ROI:
            return [text(self.balance, 2306, 82)] if self.balance else []
        if box == self.CARDS_ROI and self.page in self.first_screens:
            found = []
            for i, (name, stock) in enumerate(self.first_screens[self.page]):
                found.append(text(f"本月库存：{stock}", 656 + 407 * i, 612, 230))
                found.append(text(name, 656 + 407 * i, 656, 180))
            return found
        if box == self.CARDS_ROI:
            found = []
            for (x, name, limit, _price), stock in zip(CARDS, self.stocks, strict=True):
                found.append(text(f"本月库存: {stock}/{limit}", x, 600, 230))
                found.append(text(name, x, 641, 180))
            return found
        x0, y0, x1, y1 = box  # one card's price row
        if not y0 < 706 / H < y1 or not self.prices:
            return []
        price = next(p for x, _n, _l, p in CARDS if x0 < x / W < x1)
        return [text("C", x0 * W + 90, 706, 30), text(str(price), x1 * W - 130, 706, 40)]


class TestStoreReminder(unittest.TestCase):
    def test_everything_sold_out_stays_quiet(self):
        task = Shop()
        self.assertTrue(task.do_run())
        task.log_bot_info.assert_not_called()
        task.ensure_main.assert_called_once()

    def test_affordable_stock_is_reported_with_price_and_count(self):
        task = Shop(balance="11", stocks=(35, 0, 5))
        self.assertTrue(task.do_run())
        message = task.log_bot_info.call_args.args[0]
        self.assertIn("方斯x2500: 剩 5 个, 单价 9", message)
        self.assertNotIn("特级猎人攻略", message)  # costs 12
        self.assertNotIn("混沌染剂", message)  # sold out

    def test_nothing_affordable_stays_quiet(self):
        task = Shop(balance="8", stocks=(35, 35, 72))
        self.assertTrue(task.do_run())
        task.log_bot_info.assert_not_called()

    def test_unread_price_still_reminds(self):
        task = Shop(stocks=(1, 0, 0), prices=False)
        task.do_run()
        self.assertIn("价格没认出", task.log_bot_info.call_args.args[0])

    def test_unreadable_page_fails_instead_of_staying_quiet(self):
        with self.assertRaises(CannotFindException):
            Shop(balance="").do_run()

    def test_market_restock_is_reported_per_item(self):
        task = Shop(market=(("质实骰子", "5/5"), ("三重钥匙", "20/20"), ("捏造骰子", "0/5")))
        self.assertTrue(task.do_run())
        task.log_bot_info.assert_called_once()
        message = task.log_bot_info.call_args.args[0]
        self.assertIn("质实骰子: 剩 5 个", message)
        self.assertIn("三重钥匙: 剩 20 个", message)
        self.assertNotIn("捏造骰子", message)  # sold out
        self.assertNotIn("无梦果核", message)  # always in stock, not watched

    def test_hunter_key_restock_is_reported(self):
        task = Shop(hunter=(("三重钥匙", "10/10"), ("环石", "5/5")))
        self.assertTrue(task.do_run())
        task.log_bot_info.assert_called_once()
        message = task.log_bot_info.call_args.args[0]
        self.assertIn("猎人交易所到货了", message)
        self.assertIn("三重钥匙: 剩 10 个", message)
        self.assertIn("环石: 剩 5 个", message)
        self.assertNotIn("特级猎人攻略", message)

    def test_hunter_sold_out_key_stays_quiet(self):
        task = Shop(hunter=(("三重钥匙", "0/10"),))
        task.do_run()
        task.log_bot_info.assert_not_called()

    def test_market_duplicate_name_keeps_the_one_in_stock(self):
        task = Shop(market=(("质实骰子", "5/5"), ("质实骰子", "0/5")))
        task.do_run()
        self.assertIn("质实骰子: 剩 5 个", task.log_bot_info.call_args.args[0])

    def test_one_unreadable_page_still_reports_the_other(self):
        task = Shop(balance="", market=(("捏造骰子", "3/5"),))
        with self.assertRaisesRegex(CannotFindException, "异境回收站"):
            task.do_run()
        self.assertIn("捏造骰子: 剩 3 个", task.log_bot_info.call_args.args[0])
        task.ensure_main.assert_called_once()

        task = Shop(stocks=(35, 0, 0))
        task.first_screens[MARKET_PAGE] = ()
        with self.assertRaisesRegex(CannotFindException, "迷迭兑换"):
            task.do_run()
        self.assertIn("特级猎人攻略", task.log_bot_info.call_args.args[0])

    def test_boundaries(self):
        item = RecycleItem("a", 1, 9)
        self.assertEqual(affordable([item], 9), [item])
        self.assertEqual(affordable([item], 8), [])
        self.assertEqual(parse_number(["C", "1,200"]), 1200)
        self.assertIsNone(parse_number(["C"]))

    def test_registered_in_the_routine(self):
        self.assertIn(StoreReminderTask, [e.task_class for e in DAILY_ROUTINE_ENTRIES])
        self.assertIn(
            ["src.tasks.StoreReminderTask", "StoreReminderTask"],
            [list(item) for item in config["onetime_tasks"]],
        )


class TestOpenShopPage(unittest.TestCase):
    def test_sidebar_is_scrolled_until_the_entry_shows(self):
        task = object.__new__(StoreReminderTask)
        entry, tab = object(), object()
        shown = {"scrolls": 0, "clicked": False}

        def find(roi, _pattern):
            if roi == task.SIDEBAR_ROI:
                return entry if shown["scrolls"] >= 2 else None
            if roi == task.TABS_ROI:
                return tab if shown["clicked"] else None
            return object()

        def scroll(*_args):
            shown["scrolls"] += 1

        def click(target, **_kwargs):
            shown["clicked"] = shown["clicked"] or target is entry

        def wait_until(condition, pre_action=None, **_kwargs):
            if pre_action:
                pre_action()
            return condition()

        task._lw_find_text = find
        task.scroll_relative = scroll
        task.operate = lambda action, **_kwargs: action()
        task.operate_click = Mock(side_effect=click)
        task.wait_until = wait_until
        task.sleep = Mock()
        task.calculate_color_percentage = Mock(return_value=0.6)
        task.lw_open_shop_page(*RECYCLE_PAGE)
        self.assertEqual(shown["scrolls"], 2)
        self.assertEqual([c.args[0] for c in task.operate_click.call_args_list], [entry, tab])

    def test_hunter_page_has_no_tab_to_click(self):
        task = object.__new__(StoreReminderTask)
        entry = object()
        task._lw_find_text = lambda roi, _pattern: None if roi == task.TABS_ROI else entry
        task.operate_click = Mock()
        task.wait_until = lambda condition, **_kwargs: condition()
        task.lw_open_shop_page(*HUNTER_PAGE)
        task.operate_click.assert_called_once()
        self.assertIs(task.operate_click.call_args.args[0], entry)


if __name__ == "__main__":
    unittest.main()
