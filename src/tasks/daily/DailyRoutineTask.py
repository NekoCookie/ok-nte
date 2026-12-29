import re
import unicodedata
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
from itertools import islice

from ok import TaskDisabledException
from ok.util.config import Config

from src.lw.daily_routine_ext import DailyRoutineExtMixin  # [lw]
from src.tasks.AbyssTask import AbyssTask  # [lw]
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.CultivationTask import CultivationTask  # [lw]
from src.tasks.daily.CinemaDateTask import CinemaDateTask
from src.tasks.daily.CoffeeTask import CoffeeTask
from src.tasks.daily.DailyClaimTask import DailyClaimTask
from src.tasks.daily.FountainTask import FountainTask
from src.tasks.daily.FurnitureTask import FurnitureTask
from src.tasks.daily.GiftTask import GiftTask
from src.tasks.daily.StoreTask import StoreTask
from src.tasks.NTEOneTimeTask import NTEOneTimeTask
from src.tasks.StoreReminderTask import StoreReminderTask  # [lw]
from src.tasks.onetime.AnomalyHunter import AnomalyHunter
from src.tasks.onetime.AnomalyPilgrimage import AnomalyPilgrimage
from src.tasks.onetime.AnomalyTask import AnomalyTask
from src.tasks.onetime.VolleyballTask import VolleyballTask  # [lw]

__all__ = ["DailyRoutineEntry", "DailyRoutineTask", "format_failed_item", "selection_is_complete"]


@dataclass(frozen=True)
class DailyRoutineEntry:
    task_id: str
    task_class: type
    enabled_by_default: bool = False
    exclusive_group: str | None = None
    daily_config: bool = False


_ANOMALY_HUNTER_ID = "daily_anomaly_hunter"

DAILY_ROUTINE_ENTRIES = (
    DailyRoutineEntry("anomaly_pilgrimage", AnomalyPilgrimage, daily_config=True),
    DailyRoutineEntry("daily_anomaly", AnomalyTask, True, "daily_anomaly", daily_config=True),
    DailyRoutineEntry(_ANOMALY_HUNTER_ID, AnomalyHunter, False, "daily_anomaly", daily_config=True),
    DailyRoutineEntry("cultivation", CultivationTask, False, "daily_anomaly", daily_config=True),  # [lw] 养成
    DailyRoutineEntry("coffee", CoffeeTask),
    DailyRoutineEntry("daily_claim", DailyClaimTask, True),
    DailyRoutineEntry("cinema_date", CinemaDateTask),
    DailyRoutineEntry("fountain", FountainTask),
    DailyRoutineEntry("furniture", FurnitureTask),
    DailyRoutineEntry("gift", GiftTask),
    DailyRoutineEntry("store_purchase", StoreTask),
    DailyRoutineEntry("store_reminder", StoreReminderTask),  # [lw] 商店提醒
    DailyRoutineEntry("volleyball_weekly", VolleyballTask, daily_config=True),  # [lw] 排球: 刷经验+周赛
    DailyRoutineEntry("abyss", AbyssTask, daily_config=True),  # [lw] 轨外之境
)


DAILY_RESULT_TEMPLATE_ZH = """【ok-nte · 日常任务报告】

状态: {state}
成功 {success_count} 项 | 失败 {failed_count} 项 | 跳过 {skipped_count} 项

❌ 失败
{failed}

✅ 成功
{success}

⏭️ 跳过
{skipped}"""

DAILY_RESULT_TEMPLATE_EN = """[ok-nte · Daily Routine Report]

Status: {state}
Succeeded: {success_count} | Failed: {failed_count} | Skipped: {skipped_count}

❌ Failed
{failed}

✅ Succeeded
{success}

⏭️ Skipped
{skipped}"""

FAILED_REASON_MAX_WIDTH = 34
FAILED_REASON_MAX_LINES = 6

