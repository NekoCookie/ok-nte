"""[lw] 自动炭团: 守卫蛋糕, 复用自动战斗, 脱战后朝怪物或黑球走回蛋糕, 卡片按 OCR 文字优先级选择."""

from __future__ import annotations

import math
import statistics
import time
from dataclasses import dataclass

import cv2
import numpy as np
from ok import Box, find_color_rectangles

from src.combat.CombatCheck import enemy_health_color_red, enemy_health_hsv
from src.lw.ocr_click_ext import parse_words, pick_text
from src.utils import image_utils as iu

# Monsters always march on the cake, so their health bars point back to it even from the
# arena edge. Combat entry needs bars >= 100px (2560 wide); far ones are shorter.
FAR_BAR_MIN_WIDTH = 24 / 2560
BAR_MIN_HEIGHT = 4 / 1440
BAR_MAX_WIDTH = 200 / 2560
# World bars are 4-5px tall at 1440p; the pinned elite/boss bars are about 10px.
BAR_MAX_HEIGHT = 7 / 1440
# Skip the top strip: elite/boss bars pinned there are UI, not a direction.
BAR_REGION = (0.0984, 0.1, 0.8961, 0.8944)

# The charcoal balls float right above the cake, a dark mass against the bright sky.
# Measured peaks: 0.13-0.27 near the cake, <= 0.09 with no balls in view.
WORK_SIZE = (960, 540)
SKY_BAND = (22, 270)
BALL_DARK_V = 60
BALL_COLUMN_WINDOW = 96
# HUD panels in work pixels (x, y, w, h): wave info on the left and the team column.
HUD_MASKS = ((0, 124, 192, 200), (864, 0, 96, 540))


def ball_column_peak(frame: np.ndarray) -> tuple[float, float]:
    """Return (x fraction, dark ratio) of the darkest sky column window."""
    work = cv2.resize(frame[:, :, :3], WORK_SIZE, interpolation=cv2.INTER_AREA)
    value = cv2.GaussianBlur(cv2.cvtColor(work, cv2.COLOR_BGR2HSV)[:, :, 2], (5, 5), 0)
    dark = (value < BALL_DARK_V).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    dark = cv2.morphologyEx(dark, cv2.MORPH_OPEN, kernel)
    for x, y, w, h in HUD_MASKS:
        dark[y:y + h, x:x + w] = 0
    columns = dark[SKY_BAND[0]:SKY_BAND[1]].mean(axis=0)
    window = np.ones(BALL_COLUMN_WINDOW) / BALL_COLUMN_WINDOW
    smoothed = np.convolve(columns, window, "same")
    index = int(smoothed.argmax())
    return index / WORK_SIZE[0], float(smoothed[index])


def bar_target(centers) -> tuple[float, float] | None:
    """Median of bar centers: robust to one stray bar far from the crowd at the cake."""
    if not centers:
        return None
    return statistics.median(c[0] for c in centers), statistics.median(c[1] for c in centers)


@dataclass(frozen=True)
class GuardTarget:
    kind: str  # "enemy" or "cake"
    box: Box


