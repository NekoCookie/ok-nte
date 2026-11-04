"""[lw-temp] 全站深境选人: OCR识别点击里的临时功能, 用户 2026-11-04 要求, 后期删除.

参战人员一个没选时(左边第一格是空位): 点"设置", 在右边列表按所选队伍的顺序点 12 个头像
(模板 assets/lw_temp_abyss_team/01-12.png, 从用户截图裁出, 编号是"队伍伊洛伊"的顺序),
点"关闭", 再在左边按顺序点第一行 4 个头像排出上场顺序; 做完交还 OCR 识别点击
(随后照常点"开始挑战")。配置"全站深境选人(临时)"选队伍或关闭。
删除时: 删本文件、assets/lw_temp_abyss_team/、tests/test_ocr_temp_abyss_team.py,
以及 src/lw/ocr_click_ext.py 里标 [lw-temp] 的几行。
"""

from __future__ import annotations

import os
import time

import cv2
import numpy as np
from ok import Box

TEMPLATE_DIR = os.path.join("assets", "lw_temp_abyss_team")
TEMPLATE_COUNT = 12
# Measured on 2560x1440 screenshots; scaled to the live frame.
REF_WIDTH, REF_HEIGHT = 2560, 1440
LEFT_ROW_ONE = ((195, 420), (375, 420), (553, 420), (732, 420))
SLOT_SAMPLE_RADIUS = 45
EMPTY_SLOT_MAX_SATURATION = 10  # an empty slot is pure gray (0); avatars are 25+
RIGHT_PANEL = (930, 320, 2500, 1180)  # x1, y1, x2, y2 of the character list
TEMPLATE_CENTER = (50, 55)  # avatar center inside a template crop
CHECK_OFFSET = (61, -54)  # green check badge of a selected avatar, from its center
CHECK_RADIUS = 12
CHECK_MIN_GREEN = 0.15  # selected 0.34, unselected 0.0
MATCH_THRESHOLD = 0.8  # own avatar 1.0, best other avatar 0.63
STEP_WAIT = 0.5
SCREEN_TIMEOUT = 5.0

CONF_TEAM = "全站深境选人(临时)"
TEAM_OFF = "关闭"
# Template numbers in pick order. 01 伊洛伊, 02 早雾, 03 安魂曲, 04 残虹, 05 黑羽.
TEAMS = {
    "队伍伊洛伊": tuple(range(1, TEMPLATE_COUNT + 1)),
    "队伍黑羽": (5, 2, 3, 4, 1, 6, 7, 8, 9, 10, 11, 12),  # 黑羽 and 伊洛伊 swapped
}
DEFAULT_TEAM = "队伍伊洛伊"


def configure(task) -> None:
    """Register the team option on the OCR click task."""
    task.default_config[CONF_TEAM] = DEFAULT_TEAM
    task.config_description[CONF_TEAM] = (
        "临时功能: 全站深境参战人员为空时, 点设置按所选队伍顺序选 12 人, 关闭后点左边前 4 人排顺序; "
        "队伍黑羽 = 队伍伊洛伊里黑羽和伊洛伊换位置"
    )
    config_type = getattr(task, "config_type", None)
    if isinstance(config_type, dict):
        config_type[CONF_TEAM] = {"type": "drop_down", "options": [*TEAMS, TEAM_OFF]}


def _scale(frame) -> tuple[float, float]:
    height, width = frame.shape[:2]
    return width / REF_WIDTH, height / REF_HEIGHT


def _region(frame, cx, cy, radius):
    sx, sy = _scale(frame)
    x, y, r = int(cx * sx), int(cy * sy), max(1, int(radius * sx))
    return frame[max(0, y - r): y + r, max(0, x - r): x + r]


def slot_empty(frame, index: int = 0) -> bool:
    cx, cy = LEFT_ROW_ONE[index]
    patch = _region(frame, cx, cy, SLOT_SAMPLE_RADIUS)
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    return float(hsv[..., 1].mean()) < EMPTY_SLOT_MAX_SATURATION


def avatar_selected(frame, center) -> bool:
    """Reference-space avatar center -> whether its green check badge shows."""
    patch = _region(frame, center[0] + CHECK_OFFSET[0], center[1] + CHECK_OFFSET[1], CHECK_RADIUS)
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    green = (hsv[..., 0] > 60) & (hsv[..., 0] < 95) & (hsv[..., 1] > 80) & (hsv[..., 2] > 80)
    return float(green.mean()) >= CHECK_MIN_GREEN


