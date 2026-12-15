"""[lw] Standalone full-screen OCR text clicker, independent of the activity assist."""

import math
import re
import time

from ok import Box

from src.lw import ocr_temp_abyss_team  # [lw-temp]

WORD_SPLIT_RE = re.compile(r"[/,\uFF0C\u3001;\uFF1B\n]")
# One offset per line: \u6587\u5B57=\u6A2A\u5411,\u7EB5\u5411 (also accepts ':' and full-width separators).
OFFSET_LINE_RE = re.compile(
    r"^(?P<word>[^=:\uFF1A]+)[=:\uFF1A]\s*(?P<dx>[-+]?\d*\.?\d+)\s*[,\uFF0C\u3001/ ]\s*(?P<dy>[-+]?\d*\.?\d+)$"
)


def _normalize(text) -> str:
    return re.sub(r"\s+", "", text or "")


def parse_words(text) -> list[str]:
    """Split the priority list; words shorter than 2 chars are too ambiguous to click."""
    words = [_normalize(part) for part in WORD_SPLIT_RE.split(str(text or ""))]
    return [word for word in words if len(word) >= 2]


def pick_text(names, words) -> tuple[int, str] | None:
    """Return (box index, matched word); earlier words win, then earlier OCR boxes."""
    normalized = [_normalize(name).casefold() for name in names]
    for word in words:
        folded = word.casefold()
        for index, name in enumerate(normalized):
            if folded in name:
                return index, word
    return None


def rank_matches(boxes, words) -> list[tuple[str, object]]:
    """Every (word, box) match in click order: word priority, exact text first, then lowest.

    A dialog usually shows the word twice, in the prompt sentence and on the button below it,
    so exact matches and lower boxes are the better first guess."""
    normalized = [_normalize(box.name).casefold() for box in boxes]
    ranked, used = [], set()
    for word in words:
        folded = word.casefold()
        hits = [i for i, name in enumerate(normalized) if folded in name and i not in used]
        used.update(hits)
        matched = [boxes[i] for i in hits]
        matched.sort(key=lambda b: (_normalize(b.name).casefold() != folded, -b.y, b.x))
        ranked.extend((word, box) for box in matched)
    return ranked


def _box_center(box):
    return box.x + box.width / 2, box.y + box.height / 2


def _near(box, center) -> bool:
    cx, cy = _box_center(box)
    return abs(cx - center[0]) <= box.height and abs(cy - center[1]) <= box.height


def choose_match(ranked, tried) -> tuple[int, list]:
    """Pick the first match not clicked yet while the screen stayed put.

    `tried` holds centers clicked so far; a center whose box is gone was a real click and is
    dropped. Once every visible match has been tried the rotation starts over."""
    tried = [c for c in tried if any(_near(box, c) for _, box in ranked)]
    for index, (_, box) in enumerate(ranked):
        if not any(_near(box, c) for c in tried):
            return index, tried
    return 0, []


def parse_offsets(text) -> dict[str, tuple[float, float]]:
    """Per-word click offsets in units of the OCR box height; right/down positive."""
    offsets = {}
    for line in re.split(r"[;；\n]", str(text or "")):
        match = OFFSET_LINE_RE.match(line.strip())
        if match is None:
            continue
        word = _normalize(match.group("word"))
        if word:
            offsets[word] = (float(match.group("dx")), float(match.group("dy")))
    return offsets


def offset_box(box, offset):
    """Shift the click target by multiples of the text height so it scales with resolution."""
    if not offset or offset == (0, 0):
        return box
    dx, dy = offset
    return Box(
        box.x + round(dx * box.height), box.y + round(dy * box.height),
        box.width, box.height, box.confidence, box.name,
    )


