"""[lw] 从游戏背包读养成材料的数量。

背包"道具"页 7 列, 一屏 4 行。每个格子底部有品质色条, 先按色条定出格子和品质, 再和同品质的
材料图标比对: 同一种材料的绿蓝紫三档图标几乎一样, 不看颜色会把绿档认成背包里没有的紫档。
除了最后一行每行都要满 7 格, 而且翻到底了, 才算读完, 免得漏掉的材料被当成 0。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from ok import get_path_relative_to_exe

from src.lw.cultivation_plan import GOLD, TRACKED_ITEMS
from src.lw.hunter_treasure import save_diag_frame

# 以下像素都按 2560x1440
COLUMNS = tuple(254 + 220 * i for i in range(7))
ROW_PITCH = 260
FIRST_BOTTOM = 416  # 没翻动时第一行色条的底边
CELL = 192
GRID = (216, 1252)  # 格子区域的上下边
BAR_HALF_WIDTH = 50
BAR_MIN_HEIGHT = 5
PILL = (-90, 15, 180, 38)  # 数量条, 相对色条底部中点
PILL_LIMIT = 1258  # 翻到底时最后一行的数量条露到这里
COUNT_TOLERANCE = 10  # 页面写 98 实际 95 格 (2026-12-30), 总数只防漏掉一大段
HUES = {"gold": 22, "purple": 158, "blue": 113, "green": 86}
TIER_QUALITY = {"1": "green", "2": "blue", "3": "purple"}
TITLE_BOX = (0.055, 0.03, 0.10, 0.08)
COUNT_BOX = (0.065, 0.118, 0.155, 0.148)
GOLD_BOX = (0.628, 0.036, 0.697, 0.078)
FIRST_TAB = (0.207, 0.064)
SCROLL_POINT = (0.357, 0.486)

MATCH_SCALE = 3
MATCH_THRESHOLD = 0.66  # 实测 180 格: 对的最低 0.80, 不是养成材料的最高 0.53
SCROLL_NOTCHES = 16  # 一格约 43 像素, 共约 685; 要小于 JOIN 的上沿才接得上
JOIN = (740, 1000)  # 用上一屏的这一条在下一屏里找位移, 相对格子区域
JOIN_THRESHOLD = 0.9  # 实测接得上 0.97 以上, 接不上 0.7 以下
MAX_PAGES = 40

class BagReadError(RuntimeError):
    """背包没读完整; 不能把没读到的材料当成 0。"""


@dataclass(frozen=True)
class Cell:
    column: int
    bottom: int  # 色条底边, 1440p 像素
    quality: str
    item: str | None


def quality_of(item: str) -> str:
    return "purple" if item.startswith("Worldboss_") else TIER_QUALITY[item[-1]]


@lru_cache(maxsize=1)
def icons_by_quality() -> dict[str, list]:
    folder = Path(get_path_relative_to_exe("assets", "lw_cultivation"))
    size = (CELL // MATCH_SCALE,) * 2
    icons: dict[str, list] = {quality: [] for quality in HUES}
    for item in sorted(TRACKED_ITEMS - {GOLD}):
        image = cv2.imdecode(np.fromfile(folder / f"{item}.png", np.uint8), cv2.IMREAD_UNCHANGED)
        image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        mask = (image[..., 3] > 200).astype(np.uint8)
        icons[quality_of(item)].append((item, image[..., :3], mask))
    return icons


def _bars(hsv, x) -> list[tuple[int, str]]:
    strip = hsv[GRID[0] : GRID[1], x - BAR_HALF_WIDTH : x + BAR_HALF_WIDTH]
    hue, saturation, value = (strip[..., i] for i in range(3))
    solid = (
        (saturation.min(1) > 130)
        & (value.min(1) > 150)
        & (hue.max(1).astype(int) - hue.min(1) < 6)
    )
    found, start = [], None
    for y, on in enumerate(np.append(solid, False)):
        if on and start is None:
            start = y
        elif not on and start is not None:
            if y - start >= BAR_MIN_HEIGHT:
                tone = int(np.median(hue[y - 3 : y]))
                quality = next((q for q, h in HUES.items() if abs(tone - h) <= 6), None)
                if quality:
                    found.append((GRID[0] + y - 1, quality))
            start = None
    return found


def identify(cell, quality) -> str | None:
    """cell 是 1440p 的整格图像 (四周多留 6 像素)。"""
    small = cv2.resize(
        cell, None, fx=1 / MATCH_SCALE, fy=1 / MATCH_SCALE, interpolation=cv2.INTER_AREA
    )
    best, best_score = None, MATCH_THRESHOLD
    for item, icon, mask in icons_by_quality()[quality]:
        result = cv2.matchTemplate(small, icon, cv2.TM_CCOEFF_NORMED, mask=mask)
        score = float(np.nan_to_num(result, posinf=0, neginf=0).max())
        if score > best_score:
            best, best_score = item, score
    return best


def to_1440p(frame):
    height, width = frame.shape[:2]
    image = frame[..., :3]
    if (width, height) != (2560, 1440):
        image = cv2.resize(image, (2560, 1440), interpolation=cv2.INTER_AREA)
    return image


def read_cells(image) -> list[Cell]:
    """一屏里整格都露出来的格子, 从上到下从左到右; 数量条被裁掉的不算。"""
    band = image[:, : COLUMNS[-1] + CELL]
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    cells = []
    for column, x in enumerate(COLUMNS):
        for bottom, quality in _bars(hsv, x):
            top = bottom - CELL + 1
            if top < GRID[0] or bottom + PILL[1] + PILL[3] > PILL_LIMIT:
                continue
            crop = image[top - 6 : bottom + 7, x - CELL // 2 - 6 : x + CELL // 2 + 6]
            cells.append(Cell(column, bottom, quality, identify(crop, quality)))
    return sorted(cells, key=lambda c: (round(c.bottom / 40), c.column))


def _grid(image):
    grid = image[GRID[0] : GRID[1], COLUMNS[0] - 100 : COLUMNS[-1] + 100]
    return cv2.cvtColor(
        cv2.resize(grid, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY
    )


def scrolled_by(before, after) -> int | None:
    """往下翻了多少像素 (1440p, 精度 4); 0 是没动, None 是接不上。"""
    top, bottom = (y // 4 for y in JOIN)
    strip = _grid(before)[top:bottom]
    result = cv2.matchTemplate(_grid(after), strip, cv2.TM_CCOEFF_NORMED)
    _, score, _, (_, y) = cv2.minMaxLoc(result)
    return (top - y) * 4 if score > JOIN_THRESHOLD else None


def parse_amount(text: str | None) -> int | None:
    text = re.sub(r"[,\uff0c.\s]", "", text or "")
    return int(text) if re.fullmatch(r"\d{1,9}", text) else None


def last_row_open(seen) -> bool:
    """最后一行没满 7 格, 后面不会再有了。"""
    last = max((row for row, _ in seen), default=0)
    return bool(seen) and sum(row == last for row, _ in seen) < len(COLUMNS)


def check_complete(seen, total) -> None:
    last = max((row for row, _ in seen), default=0)
    missing = [(r, c) for r in range(last) for c in range(len(COLUMNS)) if (r, c) not in seen]
    if missing or total - len(seen) > COUNT_TOLERANCE:
        raise BagReadError(f"背包没读完整: 页面写 {total}, 读到 {len(seen)} 格, 中间缺 {missing[:5]}")


class BagReader:
    """在大世界里打开背包读全部养成材料; 读完关掉背包。"""

    def __init__(self, task):
        self.task = task

    def read(self) -> dict[str, int]:
        task = self.task
        timer = task.clock.timer(timeout=60)
        try:
            image, total = self._open()
            amounts = {GOLD: self._gold()}
            amounts |= self._read_pages(image, total)
        finally:
            task.ensure_main()
        task.log_info(f"背包读取完成: {total} 格, 用时 {timer.elapsed():.1f} 秒")
        return {item: amounts.get(item, 0) for item in TRACKED_ITEMS}

    def _open(self):
        task = self.task
        task.ensure_main(check_exit=True)

        def opened():
            title = task.ocr(*TITLE_BOX)
            return any("背包" in box.name for box in title)

        def press():
            task.send_key("b", after_sleep=0.5)
            return task.wait_until(opened, time_out=3)

        if not task.retry_on_action(press, reset_action=task.ensure_main):
            raise BagReadError("按 B 没能打开背包")
        for _ in range(3):
            if total := self._total():
                return self._still(), total
            task.operate_click(*FIRST_TAB, after_sleep=0.6)
            task.next_frame()
        raise BagReadError("没找到背包的道具页")

    def _still(self):
        """等打开背包的动画放完: 连着两张画面的格子区域一样才算。"""
        task = self.task
        timer, last = task.clock.timer(timeout=3), None
        while not timer.expired():
            image = to_1440p(task.next_frame())
            grid = _grid(image)
            if last is not None and cv2.absdiff(grid, last).mean() < 0.5:
                return image
            last = grid
            task.sleep(0.1)
        raise BagReadError("背包画面一直在动")

    def _total(self) -> int | None:
        text = "".join(box.name for box in self.task.ocr(*COUNT_BOX))
        found = re.search(r"道具\s*(\d+)\s*/\s*\d+", text)
        return int(found[1]) if found else None

    def _gold(self) -> int:
        for _ in range(3):
            text = "".join(box.name for box in self.task.ocr(*GOLD_BOX))
            if (value := parse_amount(text)) is not None:
                return value
            self.task.sleep(0.2)
            self.task.next_frame()
        raise BagReadError("甲硬币数量没读出来")

    def _read_pages(self, image, total) -> dict[str, int]:
        amounts, seen, offset = {}, set(), 0
        for _ in range(MAX_PAGES):
            new = []
            for cell in read_cells(image):
                place = (round((cell.bottom + offset - FIRST_BOTTOM) / ROW_PITCH), cell.column)
                if place not in seen:
                    seen.add(place)
                    new.append(cell)
            amounts |= self._amounts(image, [cell for cell in new if cell.item])
            if last_row_open(seen):
                break
            image, moved = self._scroll(image)
            if not moved:
                break
            offset += moved
        check_complete(seen, total)
        return amounts

    def _amounts(self, image, cells) -> dict[str, int]:
        from ok import Box

        dx, dy, width, height = PILL
        boxes = [Box(COLUMNS[c.column] + dx, c.bottom + dy, width, height) for c in cells]
        result = {}
        for cell, line in zip(cells, self.task.ocr_batch(boxes, frame=image)):
            value = parse_amount(line.name if line else None)
            if value is None:
                raise BagReadError(f"{cell.item} 的数量没读出来")
            result[cell.item] = value
        return result

    def _scroll(self, before):
        """翻一屏, 返回停稳后的画面和位移; 连翻两次都不动就是到底了, 位移为 0。"""
        task = self.task
        x, y = (round(v * s) for v, s in zip(SCROLL_POINT, (task.width, task.height)))
        last = None
        for _ in range(2):
            task.operate(lambda: task.scroll(x, y, count=-SCROLL_NOTCHES), block=True)
            timer = task.clock.timer(timeout=1.2)
            while not timer.expired():
                task.sleep(0.08)
                image = to_1440p(task.next_frame())
                moved = scrolled_by(before, image)
                if moved and moved == last:
                    return image, moved
                last = moved
        if last == 0:
            return before, 0
        names = [save_diag_frame(frame, f"bag_{n}") for n, frame in (("a", before), ("b", image))]
        raise BagReadError(f"背包往下翻后和上一屏接不上, 现场图 {names}")
