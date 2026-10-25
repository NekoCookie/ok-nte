"""[lw] 自动炭团: 守卫蛋糕, 复用自动战斗, 脱战后朝怪物走回蛋糕, 卡片按 OCR 文字优先级选择."""

from __future__ import annotations

import math
import statistics
import time

from ok import Box, find_color_rectangles

from src.combat.CombatCheck import enemy_health_color_red, enemy_health_hsv
from src.lw.ocr_click_ext import parse_words, pick_text
from src.utils import image_utils as iu

# Monsters always march on the cake, so their health bars point back to it even from the
# arena edge. Combat entry needs bars >= 100px (2560 wide); far ones are shorter.
# The cake and the charcoal balls above it were tried as markers and dropped: from the
# edge they are indistinguishable from the dark castle wall and doorways.
FAR_BAR_MIN_WIDTH = 24 / 2560
BAR_MIN_HEIGHT = 4 / 1440
BAR_MAX_WIDTH = 200 / 2560
# World bars are 4-5px tall at 1440p; the pinned elite/boss bars are about 10px.
BAR_MAX_HEIGHT = 7 / 1440
# Skip the top strip: elite/boss bars pinned there are UI, not a direction.
BAR_REGION = (0.0984, 0.1, 0.8961, 0.8944)


def bar_target(centers) -> tuple[float, float] | None:
    """Median of bar centers: robust to one stray bar far from the crowd at the cake."""
    if not centers:
        return None
    return statistics.median(c[0] for c in centers), statistics.median(c[1] for c in centers)


class CakeGuardTaskMixin:
    """[lw] 循环: 战斗中跑自动战斗; 脱战后朝怪物血条走; 离开队伍画面时 OCR 点卡片."""

    CONF_CARD_WORDS = "卡片文字"
    CONF_USE_ULT = "使用终结技"
    CONF_MAX_MINUTES = "最长运行(分钟)"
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
        })
        self.config_description.update({
            self.CONF_CARD_WORDS: "离开战斗画面(如卡片选择)时全屏OCR, 按文字从左到右优先点击, "
                                  "支持/、逗号和换行, 如 卡片名A/卡片名B/确认; 每项至少2个字",
            self.CONF_MAX_MINUTES: "到时自动停止, 0为不限, 手动停止任务即可结束",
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

    def enemy_target(self) -> Box | None:
        """Monsters gather on the cake, so heading to them heads back to it."""
        target = bar_target([b.center() for b in self.find_enemy_bars()])
        if target is None:
            return None
        return Box(round(target[0]), round(target[1]), 1, 1, name="enemy_bars")

    # ---------- movement ----------

    def walk_toward_enemies(self):
        self.walk_to_box(
            self.enemy_target, time_out=self.WALK_LEG_SECONDS, y_offset=0.1, x_threshold=0.15
        )

    def scan_step(self):
        """Turn about a quarter, as rotate_and_find does for chests."""
        # No attacks out of combat: swing animations root the character in place.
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
            if self.enemy_target() is not None:
                self.info_set("状态", "走向怪物")
                self.walk_toward_enemies()
                scan_steps = 0
                wait_until = 0.0
                continue
            if time.monotonic() < wait_until:
                self.info_set("状态", "等待下一波")
                self.sleep(self.IDLE_INTERVAL)
                continue
            if scan_steps >= self.SCAN_STEPS_PER_TURN:
                self.log_info("自动炭团: 转一圈没看到怪物, 原地等下一波")
                scan_steps = 0
                wait_until = time.monotonic() + self.WAIT_AFTER_EMPTY_SCAN
                continue
            self.info_set("状态", "转视角找怪物")
            self.scan_step()
            scan_steps += 1
        self.log_info("自动炭团到达最长运行时间", notify=True)
