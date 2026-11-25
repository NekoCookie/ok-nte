"""[lw] Report gift shortfalls to the daily routine so they can be retried."""

from src.Labels import Labels

# 2026-11-25: one click pair out of 76 was not taken by the game; the character was given up
# with two gifts unsent. Clicks run under BlockInput, so it was not the user's mouse.
GIFT_CLICK_RETRIES = 2


class GiftTaskExtMixin:
    """Expose unfinished gift profiles through the daily routine ``failure_details`` protocol.

    A profile that did not reach its target for a reason other than "already done" or
    "affection maxed" is a failure: e.g. the configured gift is used up, the counter
    could not be read or the character was not found in the list.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.failure_details: list[str] = []

    def lw_begin_gift_run(self) -> None:
        """Forget an earlier run so a raised error cites only this run."""
        self.failure_details = []

    def lw_give_with_retry(self, gift_box, previous_count: int) -> bool:
        """Give one gift; when the counter did not drop, select the gift and send it again."""
        for retry in range(GIFT_CLICK_RETRIES + 1):
            if retry:
                remaining = self._read_character_gift_remaining()
                if remaining is not None and remaining < previous_count:
                    return True  # it went through, the counter was just late
                if self.find_one(Labels.unlimit_gift, box=self.get_unlimit_gift_box(gift_box)):
                    return False  # _give_once refused on purpose; clicking again won't help
                self.log_info(f"送出后剩余次数没减少, 重新选礼物再送 (第 {retry} 次重试)")
            if self._give_once(gift_box, previous_count):
                return True
        return False

    def lw_gift_result(self, summary: dict) -> bool:
        self.failure_details = list(summary["failed"])
        return not self.failure_details
