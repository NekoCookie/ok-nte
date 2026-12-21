"""[lw] 地图卡片右下角"传送"按钮停在按下状态(粉色底、白字)时也认出来.

按住"传送"不松开时按钮变成粉色, 松开才传送. 2026-12-21 起几次传送时按钮一直停在粉色,
直到真实鼠标移到按钮上才恢复. RU 的模板是灰色按钮的右端, 在粉色按钮上只有 0.65 分,
认不到就被当成"按钮消失=已传送", 任务停在地图上等主界面超时.
这里认出粉色按钮, 交给 RU 原有的"按钮还在就隔 2 秒重点"; 重点时光标先移到按钮上.
"""

from __future__ import annotations

import cv2
from ok import Box, Logger

logger = Logger.get_logger(__name__)

TEMPLATE_PATH = "assets/images/lw_travel_btn_pressed.png"
TEMPLATE_SOURCE_WIDTH = 2560
# 2026-12-21 截图: 粉色按钮 1.0; 粉色模板对灰色按钮 0.64, 灰色模板对粉色按钮 0.65.
MATCH_THRESHOLD = 0.8

_template_cache: dict[int, object] = {}


def _template(frame_width: int):
    if frame_width not in _template_cache:
        image = cv2.imread(TEMPLATE_PATH, cv2.IMREAD_COLOR)
        if image is None:
            logger.warning(f"传送按钮按下状态模板读不到: {TEMPLATE_PATH}")
        elif frame_width != TEMPLATE_SOURCE_WIDTH:
            scale = frame_width / TEMPLATE_SOURCE_WIDTH
            size = max(1, round(image.shape[1] * scale)), max(1, round(image.shape[0] * scale))
            image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        _template_cache[frame_width] = image
    return _template_cache[frame_width]


def find_pressed_travel_button(frame, box: Box) -> Box | None:
    """The pressed (pink) travel button inside ``box`` of ``frame``, or None."""
    if frame is None or box is None or frame.ndim != 3:
        return None
    template = _template(frame.shape[1])
    if template is None:
        return None
    left, top = max(0, int(box.x)), max(0, int(box.y))
    right = min(frame.shape[1], int(box.x + box.width))
    bottom = min(frame.shape[0], int(box.y + box.height))
    roi = frame[top:bottom, left:right]
    if roi.shape[0] < template.shape[0] or roi.shape[1] < template.shape[1]:
        return None
    result = cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(result)
    if score < MATCH_THRESHOLD:
        return None
    return Box(
        left + x,
        top + y,
        template.shape[1],
        template.shape[0],
        confidence=float(score),
        name="travel_button_pressed",
    )
