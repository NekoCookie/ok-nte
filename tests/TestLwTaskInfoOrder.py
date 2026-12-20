import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ok.ui.qt.kit import Table
from ok.ui.qt.tasks import tasks_page
from PySide6.QtWidgets import QApplication

from src.lw.task_info_layout import install_task_info_order
from src.ui.DailyRoutineTab import DailyRoutineTab


class TestTaskInfoOrder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(patch.object(tasks_page.TaskDetail, "_fill_info", tasks_page.TaskDetail._fill_info))
        self.enterContext(patch.object(tasks_page, "_app_tr", lambda text: text))
        install_task_info_order()
        self.detail = tasks_page.TaskDetail()
        self.addCleanup(self.detail.deleteLater)

    @staticmethod
    def keys(table):
        return [table.item(i, 0).text() for i in range(table.rowCount())]

    def test_farm_progress_before_keys_and_filled_failure_rises_on_refresh(self):
        info = {
            "Skill Key": "e", "Ultimate Key": "q", "Arc Key": "r", "Use QWERTY Physical Keys": False,
            "Log": "开始", "闪避情况": "等待触发", "char elements": "White", "chars": "零",
            "999 前缀": "完成", "轮次": "2 / ∞", "成功次数": 1, "失败次数": 0,
            "失败原因": None, "停止原因": None, "连续无纽扣": "3/30", "累计新增纽扣": 50,
            "最后掉纽扣轮次": 1,
        }
        original = dict(info)
        self.detail.task = SimpleNamespace(info=info)
        table = self.detail.info_table
        self.detail._fill_info()
        self.assertEqual(self.keys(table)[:6], [
            "轮次", "成功次数", "失败次数", "连续无纽扣", "累计新增纽扣", "最后掉纽扣轮次",
        ])
        self.assertEqual(self.keys(table)[-4:], list(info)[:4])
        self.assertEqual(table.item(2, 1).text(), "0")
        self.assertEqual(list(info.items()), list(original.items()))
        info["失败原因"] = "未检测到战斗"
        self.detail._fill_info()
        self.assertEqual(table.item(0, 0).text(), "失败原因")
        self.assertEqual(table.item(0, 1).toolTip(), "未检测到战斗")
        self.detail.task = None
        self.detail._fill_info()
        self.assertEqual(table.rowCount(), 0)

    def test_trigger_and_daily_share_priority_before_translation(self):
        info = {"Arc Key": "r", "插件甲": 1, "插件乙": 2, "Log": "更新", "当前任务": "商店", "进度": "2/5"}
        self.detail.task = SimpleNamespace(info=info)
        self.detail.is_trigger = True
        self.detail._fill_info()
        expected = ["当前任务", "进度", "Log", "插件甲", "插件乙", "Arc Key"]
        self.assertEqual(self.keys(self.detail.info_table), expected)
        page = SimpleNamespace(info_table=Table(0, 2), tr=lambda text: "译 " + text)
        DailyRoutineTab._fill_info(page, info)
        self.assertEqual(self.keys(page.info_table), ["译 " + key for key in expected])

    def test_live_stage_and_nonempty_results(self):
        info = {"失败原因": "无", "failed": "[]", "999 前缀": "进入沃伦大陆", "已购买": "异构单元"}
        self.detail.task = SimpleNamespace(info=info)
        self.detail._fill_info()
        self.assertEqual(self.keys(self.detail.info_table)[:2], ["999 前缀", "已购买"])
        info.update({"999 前缀": "完成", "停止原因": "已刷满"})
        self.detail._fill_info()
        self.assertEqual(self.keys(self.detail.info_table)[:2], ["停止原因", "已购买"])
