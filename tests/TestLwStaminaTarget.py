import unittest

from src.tasks.BaseStaminaTask import BaseStaminaTask, DailyActivity


class TestLwStaminaTarget(unittest.TestCase):
    """User 2026-12-18: a target above the daily 180 is today's total consumption.

    RU skips once 180 is used or activity reaches 100, whatever the target; with a 320
    target the anomaly domain was skipped after the pilgrimage used 180.
    """

    def test_target_above_daily_requirement_counts_todays_total(self):
        remaining = BaseStaminaTask.calculate_remaining_stamina(DailyActivity(180, 100), 320)
        self.assertEqual(remaining, 140)

    def test_target_above_daily_requirement_is_done_once_reached(self):
        self.assertEqual(
            BaseStaminaTask.calculate_remaining_stamina(DailyActivity(320, 100), 320), 0
        )

    def test_target_above_daily_requirement_needs_todays_consumption(self):
        with self.assertRaises(ValueError):
            BaseStaminaTask.calculate_remaining_stamina(DailyActivity(None, 100), 320)

    def test_target_up_to_daily_requirement_keeps_ru_early_skip(self):
        self.assertEqual(
            BaseStaminaTask.calculate_remaining_stamina(DailyActivity(None, 100), 180), 0
        )
        self.assertEqual(
            BaseStaminaTask.calculate_remaining_stamina(DailyActivity(150, 100), 160), 0
        )


if __name__ == "__main__":
    unittest.main()
