"""[lw] F1 探索指南左侧栏: 按图标模板认出目标页面的图标, 直接点它, 以目标页面特征确认.

游戏更新会调整侧栏图标的顺序(2026-11 版本活跃度和副本入口都下移过), 固定坐标随之失效.
这里在侧栏那一列里用模板认出要点的图标, 点它; 页面没出来就隔一会儿再点同一个图标.
不再挨个试别的图标: 2026-11-30 挨个试时点进了同样显示体力的"敌影清剿", 被当成副本页记住,
之后每次日常都进了敌影清剿.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
from ok import Logger

from src.Labels import Labels

logger = Logger.get_logger(__name__)

# Sidebar column in screen ratios; measured on 2560x1440 screenshots of the 2026-11 build.
SIDEBAR_ROI = (0.035, 0.14, 0.078, 0.88)
TEMPLATE_SOURCE_WIDTH = 2560
# Own icon scores 1.0; the other five sidebar icons scored at most 0.56 (2026-11-30).
ICON_MATCH_THRESHOLD = 0.8
STAMINA_ICON_BOX = (0.785, 0.022, 0.814, 0.076)
# The page title left of the list; "敌影清剿" also shows the stamina icon, so the icon alone
# would take it for the domain page.
PAGE_TITLE_BOX = (0.10, 0.12, 0.30, 0.18)
NOT_DOMAIN_TITLES = ("敌影清剿",)
VERIFY_TIMEOUT = 2.5
# A page that loads slowly (right after a game start) is caught by clicking the same icon
# again, not by waiting longer on the first click.
CLICK_ATTEMPTS = 3


@dataclass(frozen=True)
class SidebarPage:
    name: str
    template_path: str
    # RU's fixed coordinate; clicked only when the icon is not recognized.
    fallback: tuple[float, float]


ACTIVITY = SidebarPage("activity", "assets/images/lw_f1_activity_icon.png", (0.055469, 0.30625))
DOMAIN = SidebarPage("domain", "assets/images/lw_f1_domain_icon.png", (0.055469, 0.5625))

_templates: dict[str, object] = {}


def _template(page: SidebarPage):
    if page.name not in _templates:
        image = cv2.imread(page.template_path, cv2.IMREAD_GRAYSCALE)
        if image is None:
            logger.warning(f"F1 侧栏图标模板读不到: {page.template_path}")
        _templates[page.name] = image
    return _templates[page.name]


def find_page_icon(frame, page: SidebarPage) -> tuple[float, float] | None:
    """Center ``(x, y)`` in screen ratios of ``page``'s icon in the F1 sidebar, or None."""
    template = _template(page)
    if frame is None or template is None:
        return None
    height, width = frame.shape[:2]
    left, top = int(width * SIDEBAR_ROI[0]), int(height * SIDEBAR_ROI[1])
    right, bottom = int(width * SIDEBAR_ROI[2]), int(height * SIDEBAR_ROI[3])
    roi = frame[top:bottom, left:right]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
    scale = width / TEMPLATE_SOURCE_WIDTH
    if scale != 1:
        size = max(1, round(template.shape[1] * scale)), max(1, round(template.shape[0] * scale))
        template = cv2.resize(template, size, interpolation=cv2.INTER_AREA)
    if gray.shape[0] < template.shape[0] or gray.shape[1] < template.shape[1]:
        return None
    result = cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(result)
    if score < ICON_MATCH_THRESHOLD:
        return None
    return (left + x + template.shape[1] / 2) / width, (top + y + template.shape[0] / 2) / height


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
    for attempt in range(CLICK_ATTEMPTS):
        if page_shown(task, page):
            return True
        icon = find_page_icon(task.frame, page)
        if icon is None:
            logger.warning(f"F1 侧栏没认出 {page.name} 图标, 按默认坐标点击")
            icon = page.fallback
        elif attempt:
            logger.info(f"F1 侧栏 {page.name} 页面没出来, 再点一次图标 y={icon[1]:.4f}")
        task.operate_click(*icon)
        if task.wait_until(lambda: page_shown(task, page), time_out=VERIFY_TIMEOUT):
            return True
    logger.warning(f"F1 侧栏点了 {CLICK_ATTEMPTS} 次 {page.name} 图标都没打开页面")
    return False
