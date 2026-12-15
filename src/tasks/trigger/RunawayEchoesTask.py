"""[lw] 轨外回响辅助: 热键启停的活动辅助, 独立于角色自定义配置."""

from ok import TriggerTask
from ok.util.config import Config
from ok.util.file import get_relative_path

from src.lw.activity import (
    LEGACY_TASK_CONFIG,
    ActivityController,
    configure_activity,
    migrate_legacy_config,
    read_json,
)
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask
from src.ui.icons import task_icon


class RunawayEchoesTask(BaseNTETask, TriggerTask):  # [lw]
    CHECK_INTERVAL = 0.03
    # 热键名到虚拟键码的规则和角色自定义配置的手动按键一致。
    KEY_MAP = RequiemCombatConfigTask.KEY_MAP
    _get_vk_code = RequiemCombatConfigTask._get_vk_code
    _is_key_pressed = RequiemCombatConfigTask._is_key_pressed

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "轨外回响辅助"
        self.description = (
            "实验功能: 打开后按热键启动/停止; 自动躲避红色危险区与BOSS预警圈, "
            "按选卡优先级点选卡片和下一关"
        )
        self.icon = task_icon("activity")
        self.group_name = "活动"
        self.group_icon = task_icon("activity")
        configure_activity(self)
        self._activity = ActivityController(self)
        self._submitted = False

    def load_config(self):
        """首次打开时沿用拆分前在角色自定义配置里的值与开关, 已有自己的配置时不覆盖."""
        folder = Config.config_folder
        old_values = read_json(get_relative_path(folder, f"{LEGACY_TASK_CONFIG}.json"))
        migrate_legacy_config(old_values, folder)
        super().load_config()

    def run(self):
        if not self._submitted:
            if not hasattr(self._activity, "_pause_observer"):  # Bind once per task.
                self._activity.install_pause_diagnostics()
            self._submitted = True
            self.submit_periodic_task(self.CHECK_INTERVAL, self._loop)
        # Vision/input runs on the executor, not against its trigger scheduler.
        if self._activity.running:
            self._activity.process()
            return self._activity.running
        return False

    def _loop(self):
        if not self.enabled:
            self._activity.stop()
            self._submitted = False
            return False
        self._activity.poll()
        return True
