from ok import TaskDisabledException

from src.lw.hide_seek_ext import HideSeekTaskMixin  # [lw]
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.NTEOneTimeTask import NTEOneTimeTask
from src.ui.icons import task_icon


class HideSeekTask(HideSeekTaskMixin, NTEOneTimeTask, BaseNTETask):  # [lw]
    """徊影憧憧活动挂机任务, 自动点击开始匹配循环对局。  # [lw]"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "自动捉迷藏"
        self.description = "徊影憧憧活动自动挂机: 自动点击开始匹配, 对局结束自动开始下一局"
        self.icon = task_icon("activity")
        self.group_name = "都市闲趣"
        self.group_icon = task_icon("city_fun")
        self.add_rounds_config(default=0)

    def run(self):
        super().run()
        try:
            return self.do_run()
        except TaskDisabledException:
            raise
        except Exception as exc:
            self.screenshot("hide_seek_unexpected_exception")
            self.log_error("HideSeekTask error", exc)
            raise

    def do_run(self):
        start_score = None
        self.start_rounds()
        while self.begin_round():
            button = self.wait_for_start_button(time_out=60)
            if button is None:
                self.add_failed("未识别到开始匹配按钮, 任务结束")
                break
            score = self.read_match_score()
            if score is not None:
                current, score_total = score
                self.info_set("当前积分", f"{current}/{score_total}")
                if start_score is None:
                    start_score = current
                    self.info_set("起始积分", current)
                    self.log_info(f"启动时初始积分: {current}/{score_total}")
                elif current > start_score:
                    self.info_set("自动获取积分", current - start_score)
                    self.log_info(
                        f"当前积分 {current}/{score_total}, 自动累计获取 {current - start_score}"
                    )
            else:
                self.log_warning("本轮积分识别失败, 未更新积分信息")
            self.operate_click(button, action_name="hide_seek_start_match", interval=1)
            self.wait_enter_match()
            self.wait_round_end()
            self.add_success()
            self.log_round_info("挂机结束")
        self.finish_rounds()
