"""999 掉落条: 战斗时只缓存变化的小图, 轮末 OCR 并按行位跟踪滚动, 逐条计数。"""

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

import cv2
from ok import TaskDisabledException

from src.runtime.paths import APP_DIR
from src.utils import clock, image_utils

CONF_DRY = "连续无纽扣掉落条数"
CONF_TRACE = "记录纽扣掉落截图"
DEFAULT_DRY = 30
_ITEM = re.compile(r"([\u4e00-\u9fff]{2,10})[×xX*](\d{1,8})")
_BUTTON = "神秘纽扣"
_COIN = "沃伦金币"
# 归一化小图里六行的位置固定: 新掉落接在最下面, 顶行淡出后整体上移。
_ROWS = 6
_ROW_CENTER = 37.5
_ROW_PITCH = 58.4
# 实测每条显示约 3.3 秒 (2.3-3.6)。只用于打分, 不当硬性条件。
_MIN_STAY_MS = 2300
_MAX_STAY_MS = 4000
_BLUE = image_utils.HSVRange((99, 125, 75), (132, 255, 255))
_GOLD = image_utils.HSVRange((12, 130, 100), (34, 255, 255))


def _read_row(text):
    """返回 (物品名, 可信数量或 None, 残缺数字), 无法判断是掉落时返回 None。"""
    text = re.sub(r"[\s,，.]", "", text)
    match = _ITEM.fullmatch(text)
    if "纽" in text or re.fullmatch(r"神秘\D?扣?\D?\d*", text):
        name = _BUTTON
    elif "金币" in text or "沃伦" in text or "伦金" in text:
        name = _COIN
    elif match:
        name = match[1]
    else:
        return None
    digits = re.findall(r"\d+", text)
    amount = int(match[2]) if match else 0
    return name, amount or None, digits[-1] if digits else ""


def _read_rows(boxes):
    """按固定行位合并 OCR 框, 返回 {行号: 文字}。伤害数字太高或不在行位上, 不拼进数量。"""
    rows = {}
    for box in boxes:
        offset = box.y + box.height / 2 - _ROW_CENTER
        row = round(offset / _ROW_PITCH)
        if box.height <= 58 and 0 <= row < _ROWS and abs(offset - row * _ROW_PITCH) <= 16:
            rows.setdefault(row, []).append(box)
    return {
        row: "".join(b.name for b in sorted(rows[row], key=lambda b: b.x)) for row in sorted(rows)
    }


def add_loot_config(task, *, store):
    task.default_config[CONF_DRY] = DEFAULT_DRY if store else 0
    task.default_config[CONF_TRACE] = store
    task.config_description[CONF_DRY] = (
        "每条掉落算一次, 掉纽扣清零。轮末达到阈值判为疑似刷满, 提前停刷。"
        "首次刷新前和每轮战后按 B 核对背包余额。0 关闭识别, 仅按轮数运行。快速滚动和遮挡可能误判。"
    )
    task.config_description[CONF_TRACE] = (
        "开启掉落识别时保存左侧掉落区和判定记录到 logs/dsd_loot, 仅本地保留最近 240 张。"
    )


@dataclass
class Drop:
    """列表里的一条掉落。同一条会出现在多张图里, 名称和数量取多数。"""

    since: int
    names: Counter = field(default_factory=Counter)
    amounts: Counter = field(default_factory=Counter)

    @property
    def name(self):
        return self.names.most_common(1)[0][0] if self.names else None

    @property
    def amount(self):
        return self.amounts.most_common(1)[0][0] if self.amounts else None

    def match(self, name, amount, digits):
        if not self.names:
            return 0
        if name != self.name:
            return -4
        if not self.amounts:
            return 0.5
        known = str(self.amount)
        if amount is None:
            return 1 if digits and (digits in known or known in digits) else 0
        if amount in self.amounts:
            return 3
        text = str(amount)
        one_digit_off = len(text) == len(known) and sum(a != b for a, b in zip(text, known)) == 1
        return -1 if one_digit_off else -3


class DropTracker:
    """还原一轮的掉落顺序: 每帧是这个序列上的一个连续窗口, 只会往后移。"""

    def __init__(self):
        self.drops = []
        self.top = 0

    def observe(self, ms, rows):
        """rows 为 {行号: _read_row 结果}。选最合理的上移行数, 只有窗口超出末尾才算新掉落。"""
        if not rows:
            return
        drops = self.drops
        height = max(rows) + 1

        def score(top):
            total = -0.2 * (top - self.top) - max(0, top + height - len(drops))
            total -= 3 * sum(ms - d.since < _MIN_STAY_MS for d in drops[self.top:top])
            total -= 5 * sum(ms - d.since > _MAX_STAY_MS for d in drops[top:top + height])
            return total + sum(
                drops[top + row].match(*read)
                for row, read in rows.items()
                if top + row < len(drops)
            )

        # 同分时取上移最少的, 即新增最少的。
        self.top = max(range(self.top, len(drops) + 1), key=score)
        while len(drops) < self.top + height:
            drops.append(Drop(ms))
        for row, (name, amount, _) in rows.items():
            drop = drops[self.top + row]
            drop.names[name] += 1
            if amount is not None:
                drop.amounts[amount] += 1

    @property
    def buttons(self):
        """每条纽扣的数量, 始终读不清的为 None。"""
        return [d.amount for d in self.drops if d.name == _BUTTON]


