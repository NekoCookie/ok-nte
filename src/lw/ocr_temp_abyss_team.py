"""[lw-temp] 全站深境选人: OCR识别点击里的临时功能, 用户 2026-11-04 要求, 后期删除.

参战人员一个没选时(左边第一格是空位): 点"设置", 在右边列表按所选队伍的顺序点 12 个头像
(模板 assets/lw_temp_abyss_team/01-12.png, 从用户截图裁出, 编号是"队伍伊洛伊"的顺序),
点"关闭", 再在左边按顺序点第一行 4 个头像排出上场顺序; 做完交还 OCR 识别点击
(随后照常点"开始挑战")。配置"全站深境选人(临时)"选队伍或关闭。

弹出"还有N个BUFF可选择为正位效果, 是否继续挑战?"时: 点"取消"; 把参战人员已编号的头像都点掉,
再按 黑羽、早雾、安魂曲、残虹 重新编 1-4; 点开始挑战上方的金色问号卡进"挑战设计", 从第 1 张卡起
看正向效果: 属性伤害只要咒和暗(含全属性), 其他属性先跳过, 咒/暗和非属性的效果点"更换";
看完 5 张还没满, 再从第 1 张起把跳过的补上(每次更换也去掉一个反向效果, 如 boss 抗性);
底部"正向效果"满了(如 3/3)就点右上角关闭。配置"全站深境选BUFF(临时)"可关。

战斗中确认有角色战死(头像变灰/小羊、复活弹窗或切人超时): 退出战斗循环, 按 ESC, 点"重新挑战";
之后的确认、开始挑战照常交给 OCR 识别点击。配置"全站深境战死重开(临时)"可关。
删除时: 删本文件、assets/lw_temp_abyss_team/、tests/test_ocr_temp_abyss_team.py,
以及 src/lw/ocr_click_ext.py 里标 [lw-temp] 的行(grep "lw-temp" 可列全)。
只为本功能加的通用接口 combat_ext.lw_combat_abort_reason() 默认不中止, 可留可删; 删时连同
tests/TestCombatSession.py 的 test_a_task_abort_reason_leaves_the_combat_loop_and_cleans_up。
模块名里的 abyss 指"全站深境", 与深渊任务(abyss_ext.py / AbyssTask)无关, 未改动它。
"""

from __future__ import annotations

import os
import re
import time
from functools import cache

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

CONF_BUFF = "全站深境选BUFF(临时)"
BUFF_PROMPT = "可选择为正位效果"
ALL_SLOTS = tuple((x, y) for y in (420, 633, 846) for x in (195, 375, 553, 732))
LEFT_PANEL = (90, 300, 840, 1000)
FACE_CROP = (10, 15, 75, 75)  # inside a template: the face, clear of the number badge
BADGE_OFFSET = (-58, -60)  # pink order number of a left slot, from the avatar center
BADGE_RADIUS = 14
BADGE_MIN_PINK = 0.3  # numbered 0.49-0.69, a pink avatar ring 0.12
BUFF_ORDER = TEAMS["队伍黑羽"][:4]  # 黑羽, 早雾, 安魂曲, 残虹
GOLD_CARD = (2185, 1060)  # the question-mark card above 开始挑战
DESIGN_CARDS = ((417, 270), (845, 270), (1272, 270), (1700, 270), (2127, 270))
POSITIVE_PANEL = (1315, 445, 1865, 1220)
POSITIVE_TEXT = (1315, 740, 1865, 1090)
DESIGN_CLOSE = (2468, 80)
WANTED_ELEMENTS = frozenset("咒暗全")
POSITIVE_COUNT_RE = re.compile(r"正向效果\s*(\d+)\s*/\s*(\d+)")
ELEMENT_RE = re.compile(r"(\S)属性")

CONF_DEATH_RESTART = "全站深境战死重开(临时)"
RESTART_TEXT = "重新挑战"


