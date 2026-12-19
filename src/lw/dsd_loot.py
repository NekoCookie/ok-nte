"""999 掉落条: 战斗时只缓存变化的小图, 轮末按出现顺序 OCR。"""

import json
import re
from dataclasses import dataclass
from datetime import datetime

import cv2

from src.runtime.paths import APP_DIR
from src.utils import clock, image_utils

CONF_DRY = "连续无纽扣掉落条数"
CONF_TRACE = "记录纽扣掉落截图"
DEFAULT_DRY = 30
_ITEM = re.compile(r"([\u4e00-\u9fff]{2,10})[×xX*](\d{1,8})")
_BUTTON = "神秘纽扣"
_BLUE = image_utils.HSVRange((99, 125, 75), (132, 255, 255))
_GOLD = image_utils.HSVRange((12, 130, 100), (34, 255, 255))


def add_loot_config(task, *, store):
    task.default_config[CONF_DRY] = DEFAULT_DRY if store else 0
    task.default_config[CONF_TRACE] = store
    task.config_description[CONF_DRY] = (
        "每条掉落算一次, 掉纽扣清零。轮末达到阈值判为疑似刷满, 提前停刷。"
        "0 关闭识别, 仅按轮数运行。快速滚动和遮挡可能误判。"
    )
    task.config_description[CONF_TRACE] = (
        "开启掉落识别时保存左侧掉落区和判定记录到 logs/dsd_loot, 仅本地保留最近 240 张。"
    )


@dataclass
class DropCounter:
    dry: int = 0
    buttons: int = 0
    last_button_round: int = 0
    previous: tuple = ()

    def observe(self, texts, number):
        rows = []
        for text in texts:
            clean = re.sub(r"[\s,，]", "", text)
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
        # 首个新行以前允许存在漏字的旧行, 例如 ABC -> ACD 只追加 D。
        overlap = 0
        it = iter(old)
        for row in rows:
            if row not in it:
                break
            overlap += 1
        if overlap == len(rows):
            return ()
        new = rows[overlap:]
        self.previous = rows
        for name, amount in new:
            if name == _BUTTON:
                self.dry = 0
                self.buttons += amount
                self.last_button_round = number
            else:
                self.dry += 1
        return new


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
        self.reset_round()

    def reset_round(self):
        self.counter.previous = ()
        self.samples = []
        self.last_mask = None
        self.last_check = clock.UNSET
        self.started = clock.UNSET
        self.overflow = False
        self.checked = 0

    def capture(self, frame):
        now = clock.now()
        if frame is None or now - self.last_check < 0.1 or self.overflow:
            return
        self.last_check = now
        self.started = self.started or now
        self.checked += 1
        h, w = frame.shape[:2]
        crop = frame[round(h * 0.438):round(h * 0.70), round(w * 0.018):round(w * 0.17), :3]
        # 归一化到 1440p 的掉落区, 含图标方便人工对照。只对文字部分跑 OCR。
        crop = cv2.resize(crop, (389, 377))
        text = crop[:, 95:335]
        mask = cv2.bitwise_or(
            image_utils.filter_by_hsv(text, _BLUE, return_mask=True),
            image_utils.filter_by_hsv(text, _GOLD, return_mask=True),
        )
        # 过滤大片战斗特效, 保留有深色描边的彩色字。
        dark = cv2.inRange(text, (0, 0, 0), (85, 85, 85))
        mask = cv2.bitwise_and(mask, image_utils.morphology_mask(dark, kernel_size=7, to_bgr=False))
        # 六行各 58px, 物品名和数量需要同时出现。忽略空行的背景变化。
        visible = False
        for top in range(9, 357, 58):
            band = mask[top:top + 58]
            if cv2.countNonZero(band[:, :114]) >= 680 and cv2.countNonZero(band[:, 114:]) >= 150:
                visible = True
            else:
                band.fill(0)
        if not visible:
            self.last_mask = None
            return
        if self.last_mask is not None and cv2.countNonZero(cv2.absdiff(mask, self.last_mask)) < 400:
            return
        self.last_mask = mask
        if len(self.samples) >= self.MAX_SAMPLES:
            self.overflow = True
            return
        self.samples.append((round((now - self.started) * 1000), crop))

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
            event.update(run=self.run, sequence=self.sequence, limit=self.limit, overflow=self.overflow)
            (self.root / f"{slot:03}.json").write_text(
                json.dumps(event, ensure_ascii=False), encoding="utf-8"
            )
        except (OSError, cv2.error):
            self.root = None
            task.log_warning("掉落截图写入失败, 本次仅统计")

    def finish(self, task):
        number = task.current_round
        count = self.counter
        for ms, crop in self.samples:
            task.lw_wait_until_input_allowed()
            boxes = task.ocr(frame=crop[:, 69:].copy(), threshold=0.8)
            texts = [b.name for b in sorted(boxes, key=lambda b: b.y)]
            new = count.observe(texts, number)
            self._record(task, crop, dict(round=number, ms=ms, texts=texts, new=new, dry=count.dry))
        if self.overflow:
            count.dry = 0
            task.log_warning("掉落采样超限, 本轮不判满")
        task.info_set("识别纽扣总数", count.buttons)
        task.info_set("最后掉纽扣轮次", count.last_button_round or "未识别到")
        task.info_set("连续无纽扣", f"{count.dry}/{self.limit}")
        task.log_info(
            f"999 第 {number} 轮掉落: 检查 {self.checked} 帧, OCR {len(self.samples)} 张, "
            f"累计识别纽扣 {count.buttons}, 最后掉落轮次 {count.last_button_round}, 连续无纽扣 {count.dry}"
        )
        if count.dry >= self.limit:
            task.info_set("疑似刷满轮次", number)
            task.stop_rounds(f"第 {number} 轮连续 {count.dry} 条掉落无纽扣, 疑似刷满")
