import unittest
from types import SimpleNamespace
from unittest import mock

from src.lw.daily_claim_ext import DailyClaimExtMixin


class _ClaimTask(DailyClaimExtMixin):
    def __init__(self, ocr_text):
        super().__init__()
        self.box_of_screen = mock.Mock(return_value="activity_box")
        self.ocr = mock.Mock(return_value=[SimpleNamespace(name=ocr_text)] if ocr_text else [])
        self.log_info = mock.Mock()
        self.log_error = mock.Mock()


class TestNoActivityRewardBox(unittest.TestCase):
    def test_full_activity_already_claimed_is_done(self):
        # 2026-12-04 19:23: activity 100, every reward claimed earlier, reported as "未完成".
        task = _ClaimTask("100")

        self.assertTrue(task.lw_no_activity_reward_box())
        self.assertIsNone(task._lw_claim_reason)
        task.log_error.assert_not_called()

    def test_unfinished_activity_names_the_number(self):
        task = _ClaimTask("80")

        self.assertFalse(task.lw_no_activity_reward_box())
        self.assertEqual(task._lw_claim_reason, "活跃度 80/100 未满, 没有可领的奖励")

    def test_unreadable_number_is_a_failure(self):
        task = _ClaimTask(None)

        self.assertFalse(task.lw_no_activity_reward_box())
        self.assertIn("没认出来", task._lw_claim_reason)

    def test_reason_reaches_the_failure_summary(self):
        task = _ClaimTask("60")

        task.lw_run_claim_item("活跃度奖励", task.lw_no_activity_reward_box)

        self.assertEqual(task.failure_details, ["活跃度奖励: 活跃度 60/100 未满, 没有可领的奖励"])


if __name__ == "__main__":
    unittest.main()
