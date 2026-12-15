from ok import TaskDisabledException

from src.combat.BaseCombatTask import BaseCombatTask
from src.lw.cake_guard_ext import CakeGuardTaskMixin  # [lw]
from src.tasks.NTEOneTimeTask import NTEOneTimeTask
from src.ui.icons import task_icon


class CakeGuardTask(CakeGuardTaskMixin, NTEOneTimeTask, BaseCombatTask):  # [lw]
    """自动炭团: 守卫蛋糕, 脱战后回到蛋糕旁, 卡片按OCR文字优先级选择.  # [lw]"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "自动炭团"
        self.description = "守卫蛋糕: 进战斗自动战斗, 丢失目标后朝怪物血条走回蛋糕, 卡片按配置文字OCR点击"
        self.icon = task_icon("activity")
        self.group_name = "活动"
        self.group_icon = task_icon("activity")
        self.configure_cake_guard()

    def run(self):
        super().run()
        try:
            self.cake_guard_run()
        except TaskDisabledException:
            pass
        except Exception as e:
            self.screenshot("cake_guard_unexpected_exception")
            self.log_error("CakeGuardTask Error", e)
