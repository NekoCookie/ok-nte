"""[lw] 运通全城插件外部补丁: 结算提速和跳过委托信息。"""

import sys
import types
import unittest
from unittest.mock import patch

from src.lw import city_delivery_patch as cdp

FLOW_MODULE = "_lw_test_city_delivery_flow"


class _Box:
    def __init__(self, name, x, y, width=60, height=30):
        self.name, self.x, self.y, self.width, self.height = name, x, y, width, height


class _Timer:
    def __init__(self, clock, timeout):
        self.clock, self.end = clock, clock.t + timeout

    def expired(self):
        return self.clock.t >= self.end


class _Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def timer(self, *, timeout):
        return _Timer(self, timeout)


def _make_flow_module():
    module = types.ModuleType(FLOW_MODULE)
    module.TXT_SETTLE_ALL = "全部结算"
    module.TXT_ORDER_TITLE = "今日派送"
    module.TXT_MANAGE = "派遣管理"
    module.POS = types.SimpleNamespace(manage_area=(0.02, 0.86, 0.30, 0.99))

    class CityDeliveryMixin:
        def _cd_skip_row(self, row, reason):
            self.skipped.add(row.index)
            return "skip"

        def settle_deliveries(self):
            # 与插件同形: 等「全部结算」, 等不到就走关面板的收尾。
            if not self.wait_ocr(match=module.TXT_SETTLE_ALL, time_out=10):
                self.closed = True
                return False
            self.settled = True
            return True

    CityDeliveryMixin.__module__ = FLOW_MODULE
    module.CityDeliveryMixin = CityDeliveryMixin
    return module


class CityDeliveryPatchTest(unittest.TestCase):
    def setUp(self):
        self.flow = _make_flow_module()
        sys.modules[FLOW_MODULE] = self.flow
        self.addCleanup(sys.modules.pop, FLOW_MODULE, None)

        clock = _Clock()

        class Task(self.flow.CityDeliveryMixin):
            width, height = 2560, 1440
            frame = None

            def __init__(self, screens):
                self.clock = clock
                self.screens = screens  # 每帧的 OCR 结果, 用完停在最后一帧
                self.closed = self.settled = False
                self.logs = []
                self.skipped = set()
                self.info = {}
                self.info_set = self.info.__setitem__

            def next_frame(self):
                if len(self.screens) > 1:
                    self.screens.pop(0)

            def ocr(self):
                return list(self.screens[0])

            def sleep(self, seconds):
                clock.t += seconds

            def wait_ocr(self, **kwargs):
                raise AssertionError("plugin wait should be replaced")

            def log_info(self, message):
                self.logs.append(message)

        self.Task, self.clock = Task, clock
        self.assertTrue(cdp.patch_plugin_task(Task([[]])))

    def list_screen(self):
        return [_Box("今日派送", 100, 160), _Box("派遣管理", 260, 1260)]

    def test_list_still_shown_skips_settle_after_short_wait(self):
        task = self.Task([self.list_screen()])

        self.assertFalse(task.settle_deliveries())

        self.assertTrue(task.closed)
        self.assertLess(self.clock.t, 4.5)
        self.assertNotIn("wait_ocr", task.__dict__)

    def test_settle_all_found_continues_settlement(self):
        task = self.Task([self.list_screen(), [], [_Box("全部结算", 1800, 1250)]])

        self.assertTrue(task.settle_deliveries())

        self.assertTrue(task.settled)

    def test_panel_open_without_settle_all_waits_full_timeout(self):
        task = self.Task([[_Box("派遣管理", 500, 200)]])  # 面板标题, 列表已被盖住

        with patch("src.lw.hunter_treasure.save_diag_frame", return_value=None):
            self.assertFalse(task.settle_deliveries())

        self.assertGreaterEqual(self.clock.t, 10.0)

    def test_skipped_orders_remain_visible_after_next_dispatch(self):
        task = self.Task([[]])
        ambulance = types.SimpleNamespace(index=0, name="救护车服务", stars=4)
        other = types.SimpleNamespace(index=1, name="其他委托", stars=3)

        self.assertEqual(task._cd_skip_row(ambulance, "特殊订单"), "skip")
        task._cd_skip_row(other, "需亲自派送")
        task._cd_skip_row(ambulance, "特殊订单")
        task.info_set("当前阶段", "派遣第 2 单")

        self.assertEqual(task.skipped, {0, 1})
        self.assertEqual(task.info, {
            "跳过 救护车服务 (4星)": "特殊订单",
            "跳过 其他委托 (3星)": "需亲自派送",
            "当前阶段": "派遣第 2 单",
        })

    def test_patch_applies_once(self):
        self.assertFalse(cdp.patch_plugin_task(self.Task([[]])))

    def test_other_tasks_untouched(self):
        self.assertFalse(cdp.patch_plugin_task(object()))


