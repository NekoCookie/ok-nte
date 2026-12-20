"""999 掉落条: 战斗时只缓存变化的小图, 轮末按出现顺序 OCR。"""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher

import cv2
from ok import TaskDisabledException

from src.runtime.paths import APP_DIR
from src.utils import clock, image_utils

CONF_DRY = "连续无纽扣掉落条数"
CONF_TRACE = "记录纽扣掉落截图"
DEFAULT_DRY = 30
_ITEM = re.compile(r"([\u4e00-\u9fff]{2,10})[×xX*](\d{1,8})")
_BUTTON = "神秘纽扣"
_BLUE = image_utils.HSVRange((99, 125, 75), (132, 255, 255))
_GOLD = image_utils.HSVRange((12, 130, 100), (34, 255, 255))


def _drop_lines(boxes):
    """名称和数量有时被 OCR 拆成两个框, 在归一化的 58px 行内合并。"""
    lines = []
    for box in sorted(boxes, key=lambda b: b.y):
        # 伤害数字可能盖住掉落区, 不把跨行的大字拼进物品数量。
        if box.height > 58:
            continue
        if not lines or box.y - lines[-1][0].y > 22:
            lines.append([])
        lines[-1].append(box)
    return ["".join(b.name for b in sorted(line, key=lambda b: b.x)) for line in lines]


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
class DropCounter:
    dry: int = 0
    last_button_round: int = 0
    previous: tuple = ()

    def observe(self, texts, number):
        rows = []
        for text in texts:
            clean = re.sub(r"[\s,，.]", "", text)
            match = _ITEM.fullmatch(clean)
            if "纽扣" in clean or "神秘纽" in clean:
                # 数量读不清也不能据此判满。
                rows.append((_BUTTON, int(match[2]) if match else 0))
            elif match and int(match[2]) > 0:
                rows.append((match[1], int(match[2])))
        if not rows:
            return ()
        rows = tuple(rows)
        # 列表从上向下追加, 顶部逐条淡出。漏读或淡出只剩旧行时保留原窗口。
        old = self.previous
        # 淡出时首行会残缺, 中间也会漏行。按最后一段匹配对齐, 只追加它后面的行。
        blocks = SequenceMatcher(None, old, rows, autojunk=False).get_matching_blocks()
        overlap = 0
        if len(blocks) > 1:  # 最后一项是空哨兵
            anchor = blocks[-2]
            overlap = anchor.b + anchor.size
        # 上帧漏识别的纽扣可能出现在锚点之前。宁可少算连续条数, 也不忽略这次掉落。
        recovered = ()
        if not any(name == _BUTTON for name, _ in old):
            recovered = tuple(row for row in rows[:overlap] if row[0] == _BUTTON)
        if overlap == len(rows) and not recovered:
            return ()
        new = recovered + rows[overlap:]
        self.previous = rows
        for name, _ in new:
            if name == _BUTTON:
                self.dry = 0
                self.last_button_round = number
            else:
                self.dry += 1
        return new


def _read_balance(task):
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
        self.counter = DropCounter()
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
                self.gained = delta > 0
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
        self.gained = False
        self.counter.previous = ()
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

    def finish(self, task):
        number = task.current_round
        count = self.counter
        for ms, crop, _pattern in self.samples:
            task.lw_wait_until_input_allowed()
            boxes = task.ocr(frame=crop[:, 69:].copy(), threshold=0.8)
            texts = _drop_lines(boxes)
            new = count.observe(texts, number)
            self._record(task, crop, dict(round=number, ms=ms, texts=texts, new=new, dry=count.dry))
        if self.gained:
            count.last_button_round = number
            count.dry = 0
        task.info_set("最后掉纽扣轮次", count.last_button_round or "未识别到")
        task.info_set("连续无纽扣", f"{count.dry}/{self.limit}")
        task.log_info(
            f"999 第 {number} 轮掉落: 检查 {self.checked} 帧, 精简 {self.thinned} 张, OCR {len(self.samples)} 张, "
            f"最后掉落轮次 {count.last_button_round}, 连续无纽扣 {count.dry}"
        )
        if count.dry >= self.limit:
            task.info_set("疑似刷满轮次", number)
            task.stop_rounds(f"第 {number} 轮连续 {count.dry} 条掉落无纽扣, 疑似刷满")
