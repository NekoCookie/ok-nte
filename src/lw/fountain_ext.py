"""[lw] 喷泉签到: 点许愿后点击丢失时补点。

许愿成功会播动画然后回大世界; 点击没被游戏接收时选项菜单一直停着,
原流程只会等跳过按钮, 20 秒后失败并把游戏留在对话里。
接线: FountainTask.fountain_sign_in 一行。
"""

from __future__ import annotations

import time

LW_WISH_MENU_STUCK_SECONDS = 2.0
LW_WISH_RECLICK_MAX = 2


class FountainTaskExtMixin:
    def lw_wait_wish_until_world(self, sign_btn, sign_mode, time_out) -> bool:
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
                self.click_sign_action(sign_btn, sign_mode)
                menu_since = None
            self.sleep(0.2)
        return False
