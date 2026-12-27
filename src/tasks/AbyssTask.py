from ok import TaskDisabledException

from src.combat.BaseCombatTask import BaseCombatTask
from src.lw.abyss_daily import AbyssDailyMixin  # [lw]
from src.lw.abyss_ext import AbyssAbort, AbyssTaskMixin  # [lw]
from src.tasks.NTEOneTimeTask import NTEOneTimeTask
from src.ui.icons import task_icon


class AbyssTask(AbyssDailyMixin, AbyssTaskMixin, NTEOneTimeTask, BaseCombatTask):  # [lw]
    """轨外之境自动挑战, 从第一个未满星站点开始逐站推进。  # [lw]"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "轨外之境"
        self.description = "轨外之境: 从首个未满星站点开始自动挑战, 通关后找乘务员去下一站"
        self.icon = task_icon("ghost_train")
        self.configure_abyss()

    def run(self):
        super().run()
        try:
            self.abyss_run()
        except TaskDisabledException:
            pass
        except AbyssAbort as e:
            self.screenshot("abyss_abort")
            self.log_error(f"轨外之境停止: {e}", notify=True)
        except Exception as e:
            self.screenshot("abyss_unexpected_exception")
            self.log_error("AbyssTask Error", e)