class CakeGuardTaskMixin:
    """[lw] 循环: 战斗中跑自动战斗; 脱战后朝怪物血条或黑球走; 离开队伍画面时 OCR 点卡片."""

    CONF_CARD_WORDS = "卡片文字"
    CONF_USE_ULT = "使用终结技"
    CONF_MAX_MINUTES = "最长运行(分钟)"
    CONF_BALL_PEAK = "黑球判定阈值"
    OCR_THRESHOLD = 0.8
    CARD_CLICK_INTERVAL = 1.5
    CARD_SCAN_INTERVAL = 0.5
    IDLE_INTERVAL = 0.4
    # Walk in short legs: in_combat() can spend 3s trying to lock far enemies.
    WALK_LEG_SECONDS = 1.5
    SCAN_STEPS_PER_TURN = 4
    WAIT_AFTER_EMPTY_SCAN = 8.0

    def configure_cake_guard(self):
        self.default_config.update({
            self.CONF_CARD_WORDS: "",
            self.CONF_USE_ULT: True,
            self.CONF_MAX_MINUTES: 0,
            self.CONF_BALL_PEAK: 0.12,
        })
        self.config_description.update({
            self.CONF_CARD_WORDS: "离开战斗画面(如卡片选择)时全屏OCR, 按文字从左到右优先点击, "
                                  "支持/、逗号和换行, 如 卡片名A/卡片名B/确认; 每项至少2个字",
            self.CONF_MAX_MINUTES: "到时自动停止, 0为不限, 手动停止任务即可结束",
            self.CONF_BALL_PEAK: "画面上半部黑球团的深色占比达到该值即算在蛋糕旁, 默认0.12; "
                                 "离蛋糕很近还判不到就调低, 远处误判到就调高",
        })

    def _cake_float(self, key, default, low, high) -> float:
        try:
            value = float(self.config.get(key, default))
        except (TypeError, ValueError):
            return default
        return min(high, max(low, value)) if math.isfinite(value) else default

    # ---------- vision ----------

    def find_enemy_bars(self) -> list[Box]:
        frame = self.frame
        if frame is None:
            return []
        filtered = iu.filter_by_hsv(frame, enemy_health_hsv)
        return find_color_rectangles(
            filtered,
            enemy_health_color_red,
            self.width_of_screen(FAR_BAR_MIN_WIDTH),
            self.height_of_screen(BAR_MIN_HEIGHT),
            self.width_of_screen(BAR_MAX_WIDTH),
            self.height_of_screen(BAR_MAX_HEIGHT),
            box=self.box_of_screen(*BAR_REGION, name="cake_guard_bars"),
        ) or []

    def guard_target(self) -> GuardTarget | None:
        """Monsters first: they gather on the cake and must be fought anyway."""
        target = bar_target([b.center() for b in self.find_enemy_bars()])
        if target is not None:
            x, y = target
            return GuardTarget("enemy", Box(round(x), round(y), 1, 1, name="enemy_bars"))
        if self.frame is None:
            return None
        x, peak = ball_column_peak(self.frame)
        if peak >= self._cake_float(self.CONF_BALL_PEAK, 0.12, 0.03, 0.5):
            box = Box(self.width_of_screen(x), self.height_of_screen(0.25), 1, 1, name="balls")
            return GuardTarget("cake", box)
        return None

    # ---------- movement ----------

    def walk_toward_enemies(self):
        def find():
            target = self.guard_target()
            return target.box if target is not None and target.kind == "enemy" else None

        self.walk_to_box(find, time_out=self.WALK_LEG_SECONDS, y_offset=0.1, x_threshold=0.15)

    def scan_step(self):
        """Turn about a quarter while still swinging, as rotate_and_find does for chests."""
        self.click()
        self.send_key("a")
        self.sleep(0.3)
        self.middle_click()
        self.sleep(0.6)

    # ---------- main loop ----------

    def cake_guard_run(self):
        started = time.monotonic()
        self.info_set("卡片点击次数", 0)
        clicks = 0
        scan_steps = 0
        wait_until = next_click = 0.0
        last_words = None
        while True:
            max_minutes = self._cake_float(self.CONF_MAX_MINUTES, 0.0, 0.0, 24 * 60.0)
            if max_minutes > 0 and time.monotonic() - started >= max_minutes * 60:
                break
            self.next_frame()
            if self.in_combat():
                self.info_set("状态", "战斗中")
                self.lw_combat_run()
                self.log_info("自动炭团: 丢失目标, 找回蛋糕")
                scan_steps = 0
                wait_until = 0.0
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
            target = self.guard_target()
            if target is not None and target.kind == "enemy":
                self.info_set("状态", "走向怪物")
                self.walk_toward_enemies()
                scan_steps = 0
                continue
            if target is not None:
                self.info_set("状态", "守在蛋糕旁")
                scan_steps = 0
                self.click()
                self.sleep(self.IDLE_INTERVAL)
                continue
            if time.monotonic() < wait_until:
                self.info_set("状态", "等待下一波")
                self.click()
                self.sleep(self.IDLE_INTERVAL)
                continue
            if scan_steps >= self.SCAN_STEPS_PER_TURN:
                self.log_info("自动炭团: 转一圈没看到怪物和黑球, 原地平A等下一波")
                scan_steps = 0
                wait_until = time.monotonic() + self.WAIT_AFTER_EMPTY_SCAN
                continue
            self.info_set("状态", "转视角找怪物和黑球")
            self.scan_step()
            scan_steps += 1
        self.log_info("自动炭团到达最长运行时间", notify=True)
