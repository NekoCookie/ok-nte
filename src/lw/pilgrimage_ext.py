"""[lw] 异象巡礼连打同一目标: 奖励页直接点"再次挑战", 不退出再走 F1 传送。

2026-12-22 00:21 领完第一把后退出、开地图传送、F1 选目标、前往、走到入口、确认挑战和队伍,
约 75 秒后才开打第二把; 奖励页上本来就有"再次挑战"(RU 的 REWARD_RETRY_BOX)。
任何一步不顺, 都交回 RU 的退出 + 完整进入流程。
"""

from __future__ import annotations

RETRY_ENTRY_TIMEOUT = 60


def retry_same_target(task) -> bool:
    """Click "再次挑战" on the reward page and wait until back in the arena."""
    retry_box = task.box_of_screen(*task.REWARD_RETRY_BOX, hcenter=True)
    if not task.find_confirm(box=retry_box):
        task.log_info("奖励页没有再次挑战按钮, 退出后重新传送")
        return False
    task.log_info("下一把还是同一目标, 奖励页直接点再次挑战")
    if not task.wait_click_confirm(range=retry_box, raise_if_not_found=False):
        task.log_warning("再次挑战按钮点了没反应, 退出后重新传送")
        return False

    confirm_boxes = [
        task.box_of_screen(*task.CHALLENGE_CONFIRM_BOX, hcenter=True),
        task.box_of_screen(*task.TEAM_CONFIRM_BOX, hcenter=True),
    ]

    def back_in_arena():
        for box in confirm_boxes:
            if button := task.find_confirm(box=box):
                task.operate_click(button, interval=2, action_name="lw_pilgrimage_retry_confirm")
                return None
        return task.is_in_team()

    if task.wait_until(back_in_arena, time_out=RETRY_ENTRY_TIMEOUT, settle_time=1):
        task.log_info("再次挑战已进入, 原地开打")
        return True
    task.log_warning(f"点再次挑战后 {RETRY_ENTRY_TIMEOUT} 秒没回到战斗场景, 退出后重新传送")
    return False