if __name__ == "__main__":
    unittest.main()


DISPATCH_MODULE = "_lw_test_city_delivery_dispatch_flow"


def _make_dispatch_module():
    module = types.ModuleType(DISPATCH_MODULE)
    module.TXT_SETTLE_ALL = "全部结算"
    module.TXT_ORDER_TITLE = "今日派送"
    module.TXT_MANAGE = "派遣管理"
    module.TXT_DISPATCH = "派遣"
    module.DISPATCH_OK = "ok"
    module.DISPATCH_TIMEOUT = "timeout"
    module.POS = types.SimpleNamespace(
        manage_area=(0.02, 0.86, 0.30, 0.99), main_button_area=(0.62, 0.84, 0.94, 0.96)
    )

    class CityDeliveryMixin:
        def settle_deliveries(self):
            return True

        def _cd_wait_dispatch_result(self, time_out=20):
            # 与插件同形: 只看「派遣中」; 每次调用消耗一屏, 用完停在最后一屏。
            self.waits.append(time_out)
            screen = self.screens.pop(0) if len(self.screens) > 1 else self.screens[0]
            return "ok" if "派遣中" in screen else "timeout"

        def _cd_fail(self, tag, message):
            self.failures.append(message)
            return False

        def run_city_delivery(self, daily_limit=4):
            # 与插件同形: 派出一单后中途失败, 返回"派出单数 > 0"。
            self._cd_delivered = self.delivered
            if self.fail_with:
                self._cd_fail("tag", self.fail_with)
            return self._cd_delivered > 0

    CityDeliveryMixin.__module__ = DISPATCH_MODULE
    module.CityDeliveryMixin = CityDeliveryMixin
    return module


class CityDeliveryDispatchPatchTest(unittest.TestCase):
    def setUp(self):
        self.flow = _make_dispatch_module()
        sys.modules[DISPATCH_MODULE] = self.flow
        self.addCleanup(sys.modules.pop, DISPATCH_MODULE, None)

        class Task(self.flow.CityDeliveryMixin):
            width, height = 2560, 1440
            frame = None

            def __init__(self, screens=(), delivered=0, fail_with=None):
                self.screens = [list(s) for s in screens] or [[]]
                self.waits, self.failures, self.logs, self.clicks = [], [], [], []
                self.delivered, self.fail_with = delivered, fail_with

            def box_of_screen(self, *coords):
                return coords

            def ocr(self, box=None):
                return [_Box(text, 2100, 1250) for text in self.screens[0]]

            def operate_click(self, box, after_sleep=0):
                self.clicks.append(box.name)

            def log_info(self, message):
                self.logs.append(message)

        self.Task = Task
        self.assertTrue(cdp.patch_plugin_task(Task()))

    def test_stuck_dispatch_button_is_clicked_again_until_in_transit(self):
        # 2026-12-22 01:11: 点「派遣」后按钮停在粉色, 20 秒没出现「派遣中」。
        task = self.Task([["派遣"], ["派遣"], ["派遣"], ["派遣中"]])

        with patch("src.lw.hunter_treasure.save_diag_frame", return_value="x.png") as save:
            self.assertEqual(task._cd_wait_dispatch_result(time_out=20), "ok")

        self.assertEqual(task.clicks, ["派遣", "派遣"])
        save.assert_called_once()

    def test_in_transit_or_missing_button_is_never_clicked(self):
        for screens in ([["派遣中"]], [["派遣司机"]]):
            with self.subTest(screens=screens):
                task = self.Task(screens)
                task._cd_wait_dispatch_result(time_out=20)
                self.assertEqual(task.clicks, [])

    def test_reclicks_are_bounded(self):
        task = self.Task([["派遣"]])

        with patch("src.lw.hunter_treasure.save_diag_frame", return_value=None):
            self.assertEqual(task._cd_wait_dispatch_result(time_out=20), "timeout")

        self.assertEqual(len(task.clicks), cdp.DISPATCH_RECLICKS)

    def test_failure_after_some_dispatches_is_reported_as_failure(self):
        # 2026-12-22 01:11: 派出 1 单后第 2 单失败, 日常却记成功、没有提示。
        self.assertFalse(self.Task(delivered=1, fail_with="点「派遣」后没出现「派遣中」").run_city_delivery())
        self.assertTrue(self.Task(delivered=4).run_city_delivery())
        self.assertFalse(self.Task(delivered=0).run_city_delivery())


