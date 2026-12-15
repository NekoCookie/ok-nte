"""[lw] 配置分组在 ok-script 3 配置表单里渲染成可点击的展开标题."""

import unittest
from unittest import mock

from ok.ui.qt.kit.cards import SUB_ROW_INDENT
from ok.ui.qt.tasks import config_form
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from src.lw.config_group import config_group
from src.lw.config_group_ui import install_config_group_widgets


class _Config(dict):
    def __init__(self, values):
        super().__init__(values)
        self.defaults = dict(values)

    def has_user_config(self):
        return True

    def get_default(self, key):
        return self.defaults.get(key)

    def reset_to_default(self):
        self.update(self.defaults)


def _click(widget):
    point = QPointF(5, 5)
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        event = QMouseEvent(kind, point, point, Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, event)


class TestConfigGroupUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._qt_app = QApplication.instance() or QApplication([])

    def setUp(self):
        # 安装补丁会改框架模块, 测试结束还原
        mock.patch.object(config_form, "config_editor", config_form.config_editor).start()
        mock.patch.object(config_form.ConfigForm, "_mark_sub_config",
                          config_form.ConfigForm._mark_sub_config).start()
        self.addCleanup(mock.patch.stopall)
        install_config_group_widgets()
        self.config_type = {
            "section": config_group(["inner", "flat"]),
            "inner": config_group(["leaf"]),
        }
        self.config = _Config({"section": True, "inner": False, "flat": True, "leaf": 1})
        self.form = config_form.ConfigForm(
            None, self.config, dict(self.config), {}, self.config_type)
        self.addCleanup(self.form.deleteLater)
        self.rows = self.form.config_widget_by_key

    def test_group_is_header_not_switch_and_starts_collapsed(self):
        header = self.rows["section"]

        self.assertTrue(hasattr(header, "toggle"))
        self.assertFalse(hasattr(header, "switch_button"))
        self.assertFalse(self.config["section"])  # 每次打开表单都收起
        self.assertEqual(header.control.width(), header.control.height())  # 箭头不被拉成整列宽
        for key in ("inner", "flat", "leaf"):
            self.assertTrue(self.rows[key].isHidden(), key)

    def test_clicking_header_row_expands_only_its_own_level(self):
        _click(self.rows["section"])

        self.assertTrue(self.config["section"])
        self.assertFalse(self.rows["flat"].isHidden())
        self.assertFalse(self.rows["inner"].isHidden())
        self.assertTrue(self.rows["leaf"].isHidden())

        _click(self.rows["inner"])
        self.assertFalse(self.rows["leaf"].isHidden())

        _click(self.rows["section"])
        self.assertFalse(self.config["section"])
        self.assertTrue(self.rows["leaf"].isHidden())

    def test_nested_group_rows_indent_one_step_per_level(self):
        flat = self.rows["flat"].layout().contentsMargins().left()
        leaf = self.rows["leaf"].layout().contentsMargins().left()

        self.assertEqual(leaf - flat, SUB_ROW_INDENT)

    def test_install_is_idempotent(self):
        patched = config_form.config_editor
        install_config_group_widgets()

        self.assertIs(config_form.config_editor, patched)


if __name__ == "__main__":
    unittest.main()
