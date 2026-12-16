"""[lw] 铺满全城: 卡牌商店价格解析, 按价格从高到低购买, 买不起后点下一关."""

import unittest
from unittest.mock import MagicMock

import cv2
import numpy as np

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

    def test_card_kinds_from_face_texts(self):
        texts = [
            (0.367, 0.457, "烘焙工坊"), (0.367, 0.30, "sale"), (0.571, 0.457, "购买"),
            (0.469, 0.42, "120"), (0.571, 0.68, "TYCOON'S"), (0.5, 0.49, "策略槽位不足"),
        ]
        kinds = ct.classify_cards(texts)
        self.assertEqual(kinds[0], ct.BUILDING)
        self.assertEqual(kinds[1], ct.STRATEGY)
        self.assertEqual(kinds[2], ct.STRATEGY)
        self.assertEqual(kinds[6], ct.PACK)

    def test_text_outside_columns_and_words_are_ignored(self):
        self.assertEqual(parse_offers([[(0.22, "10"), (0.80, "3"), (0.38, "购买")], []]), [])

    def test_money_digits_crop_is_recognised_alone(self):
        frame = np.zeros((1440, 2560, 3), np.uint8)
        seen = []

        def recognise(crop):
            seen.append(crop.shape)
            return "4", 0.99
        self.assertEqual(ct.read_money_digits(frame, recognise), 4)
        self.assertEqual(seen, [(108, 153, 3)])  # the digits right of the coin, not the coin

    def test_money_digits_rejects_unsure_or_non_numbers(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        self.assertIsNone(ct.read_money_digits(frame, lambda crop: ("4", 0.5)))
        self.assertIsNone(ct.read_money_digits(frame, lambda crop: ("D", 0.99)))
        self.assertIsNone(ct.read_money_digits(frame, lambda crop: ("", 0.0)))
        self.assertIsNone(ct.read_money_digits(None, lambda crop: ("4", 0.99)))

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

    # Shop layout seen in game: 1-2 buildings, 3-5 strategy cards, 7 a card pack.
    FACES = {0: "烘焙工坊", 1: "便利快餐", 6: "TYCOON'S DECK"}

    def __init__(self, money, prices, broken=(), glitches=(), slots_full=False):
        self.money = money
        # Money texts shown before the real amount, as while the counter animates.
        self.glitches = list(glitches)
        self.prices = dict(prices)
        self.broken = set(broken)
        self.slots_full = slots_full
        self.toast_reads = 0
        self.in_shop = True
        self.selected = None
        self.bought = []
        self.next_clicks = 0
        self.screen_width, self.screen_height = W, H
        self.state = {}
        self._city_state = lambda: self.state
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
        if box == ct.CARD_AREA_ROI:
            result = []
            for slot, text in self.FACES.items():
                x, y = ct.card_center(slot)
                result.append(Box(round(x * W) - 50, round((y + 0.07) * H), 100, 30, name=text))
            return result
        if box == ct.SLOT_FULL_ROI:
            if self.toast_reads:
                self.toast_reads -= 1
                return [Box(1160, 690, 250, 60, name="策略槽位不足")]
            return []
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
        elif action_name == "city_buy" and self.slots_full and self.selected not in self.FACES:
            self.toast_reads = 2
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
        shop = _FakeShop(10, {0: 9, 2: 4}, broken={0})
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [2])

    def test_card_pack_only_with_money_nothing_else_fits(self):
        # Cards first even when the pack is cheaper; the pack only gets what is left.
        shop = _FakeShop(10, {6: 4, 1: 5, 0: 8})
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [0])  # 10 -> 2: neither the building nor the pack fits
        shop = _FakeShop(10, {6: 4, 1: 5})
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [1, 6])  # 10 -> 5 -> 1
        self.assertEqual(shop.next_clicks, 1)

    def test_pack_after_strategy_slots_are_full(self):
        shop = _FakeShop(9, {6: 4, 3: 7}, slots_full=True)
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [6])
        self.assertEqual(shop.money, 5)

    def test_slot_full_toast_stops_all_strategy_cards(self):
        # 3-5 are strategy cards; the toast on the first means the rest cannot fit either.
        shop = _FakeShop(20, {4: 10, 3: 7, 2: 6, 1: 5}, slots_full=True)
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [1])
        self.assertEqual(shop.money, 15)

    def test_strategy_card_without_money_drop_counts_as_full(self):
        shop = _FakeShop(20, {4: 10, 3: 7, 1: 5}, broken={4})
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [1])
        self.assertEqual(shop.next_clicks, 1)

    def test_money_misread_on_one_frame_is_not_trusted(self):
        shop = _FakeShop(8, {0: 5, 1: 4}, glitches=["1", "1"])
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [0])
        self.assertEqual(shop.next_clicks, 1)

    def test_no_money_goes_straight_to_next_level(self):
        shop = _FakeShop(3, {0: 5})
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [])
        self.assertEqual(shop.next_clicks, 1)

    def test_money_hidden_after_a_purchase_is_waited_for(self):
        shop = _FakeShop(11, {0: 5, 1: 5})
        buy = shop.operate_click

        def hide_money_after_buy(x, y=-1, action_name=None, **kwargs):
            buy(x, y, action_name=action_name, **kwargs)
            if action_name == "city_buy":
                shop.glitches = ["云"] * 30
        shop.operate_click = hide_money_after_buy
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.bought, [0, 1])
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


