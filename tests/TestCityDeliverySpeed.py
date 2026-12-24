"""[lw] 运通全城提速: 用插件真实的 flow.py, 假画面 + 假时钟跑完整的一轮。"""

import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from src.lw import city_delivery_patch as cdp
from src.lw import city_delivery_speed as speed

ROOT = Path(__file__).resolve().parents[1] / "ok_import" / "city_delivery"
OCR_COST = 0.15


class _Box:
    def __init__(self, name, cx, cy):
        self.name, self.width, self.height = name, 100, 30
        self.x, self.y = cx * 2560 - 50, cy * 1440 - 15


SCREENS = {
    "map": [("都市闲趣", 0.061, 0.938)],
    "menu": [("都市闲趣", 0.27, 0.15), ("同城派送", 0.33, 0.505)],
    "list": [("今日派送", 0.07, 0.12), ("派遣管理", 0.13, 0.895), ("派遣司机", 0.89, 0.07)],
    "manage": [("全部结算", 0.80, 0.86)],
    "drivers": [("司机列表", 0.17, 0.13), ("本单预估", 0.46, 0.13), ("派遣司机", 0.89, 0.07),
                ("派遣", 0.83, 0.87)],
}


class _Clock:
    t = 0.0

    def now(self):
        return self.t

    def timer(self, *, timeout):
        end = self.t + timeout
        return types.SimpleNamespace(expired=lambda: self.t >= end)