REPORT_STATES_ZH = {
    "completed": "✅ 执行完成",
    "completed_with_failures": "⚠️ 执行结束, 存在失败",
    "interrupted": "❌ 异常中断",
}

REPORT_STATES_EN = {
    "completed": "✅ Completed",
    "completed_with_failures": "⚠️ Finished with failures",
    "interrupted": "❌ Interrupted",
}


def _char_display_width(char: str) -> int:
    if unicodedata.category(char) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def _display_width(text: str) -> int:
    return sum(_char_display_width(ch) for ch in text)


def _wrap_reason(text: str, max_width: int):
    # Keep ASCII words together, splitting only words longer than a full line.
    tokens = re.compile(rf"[!-~]{{1,{max_width}}}|.")
    for paragraph in text.splitlines():
        line = ""
        width = 0
        for match in tokens.finditer(" ".join(paragraph.split())):
            token = match.group()
            size = _display_width(token)
            if line and width + size > max_width:
                yield line.rstrip()
                line = ""
                width = 0
            if line or token != " ":
                line += token
                width += size
        if line:
            yield line.rstrip()


def format_failed_item(
    name: str,
    reason: str | None = None,
    *,
    max_width: int = FAILED_REASON_MAX_WIDTH,
    max_lines: int = FAILED_REASON_MAX_LINES,
) -> str:
    title = f"• {name}"
    if not reason or max_width <= 0 or max_lines <= 0:
        return title

    wrapped = _wrap_reason(reason, max_width)
    lines = list(islice(wrapped, max_lines))
    if not lines:
        return title
    if next(wrapped, None) is not None:
        last = lines[-1]
        while last and _display_width(last) + 3 > max_width:
            last = last[:-1]
        lines[-1] = last.rstrip() + "..."[:max_width]
    return title + "\n  └ " + "\n    ".join(lines)


def selection_is_complete(items, entries) -> bool:
    if not items:
        return False
    enabled_groups = set()
    for item in items:
        entry = entries[item["id"]]
        if entry.exclusive_group:
            if item["enabled"]:
                enabled_groups.add(entry.exclusive_group)
        elif not item["enabled"]:
            return False
    return all(
        entry.exclusive_group is None or entry.exclusive_group in enabled_groups
        for entry in entries.values()
    )


def selected_routine_tasks(routine_task):
    tasks = []
    for item in routine_task.normalize_items():
        if not item["enabled"]:
            continue
        if task := routine_task.task_for_id(item["id"]):
            tasks.append(task)
    return tasks


def routine_has_active_tasks(tasks):
    return any(task.enabled or task.running for task in tasks)


def start_routine_tasks(start_controller, routine_task):
    return start_controller.do_start(routine_task)


@dataclass
class _DailyTaskSchema:
    default_config: dict
    config_description: dict
    config_type: dict


class _RoutineStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class _SingleTaskRequest:
    task_id: str
    started: bool = False
    cancelled: bool = False


class _DailyTaskConfig(Config):
    """A task config view persisted in the daily routine task-config store."""

    def __init__(self, routine_task, task_id, task, default_config):
        self.routine_task = routine_task
        self.task_id = task_id
        self.task = task
        self.default = deepcopy(default_config)
        self.validator = getattr(task, "validate", None)
        dict.__init__(self)
        stored_values = deepcopy(routine_task.routine_task_configs.get(task_id, {}))
        if self.verify_config(stored_values, self.default):
            self.save_file()

    def save_file(self):
        self.routine_task.routine_task_configs[self.task_id] = deepcopy(dict(self))


