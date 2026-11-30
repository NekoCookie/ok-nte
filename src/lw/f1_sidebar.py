"""[lw] F1 探索指南左侧栏: 识别图标位置后点击, 以目标页面特征确认点对.

游戏更新会调整侧栏图标的数量和顺序, 固定坐标随之失效(2026-11 版本活跃度和副本入口都下移).
这里先在侧栏区域按亮度找出所有图标, 从上次点对的位置或预估位置最近的图标开始逐个点,
直到目标页面的特征出现; 点对的位置记住, 之后直接用.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from ok import Logger

from src.Labels import Labels

logger = Logger.get_logger(__name__)

# Sidebar column in screen ratios; measured on 2560x1440 screenshots of the 2026-11 build.
SIDEBAR_ROI = (0.035, 0.14, 0.078, 0.88)
# Unselected icons are gray (~82) on a near-black bar (~15); the selected one is white.
ICON_GRAY_THRESHOLD = 45
ICON_MIN_HEIGHT = 0.012  # drops stray bright pixels
ICON_MERGE_GAP = 0.008  # joins a glyph split by a thin dark gap
STAMINA_ICON_BOX = (0.785, 0.022, 0.814, 0.076)
# The page title left of the list; "敌影清剿" also shows the stamina icon, so the icon alone
# took it for the domain page (2026-11-30: learned y=0.8181 and every later run opened it).
PAGE_TITLE_BOX = (0.10, 0.12, 0.30, 0.18)
NOT_DOMAIN_TITLES = ("敌影清剿",)
VERIFY_TIMEOUT = 2.5
# Right after a game start the right page loaded slower than 2.5s and its icon was skipped
# (2026-11-30). Instead of waiting longer on every click, a round where no icon opened the
# page is retried once, again starting from the most likely icon.
CLICK_ROUNDS = 2


@dataclass(frozen=True)
class SidebarPage:
    name: str
    hint_y: float  # where the icon sat in the 2026-11 build; only orders the candidates


ACTIVITY = SidebarPage("activity", 0.3063)
DOMAIN = SidebarPage("domain", 0.5625)

_learned_y: dict[str, float] = {}


def find_sidebar_icons(frame) -> list[tuple[float, float]]:
    """Return ``(x, y)`` screen ratios of the icon centers in the F1 sidebar, top to bottom."""
    height, width = frame.shape[:2]
    left, top = int(width * SIDEBAR_ROI[0]), int(height * SIDEBAR_ROI[1])
    right, bottom = int(width * SIDEBAR_ROI[2]), int(height * SIDEBAR_ROI[3])
    roi = frame[top:bottom, left:right]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
    mask = gray > ICON_GRAY_THRESHOLD
    rows = np.flatnonzero(mask.sum(axis=1) > 2)
    if rows.size == 0:
        return []

    merge_gap = max(1, int(height * ICON_MERGE_GAP))
    segments = []
    start = previous = int(rows[0])
    for row in rows[1:]:
        row = int(row)
        if row - previous > merge_gap:
            segments.append((start, previous))
            start = row
        previous = row
    segments.append((start, previous))

    icons = []
    min_height = height * ICON_MIN_HEIGHT
    for seg_top, seg_bottom in segments:
        if seg_bottom - seg_top + 1 < min_height:
            continue
        columns = np.flatnonzero(mask[seg_top : seg_bottom + 1].any(axis=0))
        x = (left + float(np.median(columns))) / width
        y = (top + (seg_top + seg_bottom) / 2) / height
        icons.append((x, y))
    return icons


def order_candidates(icons, page: SidebarPage) -> list[tuple[float, float]]:
    """Try the icon nearest to the last confirmed (or hinted) position first."""
    target_y = _learned_y.get(page.name, page.hint_y)
    return sorted(icons, key=lambda icon: abs(icon[1] - target_y))


def page_shown(task, page: SidebarPage):
    if page is ACTIVITY:
        return task.find_one(Labels.f1_activity_panel, threshold=0.7)
    box = task.box_of_screen(*STAMINA_ICON_BOX, name="stamina_icon")
    stamina = task.find_one(Labels.stamina_icon, box=box)
    if not stamina:
        return None
    title_box = task.box_of_screen(*PAGE_TITLE_BOX, name="f1_page_title")
    titles = task.ocr(box=title_box) or []
    if any(name in (text.name or "") for text in titles for name in NOT_DOMAIN_TITLES):
        return None
    return stamina


def click_sidebar_page(task, page: SidebarPage) -> bool:
    """Open ``page`` from an already opened F1 panel; True once its feature is visible."""
    if page_shown(task, page):
        return True
    icons = find_sidebar_icons(task.frame)
    if not icons:
        logger.warning(f"F1 侧栏没识别到图标, 按预估位置点击 {page.name}")
        icons = [(0.0566, _learned_y.get(page.name, page.hint_y))]
    for round_index in range(CLICK_ROUNDS):
        if round_index:
            logger.info(f"F1 侧栏 {len(icons)} 个图标都没打开 {page.name}, 再试一轮")
        for x, y in order_candidates(icons, page):
            task.operate_click(x, y)
            if task.wait_until(lambda: page_shown(task, page), time_out=VERIFY_TIMEOUT):
                if abs(_learned_y.get(page.name, -1.0) - y) > ICON_MERGE_GAP:
                    logger.info(f"F1 侧栏 {page.name} 图标位置 y={y:.4f}")
                _learned_y[page.name] = y
                return True
    logger.warning(f"F1 侧栏 {len(icons)} 个图标试了 {CLICK_ROUNDS} 轮都没打开 {page.name}")
    return False
