"""[lw] 自动炭团: 守卫蛋糕, 复用自动战斗, 脱战后回到蛋糕旁, 卡片按 OCR 文字优先级选择."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import cv2
import numpy as np
from ok import Box

from src.lw.ocr_click_ext import parse_words, pick_text

# Template cut from a 2000px-wide capture; matching runs on a downscaled grey frame.
CAKE_TEMPLATE_PATH = "assets/images/lw_cake_guard.png"
CAKE_SOURCE_WIDTH = 2000
CAKE_WORK_WIDTH = 960
# Relative to the template's capture distance (about 4-5m away from the cake).
CAKE_SCALES = (0.5, 0.62, 0.75, 0.9, 1.05, 1.25, 1.5, 1.8)


@dataclass(frozen=True)
class CakeMatch:
    x: int
    y: int
    width: int
    height: int
    confidence: float
    scale: float


def _prepare(image: np.ndarray) -> np.ndarray:
    grey = cv2.cvtColor(image[:, :, :3], cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    # Blur away particle sparkles and capture dithering before correlation.
    return cv2.GaussianBlur(grey, (3, 3), 0)


def locate_cake(
    frame: np.ndarray,
    template: np.ndarray,
    threshold: float,
    source_width: int = CAKE_SOURCE_WIDTH,
    scales=CAKE_SCALES,
) -> CakeMatch | None:
    """Multi-scale template match; returns the best hit in full-frame pixels."""
    if frame is None or template is None:
        return None
    factor = CAKE_WORK_WIDTH / frame.shape[1]
    work = _prepare(cv2.resize(frame, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA))
    tpl = _prepare(template)
    base = CAKE_WORK_WIDTH / source_width
    best = None
    for scale in scales:
        size = round(tpl.shape[1] * base * scale), round(tpl.shape[0] * base * scale)
        if min(size) < 12 or size[0] >= work.shape[1] or size[1] >= work.shape[0]:
            continue
        scaled = cv2.resize(tpl, size, interpolation=cv2.INTER_AREA)
        _, confidence, _, (x, y) = cv2.minMaxLoc(
            cv2.matchTemplate(work, scaled, cv2.TM_CCOEFF_NORMED)
        )
        if best is None or confidence > best[0]:
            best = confidence, x, y, size, scale
    if best is None or not math.isfinite(best[0]) or best[0] < threshold:
        return None
    confidence, x, y, (w, h), scale = best
    return CakeMatch(
        round(x / factor), round(y / factor), round(w / factor), round(h / factor),
        float(confidence), scale,
    )


class CakeGuardTaskMixin:
    """[lw] 循环: 战斗中跑自动战斗; 脱战回蛋糕; 离开队伍画面时 OCR 点卡片."""

    CONF_CARD_WORDS = "卡片文字"
    CONF_USE_ULT = "使用终结技"
    CONF_MAX_MINUTES = "最长运行(分钟)"
    CONF_CAKE_THRESHOLD = "蛋糕识别阈值"
    CONF_NEAR_SCALE = "到达蛋糕的大小"
    OCR_THRESHOLD = 0.8
    CARD_CLICK_INTERVAL = 1.5
    CARD_SCAN_INTERVAL = 0.5
    IDLE_INTERVAL = 0.3
    NEAR_CHECK_INTERVAL = 1.0
    RETURN_TIME_OUT = 15
    # After a failed search, wait before spinning the camera again.
    RETURN_RETRY_COOLDOWN = 5.0
    _cake_template = None

    def configure_cake_guard(self):
        self.default_config.update({
            self.CONF_CARD_WORDS: "",
            self.CONF_USE_ULT: True,
            self.CONF_MAX_MINUTES: 0,
            self.CONF_CAKE_THRESHOLD: 0.65,
            self.CONF_NEAR_SCALE: 0.8,
        })
        self.config_description.update({
            self.CONF_CARD_WORDS: "离开战斗画面(如卡片选择)时全屏OCR, 按文字从左到右优先点击, "
                                  "支持/、逗号和换行, 如 卡片名A/卡片名B/确认; 每项至少2个字",
            self.CONF_MAX_MINUTES: "到时自动停止, 0为不限, 手动停止任务即可结束",
            self.CONF_CAKE_THRESHOLD: "蛋糕模板匹配阈值, 默认0.65; 认错东西调高, 认不出蛋糕调低",
            self.CONF_NEAR_SCALE: "蛋糕在画面中的大小达到该倍数(1.0约为站在蛋糕前4-5米)即算回到蛋糕旁, "
                                  "默认0.8",
        })
        self._cake_cache = (None, None)

    def _cake_float(self, key, default, low, high) -> float:
        try:
            value = float(self.config.get(key, default))
        except (TypeError, ValueError):
            return default
        return min(high, max(low, value)) if math.isfinite(value) else default

    # ---------- cake vision ----------

    def find_cake(self) -> Box | None:
        """Cached per frame so walk end checks and steering share one match."""
        frame = self.frame
        cached_frame, cached = self._cake_cache
        if frame is not None and cached_frame is frame:
            return cached
        cls = type(self)
        if cls._cake_template is None:
            cls._cake_template = cv2.imread(CAKE_TEMPLATE_PATH)
            if cls._cake_template is None:
                self.log_error(f"蛋糕模板缺失: {CAKE_TEMPLATE_PATH}")
        threshold = self._cake_float(self.CONF_CAKE_THRESHOLD, 0.65, 0.3, 0.95)
        match = locate_cake(frame, cls._cake_template, threshold)
        box = None
        if match is not None:
            box = Box(match.x, match.y, match.width, match.height,
                      confidence=match.confidence, name=f"cake_x{match.scale:g}")
            box.cake_scale = match.scale
        self._cake_cache = (frame, box)
        return box

    def near_cake(self) -> bool:
        box = self.find_cake()
        if box is None:
            return False
        near_scale = self._cake_float(self.CONF_NEAR_SCALE, 0.8, 0.3, 2.0)
        centered = abs(box.center()[0] - self.width_of_screen(0.5)) <= self.width_of_screen(0.3)
        return centered and box.cake_scale >= near_scale

    def cake_return(self) -> str:
        """Turn to find the cake, then walk until near it; combat interrupts at any point."""
        self.info_set("状态", "回到蛋糕")
        if self.in_combat():
            return "combat"
        if not self.find_cake():
            self.middle_click(after_sleep=0.3)
            self.rotate_and_find(self.find_cake, self.in_combat)
        if self.in_combat():
            return "combat"
        if not self.find_cake():
            return "not_found"
        self.walk_to_box(
            self.find_cake,
            time_out=self.RETURN_TIME_OUT,
            end_condition=lambda: self.in_combat() or self.near_cake(),
            y_offset=0.1,
            x_threshold=0.15,
        )
        if self.in_combat():
            return "combat"
        self.next_frame()
        return "near" if self.near_cake() else "lost"

    # ---------- main loop ----------

    def cake_guard_run(self):
        started = time.monotonic()
        self.info_set("回蛋糕次数", 0)
        self.info_set("卡片点击次数", 0)
        returns = clicks = 0
        at_cake = False
        next_return = next_near_check = next_click = 0.0
        last_words = None
        while True:
            max_minutes = self._cake_float(self.CONF_MAX_MINUTES, 0.0, 0.0, 24 * 60.0)
            if max_minutes > 0 and time.monotonic() - started >= max_minutes * 60:
                break
            self.next_frame()
            if self.in_combat():
                self.info_set("状态", "战斗中")
                self.lw_combat_run()
                self.log_info("自动炭团: 丢失目标, 回到蛋糕")
                at_cake = False
                next_return = 0.0
                continue
            if not self.is_in_team():
                words = parse_words(self.config.get(self.CONF_CARD_WORDS, ""))
                if words != last_words:
                    self.log_info(f"自动炭团卡片优先级: {' > '.join(words) or '(空)'}")
                    last_words = words
                if not words:
                    self.info_set("状态", "非战斗画面, 未配置卡片文字")
                elif time.monotonic() >= next_click:
                    boxes = self.ocr(threshold=self.OCR_THRESHOLD) or []
                    picked = pick_text([box.name for box in boxes], words)
                    if picked is None:
                        self.info_set("状态", "非战斗画面, 未识别到卡片文字")
                    else:
                        index, word = picked
                        if self.operate_click(boxes[index], action_name="cake_card") is not False:
                            clicks += 1
                            self.info_set("卡片点击次数", clicks)
                            self.info_set("状态", f"已点击: {word}")
                            self.log_info(f"自动炭团: 点击卡片文字 {word}")
                            next_click = time.monotonic() + self.CARD_CLICK_INTERVAL
                self.sleep(self.CARD_SCAN_INTERVAL)
                continue
            now = time.monotonic()
            if at_cake and now >= next_near_check:
                next_near_check = now + self.NEAR_CHECK_INTERVAL
                # Monsters can push the character away while no target is locked.
                at_cake = self.near_cake()
            if not at_cake and now >= next_return:
                result = self.cake_return()
                if result == "combat":
                    continue
                returns += 1
                self.info_set("回蛋糕次数", returns)
                at_cake = result == "near"
                if not at_cake:
                    self.log_info(f"自动炭团: 回蛋糕未完成({result}), 稍后重试")
                    next_return = time.monotonic() + self.RETURN_RETRY_COOLDOWN
                continue
            self.info_set("状态", "守在蛋糕旁" if at_cake else "等待重找蛋糕")
            self.sleep(self.IDLE_INTERVAL)
        self.log_info("自动炭团到达最长运行时间", notify=True)