ENTER_MODULE = "_lw_test_city_delivery_enter_flow"


class CityDeliveryEnterPatchTest(unittest.TestCase):
    """2026-12-22 20:49: 点「同城派送」没反应, 停在菜单等满 15 秒后报错。"""

    MENU = [_Box("都市闲趣", 545, 185, 320, 75), _Box("同城派送", 780, 710, 155, 35)]
    MAP = [_Box("都市闲趣", 90, 1340, 140, 30), _Box("同城派送", 780, 710, 155, 35)]
    ORDERS = [_Box("今日派送", 100, 160)]

    def setUp(self):
        flow = _make_flow_module()
        flow.TXT_PASTIME, flow.TXT_DELIVERY = "都市闲趣", "同城派送"

        def enter_city_delivery(task):
            return bool(task.wait_ocr(match=flow.TXT_ORDER_TITLE, time_out=15))

        flow.CityDeliveryMixin.enter_city_delivery = enter_city_delivery
        flow.CityDeliveryMixin.__module__ = ENTER_MODULE
        sys.modules[ENTER_MODULE] = flow
        self.addCleanup(sys.modules.pop, ENTER_MODULE, None)

        class Task(flow.CityDeliveryMixin):
            width, height = 2560, 1440

            def __init__(self, screen, clicks_needed=None):
                self.screen, self.clicks_needed = screen, clicks_needed
                self.waited, self.clicks, self.logs = 0, [], []

            def ocr(self):
                return list(self.screen)

            def wait_ocr(self, match, time_out):
                found = [box for box in self.screen if match in box.name]
                self.waited += 0 if found else time_out
                return found or None

            def operate_click(self, box, after_sleep=0):
                self.clicks.append(box.name)
                if len(self.clicks) == self.clicks_needed:
                    self.screen = CityDeliveryEnterPatchTest.ORDERS

            def log_info(self, message):
                self.logs.append(message)

        self.Task = Task
        self.assertTrue(cdp.patch_plugin_task(Task([])))

    def test_lost_card_click_is_repeated(self):
        task = self.Task(self.MENU, clicks_needed=2)

        self.assertTrue(task.enter_city_delivery())

        self.assertEqual(task.clicks, ["同城派送", "同城派送"])
        self.assertNotIn("wait_ocr", task.__dict__)

    def test_no_click_when_entered_or_not_on_menu(self):
        for screen, entered in ((self.ORDERS, True), ([], False), (self.MAP, False)):
            with self.subTest(screen=[box.name for box in screen]):
                task = self.Task(screen)
                self.assertEqual(task.enter_city_delivery(), entered)
                self.assertEqual(task.clicks, [])
                self.assertEqual(task.waited, 0 if entered else 15)

    def test_reclicks_are_bounded_and_failure_is_kept(self):
        task = self.Task(self.MENU)

        self.assertFalse(task.enter_city_delivery())

        self.assertEqual(len(task.clicks), cdp.ENTER_RECLICKS)
        self.assertEqual(task.waited, 15)


