"""[lw] 异象追猎连打: 领完宝箱后 BOSS 会在原地刷新, 先原地等它, 等不到才重走 F1 传送流程。"""

HUNTER_RESPAWN_WAIT_SECONDS = 10


def wait_hunter_respawn(task, time_out: float = HUNTER_RESPAWN_WAIT_SECONDS) -> bool:
    """原地等 BOSS 刷新并进入战斗; 超时返回 False, 由调用方走完整的传送流程兜底。"""
    task.log_info(f"领完奖励, 原地等待BOSS刷新(最多{time_out:g}秒)")
    if task.wait_until(task.in_combat, time_out=time_out, raise_if_not_found=False):
        task.log_info("BOSS已刷新, 原地直接开打")
        return True
    task.log_info(f"{time_out:g}秒内BOSS没刷新, 重新打开F1传送过去")
    return False
