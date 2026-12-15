"""[lw] Resend a gift whose click the game did not take."""

from src.Labels import Labels

# 2026-11-25: one click pair out of 76 was not taken by the game; the character was given up
# with two gifts unsent. Clicks run under BlockInput, so it was not the user's mouse.
GIFT_CLICK_RETRIES = 2


class GiftTaskExtMixin:
    """Resend a gift whose click the game did not take."""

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
