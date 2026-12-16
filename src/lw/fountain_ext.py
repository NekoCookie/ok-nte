"""[lw] 喷泉签到: 模板认不到时按文字认许愿选项; 点许愿后点击丢失时补点。

- 选项: RU 12-06 起按"许愿"/"捞"两个选项各自的模板认(#430)。模板认不到时再按文字认
  ("许愿"/"捞"), 都认不到存现场图(fountain_no_option)。原先 LW 按文字认, 是因为旧流程
  等第一项变粉色高亮才点, 12-14 02:00 第一项 30 秒没变粉, 任务失败。
- 许愿成功会播动画然后回大世界; 点击没被游戏接收时选项菜单一直停着,
  原流程只会等跳过按钮, 20 秒后失败并把游戏留在对话里。
- 签到完 RU 会开地图传送到最近的电话亭离开喷泉。日常里下一项(异象家具等)都自己开面板传送,
  这一下白花 10~14 秒(12-17 实测), 日常里跳过; 单独运行喷泉签到时照旧传送。
接线: FountainTask.fountain_sign_in 三行。
"""

from __future__ import annotations

import re

from ok import WaitFailedException

from src.Labels import Labels
from src.lw.nte_task_ext import DIALOG_OPTION_TEXT_ROI, dialog_leave_text_re
from src.utils import clock

LW_WISH_MENU_STUCK_SECONDS = 2.0
LW_WISH_RECLICK_MAX = 2
# 签到方式 -> 选项文字: "虔诚许愿" / "硬币，喜欢，捞捞"
LW_SIGN_OPTION_RE = {
    "签到": re.compile("许愿"),
    "捞币": re.compile("捞"),
}


class FountainTaskExtMixin:
    def lw_leave_fountain(self):
        """签到完离开喷泉: 由日常调用时不传送, 后面的项各自传送。"""
        routine = getattr(self.executor, "current_task", None)
        if routine is not self and getattr(routine, "_active_routine_task", None) is self:
            self.log_info("日常中签到完不传送电话亭, 下一项会自己传送")
            return
        self.click_nearest_map_teleport()

    def lw_find_sign_option(self, sign_mode):
        """返回要点的选项框: 先按 RU 的选项模板认, 认不到再按文字认。"""
        label = Labels.fountain_coin if sign_mode == self.SIGN_MODE_COIN else Labels.fountain_sign
        if box := self.find_one(label, box=self.box_of_screen(*self.FOUNTAIN_OPTION_BOX)):
            return box
        match = LW_SIGN_OPTION_RE.get(sign_mode, LW_SIGN_OPTION_RE["签到"])
        texts = self.ocr(box=self.box_of_screen(*DIALOG_OPTION_TEXT_ROI)) or []
        # 大世界里喷泉的交互提示也在这一列, 有"离开"才算选项菜单已打开
        if any(dialog_leave_text_re.search(t.name) for t in texts):
            if hits := [t for t in texts if match.search(t.name)]:
                return min(hits, key=lambda b: b.y)
        return None

    def lw_wait_sign_option(self, sign_mode, pre_action, time_out):
        found = self.wait_until(
            lambda: self.lw_find_sign_option(sign_mode),
            pre_action=pre_action,
            time_out=time_out,
            raise_if_not_found=False,
        )
        if not found:
            from src.lw.hunter_treasure import save_diag_frame

            self.log_info(f"喷泉选项认不到, 现场图: {save_diag_frame(self.frame, 'fountain_no_option')}")
            raise WaitFailedException("fountain sign option not found")
        return found

    def lw_wait_wish_until_world(self, option, time_out) -> bool:
        """等许愿动画结束回到大世界; 选项菜单停留超过 2 秒视为点击丢失, 最多补点 2 次。"""
        deadline = clock.now() + time_out
        menu_since = None
        reclicks = 0
        while clock.now() < deadline:
            self.next_frame()
            self.check_skip()
            if self.in_team_and_world():
                return True
            if self.lw_find_dialog_leave_option() is None:
                menu_since = None
            elif menu_since is None:
                menu_since = clock.now()
            elif clock.now() - menu_since >= LW_WISH_MENU_STUCK_SECONDS:
                if reclicks >= LW_WISH_RECLICK_MAX:
                    break
                reclicks += 1
                self.log_info(f"许愿后选项菜单仍在, 补点第 {reclicks} 次")
                self.operate_click(option, after_sleep=1)
                menu_since = None
            self.sleep(0.2)
        return False