def load_templates() -> list[np.ndarray]:
    templates = []
    for i in range(1, TEMPLATE_COUNT + 1):
        image = cv2.imread(os.path.join(TEMPLATE_DIR, f"{i:02d}.png"), cv2.IMREAD_COLOR)
        if image is None:
            raise FileNotFoundError(f"{TEMPLATE_DIR}/{i:02d}.png")
        templates.append(image)
    return templates


def find_avatar(frame, template) -> tuple[tuple[int, int] | None, float]:
    """Best match in the right list: (reference-space avatar center, score)."""
    sx, sy = _scale(frame)
    x1, y1, x2, y2 = RIGHT_PANEL
    panel = frame[int(y1 * sy): int(y2 * sy), int(x1 * sx): int(x2 * sx)]
    if abs(sx - 1) > 1e-3 or abs(sy - 1) > 1e-3:
        template = cv2.resize(template, None, fx=sx, fy=sy, interpolation=cv2.INTER_AREA)
    if panel.shape[0] < template.shape[0] or panel.shape[1] < template.shape[1]:
        return None, 0.0
    result = cv2.matchTemplate(panel, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(result)
    center = (
        round(x1 + loc[0] / sx + TEMPLATE_CENTER[0]),
        round(y1 + loc[1] / sy + TEMPLATE_CENTER[1]),
    )
    return center, float(score)


class TempAbyssTeamSetup:
    """[lw-temp] Picks the fixed 12-character roster on an empty 全站深境 screen."""

    def __init__(self, task):
        self.task = task
        self.disabled = False
        self._templates = None

    def maybe_run(self, box_names) -> bool:
        """Called with this scan's OCR texts; True when it took over the scan."""
        if self.disabled:
            return False
        order = TEAMS.get(self.task.config.get(CONF_TEAM, DEFAULT_TEAM))
        if order is None:  # 关闭
            return False
        if not any("参战人员" in name for name in box_names):
            return False
        if not any(name.strip() == "设置" for name in box_names):
            return False
        frame = self.task.frame
        if frame is None or not slot_empty(frame, 0):
            return False
        try:
            self._run(order)
        except _SetupFailed as error:
            self.disabled = True
            self.task.log_error(f"[临时] 全站深境选人失败, 本次运行不再尝试: {error}", notify=True)
        return True

    def _run(self, order):
        task = self.task
        if self._templates is None:
            self._templates = load_templates()
        task.log_info(f"[临时] 全站深境参战人员为空, 开始选人: {task.config.get(CONF_TEAM)}")
        self._click_text("设置", then_wait_for="关闭")
        for number, template_number in enumerate(order, 1):
            self._pick(number, self._templates[template_number - 1])
        self._click_text("关闭", then_wait_for="设置")
        for index, (x, y) in enumerate(LEFT_ROW_ONE, 1):
            self._click_point(x, y, f"lw_temp_abyss_order_{index}")
            task.sleep(STEP_WAIT)
        task.log_info("[临时] 全站深境选人完成, 继续OCR识别点击")

    def _pick(self, number, template):
        task = self.task
        for _attempt in range(2):
            task.next_frame()
            center, score = find_avatar(task.frame, template)
            if center is None or score < MATCH_THRESHOLD:
                raise _SetupFailed(f"右边列表没找到第{number}个角色(匹配度 {score:.2f})")
            if avatar_selected(task.frame, center):
                return
            self._click_point(*center, f"lw_temp_abyss_pick_{number}")
            task.sleep(STEP_WAIT)
        task.next_frame()
        if not avatar_selected(task.frame, center):
            raise _SetupFailed(f"第{number}个角色点了两次仍未选中")

    def _click_text(self, text, then_wait_for):
        box = self._wait_text(text)
        if box is None:
            raise _SetupFailed(f"没找到\"{text}\"")
        self.task.operate_click(box, action_name="lw_temp_abyss_text")
        if self._wait_text(then_wait_for) is None:
            raise _SetupFailed(f"点\"{text}\"后没出现\"{then_wait_for}\"")

    def _wait_text(self, text):
        task = self.task
        deadline = time.monotonic() + SCREEN_TIMEOUT
        while True:
            task.next_frame()
            for box in task.ocr(threshold=0.8) or []:
                if str(box.name).strip() == text:
                    return box
            if time.monotonic() >= deadline:
                return None
            task.sleep(STEP_WAIT)

    def _click_point(self, x, y, action_name):
        sx, sy = _scale(self.task.frame)
        px, py = int(x * sx), int(y * sy)
        self.task.operate_click(Box(px - 5, py - 5, 10, 10), action_name=action_name)


class _SetupFailed(Exception):
    pass
