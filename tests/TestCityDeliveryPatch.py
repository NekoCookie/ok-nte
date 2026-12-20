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
        self.assertLess(self.clock.t, 3.0)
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
