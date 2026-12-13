"""[lw] 影院约会: 目标角色今天已约过时算"今天无需执行", 不算失败。

约会名单里每个角色右边是电话图标: 绿色可约, 红色挂断表示今天已约过(用户确认,
12-14 03:05 截图: 法帝娅已约过时是红色挂断, 点了弹"今日在此处对该角色的邀约已达上限")。
右上角"完成今日约会 0/1"约过后仍是 0/1, 不能用来判断。弹出的提示文字往上飘、停留短, 也不用。
红/绿颜色取自同一张截图(2560x1440): 挂断约 RGB(255,90,96), 电话约 RGB(60,190,165);
选中行的粉色边框 B 分量在 130 以上, 不在红色范围内。
接线: CinemaDateTask._select_date 一行。
"""

from __future__ import annotations

# 电话图标列, 同 CinemaDateTask._find_selectable_target
DATE_CALL_ICON_X = (0.907, 0.947)
# 名字框上下各放宽这么多(画面比例)取同一行的图标; 一行约 0.12 高, 图标在名字下方
DATE_ROW_PAD = 0.03
DATED_RED_MIN_RATIO = 0.03

hangup_red_color = {
    "r": (225, 255),
    "g": (75, 105),
    "b": (85, 115),
}


class CinemaDateTaskExtMixin:
    def lw_target_already_dated(self, name_box, target) -> bool:
        """目标名字那一行右边是红色挂断图标: 记为今天无需执行并返回 True。"""
        x0, x1 = DATE_CALL_ICON_X
        top = max(0.0, name_box.y / self.height - DATE_ROW_PAD)
        bottom = min(1.0, (name_box.y + name_box.height) / self.height + DATE_ROW_PAD)
        icon_box = self.box_of_screen(x0, top, x1, bottom, name="date_call_icon")
        if self.calculate_color_percentage(hangup_red_color, icon_box) < DATED_RED_MIN_RATIO:
            return False
        note = self.lw_today_record_note("约过", "今天的记录里没约过, 可能是手动约的")
        self.lw_skip_today(f"今天已约过 {target}(右边是红色挂断); {note}")
        return True
