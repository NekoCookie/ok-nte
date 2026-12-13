"""[lw] 喷泉签到: 按文字认许愿选项; 点许愿后点击丢失时补点。

- 选项按文字认("许愿"/"捞"): 原流程等第一项变粉色高亮才点, 高亮表示当前选中哪一行
  (可能被鼠标悬停等改变), 不表示是哪个选项。12-14 02:00 菜单打开后第一项 30 秒没变粉,
  任务失败; 当时没留现场图, 第一项为什么不亮不确定。
  认不到文字才退回原来的粉色判断; 都认不到存现场图(fountain_no_option)。
- 许愿成功会播动画然后回大世界; 点击没被游戏接收时选项菜单一直停着,
  原流程只会等跳过按钮, 20 秒后失败并把游戏留在对话里。
接线: FountainTask.fountain_sign_in 两行。
"""

from __future__ import annotations

import re
import time

from ok import WaitFailedException

from src.lw.nte_task_ext import DIALOG_OPTION_TEXT_ROI, dialog_leave_text_re

LW_WISH_MENU_STUCK_SECONDS = 2.0
LW_WISH_RECLICK_MAX = 2
# 签到方式 -> 选项文字: "虔诚许愿" / "硬币，喜欢，捞捞"
LW_SIGN_OPTION_RE = {
    "签到": re.compile("许愿"),
    "捞币": re.compile("捞"),
}


class FountainTaskExtMixin:
    def lw_find_sign_option(self, sign_mode):
        """返回 (要点的框, 是否按文字认到)。按文字认到的框直接点; 粉色高亮框交给 click_sign_action。"""
        match = LW_SIGN_OPTION_RE.get(sign_mode, LW_SIGN_OPTION_RE["签到"])
        texts = self.ocr(box=self.box_of_screen(*DIALOG_OPTION_TEXT_ROI)) or []
        # 大世界里喷泉的交互提示也在这一列, 有"离开"才算选项菜单已打开
        if any(dialog_leave_text_re.search(t.name) for t in texts):
            if hits := [t for t in texts if match.search(t.name)]:
                return min(hits, key=lambda b: b.y), True
        if pink := self.find_sign_in_btn():
            return pink, False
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

    def lw_click_sign_option(self, option, sign_mode):
        box, by_text = option
        if by_text:
            self.log_info(f"点喷泉选项 {box.name}")
            self.operate_click(box, after_sleep=1)
        else:
            self.click_sign_action(box, sign_mode)

    def lw_wait_wish_until_world(self, option, sign_mode, time_out) -> bool:
        """等许愿动画结束回到大世界; 选项菜单停留超过 2 秒视为点击丢失, 最多补点 2 次。"""
        deadline = time.time() + time_out
        menu_since = None
        reclicks = 0
        while time.time() < deadline:
            self.next_frame()
            self.check_skip()
            if self.in_team_and_world():
                return True
            if self.lw_find_dialog_leave_option() is None:
                menu_since = None
            elif menu_since is None:
                menu_since = time.time()
            elif time.time() - menu_since >= LW_WISH_MENU_STUCK_SECONDS:
                if reclicks >= LW_WISH_RECLICK_MAX:
                    break
                reclicks += 1
                self.log_info(f"许愿后选项菜单仍在, 补点第 {reclicks} 次")
                self.lw_click_sign_option(option, sign_mode)
                menu_since = None
            self.sleep(0.2)
        return False