class DailyRoutineTask(DailyRoutineExtMixin, NTEOneTimeTask, BaseNTETask):  # [lw]
    CONF_ITEMS = "Routine Items"
    CONF_BOT_ON_FAILURE = "存在失败时发送 BOT 通知"
    TASK_CONFIGS_FILE_NAME = "DailyRoutineTaskConfigs"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "日常任务"
        self.support_schedule_task = True
        self.show_in_task_tab = False
        self.visible = False
        self.task_status: dict[str, _RoutineStatus] = {}
        self.single_task_request: _SingleTaskRequest | None = None
        self._active_routine_task = None
        self.routine_task_configs = None
        self.default_config[self.CONF_ITEMS] = self.default_items()
        self.default_config.update(
            {
                self.CONF_ITEMS: self.default_items(),
                self.CONF_BOT_ON_FAILURE: True,
            }
        )
        self.config_description.update(
            {
                self.CONF_BOT_ON_FAILURE: "开启仅失败或中断时通知, 关闭每次都通知。\n需在通知设置中启用接收渠道。"  # noqa: E501
            }
        )
        self.config_type[self.CONF_ITEMS] = {"hidden": True}
        self.add_exit_after_config()

    @staticmethod
    def default_items():
        return [
            {"id": entry.task_id, "enabled": entry.enabled_by_default}
            for entry in DAILY_ROUTINE_ENTRIES
        ]

    @staticmethod
    def default_task_configs():
        return {entry.task_id: {} for entry in DAILY_ROUTINE_ENTRIES} | {"city_delivery": {}}  # [lw] 插件稍后注册, 预留键避免 Config 清除派遣设置

    @staticmethod
    def entries_by_id():
        return {entry.task_id: entry for entry in DAILY_ROUTINE_ENTRIES}

    @property
    def current_task_key(self):
        return next(
            (key for key, status in self.task_status.items() if status == _RoutineStatus.RUNNING),
            None,
        )

    @property
    def has_pending_items(self):
        return _RoutineStatus.PENDING in self.task_status.values()

    def queue_batch_status(self):
        task_ids = [item["id"] for item in self.normalize_items() if item["enabled"]]
        self.task_status = dict.fromkeys(task_ids, _RoutineStatus.PENDING)
        return task_ids

    def request_single_task(self, task_id):
        request = _SingleTaskRequest(task_id)
        self.single_task_request = request
        self.task_status = {task_id: _RoutineStatus.PENDING}
        return request

    def clear_unfinished_statuses(self):
        if self.has_pending_items or self.current_task_key is not None:
            self.task_status = {
                key: status
                for key, status in self.task_status.items()
                if status not in (_RoutineStatus.PENDING, _RoutineStatus.RUNNING)
            }

    def on_create(self):
        self.routine_task_configs = Config(
            self.TASK_CONFIGS_FILE_NAME,
            self.default_task_configs(),
        )
        hunter_config = self.routine_task_configs[_ANOMALY_HUNTER_ID]
        target_key = AnomalyHunter.CONF_HUNTER_TARGET
        target = hunter_config.get(target_key)
        migrated = AnomalyHunter.migrate_target(target)
        if migrated != target:
            self.routine_task_configs[_ANOMALY_HUNTER_ID] = {**hunter_config, target_key: migrated}
        # Defer normalization to UI refresh or execution: imported plugins register after on_create.

    def normalize_items(self):
        entries = self.entries_by_id()
        raw_items = self.config.get(self.CONF_ITEMS, [])
        raw_item_list = raw_items if isinstance(raw_items, list) else []
        normalized = []
        seen = set()
        enabled_groups = set()
        for item in raw_item_list:
            if not isinstance(item, dict):
                continue
            task_id = item.get("id")
            if task_id not in entries or task_id in seen:
                continue
            group = entries[task_id].exclusive_group
            enabled = bool(item.get("enabled", False)) and group not in enabled_groups
            if enabled and group:
                enabled_groups.add(group)
            normalized.append({"id": task_id, "enabled": enabled})
            seen.add(task_id)

        # Insert missing tasks after their default predecessor without moving saved tasks.
        insert_at = 0
        for task_id, entry in entries.items():
            if task_id in seen:
                insert_at = next(
                    index + 1 for index, item in enumerate(normalized) if item["id"] == task_id
                )
                continue
            group = entry.exclusive_group
            enabled = entry.enabled_by_default and group not in enabled_groups
            if enabled and group:
                enabled_groups.add(group)
            normalized.insert(insert_at, {"id": task_id, "enabled": enabled})
            insert_at += 1

        if raw_items != normalized:
            self.config[self.CONF_ITEMS] = deepcopy(normalized)  # pyright: ignore[reportOptionalSubscript]
        return normalized

    def set_items(self, items):
        self.config[self.CONF_ITEMS] = deepcopy(items)  # pyright: ignore[reportOptionalSubscript]
        return self.normalize_items()

    def set_item_enabled(self, task_id, enabled):
        entries = self.entries_by_id()
        if task_id not in entries:
            return self.normalize_items()

        items = self.normalize_items()
        for item in items:
            if item["id"] == task_id:
                item["enabled"] = enabled
            elif enabled and entries[task_id].exclusive_group:
                other = entries[item["id"]]
                if other.exclusive_group == entries[task_id].exclusive_group:
                    item["enabled"] = False
        return self.set_items(items)

    def set_all_available_items_selected(self, selected):
        items = self.normalize_items()
        available_ids = {item["id"] for item in items if self.task_for_id(item["id"]) is not None}
        if not selected:
            return self.set_items(
                [
                    {
                        "id": item["id"],
                        "enabled": False if item["id"] in available_ids else item["enabled"],
                    }
                    for item in items
                ]
            )

        entries = self.entries_by_id()
        selected_groups = {
            entries[item["id"]].exclusive_group: item["id"]
            for item in items
            if item["id"] in available_ids
            and item["enabled"]
            and entries[item["id"]].exclusive_group
        }
        assigned_groups = set()
        for item in items:
            if item["id"] not in available_ids:
                continue
            group = entries[item["id"]].exclusive_group
            if not group:
                item["enabled"] = True
            elif group not in assigned_groups:
                item["enabled"] = selected_groups.get(group, item["id"]) == item["id"]
                if item["enabled"]:
                    assigned_groups.add(group)
            else:
                item["enabled"] = False
        return self.set_items(items)

    def set_available_item_order(self, ordered_task_ids):
        items = self.normalize_items()
        available_ids = {item["id"] for item in items if self.task_for_id(item["id"]) is not None}
        if set(ordered_task_ids) != available_ids or len(ordered_task_ids) != len(available_ids):
            return items

        items_by_id = {item["id"]: item for item in items}
        hidden_by_position = [[] for _ in range(len(ordered_task_ids) + 1)]
        visible_position = 0
        for item in items:
            if item["id"] in available_ids:
                visible_position += 1
            else:
                hidden_by_position[visible_position].append(item)

        reordered = []
        for index, task_id in enumerate(ordered_task_ids):
            reordered.extend(hidden_by_position[index])
            reordered.append(items_by_id[task_id])
        reordered.extend(hidden_by_position[-1])
        return self.set_items(reordered)

    def reset_items(self):
        return self.set_items(self.default_items())

    def task_for_id(self, task_id):
        entry = self.entries_by_id().get(task_id)
        return self.get_task_by_class(entry.task_class) if entry is not None else None

    def daily_task_schema(self, task_id, task):
        entry = self.entries_by_id()[task_id]
        setup_config = getattr(entry.task_class, "setup_config", None)
        if callable(setup_config):
            schema = _DailyTaskSchema({}, {}, {})
            setup_config(schema, daily=entry.daily_config)
            return schema
        return _DailyTaskSchema(
            deepcopy(task.default_config),
            deepcopy(task.config_description),
            deepcopy(task.config_type),
        )

    def daily_task_config(self, task_id, task, schema=None):
        if schema is None:
            schema = self.daily_task_schema(task_id, task)
        return _DailyTaskConfig(self, task_id, task, schema.default_config)

    @contextmanager
    def daily_task_card_context(self, task_id, task):
        schema = self.daily_task_schema(task_id, task)
        original_config = task.config
        original_default = task.default_config
        original_description = task.config_description
        original_type = task.config_type
        task.config = self.daily_task_config(task_id, task, schema)
        task.default_config = schema.default_config
        task.config_description = schema.config_description
        task.config_type = schema.config_type
        try:
            yield task
        finally:
            task.config = original_config
            task.default_config = original_default
            task.config_description = original_description
            task.config_type = original_type

    def run(self):
        request, self.single_task_request = self.single_task_request, None
        try:
            if request is not None:
                if request.cancelled:
                    raise TaskDisabledException()
                task_id = request.task_id
                task = self.task_for_id(task_id)
                if task is None or task.enabled or task.running:
                    self.task_status[task_id] = _RoutineStatus.SKIPPED
                else:
                    self._run_routine_task(task_id, task, single_request=request)
                    self.lw_after_routine_items({task_id: task}, single_request=request)  # [lw] 单点商店也刷 999 补买
                return
            super().run()
            self.lw_run_daily()  # [lw] 存盘续跑, 重试失败项, 跑完换号; 每段调用 do_run
        finally:
            self.clear_unfinished_statuses()

    def _run_batch(self):
        try:
            self.do_run()
        except TaskDisabledException:
            raise
        except Exception as error:
            self.screenshot("daily_routine_unexpected_exception")
            self._print_result(interrupted=True)
            self.log_error("DailyRoutineTask error", error)
            raise

    def do_run(self) -> bool:
        self.scene.set_logged_in(False)
        task_ids = self.lw_filter_retry_ids(self.queue_batch_status())  # [lw] 重试/续跑只跑这些项
        try:
            if not task_ids:
                self.log_info("日常任务没有已选任务，跳过执行")
                return True
            tasks = {task_id: self.task_for_id(task_id) for task_id in task_ids}
            if routine_has_active_tasks(task for task in tasks.values() if task is not None):
                self.log_warning("日常任务中的任务已在运行或排队，跳过重复入队")
                return False
            self.lw_reset_task_failure_details()  # [lw] Details belong to one account pass.
            self.lw_begin_routine_progress(task_ids)  # [lw]
            self.log_info("开始执行日常任务")
            for task_id, task in tasks.items():
                self._execute_routine_item(task_id, task)
            self.lw_after_routine_items(tasks)  # [lw] 纽扣不够时刷 999 再补买
            self.lw_finish_routine_main()  # [lw] 收尾回主界面失败也保留各项结果
            self._print_result()
            self.log_info("结束执行日常任务")
            return _RoutineStatus.FAILED not in self.task_status.values()
        finally:
            self.clear_unfinished_statuses()

    def _execute_routine_item(self, task_id, task):
        if task is None:
            self.task_status[task_id] = _RoutineStatus.SKIPPED
            self.log_info(f"任务不支持当前语言, 跳过: {task_id}")
            return
        self.lw_show_routine_progress(task_id)  # [lw]
        error = None  # [lw] Keep the exception available for the LW failure details.
        try:
            self._run_routine_task(task_id, task)
        except TaskDisabledException:
            raise
        except Exception as task_error:
            error = task_error
            self.log_error(f"任务运行失败: {task.name}", task_error)
        result = self.task_status[task_id]
        if result == _RoutineStatus.FAILED:
            self.lw_record_task_failure(task_id, task, error)  # [lw]
            self.lw_capture_routine_failure(f"daily_routine_fail_{task_id}")  # [lw]
        elif result == _RoutineStatus.SKIPPED:
            self.lw_record_task_skip(task_id, task)  # [lw] 今天无需执行的原因
        if result != _RoutineStatus.SKIPPED:
            message = "任务完成" if result == _RoutineStatus.SUCCESS else "任务失败"
            self.log_info(f"{message}: {task.name}")

    def _run_routine_task(self, task_id, task, *, single_request: _SingleTaskRequest | None = None):
        self.task_status[task_id] = _RoutineStatus.RUNNING
        try:
            task.info_clear()
            self.lw_begin_task_failure_capture(task, task_id)  # [lw]
            self.info_set("当前任务", task.name)
            if single_request is None:
                self.log_info(f"开始任务: {task.name}")
            elif not single_request.started:  # [lw] 补买沿用同一次单项请求
                single_request.started = True
                super().run()
            self.ensure_main(check_exit=True)
            with self._active_task_context(task_id, task):
                self.lw_task_start_switch(task)  # [lw] 战斗任务开始时切残虹
                if self.lw_is_retrying_task(task_id):  # [lw] Child tasks may retry failed subitems.
                    self.lw_prepare_task_retry(task)
                result = task.do_run()
                if single_request is None and hasattr(task, "on_daily_end"):
                    task.on_daily_end(result)
        except TaskDisabledException:
            raise
        except Exception as error:
            self.task_status[task_id] = _RoutineStatus.FAILED
            task.info_set("Error", str(error))
            raise
        if result is None or (not result and getattr(task, "lw_daily_skip_reason", None)):  # [lw]
            self.task_status[task_id] = _RoutineStatus.SKIPPED
        else:
            self.task_status[task_id] = _RoutineStatus.SUCCESS if result else _RoutineStatus.FAILED

    def _print_result(self, interrupted=False):
        results = {"success": [], "failed": [], "skipped": []}
        items = {status: [] for status in results}
        for task_id, status in self.task_status.items():
            if status not in results:
                continue
            task = self.task_for_id(task_id)
            name = task.name if task is not None else task_id
            if task is not None and getattr(self, "_app", None) is not None:
                name = self.tr(name)
            results[status].append(name)
            if status == _RoutineStatus.FAILED and task is not None:
                reason = task.info.get(self.INFO_DAILY_FAILURE_REASON)
                reason = reason or self.lw_task_reason_text(task_id)  # [lw]
                items[status].append(format_failed_item(name, reason))
            elif status == _RoutineStatus.SKIPPED and (reason := self.lw_task_reason_text(task_id)):
                items[status].append(format_failed_item(name, reason))  # [lw] 跳过原因
            else:
                items[status].append(f"• {name}")

        for status, names in results.items():
            self.info_set(status, str(names))
        chinese = self.is_chinese()
        template = DAILY_RESULT_TEMPLATE_ZH if chinese else DAILY_RESULT_TEMPLATE_EN
        if interrupted:
            status = "interrupted"
        elif results["failed"]:
            status = "completed_with_failures"
        else:
            status = "completed"
        state_texts = REPORT_STATES_ZH if chinese else REPORT_STATES_EN
        empty_text = "无" if chinese else "None"
        sections = {key: "\n".join(lines) or empty_text for key, lines in items.items()}
        report = template.format(
            state=state_texts[status],
            success_count=len(results["success"]),
            failed_count=len(results["failed"]),
            skipped_count=len(results["skipped"]),
            **sections,
        )

        if not self.config.get(self.CONF_BOT_ON_FAILURE, True) or results["failed"] or interrupted:
            self.log_bot_info(report)
        else:
            self.log_info(report)

    @contextmanager
    def _active_task_context(self, task_id, task, task_config=None):
        if task_config is None:
            task_config = self.daily_task_config(task_id, task)
            task_config = self.lw_merge_task_config(task, task_config)  # [lw]
        previous_task = self._active_routine_task
        previous_interval = self.sleep_check_interval
        original_config = task.config
        self._active_routine_task = task
        self.sleep_check_interval = task.sleep_check_interval
        task.config = task_config
        try:
            yield task
        finally:
            task.config = original_config
            self._active_routine_task = previous_task
            self.sleep_check_interval = previous_interval

    def sleep_check(self):
        if self._active_routine_task is not None:
            return self._active_routine_task.sleep_check()
        return super().sleep_check()