class TestPlayButton(unittest.TestCase):
    def frame_with(self, template):
        frame = np.full((1440, 2560, 3), 120, np.uint8)
        h, w = template.shape[:2]
        frame[915:915 + h, 2040:2040 + w] = template
        return frame

    def find(self, frame):
        x1, y1, x2, y2 = ct.PLAY_SEARCH_ROI
        return ct.find_play_button(frame, (int(x1 * 2560), int(y1 * 1440), int(x2 * 2560), int(y2 * 1440)))[0]

    def test_pink_button_found_where_it_is(self):
        template = cv2.imread(ct.PLAY_TEMPLATE)
        box = self.find(self.frame_with(template))
        self.assertIsNotNone(box)
        self.assertEqual((box.x, box.y), (2040, 915))

    def test_button_under_the_mouse_is_found(self):
        box = self.find(self.frame_with(cv2.imread(ct.PLAY_HOVER_TEMPLATE)))
        self.assertIsNotNone(box)
        self.assertEqual((box.x, box.y), (2040, 915))

    def test_greyed_button_is_not_clickable(self):
        grey = cv2.cvtColor(cv2.cvtColor(cv2.imread(ct.PLAY_TEMPLATE), cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        self.assertIsNone(self.find(self.frame_with(grey)))


class _FakeBoard(_FakeShop):
    def __init__(self, hand, played, ignored_settles=0, trickle=(), badge=True):
        super().__init__(8, {})
        self.in_shop = False
        self.hand = hand
        self.played = played  # hand size after 一键出牌
        self.trickle = []  # hand sizes read while the played cards leave one by one
        self.pending_trickle = list(trickle)
        self.ignored_settles = ignored_settles  # 结算 clicks made while the cards are still landing
        self.settles = 3
        self.badge = badge
        self.hand_at_settle = []
        self.clicked = []

    def ocr(self, box, match=None):
        if box == ct.HAND_ROI:
            if self.trickle:
                self.hand = self.trickle.pop(0)
            return [Box(900 + 230 * i, 1340, 100, 30, name="便利快餐") for i in range(self.hand)]
        if box == ct.SETTLE_ROI:
            return [Box(2260, 1140, 100, 60, name="结算")]
        if box == ct.SETTLE_BADGE_ROI:
            return [Box(2440, 1100, 30, 30, name=str(self.settles))] if self.badge else []
        return super().ocr(box, match)

    def operate_click(self, x, y=-1, action_name=None, **_kwargs):
        self.clicked.append(action_name)
        if action_name == "city_play_all":
            if self.pending_trickle:
                self.trickle, self.pending_trickle = self.pending_trickle, []
            else:
                self.hand = self.played
        elif action_name == "city_settle":
            self.hand_at_settle.append(self.hand)
            if self.ignored_settles:
                self.ignored_settles -= 1
            else:
                self.settles -= 1


class TestBoardStep(unittest.TestCase):
    BUTTON = Box(2040, 915, 445, 87, name="一键出牌")

    def test_settles_once_the_hand_shrinks(self):
        board = _FakeBoard(hand=5, played=2)
        self.assertTrue(board.city_board_step(self.BUTTON))
        self.assertEqual(board.clicked, ["city_play_all", "city_settle"])
        self.assertEqual(board.info["结算次数"], 1)

    def test_no_settle_when_nothing_was_played(self):
        board = _FakeBoard(hand=5, played=5)
        self.assertFalse(board.city_board_step(self.BUTTON))
        self.assertEqual(board.clicked, ["city_play_all"])

    def test_no_click_before_the_cards_are_dealt(self):
        board = _FakeBoard(hand=0, played=0)
        self.assertFalse(board.city_board_step(self.BUTTON))
        self.assertEqual(board.clicked, [])

    def test_ignored_settle_is_clicked_again(self):
        board = _FakeBoard(hand=5, played=0, ignored_settles=1)
        self.assertTrue(board.city_board_step(self.BUTTON))
        self.assertEqual(board.clicked, ["city_play_all", "city_settle", "city_settle"])
        self.assertEqual(board.settles, 2)
        self.assertEqual(board.info["结算次数"], 1)

    def test_waits_for_the_last_card_to_leave(self):
        board = _FakeBoard(hand=5, played=0, trickle=[4, 4, 2, 0])
        self.assertTrue(board.city_board_step(self.BUTTON))
        self.assertEqual(board.hand_at_settle, [0])
        self.assertEqual(board.settles, 2)

    def test_unreadable_badge_is_clicked_only_once(self):
        board = _FakeBoard(hand=5, played=0, ignored_settles=99, badge=False)
        self.assertFalse(board.city_board_step(self.BUTTON))
        self.assertEqual(board.clicked.count("city_settle"), 1)

    def test_settle_gives_up_after_attempts(self):
        board = _FakeBoard(hand=5, played=0, ignored_settles=99)
        self.assertFalse(board.city_board_step(self.BUTTON))
        self.assertEqual(board.clicked.count("city_settle"), CityTycoonTaskMixin.SETTLE_ATTEMPTS)


class _FakePick(_FakeShop):
    NAMES = {0.381: "超级建筑卡包-消费", 0.499: "超级建筑卡包-自然", 0.616: "超级建筑卡包-娱乐"}

    def __init__(self, needed=1, ignored_confirms=0):
        super().__init__(8, {})
        self.in_shop = False
        self.picked = []
        self.needed = needed
        self.ignored_confirms = ignored_confirms
        self.shown = True
        self.clicked = []

    def ocr(self, box, match=None):
        if box == ct.PICK_COUNTER_ROI:
            text = f"已选{len(self.picked)}/{self.needed}"
            return [Box(2160, 1190, 160, 60, name=text)] if self.shown else []
        if box == ct.PICK_NAME_ROI:
            return [Box(round(x * W) - 130, 805, 260, 30, name=n) for x, n in self.NAMES.items()]
        return super().ocr(box, match)

    def operate_click(self, x, y=-1, action_name=None, **_kwargs):
        self.clicked.append(action_name)
        if action_name == "city_pick_card":
            self.assertion_y = y
            name = min(self.NAMES.items(), key=lambda item: abs(item[0] - x))[1]
            if name not in self.picked and len(self.picked) < self.needed:
                self.picked.append(name)
        elif action_name == "city_pick_confirm":
            if self.ignored_confirms:
                self.ignored_confirms -= 1
            elif len(self.picked) == self.needed:
                self.shown = False


class TestPickStep(unittest.TestCase):
    def test_middle_card_then_confirm(self):
        pick = _FakePick()
        self.assertTrue(pick.city_pick_step(pick.city_pick_counter()))
        self.assertEqual(pick.picked, ["超级建筑卡包-自然"])
        self.assertEqual(pick.clicked, ["city_pick_card", "city_pick_confirm"])
        self.assertEqual(pick.assertion_y, ct.PICK_CARD_Y)
        self.assertEqual(pick.info["选牌次数"], 1)

    def test_picks_from_the_middle_outwards(self):
        pick = _FakePick(needed=2)
        self.assertTrue(pick.city_pick_step(pick.city_pick_counter()))
        self.assertEqual(pick.picked, ["超级建筑卡包-自然", "超级建筑卡包-娱乐"])

    def test_ignored_confirm_is_retried(self):
        pick = _FakePick(ignored_confirms=1)
        self.assertTrue(pick.city_pick_step(pick.city_pick_counter()))
        self.assertEqual(pick.clicked.count("city_pick_confirm"), 2)

    def test_not_shown_elsewhere(self):
        pick = _FakePick()
        pick.shown = False
        self.assertIsNone(pick.city_pick_counter())


class _FakeIdleBoard(_FakeBoard):
    """Cards played, 结算 missed: 一键出牌 greyed, hand empty, 结算 still there."""

    def __init__(self):
        super().__init__(hand=0, played=0)
        self.config = {}

    def city_play_button(self):
        return None

    def ocr(self, box, match=None):
        if box == ct.SETTLE_ROI and self.settles < 3:
            return []  # settled: the board moves on
        return super().ocr(box, match)


class TestIdleBoard(unittest.TestCase):
    def test_missed_settle_is_clicked_after_a_while(self):
        board = _FakeIdleBoard()
        board.city_tycoon_run()  # returns once the scene after settling stays unknown
        self.assertEqual(board.clicked, ["city_settle"])
        self.assertEqual(board.settles, 2)


class _FakeEarlyClear(_FakeBoard):
    def __init__(self, stuck=False, ignored=0):
        super().__init__(hand=5, played=0)
        self.shown = True
        self.stuck = stuck
        self.ignored = ignored  # clicks made before the button accepts them
        self.board_reads = 2  # 一键出牌 still looks ready for a moment after leaving

    def city_play_button(self):
        if self.shown:
            return Box(2040, 915, 445, 87)
        self.board_reads -= 1
        return Box(2040, 915, 445, 87) if self.board_reads >= 0 else None

    def ocr(self, box, match=None):
        if box == ct.EARLY_CLEAR_ROI:
            return [Box(2190, 60, 120, 50, name="提前通关")] if self.shown else []
        return super().ocr(box, match)

    def operate_click(self, x, y=-1, action_name=None, **kwargs):
        super().operate_click(x, y, action_name=action_name, **kwargs)
        if action_name == "city_early_clear" and not self.stuck:
            if self.ignored:
                self.ignored -= 1
            else:
                self.shown = False


class TestEarlyClear(unittest.TestCase):
    def test_clicks_early_clear_until_it_goes(self):
        board = _FakeEarlyClear()
        button = board.city_early_clear_button()
        self.assertIsNotNone(button)
        self.assertTrue(board.city_early_clear_step(button))
        self.assertEqual(board.clicked, ["city_early_clear"])
        self.assertEqual(board.info["提前通关次数"], 1)

    def test_reports_when_the_button_stays(self):
        board = _FakeEarlyClear(stuck=True)
        self.assertFalse(board.city_early_clear_step(board.city_early_clear_button()))
        self.assertEqual(board.clicked.count("city_early_clear"), CityTycoonTaskMixin.EARLY_CLEAR_ATTEMPTS)

    def test_ignored_first_click_is_retried(self):
        board = _FakeEarlyClear(ignored=1)
        self.assertTrue(board.city_early_clear_step(board.city_early_clear_button()))
        self.assertEqual(board.clicked, ["city_early_clear", "city_early_clear"])
        self.assertLess(board.board_reads, 0)  # waited for the board to go before returning

    def test_hidden_on_a_normal_board(self):
        board = _FakeEarlyClear()
        board.shown = False
        self.assertIsNone(board.city_early_clear_button())


class _FakeOther(_FakeShop):
    def __init__(self, words, texts):
        super().__init__(8, {})
        self.default_config, self.config_description = {}, {}
        self.configure_city_tycoon()
        self.config = dict(self.default_config, **{self.CONF_EXTRA_WORDS: words})
        self.texts = texts
        self.clicked = []

    def ocr(self, box=None, match=None, threshold=0):
        if box is None:
            return [Box(1000, 300 + 100 * i, 200, 50, name=t) for i, t in enumerate(self.texts)]
        return []

    def operate_click(self, box, y=-1, action_name=None, **_kwargs):
        self.clicked.append(box.name)


class TestExtraText(unittest.TestCase):
    def test_clicks_configured_word_in_priority_order(self):
        task = _FakeOther("继续/确认", ["确认", "点击继续"])
        self.assertTrue(task.city_click_extra_text())
        self.assertEqual(task.clicked, ["点击继续"])

    def test_nothing_configured_or_matched(self):
        self.assertFalse(_FakeOther("", ["确认"]).city_click_extra_text())
        task = _FakeOther("继续", ["确认"])
        self.assertFalse(task.city_click_extra_text())
        self.assertEqual(task.clicked, [])


GRID_5X5 = [(u, v) for u in range(5) for v in range(5)]


def _land_frame(land, preview, grid=GRID_5X5, step=None):
    """2560x1440 dialog: wireframe boxes for the grid, white tile tops for land cells and a grey
    yellow-outlined preview. step: half cell width, smaller once the view zooms out."""
    frame = np.full((H, W, 3), 22, np.uint8)
    dx = step or ct.LAND_STEP[0]
    dy = dx * ct.LAND_STEP[1] / ct.LAND_STEP[0]

    def diamond(cell, drop=0.0):
        a, b = cell
        x, y = 1410 + dx * (a - b), 383 + dy * (a + b) + drop
        points = [(x, y), (x + dx, y + dy), (x, y + 2 * dy), (x - dx, y + dy)]
        return np.array([(round(px), round(py)) for px, py in points], np.int32)

    for cell in grid:
        for drop in (0.0, dy):
            cv2.polylines(frame, [diamond(cell, drop)], True, (62, 62, 62), 2)
        for x, y in diamond(cell):
            cv2.line(frame, (int(x), int(y)), (int(x), round(y + dy)), (62, 62, 62), 2)

    for cell in land:
        cv2.fillPoly(frame, [diamond(cell)], (244, 244, 244))
    if preview is not None:
        cv2.fillPoly(frame, [diamond(preview)], (194, 192, 190))
        cv2.polylines(frame, [diamond(preview)], True, (40, 200, 250), 3)
    return frame


class TestLandGrid(unittest.TestCase):
    BLOCK = [(u, v) for u in (1, 2, 3) for v in (1, 2, 3)]

    def test_preview_is_not_land_and_target_touches_land(self):
        grid = ct.read_land_grid(_land_frame(self.BLOCK, (0, 1)))
        land = grid.occupied - {grid.preview}
        self.assertEqual(len(land), 9)
        self.assertIsNotNone(grid.preview)
        target = ct.choose_land_cell(grid)
        self.assertNotIn(target, grid.occupied)
        a, b = target
        self.assertTrue({(a - 1, b), (a + 1, b), (a, b - 1), (a, b + 1)} & land)

    def test_scaled_frames(self):
        frame = _land_frame(self.BLOCK, (0, 3))
        for size in ((1920, 1080), (3840, 2160)):
            grid = ct.read_land_grid(cv2.resize(frame, size))
            self.assertEqual(len(grid.occupied - {grid.preview}), 9)
            self.assertIsNotNone(ct.choose_land_cell(grid))

    def test_zoomed_out_land_without_grid_on_one_side(self):
        # Seen in game: 3x5 land, the view zoomed out, no wireframe left of it; clicks went there.
        land = [(u, v) for u in (1, 2, 3) for v in range(0, 5)]
        grid = [(u, v) for u in range(0, 5) for v in range(0, 6)]  # nothing at v = -1
        frame = _land_frame(land, None, grid=grid, step=104.7)
        for size in (None, (1920, 1080), (3840, 2160)):
            g = ct.read_land_grid(frame if size is None else cv2.resize(frame, size))
            scale = (size or (W, H))[0] / W
            self.assertAlmostEqual(g.step / scale, 104.7, delta=1.0)
            self.assertEqual(len(g.occupied), 15)
            empty = set(g.centers) - g.occupied
            self.assertEqual(len(empty), 15)  # 30 grid cells - 15 tiles
            target = ct.choose_land_cell(g)
            self.assertIn(target, empty)
            tried = [g.centers[target]]
            self.assertNotEqual(ct.choose_land_cell(g, tried), target)

    def test_nothing_drawn(self):
        self.assertIsNone(ct.read_land_grid(_land_frame([], None)))


class _FakeLandShop(_FakeShop):
    """Shop plus the land panel; the tile dialog closes on 确认 and charges the tile."""

    def __init__(self, money, prices, land_price=3, moves=True, **kwargs):
        super().__init__(money, prices, slots_full=True, **kwargs)
        self.land_price = land_price
        self.moves = moves
        self.dialog = False
        self.preview = (0, 1)
        self.land_bought = 0
        self.opens = True
        self.frame = None

    def city_land_price(self):
        return self.land_price

    def _city_land_grid(self):
        return ct.read_land_grid(_land_frame(TestLandGrid.BLOCK, self.preview))

    def ocr(self, box, match=None):
        if box == ct.LAND_HINT_ROI:
            return [Box(0, 0, 1, 1, name="请选择地块位置并购买")] if self.dialog else []
        if box == ct.LAND_CONFIRM_ROI:
            return [Box(2100, 1300, 300, 60, name="确认")] if self.dialog else []
        if box == ct.SHOP_TITLE_ROI and self.dialog:
            return []
        return super().ocr(box, match)

    def operate_click(self, x, y=-1, action_name=None, **_kwargs):
        if action_name == "city_land_tile":
            self.dialog = self.opens
        elif action_name == "city_land_cell" and self.moves:
            self.preview = self._drawing_cell(x * W, y * H)
        elif action_name == "city_land_confirm":
            self.dialog = False
            self.money -= self.land_price
            self.land_bought += 1
        elif action_name == "city_land_close":
            self.dialog = False
        else:
            super().operate_click(x, y, action_name=action_name)

    @staticmethod
    def _drawing_cell(px, py):
        dx, dy = ct.LAND_STEP
        # Center of drawing cell (a, b): (1410 + dx (a - b), 383 + dy (a + b + 1)).
        s, d = (py - 383) / dy - 1, (px - 1410) / dx
        return round((s + d) / 2), round((s - d) / 2)


class TestLandShop(unittest.TestCase):
    def test_land_bought_once_after_strategy_full(self):
        shop = _FakeLandShop(20, {3: 7, 1: 5})
        self.assertTrue(shop.city_shop_step())
        # 3 toasts "full"; land 3 once, then building 5; 12 left but nothing else to buy.
        self.assertEqual(shop.bought, [1])
        self.assertEqual(shop.land_bought, 1)
        self.assertEqual(shop.money, 12)
        # Placed on an empty cell touching the 3x3 block.
        a, b = shop.preview
        self.assertNotIn(shop.preview, TestLandGrid.BLOCK)
        self.assertTrue({(a - 1, b), (a + 1, b), (a, b - 1), (a, b + 1)} & set(TestLandGrid.BLOCK))

    def test_land_before_dearer_card(self):
        # Seen in game: after the toast a 4-coin 拆除 was bought instead of the 3-coin land.
        shop = _FakeLandShop(7, {3: 7, 1: 4})
        shop.city_shop_step()
        self.assertEqual(shop.land_bought, 1)
        self.assertEqual(shop.bought, [1])
        self.assertEqual(shop.money, 0)
        # Slots found full in an earlier shop: the land still goes before the card.
        shop = _FakeLandShop(6, {1: 4})
        shop.state["strategy_full"] = True
        shop.city_shop_step()
        self.assertEqual((shop.land_bought, shop.bought, shop.money), (1, [], 3))

    def test_land_that_does_not_open_stops_buying(self):
        shop = _FakeLandShop(11, {3: 7, 0: 3, 1: 3})
        shop.opens = False
        shop.city_shop_step()
        self.assertEqual((shop.land_bought, shop.bought, shop.money), (0, [], 11))
        self.assertEqual(shop.next_clicks, 0)
        self.assertTrue(shop._city_stop)

    def test_full_slots_remembered_by_a_later_shop(self):
        # Seen in game: after a restart with 5 coins the 7-coin strategy card could not be tried,
        # so the slots were not known full and a pack was bought instead of the land.
        first = _FakeLandShop(20, {3: 7})
        first.city_shop_step()
        later = _FakeLandShop(5, {3: 7, 6: 4})
        later.state = first.state
        later.city_shop_step()
        self.assertEqual((later.land_bought, later.bought, later.money), (1, [], 2))

    def test_strategy_bought_clears_full(self):
        shop = _FakeShop(10, {3: 7})
        shop.state["strategy_full"] = True
        shop.city_shop_step()
        self.assertEqual(shop.bought, [3])
        self.assertFalse(shop.state["strategy_full"])

    def test_strategy_card_tried_before_land_and_dearer_cards(self):
        # Asked for: try a strategy card first to see whether the slots are full, then the land.
        shop = _FakeLandShop(20, {0: 9, 3: 5})
        shop.state["strategy_full"] = True  # from an earlier shop
        shop.slots_full = False
        shop.city_shop_step()
        self.assertEqual((shop.bought, shop.land_bought), ([3, 0], 0))
        self.assertFalse(shop.state["strategy_full"])
        shop = _FakeLandShop(20, {0: 9, 3: 5})
        shop.city_shop_step()
        self.assertEqual((shop.bought, shop.land_bought, shop.money), ([0], 1, 8))

    def test_no_land_before_strategy_full(self):
        shop = _FakeLandShop(20, {1: 5})
        shop.slots_full = False
        self.assertTrue(shop.city_shop_step())
        self.assertEqual(shop.land_bought, 0)

    def test_preview_that_does_not_move_closes_dialog(self):
        shop = _FakeLandShop(20, {3: 7}, moves=False)
        shop.city_shop_step()
        self.assertEqual(shop.land_bought, 0)
        self.assertFalse(shop.dialog)
        self.assertTrue(shop._city_stop)
