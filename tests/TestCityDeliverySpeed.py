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
    "map": [],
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
                for row in rows:
                    if target == (row.cx, row.cy):
                        self.title, self.in_transit = row.name, False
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

    def test_unclosable_driver_panel_still_reenters(self):
        task, _ = self.run_once(1, patched=True, need_self=("订单甲",), driver_close="none")

        self.assertEqual(task.entered, 2)
        self.assertEqual(task.done, {"订单乙"})

    def test_all_order_names_get_their_own_stars(self):
        # 2026-12-22 22:11 的列表: 「农产品运输」没被认出, 它的 4 星算给了 1 星的「自行车运送」。
        core = importlib.import_module("city_delivery.core")
        self.assertTrue(cdp.patch_plugin_task(self.Task()))
        listed = (("自行车运送", 422, 1), ("农产品运输", 579, 4), ("生鲜运送", 732, 2),
                  ("食品饮料快送", 887, 2), ("没见过的名字", 1041, 3), ("高价值物品派送", 1196, 5))
        frame = np.zeros((1440, 2560, 3), np.uint8)
        rects = []
        for name, cy, stars in listed:
            rects.append(core.Rect(name, 188, cy - 20, 190, 40))
            for i in range(stars):
                frame[cy + 48:cy + 74, 186 + 37 * i:208 + 37 * i] = (30, 170, 250)

        rows = {row.name: row.stars for row in self.flow.read_rows(rects, frame)}

        self.assertEqual(rows, {name: stars for name, _, stars in listed if name != "没见过的名字"})
        self.assertEqual(self.flow.pick_row(self.flow.read_rows(rects[:4], frame)).name, "农产品运输")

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
        self.assertLess(spent["别的订单"], 1.2)


if __name__ == "__main__":
    unittest.main()
