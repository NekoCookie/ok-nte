"""[lw] 轨外之境预设编队的配置项要能被 ok-script 3 的设置表单画出来。

12-17: 队伍编号声明成 {"type": "int"}, 表单不认识这个类型, 建到一半抛错; 之后点任何
任务都先清理这个已销毁的表单, 任务页所有任务的设置都显示不出来。
"""

import unittest

from ok.core.config_schema import resolve_config_type

from src.lw.abyss_preset import AbyssPresetMixin

# ok.ui.qt.tasks.config_editors.config_editor 认识的显式类型; 不写 type 时按默认值的类型选编辑器。
EDITOR_TYPES = {
    "drop_down",
    "multi_selection",
    "global",
    "text_edit",
    "line_edit",
    "file_selector",
    "button",
    "mcp_server",
}


class AbyssPresetConfigTest(unittest.TestCase):
    def test_every_config_type_has_an_editor(self):
        task = object.__new__(AbyssPresetMixin)
        task.default_config, task.config_type, task.config_description = {}, {}, {}

        task.configure_abyss_preset()

        for key, spec in task.config_type.items():
            resolved = resolve_config_type(spec, task.default_config.get(key))
            self.assertTrue(resolved is None or resolved in EDITOR_TYPES, f"{key}: {resolved}")
        self.assertEqual(task.config_type[AbyssPresetMixin.CONF_UPPER_TEAM], {"min": 1, "max": 4})


if __name__ == "__main__":
    unittest.main()
