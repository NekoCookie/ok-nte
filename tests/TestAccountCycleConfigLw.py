"""[lw] 换号重跑开关存在日常配置里; 旧版放在切换账号配置里的值迁移过来。"""

import json
import os
import tempfile
import unittest
from unittest.mock import patch

from ok.util.config import Config

from src.lw.daily_routine_ext import (
    CONF_ACCOUNT_CYCLE,
    CONF_SWITCH_BACK,
    DailyRoutineExtMixin,
    migrate_account_cycle_config,
)
from src.tasks.SwitchAccountTask import SwitchAccountTask

LEGACY_CYCLE = "日常跑完自动换号再跑一轮"
LEGACY_SWITCH_BACK = "第二轮跑完切回原账号"


class MigrateAccountCycleConfigTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()

    def write(self, name, values):
        with open(os.path.join(self.folder, f"{name}.json"), "w", encoding="utf-8") as f:
            json.dump(values, f, ensure_ascii=False)

    def read(self, name):
        with open(os.path.join(self.folder, f"{name}.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_moves_old_switch_values_into_daily_config(self):
        self.write("SwitchAccountTask", {"目标账号UID": "", LEGACY_CYCLE: True, LEGACY_SWITCH_BACK: True})
        self.write("DailyRoutineTask", {"存在失败时发送 BOT 通知": False})

        self.assertTrue(migrate_account_cycle_config(self.folder))

        self.assertEqual(
            self.read("DailyRoutineTask"),
            {"存在失败时发送 BOT 通知": False, CONF_ACCOUNT_CYCLE: True, CONF_SWITCH_BACK: True},
        )
        self.assertFalse(migrate_account_cycle_config(self.folder))

    def test_keeps_values_already_set_in_daily_config(self):
        self.write("SwitchAccountTask", {LEGACY_CYCLE: True})
        self.write("DailyRoutineTask", {CONF_ACCOUNT_CYCLE: False})

        self.assertFalse(migrate_account_cycle_config(self.folder))

        self.assertEqual(self.read("DailyRoutineTask"), {CONF_ACCOUNT_CYCLE: False})

    def test_nothing_to_move_without_old_values(self):
        self.write("SwitchAccountTask", {"目标账号UID": ""})

        self.assertFalse(migrate_account_cycle_config(self.folder))

        self.assertFalse(os.path.exists(os.path.join(self.folder, "DailyRoutineTask.json")))

    def test_switch_config_loading_first_does_not_lose_old_values(self):
        # 切换账号的配置一加载就丢掉旧键; 它在加载前也调用迁移, 所以加载顺序无关。
        self.write("SwitchAccountTask", {"目标账号UID": "1001", LEGACY_CYCLE: True})

        migrate_account_cycle_config(self.folder)
        switch = Config("SwitchAccountTask", {SwitchAccountTask.CONF_TARGET_UID: ""}, folder=self.folder)
        migrate_account_cycle_config(self.folder)
        daily = Config(
            "DailyRoutineTask", {CONF_ACCOUNT_CYCLE: False, CONF_SWITCH_BACK: False}, folder=self.folder
        )

        self.assertEqual(dict(switch), {SwitchAccountTask.CONF_TARGET_UID: "1001"})
        self.assertEqual(dict(daily), {CONF_ACCOUNT_CYCLE: True, CONF_SWITCH_BACK: False})


class _Loaded:
    def load_config(self):
        self.loaded = list(self.default_config)


class _Daily(DailyRoutineExtMixin, _Loaded):
    pass


class DailyAccountCycleSchemaTest(unittest.TestCase):
    def test_switches_are_declared_after_routine_settings(self):
        task = object.__new__(_Daily)
        task.default_config = {"Routine Items": [], "存在失败时发送 BOT 通知": True}
        task.config_description = {}
        task.config_type = {}

        with patch("src.lw.daily_routine_ext.migrate_account_cycle_config") as migrate:
            task.load_config()

        migrate.assert_called_once_with()

        self.assertEqual(task.loaded[-2:], [CONF_ACCOUNT_CYCLE, CONF_SWITCH_BACK])
        self.assertFalse(task.default_config[CONF_ACCOUNT_CYCLE])
        self.assertEqual(task.config_type[CONF_ACCOUNT_CYCLE]["sub_configs"], {True: [CONF_SWITCH_BACK]})

    def test_switch_account_task_no_longer_declares_cycle_switches(self):
        self.assertFalse(hasattr(SwitchAccountTask, "CONF_CYCLE_WITH_DAILY"))
        self.assertFalse(hasattr(SwitchAccountTask, "CONF_SWITCH_BACK"))


if __name__ == "__main__":
    unittest.main()
