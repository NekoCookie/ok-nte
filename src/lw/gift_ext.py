"""[lw] Report gift shortfalls to the daily routine so they can be retried."""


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

    def lw_gift_result(self, summary: dict) -> bool:
        self.failure_details = list(summary["failed"])
        return not self.failure_details