class OcrClickTaskMixin:
    """[lw] Loop: OCR the whole screen, click the highest-priority configured word."""

    CONF_WORDS = "点击文字"
    CONF_CLICK_OFFSET = "点击位置偏移"
    CONF_SCAN_INTERVAL = "识别间隔(秒)"
    CONF_CLICK_INTERVAL = "点击间隔(秒)"
    CONF_MAX_MINUTES = "最长运行(分钟)"
    CONF_AUTO_COMBAT = "进入战斗自动战斗"
    CONF_USE_ULT = "使用终结技"
    CONF_WALK_SECONDS = "未进战斗向前走(秒)"
    OCR_THRESHOLD = 0.8
    # Words that stand for a key: the on-screen ESC hint is not clickable, so press the key.
    KEY_WORDS = {"esc": "esc"}
    WALK_POLL_INTERVAL = 0.3
    WALK_TEXT_SCAN_INTERVAL = 1.0

    def configure_ocr_click(self):
        self.default_config.update({
            self.CONF_WORDS: "",
            self.CONF_CLICK_OFFSET: "",
            self.CONF_SCAN_INTERVAL: 0.4,
            self.CONF_CLICK_INTERVAL: 2.0,
            self.CONF_MAX_MINUTES: 0,
            self.CONF_AUTO_COMBAT: True,
            self.CONF_USE_ULT: True,
            self.CONF_WALK_SECONDS: 10.0,
        })
        ocr_temp_abyss_team.configure(self)  # [lw-temp]
        self.config_description.update({
            self.CONF_WORDS: "全屏OCR, 按文字从左到右优先点击, 支持/、逗号和换行; "
                             "如 无尽挑战/开始挑战; 每项至少2个字, 忽略空格和大小写; "
                             "同一文字出现多处时先点完全相同的、再点靠下的, 点后画面没变就轮换下一处; "
                             "ESC 特殊处理: 识别到时按键盘ESC而不是点击",
            self.CONF_CLICK_OFFSET: "按文字调整点击位置, 每行一项: 文字=横向,纵向; 单位是该文字框的高度, "
                                    "向右向下为正, 向左向上为负; 如 ESC=0,-2 表示点在ESC文字上方约2个字高的图标上; "
                                    "未填写的文字点在文字中心",
            self.CONF_SCAN_INTERVAL: "每次OCR识别之间的等待, 默认0.4秒; 范围0.1~10秒",
            self.CONF_CLICK_INTERVAL: "两次点击之间的最短间隔, 默认2秒; 范围0.5~60秒; "
                                      "文字持续出现时按此间隔重复点击",
            self.CONF_MAX_MINUTES: "到时自动停止, 0为不限, 手动停止任务即可结束",
            self.CONF_AUTO_COMBAT: "本任务运行时框架不调度自动战斗, 开启后识别到战斗由本任务接管战斗, "
                                   "战斗中丢失目标先转身索敌(已出现点击文字则直接结束), "
                                   "脱战后继续OCR点击",
            self.CONF_WALK_SECONDS: "在队伍画面且没有可点文字时, 同轨外之境任务按住W加冲刺向前走找战斗; "
                                    "走满该秒数仍未进战斗就停下, 直到下次战斗或点击后再走; "
                                    "0为关闭, 最大60秒",
        })

    def _ocr_click_float(self, key, default, low, high) -> float:
        try:
            value = float(self.config.get(key, default))
        except (TypeError, ValueError):
            return default
        return min(high, max(low, value)) if math.isfinite(value) else default

    def ocr_click_run(self):
        """Re-read config every scan so words/intervals edited mid-run apply immediately."""
        if not parse_words(self.config.get(self.CONF_WORDS, "")):
            self.log_error("未配置点击文字, 请在任务设置中填写后再启动", notify=True)
            return
        started = time.monotonic()
        self.info_set("点击次数", 0)
        clicks = 0
        next_click = 0.0
        last_words = None
        last_offsets = None
        # Centers clicked without the screen changing; each one is skipped while it stays put.
        tried = []
        # One walk per combat/click, so an idle field never turns into endless running.
        walk_spent = False
        abyss_team = ocr_temp_abyss_team.TempAbyss(self)  # [lw-temp] 全站深境选人/选BUFF
        self._lw_temp_abyss = abyss_team  # [lw-temp] 战死重开
        while True:
            words = parse_words(self.config.get(self.CONF_WORDS, ""))
            if words != last_words:
                self.log_info(f"OCR识别点击优先级: {' > '.join(words) or '(空)'}")
                last_words = words
            offsets = parse_offsets(self.config.get(self.CONF_CLICK_OFFSET, ""))
            if offsets != last_offsets:
                if offsets:
                    shown = ", ".join(f"{w}=({dx:g},{dy:g})" for w, (dx, dy) in offsets.items())
                    self.log_info(f"OCR识别点击位置偏移: {shown}")
                last_offsets = offsets
            scan_interval = self._ocr_click_float(self.CONF_SCAN_INTERVAL, 0.4, 0.1, 10.0)
            click_interval = self._ocr_click_float(self.CONF_CLICK_INTERVAL, 2.0, 0.5, 60.0)
            max_minutes = self._ocr_click_float(self.CONF_MAX_MINUTES, 0.0, 0.0, 24 * 60.0)
            if max_minutes > 0 and time.monotonic() - started >= max_minutes * 60:
                break
            self.next_frame()
            if self.config.get(self.CONF_AUTO_COMBAT, True) and self.in_combat():
                self.info_set("状态", "战斗中")
                self.log_info("OCR识别点击: 进入战斗, 开始自动战斗")
                # A lost target mid-fight is usually a monster out of view: turn around while
                # retargeting like the abyss task before giving up and walking forward.
                with self.retarget_turn_policy(enable=True):
                    self.lw_combat_run()
                self.log_info("OCR识别点击: 脱离战斗, 继续识别")
                abyss_team.death.after_combat()  # [lw-temp] 战死: ESC 重新挑战
                walk_spent = False
                continue
            boxes = (self.ocr(threshold=self.OCR_THRESHOLD) or []) if words else []
            if abyss_team.maybe_run([str(box.name) for box in boxes]):  # [lw-temp]
                continue  # [lw-temp]
            ranked = rank_matches(boxes, words)
            picked = ranked or None
            if picked is None:
                tried = []
            walk_seconds = self._ocr_click_float(self.CONF_WALK_SECONDS, 10.0, 0.0, 60.0)
            if picked is None and walk_seconds > 0 and not walk_spent and self.is_in_team():
                self.info_set("状态", "向前走找战斗")
                if self.ocr_click_walk(walk_seconds, words) == "timeout":
                    walk_spent = True
                    self.log_info(f"OCR识别点击: 向前走 {walk_seconds:.0f}s 未进入战斗, 停止前进")
                continue
            if picked is None:
                self.info_set("状态", "未识别到配置文字" if words else "点击文字为空, 等待配置")
            elif time.monotonic() >= next_click:
                index, tried = choose_match(ranked, tried)
                word, box = ranked[index]
                key = self.KEY_WORDS.get(word.casefold())
                if key is not None:
                    result = self.send_key(key)
                    done = f"已按键: {word}"
                else:
                    tried.append(_box_center(box))
                    target = offset_box(box, offsets.get(word))
                    result = self.operate_click(target, action_name="ocr_click_word")
                    done = f"已点击: {word}"
                    if len(ranked) > 1:
                        done += f" (第{index + 1}/{len(ranked)}个: {_normalize(box.name)})"
                next_click = time.monotonic() + (click_interval if result is not False else 0.5)
                if result is not False:
                    walk_spent = False
                    clicks += 1
                    self.info_set("点击次数", clicks)
                    self.info_set("状态", done)
                    self.log_info(f"OCR识别点击: {done}")
                else:
                    self.info_set("状态", f"点击被拦截: {word}")
            self.sleep(scan_interval)
        self.log_info(f"OCR识别点击到达最长运行时间, 共点击 {clicks} 次", notify=True)

    def lw_combat_abort_reason(self) -> str | None:  # [lw-temp] 全站深境战死重开
        temp = getattr(self, "_lw_temp_abyss", None)  # [lw-temp]
        return temp.death.abort_reason() if temp is not None else None  # [lw-temp]

    def lw_retarget_interrupt(self) -> bool:
        """Target lost and a configured word (a settlement button) shows: the fight is over."""
        inherited = getattr(super(), "lw_retarget_interrupt", None)
        if callable(inherited) and inherited():
            return True
        words = parse_words(self.config.get(self.CONF_WORDS, ""))
        if not words:
            return False
        boxes = self.ocr(threshold=self.OCR_THRESHOLD) or []
        if pick_text([box.name for box in boxes], words) is None:
            return False
        self.log_info("OCR识别点击: 锁敌时已出现点击文字, 战斗结束, 跳过转身索敌")
        return True

    def ocr_click_walk(self, time_out: float, words) -> str:
        """Sprint forward like the abyss task; stop on combat, a clickable word or timeout."""
        self.middle_click(after_sleep=0.2)
        deadline = time.monotonic() + time_out
        next_text_scan = time.monotonic() + self.WALK_TEXT_SCAN_INTERVAL
        held = False
        try:
            while time.monotonic() < deadline:
                self.next_frame()
                # In sight, W goes up before in_combat() locks on (up to 3s) and reads the team:
                # a held W sprinted into the pack meanwhile. A failed lock-on walks on.
                if held and self.lw_enemy_in_sight():
                    self.send_key_up("w")
                    held = False
                if self.in_combat():
                    return "combat"
                if not self.is_in_team():
                    return "left_team"
                if words and time.monotonic() >= next_text_scan:
                    next_text_scan = time.monotonic() + self.WALK_TEXT_SCAN_INTERVAL
                    boxes = self.ocr(threshold=self.OCR_THRESHOLD) or []
                    if pick_text([box.name for box in boxes], words) is not None:
                        return "text"
                if not held:
                    self.send_key_down("w")
                    held = True
                    self.sleep(0.1)
                    self.send_key("lshift")
                self.sleep(self.WALK_POLL_INTERVAL)
            return "timeout"
        finally:
            if held:
                self.send_key_up("w")