def configure(task) -> None:
    """Register the team option on the OCR click task."""
    task.default_config[CONF_TEAM] = DEFAULT_TEAM
    task.config_description[CONF_TEAM] = (
        "临时功能: 全站深境参战人员为空时, 点设置按所选队伍顺序选 12 人, 关闭后点左边前 4 人排顺序; "
        "队伍黑羽 = 队伍伊洛伊里黑羽和伊洛伊换位置"
    )
    task.default_config[CONF_BUFF] = True
    task.config_description[CONF_BUFF] = (
        "临时功能: 弹出还有BUFF可选为正位效果时点取消, 参战人员改为 黑羽/早雾/安魂曲/残虹 1-4, "
        "进挑战设计依次看正向效果: 属性伤害只要咒和暗, 其余可更换的点更换, 不满再用跳过的补满, "
        "满了点关闭"
    )
    task.default_config[CONF_DEATH_RESTART] = True
    task.config_description[CONF_DEATH_RESTART] = (
        "临时功能: 战斗中确认有角色战死就按 ESC 点重新挑战, 之后照常 OCR 识别点击"
    )
    config_type = getattr(task, "config_type", None)
    if isinstance(config_type, dict):
        config_type[CONF_TEAM] = {"type": "drop_down", "options": [*TEAMS, TEAM_OFF]}


def buff_wanted(text: str) -> bool:
    """A positive effect worth taking: no element, or 咒/暗/全 element (user rule)."""
    match = ELEMENT_RE.search(text)
    return match is None or match.group(1) in WANTED_ELEMENTS


def positive_count(names) -> tuple[int, int] | None:
    for name in names:
        match = POSITIVE_COUNT_RE.search(str(name).replace(" ", ""))
        if match:
            return int(match.group(1)), int(match.group(2))
    return None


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


def slot_numbered(frame, center) -> bool:
    """Reference-space avatar center -> whether its pink order number shows."""
    patch = _region(frame, center[0] + BADGE_OFFSET[0], center[1] + BADGE_OFFSET[1], BADGE_RADIUS)
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    pink = ((hsv[..., 0] >= 150) | (hsv[..., 0] <= 5)) & (hsv[..., 1] > 100) & (hsv[..., 2] > 150)
    return float(pink.mean()) >= BADGE_MIN_PINK


@cache
def _cached_templates() -> tuple[np.ndarray, ...]:
    return tuple(load_templates())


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
    return _find(frame, template, RIGHT_PANEL, TEMPLATE_CENTER)


def find_face(frame, template) -> tuple[tuple[int, int] | None, float]:
    """Best match of the template's face in the left roster, snapped to its slot."""
    x1, y1, x2, y2 = FACE_CROP
    offset = (TEMPLATE_CENTER[0] - x1, TEMPLATE_CENTER[1] - y1)
    center, score = _find(frame, template[y1:y2, x1:x2], LEFT_PANEL, offset)
    if center is None:
        return None, score
    return min(ALL_SLOTS, key=lambda c: (c[0] - center[0]) ** 2 + (c[1] - center[1]) ** 2), score