def _read_balance(task):
    """没读到时回到主界面重开一次。刚进 999 的第一次打开容易失败。"""
    for _ in range(2):
        balance = _read_balance_once(task)
        if balance is not None:
            return balance
    return None


def _read_balance_once(task):
    """仅在确认背包后读取粉色纽扣右侧数字, 排除相邻金币。"""
    task.lw_perform_input(task.send_key, "b", after_sleep=0.35)
    opened = False
    previous = balance = None
    try:
        for _ in range(7):
            frame = task.next_frame()
            title = task.ocr(0.02, 0.03, 0.07, 0.08, frame=frame, threshold=0.85)
            value = None
            if any(box.name.strip() == "背包" for box in title):
                opened = True
                boxes = task.ocr(0.737, 0.036, 0.798, 0.078, frame=frame, threshold=0.92)
                if len(boxes) == 1:
                    text = boxes[0].name.strip().replace("\uff0c", ",")
                    if re.fullmatch(r"0|[1-9][0-9]{0,7}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2}", text):
                        value = int(text.replace(",", ""))
            if value is not None and value == previous:
                balance = value
                break
            previous = value
            task.sleep(0.18)
    except TaskDisabledException:
        raise
    except Exception as error:
        task.log_warning(f"背包识别异常: {type(error).__name__}")
    if opened:
        task.lw_perform_input(task.send_key, "esc", after_sleep=0.2)
    if not task.wait_until(task.is_in_team, time_out=2, raise_if_not_found=False):
        task.ensure_main(time_out=6)
    return balance


