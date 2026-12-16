from ok import TaskDisabledException

from src.lw.city_tycoon import CityTycoonTaskMixin  # [lw]
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.NTEOneTimeTask import NTEOneTimeTask
from src.ui.icons import task_icon


class CityTycoonTask(CityTycoonTaskMixin, NTEOneTimeTask, BaseNTETask):  # [lw]
    """[lw] 铺满全城活动: 卡牌商店按价格从高到低买卡, 钱不够后点下一关."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "铺满全城"
        self.description = "卡牌商店里按价格从高到低买卡(每次商店先试最贵的策略卡, 提示槽位不足后先买一块地块并贴着已有地块放, 其他都买不起时再买卡包), 买不起后点下一关; 选关界面点选择; 出牌界面一键出牌, 手牌变少后结算, 出现提前通关就点; N选M选牌界面从中间选起再点已选; 其他界面按配置文字OCR点击; 在活动界面启动"
        self.icon = task_icon("activity")
        self.group_name = "活动"
        self.group_icon = task_icon("activity")
        self.configure_city_tycoon()

    def run(self):
        super().run()
        try:
            self.city_tycoon_run()
        except TaskDisabledException:
            pass
        except Exception as e:
            self.screenshot("city_tycoon_unexpected_exception")
            self.log_error("CityTycoonTask Error", e)
