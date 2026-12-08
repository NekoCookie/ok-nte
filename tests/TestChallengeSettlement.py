import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

from src.combat.BaseCombatTask import BaseCombatTask
from src.lw.nte_task_ext import NTETaskExtMixin


def make_combat_task(texts=()):
    task = BaseCombatTask.__new__(BaseCombatTask)
    task._in_combat = True
    task._last_restart_dialog_check = 0.0
    task._restart_dialog_checking = False
    task.get_task_by_class = lambda _cls: None
    task.ocr = mock.MagicMock(return_value=[SimpleNamespace(name=t) for t in texts])

    @contextmanager
    def skip_sleep_checks():
        yield SimpleNamespace(all=False)

    task.skip_sleep_checks = skip_sleep_checks
    task.log_info = mock.MagicMock()
    return task


class TestChallengeSuccessEndsRetarget(unittest.TestCase):
    def test_won_banner_stops_the_end_of_combat_retarget(self):
        # Live 2026-11-05: the banner was up while the retarget kept turning for 12s.
        self.assertTrue(make_combat_task(texts=("挑战成功",)).lw_retarget_interrupt())

    def test_retarget_goes_on_without_the_banner(self):
        self.assertFalse(make_combat_task(texts=("挑战",)).lw_retarget_interrupt())
        self.assertFalse(make_combat_task().lw_retarget_interrupt())


class _SettlementTask(NTETaskExtMixin):
    width, height = 2560, 1440

    def __init__(self, ocr_results):
        self.ocr_results = list(ocr_results)
        self.box_of_screen = lambda *args: args
        self.operate_click = mock.Mock()

    def ocr(self, box=None, match=None):
        return self.ocr_results.pop(0) if len(self.ocr_results) > 1 else self.ocr_results[0]

    def wait_until(self, condition, time_out, settle_time=0):
        return condition()


BUTTON = SimpleNamespace(name="再次挑战", x=1517, y=1226, width=143, height=40)


class TestSettlementButton(unittest.TestCase):
    def test_button_is_clicked_by_caption_until_the_page_leaves(self):
        # Seen, still there after the first click (lost), gone after the second.
        task = _SettlementTask([[BUTTON], [BUTTON], [BUTTON], []])

        self.assertTrue(task.lw_click_settlement_button("再次挑战", (0.621, 0.864)))
        self.assertEqual(task.operate_click.call_count, 2)
        task.operate_click.assert_called_with(BUTTON)

    def test_missing_caption_falls_back_to_the_old_position(self):
        task = _SettlementTask([[]])

        self.assertFalse(task.lw_click_settlement_button("再次挑战", (0.621, 0.864)))
        task.operate_click.assert_called_once_with(0.621, 0.864)

    def test_gives_up_after_a_bounded_number_of_clicks(self):
        task = _SettlementTask([[BUTTON]])

        self.assertFalse(task.lw_click_settlement_button("再次挑战", (0.621, 0.864)))
        self.assertEqual(task.operate_click.call_count, 5)


CLAIM = SimpleNamespace(name="claim", x=900, y=920, width=40, height=40)
CLAIM_RIGHT = SimpleNamespace(name="claim", x=1560, y=920, width=40, height=40)
for _claim in (CLAIM, CLAIM_RIGHT):
    _claim.copy = mock.Mock(return_value=("click", _claim.x))


class _ClaimTask(_SettlementTask):
    def __init__(self, ocr_results, claims_seen):
        super().__init__(ocr_results)
        self.claims_seen = list(claims_seen)
        self.frame = None
        self.log_info = mock.Mock()
        self.log_warning = mock.Mock()

    def find_all_claim(self):
        return self.claims_seen.pop(0) if len(self.claims_seen) > 1 else self.claims_seen[0]


class TestClaimSettlement(unittest.TestCase):
    def test_settlement_shown_after_the_claim(self):
        task = _ClaimTask([[BUTTON]], [[]])

        self.assertTrue(task.lw_confirm_claim_settlement(double=True))
        task.operate_click.assert_not_called()

    def test_claim_still_shown_is_clicked_again_on_the_same_side(self):
        # Live 12-08 23:56: the claim click was lost and the task went on as if claimed.
        task = _ClaimTask([[], [BUTTON]], [[CLAIM, CLAIM_RIGHT]])

        self.assertTrue(task.lw_confirm_claim_settlement(double=True))
        task.operate_click.assert_called_once_with(("click", CLAIM_RIGHT.x))

    def test_no_settlement_and_no_claim_counts_as_not_claimed(self):
        task = _ClaimTask([[]], [[]])

        self.assertFalse(task.lw_confirm_claim_settlement(double=False))
        task.operate_click.assert_not_called()

    def test_gives_up_after_a_bounded_number_of_claim_clicks(self):
        task = _ClaimTask([[]], [[CLAIM, CLAIM_RIGHT]])

        self.assertFalse(task.lw_confirm_claim_settlement(double=False))
        self.assertEqual(task.operate_click.call_count, 2)
        task.operate_click.assert_called_with(("click", CLAIM.x))


if __name__ == "__main__":
    unittest.main()