class CityDeliveryRealFlowTest(unittest.TestCase):
    """用插件真实的 flow.py 跑派遣, 只替换画面和点击。"""

    TOAST = _Box("同时派遣数量已达上限", 1080, 700, 410, 40)
    TAB = _Box("派遣司机", 2210, 80, 145, 40)
    BUTTON = _Box("派遣", 2100, 1235, 70, 40)
    DRIVERS = _Box("司机列表", 345, 165, 160, 40)

    def setUp(self):
        import importlib
        from pathlib import Path

        root = Path(__file__).resolve().parents[1] / "ok_import" / "city_delivery"
        if not (root / "city_delivery" / "flow.py").exists():
            self.skipTest("运通全城插件没装")
        saved = {n: m for n, m in sys.modules.items() if n.split(".")[0] == "city_delivery"}
        for name in saved:
            del sys.modules[name]
        sys.path.insert(0, str(root))

        def restore():
            sys.path.remove(str(root))
            for name in [n for n in sys.modules if n.split(".")[0] == "city_delivery"]:
                del sys.modules[name]
            sys.modules.update(saved)

        self.addCleanup(restore)
        self.flow = flow = importlib.import_module("city_delivery.flow")
        clock = _Clock()
        clock_patch = patch.object(flow, "time", types.SimpleNamespace(monotonic=clock.now))
        clock_patch.start()
        self.addCleanup(clock_patch.stop)
        row = types.SimpleNamespace(index=0, name="自行车运送", stars=4, cx=200, cy=430)

        class Task(flow.CityDeliveryMixin):
            width, height, frame = 2560, 1440, None

            def __init__(self, on_plus, on_dispatch):
                self.clock, self.screen = clock, [CityDeliveryRealFlowTest.TAB]
                self.on_plus, self.on_dispatch = list(on_plus), on_dispatch
                self.plus_clicks, self.failures, self.logs, self.info = 0, [], [], {}
                self.info_set = self.info.__setitem__

            def enter_city_delivery(self):
                return True

            def settle_deliveries(self):
                return True

            def _cd_pick(self):
                return row

            def _cd_select_row(self, _row):
                return True

            def box_of_screen(self, *area):
                return area

            def ocr(self, box=(0, 0, 1, 1), match=None):
                found = [b for b in self.screen if cdp._in_area(self, b, box)]
                if match is None:
                    return found
                matches = match if isinstance(match, list) else [match]
                return [b for b in found if any(
                    m.search(b.name) if hasattr(m, "search") else m == b.name for m in matches)]

            def wait_ocr(self, match, time_out, box=(0, 0, 1, 1)):
                return self.ocr(box=box, match=match) or self.sleep(time_out)

            def wait_click_ocr(self, match, box, time_out, after_sleep):
                if match == flow.TXT_DISPATCH:
                    self.screen = self.on_dispatch
                return True

            def operate_click(self, *target, after_sleep=0):
                if target == flow.POS.plus_slot:
                    self.plus_clicks += 1
                    self.screen = self.on_plus.pop(0) if len(self.on_plus) > 1 else self.on_plus[0]
                self.sleep(after_sleep)

            def sleep(self, seconds):
                clock.t += seconds

            def add_failed(self, message):
                self.failures.append(message)

            def next_frame(self):
                pass

            start_rounds = finish_rounds = add_success = leave_delivery_panel = next_frame

            def screenshot(self, *_args):
                pass

            def log_info(self, message):
                self.logs.append(message)

            log_error = log_debug = log_info

        self.Task = Task
        # patch_plugin_task 找的是插件类, 上面覆盖的方法不受影响
        self.assertTrue(cdp.patch_plugin_task(Task([[]], [])))
        frame_patch = patch("src.lw.hunter_treasure.save_diag_frame", return_value="x.png")
        frame_patch.start()
        self.addCleanup(frame_patch.stop)

    def test_full_after_dispatch_click_ends_normally(self):
        # 用户 12-22 截图: 司机列表开着, 点「派遣」提示「同时派遣数量已达上限」。
        task = self.Task([[self.TAB, self.DRIVERS]], [self.TAB, self.DRIVERS, self.BUTTON, self.TOAST])

        self.assertTrue(task.run_city_delivery(4))

        self.assertEqual(task.failures, [])
        self.assertEqual(task.info["停止原因"], "同时派遣数量已达上限")
        self.assertNotIn("ocr", task.__dict__)
        self.assertNotIn("wait_ocr", task.__dict__)

    def test_need_self_toast_still_recognised(self):
        toast = _Box("该订单需亲自派送", 1080, 700, 410, 40)
        task = self.Task([[self.TAB, self.DRIVERS]], [self.TAB, toast])
        task._cd_skip, task._cd_delivered = set(), 0
        task._cd_back_to_list = lambda wait=8: True

        self.assertEqual(task.dispatch_one(1), self.flow.DISPATCH_SKIP)

    def test_lost_plus_click_is_repeated(self):
        in_transit = _Box("派遣中", 2090, 1235, 90, 40)
        task = self.Task([[self.TAB], [self.TAB, self.DRIVERS]], [in_transit])

        self.assertTrue(task.run_city_delivery(1))

        self.assertEqual(task.plus_clicks, 2)
        self.assertEqual(task.failures, [])

    def test_plus_never_opening_is_still_a_failure(self):
        task = self.Task([[self.TAB]], [])

        self.assertFalse(task.run_city_delivery(4))

        self.assertEqual(task.plus_clicks, 1 + cdp.PLUS_RECLICKS)
        self.assertEqual(task.failures, ["点加号后没出现司机列表"])


class DispatchButtonColorTest(unittest.TestCase):
    def test_pink_and_grey_backgrounds(self):
        import numpy as np

        frame = np.zeros((1440, 2560, 3), np.uint8)
        button = _Box("派遣", 2100, 1250, 70, 40)
        frame[1200:1300, 2050:2250] = (150, 85, 245)  # BGR: 按下的粉色
        self.assertIn("粉色", cdp.button_color(frame, button))
        frame[1200:1300, 2050:2250] = (200, 200, 200)
        self.assertNotIn("粉色", cdp.button_color(frame, button))
        self.assertEqual(cdp.button_color(None, button), "未知")
