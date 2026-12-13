"""[lw] 日常子任务的"今天无需执行": 不算失败, 不进"重试失败项", 结果里单独写原因。

子任务认清楚"今天已经做完/没东西可做"时调用 lw_skip_today(原因) 再返回 False,
日常任务看到原因就把这一项记为跳过(DailyRoutineExtMixin.lw_record_task_skip)。
认不清(比如体力没读出来)仍按失败处理。

日常任务在跑每一项前会把当天记录里这一项最后一次成功的时间放进 lw_today_success_at,
原因里据此补一句交叉验证, 只做说明, 不单靠记录改判。
"""

from __future__ import annotations

from ok import Logger

logger = Logger.get_logger(__name__)


class DailySkipMixin:
    lw_daily_skip_reason: str | None = None
    lw_today_success_at: str | None = None
    lw_stamina_text: str | None = None  # get_stamina 读到的"当前/上限", 没读出来为 None

    def lw_skip_today(self, reason: str) -> None:
        self.lw_daily_skip_reason = reason
        self.log_info(f"今天无需执行: {reason}")

    def lw_today_record_note(self, done_text: str, not_done_text: str) -> str:
        """当天记录交叉验证的说明: 今天成功过写 done_text(带时间), 否则写 not_done_text。"""
        success_at = getattr(self, "lw_today_success_at", None)
        if success_at:
            return f"今天 {success_at} {done_text}"
        return not_done_text

    def lw_stamina_short(self, stamina: int, cost: int) -> None:
        """体力不够打一次: 体力读清楚了算"今天无需执行", 没读出来仍算失败并写明。

        get_stamina 没认到字返回 -1, 认到字但不是"当前/上限"返回 0, 两种都不能当成体力不足。
        """
        text = getattr(self, "lw_stamina_text", None)
        if stamina < 0 or not text:
            self.log_warning("体力没识别出来, 不能确定是否体力不足", notify=True)
            return
        note = self.lw_today_record_note("已刷过", "今天的记录里没刷过, 体力可能用在了别处")
        self.lw_skip_today(f"体力不足 {text}, 打一次要 {cost}; {note}")
