"""[lw] 日常进度存盘: 重启程序后"开始"接着把本轮剩下的项跑完, "重试失败项"仍能用。

规则(用户 2026-12-14 定):
- 开始: 本轮没跑完 -> 只跑还没跑过的项(已成功、已失败的都不再跑); 本轮已跑完 -> 新一轮。
- 重试失败项: 只重跑失败项; 失败记录存在文件里, 重启后照样能重试。
- 进度只在同一个游戏日内有效: 游戏每天北京时间 5 点刷新日常, 过了就作废。

一轮里每个账号一段(pass): 不换号时只有一段; 开了"日常跑完自动换号再跑一轮"有两段。
文件放 configs/(本机数据, 不提交)。
"""

from __future__ import annotations

import copy
import json
import os
from datetime import datetime, timedelta, timezone

from ok import Logger

logger = Logger.get_logger(__name__)

PROGRESS_PATH = os.path.join("configs", "lw_daily_progress.json")
GAME_DAY_START_HOUR = 5  # 游戏每天北京时间 5 点刷新日常(用户确认)
_BEIJING = timezone(timedelta(hours=8))
_STATUS_KEYS = ("success", "failed", "skipped")


def game_day(now: datetime | None = None) -> str:
    """北京时间 5 点前算前一天。按固定 UTC+8 算, 不受进程 TZ 影响。"""
    now = now.astimezone(_BEIJING) if now else datetime.now(_BEIJING)
    return (now - timedelta(hours=GAME_DAY_START_HOUR)).date().isoformat()


def new_round(cycle: bool, day: str | None = None) -> dict:
    return {
        "day": day or game_day(),
        "finished": False,
        "cycle": bool(cycle),
        "passes": [],
        # 当天各项最后一次成功的时间, 按账号(UID, 不知道时 "default")分开, 同一游戏日跨轮保留
        "day_success": {},
    }


def _account_key(uid: str | None) -> str:
    return uid or "default"


def record_day_success(state: dict, account_pass: dict, now: datetime | None = None) -> None:
    """把这一段里新成功的项记进当天记录(已记过的不改时间)。"""
    now = now.astimezone(_BEIJING) if now else datetime.now(_BEIJING)
    record = state.setdefault("day_success", {}).setdefault(_account_key(account_pass.get("uid")), {})
    for task_id in account_pass.get("success", ()):
        record.setdefault(task_id, now.strftime("%H:%M"))


def day_success_at(state: dict, uid: str | None, task_id: str) -> str | None:
    return state.get("day_success", {}).get(_account_key(uid), {}).get(task_id)


def new_pass(name: str = "", uid: str | None = None) -> dict:
    return {"name": name, "uid": uid, "success": [], "failed": [], "skipped": [], "details": {}}


def done_ids(account_pass: dict) -> set[str]:
    return {task_id for key in _STATUS_KEYS for task_id in account_pass.get(key, ())}


def _ordered(ids) -> list[str]:
    return list(dict.fromkeys(ids))


def merge_pass(base: dict, status: dict | None, failure_details: dict | None) -> dict:
    """本段开始时存盘的结果 + 这次运行的结果。这次成功的项从失败里移走(重试时)。"""
    merged = copy.deepcopy(base)
    if not status:
        return merged
    succeeded = set(status.get("success", ()))
    failed_now = list(status.get("failed", ()))
    merged["success"] = _ordered([*base.get("success", ()), *status.get("success", ())])
    merged["failed"] = _ordered(
        [*(i for i in base.get("failed", ()) if i not in succeeded), *failed_now]
    )
    ran = succeeded | set(failed_now)
    merged["skipped"] = _ordered(
        [*(i for i in base.get("skipped", ()) if i not in ran), *status.get("skipped", ())]
    )
    details = {k: v for k, v in base.get("details", {}).items() if k not in succeeded}
    for task_id in [*failed_now, *status.get("skipped", ())]:
        if (failure_details or {}).get(task_id):
            details[task_id] = list(failure_details[task_id])
    merged["details"] = details
    return merged


def resume_point(state: dict | None, enabled_ids: list[str], cycle_enabled: bool):
    """本轮从哪接着跑: 返回 (段序号, 要跑的项), 段还没开始时项为 None; 本轮已跑完返回 None。

    要跑的项按当前勾选算: 断掉后取消勾选的项不再跑, 新勾上的项会补跑。
    """
    if not state or state.get("finished"):
        return None
    passes = state.get("passes", [])
    for index, account_pass in enumerate(passes):
        done = done_ids(account_pass)
        pending = [task_id for task_id in enabled_ids if task_id not in done]
        if pending:
            return index, pending
    if passes and len(passes) == 1 and state.get("cycle") and cycle_enabled:
        return 1, None
    return None


class DailyProgressStore:
    def __init__(self, path: str = PROGRESS_PATH):
        self.path = path

    def load(self) -> dict | None:
        """今天(游戏日)的进度; 没有、读不了或已过期返回 None。"""
        try:
            with open(self.path, encoding="utf-8") as file:
                state = json.load(file)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            logger.warning(f"日常进度文件读不了, 当作没有进度: {error}")
            return None
        if not isinstance(state, dict) or state.get("day") != game_day():
            return None
        passes = state.get("passes")
        if not isinstance(passes, list) or not all(isinstance(p, dict) for p in passes):
            return None
        for account_pass in passes:
            for key, default in new_pass().items():
                account_pass.setdefault(key, copy.deepcopy(default))
        if not isinstance(state.get("day_success"), dict):
            state["day_success"] = {}
        return state

    def save(self, state: dict) -> None:
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as file:
                json.dump(state, file, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError as error:
            # 存不了只影响重启后续跑, 不能让日常本身失败
            logger.warning(f"日常进度存盘失败: {error}")
