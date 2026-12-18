"""[lw] 999 从大世界启动的前缀流程。

F1 异象追猎传送到黑之书 → 地图点九百九十九夜图标传送 → 落在公寓门口, 中键回正视角,
往前走到椅子旁出现"九百九十九夜"交互 → F → 点"进入沃伦大陆" → 传送回配置的篝火,
之后交给原有的 999 刷怪循环。已经在 999 里(地图标题是配置位置所在地图)时不做任何事。
接线: DSDFarmTask.do_run 一行。
"""

from __future__ import annotations

import re
import time

import cv2
from ok import Box


def _text(box: Box) -> str:
    return re.sub(r"\s+", "", box.name or "")


class DSDWorldEntryMixin:
    # 地图九百九十九夜图标, 取自 2560x1440 中等缩放地图截图
    LW_DSD_MAP_ICON_PATH = "assets/images/lw_map_dsd.png"
    LW_DSD_MAP_ICON_SOURCE_WIDTH = 2560
    LW_DSD_MAP_ICON_THRESHOLD = 0.75
    # 999 内地图左上角卷轴标题(如"赤龙古堡"); 大世界地图没有
    LW_DSD_MAP_BANNER_ROI = (0.02, 0.03, 0.21, 0.13)
    LW_DSD_START_ROI = (0.78, 0.79, 0.94, 0.88)
    LW_DSD_START_TEXT = "沃伦大陆"
    LW_DSD_ENTRY_TEXT = "九百九十九夜"
    # 椅子的交互提示跟着椅子在画面里的位置走, 不在通常 F 图标的固定位置(实测左偏约 40px),
    # 所以直接在画面中部偏右 OCR 提示文字
    LW_DSD_ENTRY_ROI = (0.45, 0.35, 0.85, 0.75)
    # 用户实测路线: 面向门 W 约 1.5 秒走到岛台尽头, 再 D 约 0.5 秒到椅子旁; D 留余量, 找到即停
    LW_DSD_WALK_FORWARD_SECONDS = 1.5
    LW_DSD_WALK_RIGHT_SECONDS = 1.5
    _lw_dsd_map_icon = None

    def lw_dsd_map_name(self) -> str:
        return str(self.config.get(self.CONF_LOCATION, "")).split("-")[0]

    def lw_in_dsd_map(self) -> bool:
        """打开地图看左上角标题是不是配置位置所在的 999 地图。"""
        self.ensure_main()
        self.open_map(zoom=None)  # RU defaults to zoom="mid" now
        name = self.lw_dsd_map_name()
        texts = [_text(b) for b in self.ocr(box=self.box_of_screen(*self.LW_DSD_MAP_BANNER_ROI))]
        self.ensure_main()
        return bool(name) and any(name in text for text in texts)

    def lw_find_dsd_map_icon(self) -> Box | None:
        cls = type(self)
        if cls._lw_dsd_map_icon is None:
            cls._lw_dsd_map_icon = cv2.imread(self.LW_DSD_MAP_ICON_PATH)
        template, frame = cls._lw_dsd_map_icon, self.frame
        if template is None or frame is None:
            return None
        scale = frame.shape[1] / self.LW_DSD_MAP_ICON_SOURCE_WIDTH
        size = max(1, round(template.shape[1] * scale)), max(1, round(template.shape[0] * scale))
        template = cv2.resize(template, size) if size != template.shape[1::-1] else template
        result = cv2.matchTemplate(frame[:, :, :3], template, cv2.TM_CCOEFF_NORMED)
        _, confidence, _, (x, y) = cv2.minMaxLoc(result)
        if confidence < self.LW_DSD_MAP_ICON_THRESHOLD:
            return None
        return Box(x, y, size[0], size[1], confidence=confidence, name="map_dsd")

    def lw_find_dsd_entry_prompt(self) -> bool:
        """椅子旁的交互提示, 文字是"九百九十九夜"。"""
        boxes = self.ocr(box=self.box_of_screen(*self.LW_DSD_ENTRY_ROI))
        return any(self.LW_DSD_ENTRY_TEXT in _text(b) for b in boxes)

    def lw_find_dsd_start_button(self) -> Box | None:
        boxes = self.ocr(box=self.box_of_screen(*self.LW_DSD_START_ROI))
        return next((b for b in boxes if self.LW_DSD_START_TEXT in _text(b)), None)

    def lw_hold_until(self, key, seconds, condition) -> bool:
        """按住 key 直到 condition 成立或超时, 松开后返回是否成立。"""
        deadline = time.monotonic() + seconds
        self.send_key_down(key)
        try:
            while time.monotonic() < deadline:
                self.next_frame()
                if condition():
                    return True
            return False
        finally:
            self.send_key_up(key)

    def lw_walk_to_dsd_chair(self):
        """落在公寓门口面向门: 中键回正视角, W 约 1.5 秒到岛台尽头, 再 D 到出现"九百九十九夜"交互。"""
        # 落地后镜头可能还在过渡, 中键连按三次(同喷泉签到)确保回正
        for _ in range(3):
            self.middle_click(after_sleep=0.3)
        self.sleep(0.7)
        self.screenshot("dsd_entry_camera_reset")  # 诊断: 回正后应面向公寓门
        self.log_info("999 前缀: 中键回正视角, W 走向岛台尽头")
        if self.lw_hold_until("w", self.LW_DSD_WALK_FORWARD_SECONDS, self.lw_find_dsd_entry_prompt):
            self.log_info("999 前缀: 往前走时找到九百九十九夜交互")
            return
        self.log_info("999 前缀: D 走向椅子")
        if self.lw_hold_until("d", self.LW_DSD_WALK_RIGHT_SECONDS, self.lw_find_dsd_entry_prompt):
            self.log_info("999 前缀: 找到九百九十九夜交互")
            return
        self.screenshot("dsd_entry_prompt_missing")
        raise RuntimeError("999 前缀: 公寓里没走到九百九十九夜交互点, 已停止")

    def lw_press_dsd_start(self):
        start = self.wait_until(self.lw_find_dsd_start_button, time_out=15, raise_if_not_found=True)
        self.wait_until(
            lambda: not self.lw_find_dsd_start_button(),
            pre_action=lambda: self.operate_click(start, interval=2),
            time_out=10,
            raise_if_not_found=True,
        )

    def lw_wait_entered_dsd(self, time_out=300):
        """进入沃伦大陆后等回到操控界面。

        2026-12-19: 血条斜杠认不出时 (五位数血量把斜杠挤出了搜索范围, 已放宽), 只等队伍界面
        会一直等到超时; 小地图玩家箭头还在, 也算进入。
        """
        return self.wait_until(
            lambda: self.is_in_team() or self.in_world(),
            time_out=time_out,
            settle_time=1,
            raise_if_not_found=True,
        )

    def lw_enter_dsd_from_world(self) -> bool:
        """大世界启动时走完进入 999 的前缀并回到配置篝火; 已在 999 内返回 False。"""
        if not self.lw_find_dsd_start_button():
            if self.lw_in_dsd_map():
                return False
            from src.tasks.onetime.AnomalyHunter import AnomalyHunter

            self.info_set("999 前缀", "传送到黑之书")
            hunter = self.get_task_by_class(AnomalyHunter)
            hunter.open_hunter_page()
            # RU picks hunt targets by their reward item; 黑之书's is this page.
            hunter.travel_to_hunter_target(AnomalyHunter.LEGACY_TARGET_MAP["黑之书"])
            self.info_set("999 前缀", "地图传送到九百九十九夜")
            self._execute_map_teleport(find_func=self.lw_find_dsd_map_icon, zoom="mid")
            self.wait_in_team(time_out=300, settle_time=1)
            self.info_set("999 前缀", "走到椅子旁交互")
            self.lw_walk_to_dsd_chair()
            self.wait_until(
                lambda: not self.is_in_team(),
                pre_action=lambda: self.send_key("f", interval=2),
                time_out=10,
                raise_if_not_found=True,
            )
        self.info_set("999 前缀", "进入沃伦大陆")
        self.lw_press_dsd_start()
        self.lw_wait_entered_dsd()
        self.info_set("999 前缀", "传送回配置篝火")
        self.deside_map_zoom()
        self.lw_teleport_back_to_location()
        self.info_set("999 前缀", "完成")
        return True