@unittest.skipUnless((ROOT / "city_delivery" / "flow.py").exists(), "运通全城插件没装")
class CityDeliverySpeedTest(unittest.TestCase):
    def setUp(self):
        saved = {n: m for n, m in sys.modules.items() if n.split(".")[0] == "city_delivery"}
        for name in saved:
            del sys.modules[name]
        sys.path.insert(0, str(ROOT))

        def restore():
            sys.path.remove(str(ROOT))
            for name in [n for n in sys.modules if n.split(".")[0] == "city_delivery"]:
                del sys.modules[name]
            sys.modules.update(saved)

        self.addCleanup(restore)
        self.flow = flow = importlib.import_module("city_delivery.flow")
        self.clock = clock = _Clock()
        for target in (
            patch.object(flow, "time", types.SimpleNamespace(monotonic=clock.now)),
            patch("src.lw.hunter_treasure.save_diag_frame", return_value="x.png"),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.rows = [types.SimpleNamespace(index=i, name=f"订单{'甲乙丙丁'[i]}", stars=4,
                                           cx=200 + i, cy=430 + 150 * i) for i in range(4)]
        rows = self.rows

        class Task(flow.CityDeliveryMixin):
            width, height = 2560, 1440
            driver_close = "tab"  # 哪个按钮能关掉司机面板
            need_self = ()
            special = ()
            finished = ()
            title_at, tag_delay = 0.0, 0.3

            def __init__(self):
                self.clock, self.screen, self.toast = clock, "map", None
                self.title, self.in_transit = "", False
                self.clicks, self.failures, self.logs, self.entered = [], [], [], 0

            @property
            def frame(self):
                frame = np.zeros((1440, 2560, 3), np.uint8)
                frame[30:115, 2125:2406] = (40, 180, 240)  # 司机页签一直激活
                return frame

            def boxes(self):
                found = [_Box(*item) for item in SCREENS[self.screen]]
                if self.screen in ("list", "drivers"):
                    found.append(_Box(self.title, 0.83, 0.14))
                    # 点行后标签比标题晚出来
                    if self.title and clock.t - self.title_at >= self.tag_delay:
                        special = self.title in self.special
                        found.append(_Box("特殊订单" if special else "货运订单", 0.80, 0.186))
                    if self.title in self.finished:
                        found.append(_Box("已完成", 0.83, 0.87))
                    if self.in_transit:
                        found.append(_Box("派遣中", 0.83, 0.87))
                if self.toast:
                    found.append(_Box(self.toast, 0.5, 0.5))
                return found

            def box_of_screen(self, *area):
                return area

            def ocr(self, box=(0, 0, 1, 1), match=None):
                clock.t += OCR_COST
                found = [b for b in self.boxes() if cdp._in_area(self, b, box)]
                if match is None:
                    return found
                matches = match if isinstance(match, list) else [match]
                return [b for b in found if any(
                    m.search(b.name) if hasattr(m, "search") else m == b.name for m in matches)]

            def wait_ocr(self, match, time_out, box=(0, 0, 1, 1)):
                end = clock.t + time_out
                while clock.t < end:
                    if found := self.ocr(box=box, match=match):
                        return found
                return None

            def wait_click_ocr(self, match, time_out, after_sleep, box=(0, 0, 1, 1)):
                if not (found := self.wait_ocr(match=match, time_out=time_out, box=box)):
                    return None
                self.clicks.append(match)
                if match == "同城派送":
                    self.screen = "list"
                elif match == "派遣管理":
                    self.screen = "manage"
                elif match == "派遣":
                    if self.title in self.need_self:
                        self.toast = "该订单需亲自派送"
                    else:
                        self.screen, self.in_transit = "list", True
                self.sleep(after_sleep)
                return found

            def find_one(self, *_args, **_kwargs):
                return _Box("icon", 0.06, 0.89)

            def operate_click(self, *target, after_sleep=0):
                self.clicks.append(target)
                if len(target) == 1:
                    self.screen = "menu"
                elif target == flow.POS.plus_slot:
                    self.screen = "drivers"
                elif target == flow.POS.close_point:
                    self.screen = "list"
                elif self.screen == "drivers":
                    self.toast = None
                    tab = target != speed.DRIVER_CLOSE_POINT
                    if self.driver_close == ("tab" if tab else "close"):
                        self.screen = "list"
                    elif self.driver_close == "map" and not tab:
                        self.screen = "map"
                for row in rows:
                    if target == (row.cx, row.cy):
                        self.title, self.in_transit = row.name, False
                        self.title_at = clock.t
                self.sleep(after_sleep)

            def _cd_pick(self):
                return next((r for r in rows if r.index not in self._cd_skip
                             and r.name not in self.done), None)

            def add_success(self):
                self.done.add(self.title)

            def start_rounds(self):
                self.done = set()

            def open_map(self):
                self.entered += 1
                self.screen, self.toast = "map", None

            def sleep(self, seconds):
                clock.t += seconds

            def add_failed(self, message):
                self.failures.append(message)

            def next_frame(self):
                pass

            def screenshot(self, *_args):
                pass

            finish_rounds = leave_delivery_panel = scroll_to_top = ensure_main = next_frame

            def info_set(self, *_args):
                pass

            def send_key(self, _key, after_sleep=0):
                self.sleep(after_sleep)

            def log_info(self, message):
                self.logs.append(message)

            log_error = log_debug = log_warning = log_info

        self.Task = Task

    def run_once(self, limit, *, patched, **attrs):
        if patched:
            self.assertTrue(cdp.patch_plugin_task(self.Task()))
        for name, value in attrs.items():
            setattr(self.Task, name, value)
        task = self.Task()
        start = self.clock.t
        self.assertTrue(task.run_city_delivery(limit))
        self.assertEqual(task.failures, [])
        self.assertEqual(len(task.done), limit)
        return task, self.clock.t - start

    def test_dispatches_the_same_orders_faster(self):
        plain, before = self.run_once(3, patched=False)
        fast, after = self.run_once(3, patched=True)

        self.assertEqual(fast.done, plain.done)
        self.assertLess(after, before - 12)
        self.assertNotIn("operate_click", fast.__dict__)
        self.assertNotIn("wait_click_ocr", fast.__dict__)

    def test_need_self_order_returns_without_reentering(self):
        for close in ("tab", "close"):
            with self.subTest(close=close):
                self.setUp()
                task, _ = self.run_once(1, patched=True, need_self=("订单甲",), driver_close=close)
                self.assertEqual(task.entered, 1)
                self.assertEqual(task.done, {"订单乙"})

    def test_special_order_is_dispatched(self):
        # 用户确认特殊订单能派; 标签比标题晚出来也要读到。
        task, _ = self.run_once(1, patched=True, special=("订单甲",), tag_delay=0.9)

        self.assertEqual(task.done, {"订单甲"})
        self.assertTrue(any("「特殊订单」, 照样派" in line for line in task.logs))

    def test_refused_special_order_moves_on_from_the_map(self):
        # 2026-12-24 05:28: 5 星「救护车服务」被游戏拦下, 点右上角退到地图。
        task, _ = self.run_once(1, patched=True, special=("订单甲",), need_self=("订单甲",),
                                driver_close="map")

        self.assertEqual(task.done, {"订单乙"})
        self.assertEqual(task.entered, 1)
        self.assertEqual(task.clicks.count("同城派送"), 2)

    def orders_task(self, listed, *, visible=3, done="已完成的单"):
        """真实的 _cd_pick, 假的列表: 一次露出 visible 行, 滚一下走 2 行。"""
        flow = self.flow
        self.assertTrue(cdp.patch_plugin_task(self.Task()))

        class Task(flow.CityDeliveryMixin):
            top, _cd_scrolled, _cd_refresh_used = 0, False, 0
            log_info = log_debug = lambda *_: None
            scrolled_down = 0

            def scroll_relative(self, _x, _y, count):
                move = 2 if count < 0 else -3
                self.scrolled_down += count < 0
                self.top = min(max(self.top + move, 0), max(len(listed) - visible, 0))

            def sleep(self, _seconds):
                pass

        def read_list(_self, _flow):
            _self._lw_cd_done_seen = any(name == done for name, _ in listed[_self.top:_self.top + visible])
            shown = listed[_self.top:_self.top + visible]
            end = next((i for i, (name, _) in enumerate(listed) if name == done), len(listed))
            return [flow.OrderRow(i, name, 200, 400 + i, stars, _self.top + i >= end)
                    for i, (name, stars) in enumerate(shown)]

        from src.lw import city_delivery_orders as orders

        fake = patch.object(orders, "read_list", read_list)
        fake.start()
        self.addCleanup(fake.stop)
        task = Task()
        task._cd_skip = set()
        orders._reset(task)
        return task

    def test_better_order_below_the_visible_rows_is_picked(self):
        # 2026-12-24 05:29: 露出来的最高 3 星, 5 星在下面。
        listed = [("甲运送", 3), ("乙运送", 3), ("丙运送", 1), ("丁运送", 4), ("戊运送", 5), ("己运送", 2)]
        task = self.orders_task(listed)
        names = []
        for _ in range(4):
            row = task._cd_pick()
            self.assertEqual(listed[task.top + row.index], (row.name, row.stars))
            names.append(row.name)
            listed.remove((row.name, row.stars))
        self.assertEqual(names, ["戊运送", "丁运送", "甲运送", "乙运送"])

    def test_scan_stops_at_the_first_finished_order(self):
        listed = [("甲运送", 3), ("乙运送", 3), ("丙运送", 4), ("丁运送", 1), ("已完成的单", 3),
                  ("戊运送", 5), ("己运送", 5)]
        task = self.orders_task(listed)
        self.assertEqual(task._cd_pick().name, "丙运送")
        self.assertEqual(task.scrolled_down, 1)
        listed.pop(2)
        self.assertEqual(task._cd_pick().name, "甲运送")

    def test_finished_order_that_slipped_through_is_skipped(self):
        task, _ = self.run_once(1, patched=True, finished=("订单甲",))
        self.assertEqual(task.done, {"订单乙"})
        self.assertEqual(task.clicks.count("派遣"), 1)
        self.assertTrue(any("跳过 订单甲（已完成）" in line for line in task.logs))

    def test_skipped_order_stays_skipped_after_rows_shift(self):
        # 2026-12-23 21:54: 跳过的「救护车服务」换了行, 又被选中。
        listed = [("家具运送", 3), ("救护车服务", 4), ("鲜花派送", 3)]
        task = self.orders_task(listed)
        task._cd_skip_row = lambda row: task._cd_skip.add(row.index)
        task._cd_skip_row(task._cd_pick())
        self.assertEqual(task._cd_pick().name, "家具运送")
        listed.pop(0)
        self.assertEqual(task._cd_pick().name, "鲜花派送")
        # 刷新后是新列表, 重新可选
        task._cd_refresh_used += 1
        task._cd_skip.clear()
        self.assertEqual(task._cd_pick().name, "救护车服务")

    def test_unclosable_driver_panel_still_reenters(self):
        task, _ = self.run_once(1, patched=True, need_self=("订单甲",), driver_close="none")

        self.assertEqual(task.entered, 2)
        self.assertEqual(task.done, {"订单乙"})

    def read(self, listed, texts=()):
        """listed: (名字, 左边界, 名字中心 y, 画几颗金星); 坐标取自 2560x1440 现场图。"""
        core = importlib.import_module("city_delivery.core")
        self.assertTrue(cdp.patch_plugin_task(self.Task()))
        frame = np.zeros((1440, 2560, 3), np.uint8)
        rects = [core.Rect(name, x, cy - 13, 100, 26) for name, x, cy in texts]
        for name, x, cy, stars in listed:
            rects.append(core.Rect(name, x, cy - 25, 180 + 41 * 7 - x, 50))
            frame[cy + 40:cy + 82, 95:160] = (30, 170, 250)  # 左边金色箱子图标
            for i in range(stars):
                frame[cy + 48:cy + 74, 186 + 37 * i:208 + 37 * i] = (30, 170, 250)
        return self.flow.read_rows(rects, frame)

    def test_every_order_is_read_with_its_own_stars(self):
        # 12-22「农产品运输」、12-24「日用品采购」没被认出; 12-24 图标拼成「中」, 3 星算成 4 星。
        rows = self.read((("自行车运送", 180, 267, 1), ("农产品运输", 180, 422, 4),
                          ("日用品采购", 181, 577, 4), ("没见过的名字", 179, 732, 2),
                          ("中高价值物品派送", 100, 887, 3), ("高价值物品派送", 180, 1041, 5)))

        self.assertEqual([row.stars for row in rows], [1, 4, 4, 2, 3, 0])
        self.assertEqual(rows[4].name, "高价值物品派送")
        self.assertEqual(self.flow.pick_row(rows).name, "农产品运输")

    def test_nothing_from_the_first_finished_order_down_is_picked(self):
        # 2026-12-24 23:32: 最下面的「救护车服务」被切掉半截, 「已完成」没露出来, 点进去后失败。
        rows = self.read(
            (("鲜花派送", 180, 377, 2), ("神秘货物运送", 178, 531, 1), ("家具运送", 177, 685, 3),
             ("救护车服务", 179, 840, 4)),
            (("4天后刷新", 73, 612), ("已完成", 487, 614), ("已完成", 507, 767)),
        )

        self.assertEqual([row.taken for row in rows], [False, True, True, True])
        self.assertEqual(self.flow.pick_row(rows).name, "鲜花派送")

    def test_countdown_marks_the_order_in_transit(self):
        rows = self.read(
            (("高价值物品派送", 180, 346, 3), ("拍卖物派送", 180, 501, 5), ("鲜花派送", 180, 655, 1)),
            (("27分钟23秒", 470, 425), ("1小时49分钟", 466, 580)),
        )
        self.assertEqual([row.taken for row in rows], [True, True, False])

    def test_same_name_order_waits_full_time(self):
        self.assertTrue(cdp.patch_plugin_task(self.Task()))
        spent = {}
        for title in ("别的订单", "订单甲"):
            task = self.Task()
            task.screen, task.title, task._cd_skip = "list", title, set()

            def body(this):
                start = self.clock.t
                self.assertTrue(this._cd_select_row(self.rows[0]))
                spent[title] = self.clock.t - start

            speed.wrap_run(body, self.flow)(task)
        self.assertGreaterEqual(spent["订单甲"], 1.6)
        self.assertLess(spent["别的订单"], 1.5)


if __name__ == "__main__":
    unittest.main()
