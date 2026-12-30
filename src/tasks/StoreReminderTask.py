from ok import TaskDisabledException

from src.lw.store_reminder import StoreReminderMixin
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.NTEOneTimeTask import NTEOneTimeTask


class StoreReminderTask(StoreReminderMixin, NTEOneTimeTask, BaseNTETask):
    """[lw] 商店提醒: 迷迭兑换和猎人交易所到货、异境回收站还有买得起的东西就发通知, 只看不买。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "商店提醒"
        self.description = (
            "迷迭兑换的骰子和钥匙、猎人交易所的钥匙和环石到货, "
            "或异境回收站还有买得起的东西时发通知, 不会自动购买"
        )
        self.visible = False

    def run(self):
        super().run()
        try:
            self.do_run()
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_error("StoreReminderTask error", e, notify=True)
            raise