class LootMonitor:
    MAX_SAMPLES = 80
    HISTORY = 240

    def __init__(self, limit, trace, root=None):
        self.limit = limit
        self.dry = 0
        self.last_button_round = 0
        self.root = (root or APP_DIR / "logs" / "dsd_loot") if trace else None
        self.run = datetime.now().astimezone().isoformat(timespec="seconds")
        self.sequence = 0
        self.slot = None
        self.baseline = None
        self.baseline_round = 0
        self.last_balance = None
        self.last_round = None
        self.reset_round()

    def check_balance(self, task, *, initial):
        number = task.current_round
        value = _read_balance(task)
        if value is not None and self.last_balance is not None and value < self.last_balance:
            task.log_warning(f"背包纽扣余额回退 {self.last_balance} -> {value}, 忽略本次读数")
            value = None
        task.info_set("背包纽扣", value if value is not None else "未读到")
        if initial:
            self.baseline = value
            self.baseline_round = number - 1
            self.last_balance = value
            self.last_round = number - 1
            task.log_info(f"999 开始前背包纽扣 {value}")
            return
        delta = total = "未核实"
        if value is not None:
            if self.last_balance is not None and self.last_round == number - 1:
                delta = value - self.last_balance
                self.delta = delta
            if self.baseline is None:
                self.baseline = value
                self.baseline_round = number
            else:
                total = value - self.baseline
                if self.baseline_round:
                    total = f"{total} (从第 {self.baseline_round + 1} 轮起)"
            self.last_balance = value
            self.last_round = number
        task.info_set("本轮新增纽扣", delta)
        task.info_set("累计新增纽扣", total)
        task.log_info(f"999 第 {number} 轮背包纽扣 {value}, 本轮新增 {delta}, 累计新增 {total}")

    def reset_round(self):
        self.delta = None
        self.samples = []
        self.last_mask = None
        self.last_check = clock.UNSET
        self.started = clock.UNSET
        self.thinned = 0
        self.checked = 0

    def capture(self, frame):
        now = clock.now()
        if frame is None or now - self.last_check < 0.1:
            return
        self.last_check = now
        self.started = self.started or now
        self.checked += 1
        h, w = frame.shape[:2]
        crop = frame[round(h * 0.438):round(h * 0.70), round(w * 0.018):round(w * 0.17), :3]
        # 归一化到 1440p 的掉落区, 含图标方便人工对照。只对文字部分跑 OCR。
        crop = cv2.resize(crop, (389, 377))
        text = crop[:, 95:335]
        gold = image_utils.filter_by_hsv(text, _GOLD, return_mask=True)
        mask = cv2.bitwise_or(image_utils.filter_by_hsv(text, _BLUE, return_mask=True), gold)
        # 过滤大片战斗特效, 保留有深色描边的彩色字。
        dark = cv2.inRange(text, (0, 0, 0), (85, 85, 85))
        mask = cv2.bitwise_and(mask, image_utils.morphology_mask(dark, kernel_size=7, to_bgr=False))
        # 六行各 58px, 物品名和数量需要同时出现。忽略空行的背景变化。
        pattern = []
        for top in range(9, 357, 58):
            band = mask[top:top + 58]
            if cv2.countNonZero(band[:, :114]) >= 680 and cv2.countNonZero(band[:, 114:]) >= 150:
                pattern.append(cv2.countNonZero(gold[top:top + 58, :114]) >= 680)
            else:
                band.fill(0)
        if not pattern:
            self.last_mask = None
            return
        ms = round((now - self.started) * 1000)
        if self.last_mask is not None and self.samples[-1][2] == pattern:
            # 行数和颜色未变时优先看数量, 避免背景光效和文字淡出挤占缓存。
            if ms - self.samples[-1][0] < 400:
                return
            if cv2.countNonZero(cv2.absdiff(mask[:, 136:], self.last_mask[:, 136:])) < 250:
                return
        self.last_mask = mask
        self._keep_sample(ms, crop, pattern)

    def _keep_sample(self, ms, crop, pattern):
        """缓存满时压缩时间密集的重复画面, 保留首尾和短暂出现的金色物品。"""
        samples = self.samples
        samples.append((ms, crop, pattern))
        if len(samples) <= self.MAX_SAMPLES:
            return

        def cost(i):
            before, _, left = samples[i - 1]
            current = samples[i][2]
            after, _, right = samples[i + 1]
            only_gold = any(current) and not (any(left) or any(right))
            changed = current != left and current != right
            return only_gold, (after - before) * (3 if changed else 1)

        del samples[min(range(1, len(samples) - 1), key=cost)]
        self.thinned += 1

    def _record(self, task, crop, event):
        if self.root is None:
            return
        try:
            if self.slot is None:
                self.root.mkdir(parents=True, exist_ok=True)
                latest = max(
                    self.root.glob("[0-9][0-9][0-9].jpg"),
                    key=lambda p: p.stat().st_mtime_ns,
                    default=None,
                )
                self.slot = (int(latest.stem) + 1) % self.HISTORY if latest else 0
            slot = self.slot
            self.slot = (slot + 1) % self.HISTORY
            self.sequence += 1
            ok, data = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 92])
            if not ok:
                raise OSError("JPEG")
            (self.root / f"{slot:03}.jpg").write_bytes(data.tobytes())
            event.update(run=self.run, sequence=self.sequence, limit=self.limit, thinned=self.thinned)
            (self.root / f"{slot:03}.json").write_text(
                json.dumps(event, ensure_ascii=False), encoding="utf-8"
            )
        except (OSError, cv2.error):
            self.root = None
            task.log_warning("掉落截图写入失败, 本次仅统计")

    def _check_total(self, task, buttons):
        """掉落条合计和背包差值互相核对, 对不上时留下告警。"""
        total = sum(amount or 0 for amount in buttons)
        unread = buttons.count(None)
        text = f"{total} ({len(buttons)} 条{f', {unread} 条数量没读清' if unread else ''})"
        if self.delta is None:
            result = f"掉落条 {text}, 背包未核实"
        elif total == self.delta and not unread:
            result = f"掉落条 {text}, 与背包一致"
        else:
            result = f"掉落条 {text}, 背包 {self.delta}, 对不上"
            task.log_warning(f"999 第 {task.current_round} 轮纽扣核对: {result}")
        task.info_set("纽扣核对", result)
        return result

    def finish(self, task):
        number = task.current_round
        tracker = DropTracker()
        for ms, crop, _pattern in self.samples:
            task.lw_wait_until_input_allowed()
            texts = _read_rows(task.ocr(frame=crop[:, 69:].copy(), threshold=0.8))
            reads = {row: _read_row(text) for row, text in texts.items()}
            tracker.observe(ms, {row: read for row, read in reads.items() if read})
            # top 和 total 是本图对齐后的首行序号和累计条数, 供离线核对。
            self._record(task, crop, dict(
                round=number, ms=ms, rows=texts, top=tracker.top, total=len(tracker.drops)
            ))
        for drop in tracker.drops:
            if drop.name == _BUTTON:
                self.dry = 0
                self.last_button_round = number
            elif drop.name:
                self.dry += 1
        if self.delta:
            self.last_button_round = number
            self.dry = 0
        task.info_set("最后掉纽扣轮次", self.last_button_round or "未识别到")
        task.info_set("连续无纽扣", f"{self.dry}/{self.limit}")
        task.log_info(
            f"999 第 {number} 轮掉落: 检查 {self.checked} 帧, 精简 {self.thinned} 张, OCR {len(self.samples)} 张, "
            f"共 {len(tracker.drops)} 条, {self._check_total(task, tracker.buttons)}, "
            f"最后掉落轮次 {self.last_button_round}, 连续无纽扣 {self.dry}"
        )
        if self.dry >= self.limit:
            task.info_set("疑似刷满轮次", number)
            task.stop_rounds(f"第 {number} 轮连续 {self.dry} 条掉落无纽扣, 疑似刷满")
