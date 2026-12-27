"""[lw] 排球周赛接入日常: 选每周从周几开始跑, 都市活力用完(0/700)当天跳过。

日常里只显示"每周开始运行日"一项; 发球、接球等打球参数沿用"排球之星"自己的设置,
模式固定为自动周赛, 打完就结束, 不转去刷经验(刷经验不会自己停, 会卡住后面的日常)。

都市活力是大地图右上角两个数里左边的那个(右边是体力)。读到 0 说明本周已经刷过
(用户 2026-12-28); 没读出来不当成 0, 照常去打。
"""

from __future__ import annotations

import re
from datetime import date

from src.lw.daily_progress import game_day

CONF_START_DAY = "每周开始运行日"  # 与异象巡礼同名
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
DEFAULT_START_DAY = "周一"
# 数字靠右对齐, 左边留够"700/700"的宽度, 不含左侧图标和右侧加号。
VITALITY_ROI = (0.684, 0.030, 0.760, 0.080)
VITALITY_LIMIT = "700"
# 斜杠可能认成 1、l、|; 上限固定是 700, 从右边认起。
VITALITY_RE = re.compile(r"^(\d{1,3})[/|lI1]700$")


def parse_vitality(text: str) -> int | None:
    """"0/700" -> 0; 认不清返回 None。"""
    match = VITALITY_RE.match(re.sub(r"\s+", "", text or "").replace("／", "/"))
    if match is None:
        return None
    value = int(match.group(1))
    return value if value <= int(VITALITY_LIMIT) else None


class VolleyballDailyMixin:
    INFO_VITALITY = "都市活力"

    @classmethod
    def setup_config(cls, instance, daily=False):
        """日常设置页只放开始日; 独立任务的设置仍由任务自己声明。"""
        if not daily:
            return
        instance.default_config.update({CONF_START_DAY: DEFAULT_START_DAY})
        instance.config_type.update(
            {CONF_START_DAY: {"type": "drop_down", "options": WEEKDAYS}}
        )
        instance.config_description.update(
            {
                CONF_START_DAY: "仅在所选星期至周日运行自动周赛, 本周更早的日期会跳过; "
                "按游戏日算, 凌晨5点前算前一天。\n"
                "地图右上角都市活力为0表示本周已刷过, 当天跳过。\n"
                "打球参数沿用排球之星里的设置, 打完不转去刷经验。"
            }
        )

    def lw_daily_config(self, daily_config) -> dict:
        """日常里实际用的配置; 调用时 self.config 还是任务自己的配置。"""
        return {
            **self.config,
            **daily_config,
            self.CONF_MODE: self.MODE_WEEKLY,
            self.CONF_WEEKLY_THEN_EXP: False,
        }

    def lw_daily_weekly_skip(self) -> bool:
        """日常里今天不用打时记下原因并返回 True; 单独运行"排球之星"时始终返回 False。"""
        start_day = self.config.get(CONF_START_DAY)
        if start_day is None:
            return False
        today = date.fromisoformat(game_day()).weekday()
        if today < WEEKDAYS.index(start_day):
            self.lw_skip_today(f"今天{WEEKDAYS[today]}, 设置为从{start_day}开始打周赛")
            return True
        vitality = self.lw_read_vitality()
        if vitality == 0:
            self.lw_skip_today("都市活力 0/700, 本周已刷过")
            return True
        return False

    def lw_read_vitality(self) -> int | None:
        """打开大地图读都市活力, 读完关掉地图。"""
        self.ensure_main()
        self.open_map(zoom=None)

        def read():
            boxes = self.ocr(box=self.box_of_screen(*VITALITY_ROI)) or []
            value = parse_vitality("".join(b.name or "" for b in sorted(boxes, key=lambda b: b.x)))
            # 元组让 0 也算读到。
            return None if value is None else (value,)

        result = self.wait_until(read, time_out=5)
        if result is None:
            from src.lw.hunter_treasure import save_diag_frame

            shot = save_diag_frame(self.frame, "volleyball_vitality_unread")
            self.log_warning(f"都市活力没识别出来, 照常打周赛, 现场图: {shot}")
        else:
            self.info_set(self.INFO_VITALITY, f"{result[0]}/{VITALITY_LIMIT}")
        self.ensure_main()
        return result[0] if result else None
