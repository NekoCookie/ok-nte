from ok import TaskDisabledException

from src.lw.fish_catch_ext import FishCatchingTaskMixin  # [lw]
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.NTEOneTimeTask import NTEOneTimeTask
from src.ui.icons import task_icon


class FishCatchingTask(FishCatchingTaskMixin, NTEOneTimeTask, BaseNTETask):  # [lw]
    """自动捕鱼小游戏任务, 与自动钓鱼任务独立。  # [lw]"""

    CONF_TIMEOUT_SECONDS = "捕鱼单轮超时"
    DEFAULT_ROUNDS = 0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.group_name = "活动"
        self.group_icon = task_icon("activity")
        self.name = "渔获大作战"
        self.description = "自动放技能点鱼, 背包满了去卖鱼再继续; 在可与NPC交互的位置启动"
        self.icon = task_icon("fish")
        self.add_rounds_config(default=self.DEFAULT_ROUNDS)
        self.default_config.update(
            {
                self.CONF_TIMEOUT_SECONDS: self.FISH_ROUND_TIMEOUT,
            }
        )
        self.config_description.update(
            {
                self.CONF_TIMEOUT_SECONDS: "单轮捕鱼最长运行时间, 超时后结束本轮",
            }
        )

    def run(self):
        super().run()
        self.start_fish_trace()  # [lw]
        try:
            return self.do_run()
        except TaskDisabledException:
            raise
        except Exception as exc:
            self.screenshot("fish_catching_unexpected_exception")
            self.log_error("FishCatchingTask error", exc)
            raise
        finally:
            self.stop_fish_trace()  # [lw]

    def do_run(self):
        self.start_rounds()
        while self.begin_round():
            prepare_ready = self.ensure_catch_prepare()
            if prepare_ready:
                self.click_catch_start()
            if not self.run_fish_catch_round(self.config.get(self.CONF_TIMEOUT_SECONDS)):
                self.add_failed("点击开始捕鱼后未进入捕鱼场景, 任务结束")
                break
            self.add_success()
            if self.has_remaining_rounds():
                ready = None
                for attempt in range(self.CATCH_START_RETRY_LIMIT):
                    ready = self.wait_for_catch_start(self.CATCH_START_WAIT_SECONDS)
                    if ready:
                        break
                    self.log_warning(
                        f"捕鱼结束后等待开始界面超时, 重试 {attempt + 1}/"
                        f"{self.CATCH_START_RETRY_LIMIT}"
                    )
                if not ready:
                    self.stop_rounds("捕鱼结束后未回到开始界面")
                    break
        self.finish_rounds()
