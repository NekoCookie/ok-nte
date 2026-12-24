"""[lw] Line selection of the three-line last station (Off-Track Realm).

Its detail page starts nothing until one of 上行线/中行线/下行线 is clicked (user 2026-12-25),
and each line shows its own "未通关". What the game shows after one line is won was not
recorded yet, so every way on is handled: the detail page, the next line loading by itself,
and staying in the won stage, which is left through the attendant.
"""

from dataclasses import dataclass

from src.utils import clock

HALF_UPPER = "上行线"
HALF_MIDDLE = "中行线"  # the last station has three halves (seen 2026-12-25)
HALF_LOWER = "下行线"
HALVES = (HALF_UPPER, HALF_MIDDLE, HALF_LOWER)

# On the detail page: line names left, "未通关" right, both on the row above the avatars.
LINE_NAME_MAX_X = 0.45
LINE_STATUS_MIN_X = 0.80
LINE_ROW_TOLERANCE = 0.03
# The free card area between the avatars and the "+" button, below the line name.
LINE_CLICK_X = 0.731
LINE_STATUS_NAMES = {True: "通关", False: "未通关", None: "未读出"}
LINE_CLICK_DY = 0.0995


@dataclass(frozen=True)
class StationLine:
    half: str
    y: float  # center of the name row as a frame ratio
    cleared: bool | None  # None when the status text was not read


def _name(box) -> str:
    return "".join((getattr(box, "name", "") or "").split())


def parse_station_lines(texts, width, height) -> list[StationLine]:
    """The three lines of the detail page in screen order, or [] on any other page."""
    texts = list(texts or [])
    names, statuses = {}, []
    for text in texts:
        x = (text.x + text.width / 2) / width
        y = (text.y + text.height / 2) / height
        name = _name(text)
        if x <= LINE_NAME_MAX_X:
            half = next((h for h in HALVES if h[:2] in name), None)
            if half:
                names[half] = y
        elif x >= LINE_STATUS_MIN_X and "通关" in name:
            statuses.append((y, "未" not in name))
    if set(names) != set(HALVES):
        return []
    lines = []
    for half, y in sorted(names.items(), key=lambda item: item[1]):
        cleared = next((c for sy, c in statuses if abs(sy - y) <= LINE_ROW_TOLERANCE), None)
        lines.append(StationLine(half, y, cleared))
    return lines


class AbyssLinesMixin:
    LINES_ROI = (0.35, 0.18, 0.91, 0.67)
    START_PAGE_TIMEOUT = 40
    MAX_WINS_PER_LINE = 2
    # A second click could clear the selection, so the pair of clicks is not hurried.
    START_PRESS_INTERVAL = 3.0

    # Lines still to play, read from the detail page; None until such a page was seen.
    _abyss_lines_left = None
    _abyss_lines_won = ()
    _abyss_start_pressed = None

    def _abyss_reset_lines(self):
        self._abyss_lines_left = None
        self._abyss_lines_won = ()

    def abyss_read_lines(self) -> list[StationLine]:
        return parse_station_lines(self._abyss_ocr(self.LINES_ROI), self.width, self.height)

    def abyss_press_start(self, start) -> bool:
        """Press "开始挑战", on a three-line page after choosing a line.

        False when every line has been played, so there is nothing left to start.
        """
        now = clock.now()
        if (
            self._abyss_start_pressed is not None
            and now - self._abyss_start_pressed < self.START_PRESS_INTERVAL
        ):
            return True
        if lines := self.abyss_read_lines():
            line = self._abyss_choose_line(lines)
            if line is None:
                return False
            status = ", ".join(
                f"{item.half}{LINE_STATUS_NAMES[item.cleared]}"
                for item in lines
            )
            self.log_info(f"终点站选择{line.half} ({status})")
            self.operate_click(LINE_CLICK_X, line.y + LINE_CLICK_DY, after_sleep=0.6)
        self.operate_click(start)
        self._abyss_start_pressed = clock.now()
        return True

    def _abyss_choose_line(self, lines) -> StationLine | None:
        """The first line the page shows as not cleared; on a page without any, a cleared
        station is replayed for its stars, each line once."""
        open_lines = [line for line in lines if line.cleared is False]
        if not open_lines:
            open_lines = [line for line in lines if line.half not in self._abyss_lines_won]
        self._abyss_lines_left = {line.half for line in open_lines}
        if not open_lines:
            return None
        line = open_lines[0]
        if self._abyss_lines_won.count(line.half) >= self.MAX_WINS_PER_LINE:
            self.abyss_abort(f"{line.half}已打赢 {self.MAX_WINS_PER_LINE} 次, 页面仍显示未通关")
        return line

    def _abyss_line_done(self, half) -> bool:
        """Note a won line; True when no other line is known to be left."""
        self._abyss_lines_won = (*self._abyss_lines_won, half)
        if self._abyss_lines_left is None:
            return False
        self._abyss_lines_left.discard(half)
        return not self._abyss_lines_left