def _find(frame, template, region, center_offset):
    sx, sy = _scale(frame)
    x1, y1, x2, y2 = region
    panel = frame[int(y1 * sy): int(y2 * sy), int(x1 * sx): int(x2 * sx)]
    if abs(sx - 1) > 1e-3 or abs(sy - 1) > 1e-3:
        template = cv2.resize(template, None, fx=sx, fy=sy, interpolation=cv2.INTER_AREA)
    if panel.shape[0] < template.shape[0] or panel.shape[1] < template.shape[1]:
        return None, 0.0
    result = cv2.matchTemplate(panel, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(result)
    center = (
        round(x1 + loc[0] / sx + center_offset[0]),
        round(y1 + loc[1] / sy + center_offset[1]),
    )
    return center, float(score)


def _in_region(task, box, region) -> bool:
    sx, sy = _scale(task.frame)
    x = (box.x + box.width / 2) / sx
    y = (box.y + box.height / 2) / sy
    return region[0] <= x <= region[2] and region[1] <= y <= region[3]


class TempAbyss:
    """[lw-temp] Both 全站深境 helpers, asked in turn on every OCR scan."""

    def __init__(self, task):
        self.buff = TempAbyssBuffSetup(task)
        self.team = TempAbyssTeamSetup(task)
        self.death = TempAbyssDeathRestart(task)

    def maybe_run(self, box_names) -> bool:
        return self.buff.maybe_run(box_names) or self.team.maybe_run(box_names)


class _Steps:
    def __init__(self, task):
        self.task = task
        self.disabled = False
        self._templates = None

    def _templates_loaded(self):
        if self._templates is None:
            self._templates = _cached_templates()
        return self._templates

    def _fail_safely(self, run, label) -> None:
        try:
            run()
        except _SetupFailed as error:
            self.disabled = True
            self.task.log_error(f"[临时] {label}失败, 本次运行不再尝试: {error}", notify=True)

    def _click_text(self, text, then_wait_for, contains=False):
        box = self._wait_text(text)
        if box is None:
            raise _SetupFailed(f"没找到\"{text}\"")
        self.task.operate_click(box, action_name="lw_temp_abyss_text")
        if self._wait_text(then_wait_for, contains=contains) is None:
            raise _SetupFailed(f"点\"{text}\"后没出现\"{then_wait_for}\"")

    def _wait_text(self, text, contains=False):
        task = self.task
        deadline = time.monotonic() + SCREEN_TIMEOUT
        while True:
            task.next_frame()
            for box in task.ocr(threshold=0.8) or []:
                name = str(box.name).strip()
                if name == text or (contains and text in name):
                    return box
            if time.monotonic() >= deadline:
                return None
            task.sleep(STEP_WAIT)

    def _click_point(self, x, y, action_name):
        sx, sy = _scale(self.task.frame)
        px, py = int(x * sx), int(y * sy)
        self.task.operate_click(Box(px - 5, py - 5, 10, 10), action_name=action_name)


class TempAbyssTeamSetup(_Steps):
    """[lw-temp] Picks the fixed 12-character roster on an empty 全站深境 screen."""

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
        self._fail_safely(lambda: self._run(order), "全站深境选人")
        return True

    def _run(self, order):
        task = self.task
        self._templates_loaded()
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


class TempAbyssBuffSetup(_Steps):
    """[lw-temp] On the "BUFF left for the positive side" prompt: reorder and pick buffs."""

    def __init__(self, task):
        super().__init__(task)
        # The picks fell short of the limit: the prompt comes back, and 确认 then goes on.
        self.let_next_prompt_through = False

    def maybe_run(self, box_names) -> bool:
        if self.disabled or not self.task.config.get(CONF_BUFF, True):
            return False
        if not any(BUFF_PROMPT in name for name in box_names):
            return False
        if self.let_next_prompt_through:
            self.let_next_prompt_through = False
            return False
        self._fail_safely(self._run, "全站深境选BUFF")
        return True

    def _run(self):
        task = self.task
        task.log_info("[临时] 还有BUFF可选为正位效果: 取消, 调整出场顺序并选BUFF")
        self._click_text("取消", then_wait_for="参战人员", contains=True)
        self._reorder()
        self._click_point(*GOLD_CARD, "lw_temp_abyss_gold_card")
        if self._wait_text("挑战设计", contains=True) is None:
            raise _SetupFailed("点金色问号卡后没进挑战设计")
        chosen, limit = self._choose_buffs()
        self._click_point(*DESIGN_CLOSE, "lw_temp_abyss_design_close")
        if self._wait_text("开始挑战") is None:
            raise _SetupFailed("关闭挑战设计后没回到开始挑战")
        self.let_next_prompt_through = chosen < limit
        task.log_info(f"[临时] 选BUFF完成: 正向效果 {chosen}/{limit}, 继续OCR识别点击")

    def _reorder(self):
        task = self.task
        for _round in range(len(ALL_SLOTS)):
            task.next_frame()
            numbered = [slot for slot in ALL_SLOTS if slot_numbered(task.frame, slot)]
            if not numbered:
                break
            self._click_point(*numbered[0], "lw_temp_abyss_unnumber")
            task.sleep(STEP_WAIT)
        else:
            raise _SetupFailed("参战人员的编号取消不掉")
        templates = self._templates_loaded()
        for number, template_number in enumerate(BUFF_ORDER, 1):
            task.next_frame()
            slot, score = find_face(task.frame, templates[template_number - 1])
            if slot is None or score < MATCH_THRESHOLD:
                raise _SetupFailed(f"参战人员里没找到第{number}个出场角色(匹配度 {score:.2f})")
            self._click_point(*slot, f"lw_temp_abyss_number_{number}")
            task.sleep(STEP_WAIT)
            task.next_frame()
            if not slot_numbered(task.frame, slot):
                raise _SetupFailed(f"第{number}个出场角色点了没有编号")

    def _choose_buffs(self) -> tuple[int, int]:
        task = self.task
        count = self._read_count()
        if count is None:
            raise _SetupFailed("挑战设计里没读到\"正向效果N/M\"")
        chosen, limit = count
        # 咒/暗 and plain effects first; still short, the skipped ones fill up the rest:
        # each swap also drops a negative effect such as the boss's resistance (user).
        for picky in (True, False):
            chosen = self._choose_pass(chosen, limit, picky)
        return chosen, limit

    def _choose_pass(self, chosen: int, limit: int, picky: bool) -> int:
        task = self.task
        for index, card in enumerate(DESIGN_CARDS, 1):
            if chosen >= limit:
                break
            self._click_point(*card, f"lw_temp_abyss_card_{index}")
            task.sleep(STEP_WAIT)
            task.next_frame()
            boxes = task.ocr(threshold=0.8) or []
            text = "".join(
                str(box.name) for box in boxes if _in_region(task, box, POSITIVE_TEXT)
            )
            swap = next(
                (box for box in boxes
                 if str(box.name).strip() == "更换" and _in_region(task, box, POSITIVE_PANEL)),
                None,
            )
            if swap is None:
                if picky:
                    task.log_info(f"[临时] 第{index}张卡正向效果没有更换按钮(已生效?): {text}")
                continue
            if picky and not buff_wanted(text):
                task.log_info(f"[临时] 第{index}张卡先跳过(不是咒/暗属性): {text}")
                continue
            task.operate_click(swap, action_name=f"lw_temp_abyss_swap_{index}")
            task.sleep(STEP_WAIT)
            count = self._read_count()
            if count is not None and count[0] > chosen:
                chosen = count[0]
                how = "更换为正向" if picky else "补满, 更换为正向"
                task.log_info(f"[临时] 第{index}张卡{how}: {text} ({chosen}/{limit})")
            else:
                task.log_info(f"[临时] 第{index}张卡点了更换但正向效果计数没变: {text}")
        return chosen

    def _read_count(self):
        task = self.task
        deadline = time.monotonic() + SCREEN_TIMEOUT
        while True:
            task.next_frame()
            count = positive_count(box.name for box in task.ocr(threshold=0.8) or [])
            if count is not None or time.monotonic() >= deadline:
                return count
            task.sleep(STEP_WAIT)


class TempAbyssDeathRestart(_Steps):
    """[lw-temp] A teammate died: leave the fight, ESC, 重新挑战."""

    def __init__(self, task):
        super().__init__(task)
        self.restart_pending = False

    def abort_reason(self) -> str | None:
        """Asked by the combat loop before every turn."""
        if self.disabled or not self.task.config.get(CONF_DEATH_RESTART, True):
            return None
        dead = [
            char for char in getattr(self.task, "chars", None) or ()
            if char is not None and getattr(char, "is_dead", False)
        ]
        if not dead:
            return None
        self.restart_pending = True
        names = ", ".join(str(getattr(char, "char_name", char)) for char in dead)
        return f"[临时] {names} 战死, 按 ESC 重新挑战"

    def after_combat(self) -> None:
        if not self.restart_pending:
            return
        self.restart_pending = False
        self._fail_safely(self._restart, "战死重新挑战")

    def _restart(self):
        task = self.task
        task.send_key("esc")
        task.sleep(STEP_WAIT)
        caption = self._wait_text(RESTART_TEXT)
        if caption is None:
            raise _SetupFailed("按 ESC 后没找到\"重新挑战\"")
        task.operate_click(caption, action_name="lw_temp_abyss_restart")
        task.log_info("[临时] 已按 ESC 点重新挑战, 继续OCR识别点击")


class _SetupFailed(Exception):
    pass
