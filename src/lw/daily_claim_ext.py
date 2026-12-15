"""[lw] Daily-claim sub-item isolation and readable failure reasons."""

import re

from ok import TaskDisabledException

from src.Labels import Labels

F2_UNAVAILABLE_REASON = "F2面板未出现, 卡池更替期间F2可能暂时关闭"
# 活跃度面板左上角的活跃度数字(与 DailyTask.check_activity 同一区域), 满值
ACTIVITY_NUMBER_BOX = (0.184, 0.188, 0.256, 0.255)
ACTIVITY_FULL = 100
activity_number_re = re.compile(r"\d+")


class DailyClaimExtMixin:
    """Run each claim sub-item independently and report why a sub-item failed.

    ``failure_details`` is the protocol read by ``DailyRoutineTask`` for the
    failure summary, so no notification toast or exception is needed.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.failure_details: list[str] = []
        self._lw_claim_reason: str | None = None

    def lw_begin_claims(self):
        self.failure_details = []

    def lw_report_claim_failures(self):
        """Give the RU daily report the failed sub-items and their reasons."""

        if self.failure_details:
            self.set_daily_failure_reason("; ".join(self.failure_details))

    def lw_run_claim_item(self, name: str, claim) -> bool:
        """Run one sub-item; a failure is recorded and never stops later sub-items."""
        self._lw_claim_reason = None
        error_reason = None
        try:
            result = claim()
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_warning(f"{name}失败: {error}")
            error_reason = f"{type(error).__name__}: {error}"
            result = False
        if result is False:
            reason = self._lw_claim_reason or error_reason or "未完成"
            self.failure_details.append(f"{name}: {reason}")
        return result

    def lw_open_f2_panel(self):
        """Open F2 without the RU hotkey error toast; F2 can be absent between gacha pools."""
        if hasattr(self, "reset_to_false"):
            self.reset_to_false()
        if self.is_in_team():
            self.send_key("f2", after_sleep=1)
        panel = self.wait_panel(Labels.f2_panel)
        if not panel:
            self._lw_claim_reason = F2_UNAVAILABLE_REASON
            return None
        self.sleep(0.5)
        return panel

    def lw_no_activity_reward_box(self) -> bool:
        """No claimable activity reward: done when activity is already full, else a failure.

        12-04 19:23 activity was 100 with every reward claimed earlier in the day, yet
        the sub-item was reported as "未完成" because no claim box was found.
        """
        box = self.box_of_screen(*ACTIVITY_NUMBER_BOX, name="activity", hcenter=True)
        texts = self.ocr(box=box, match=activity_number_re)
        activity = int(activity_number_re.search(texts[0].name).group()) if texts else None
        if activity is not None and activity >= ACTIVITY_FULL:
            self.log_info(f"活跃度已满 {activity}, 奖励都已领过")
            return True
        self.log_error("无法找到活跃度奖励领取框")
        if activity is None:
            self._lw_claim_reason = "没找到可领的奖励, 活跃度数字也没认出来"
        else:
            self._lw_claim_reason = f"活跃度 {activity}/{ACTIVITY_FULL} 未满, 没有可领的奖励"
        return False
