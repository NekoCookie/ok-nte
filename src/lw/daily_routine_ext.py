import copy
import json
import os
from dataclasses import dataclass

from ok import TaskDisabledException, WaitFailedException
from ok.util.config import Config
from ok.util.file import get_relative_path

from src.lw import daily_progress as progress

# 换号重跑只有日常用, 存在日常任务自己的配置里。12-17 前这两项放在切换账号任务里
# (键名为 _LEGACY_ACCOUNT_KEYS 左边的名字), 单独运行切换账号时用不上, 两处界面还各显示一份。
CONF_ACCOUNT_CYCLE = "跑完自动换号再跑一轮"
CONF_SWITCH_BACK = "第二轮跑完切回原账号"
_LEGACY_ACCOUNT_KEYS = {
    "日常跑完自动换号再跑一轮": CONF_ACCOUNT_CYCLE,
    "第二轮跑完切回原账号": CONF_SWITCH_BACK,
}
_DAILY_CONFIG_NAME = "DailyRoutineTask"
_SWITCH_CONFIG_NAME = "SwitchAccountTask"


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def migrate_account_cycle_config(folder=None) -> bool:
    """把切换账号配置里的换号重跑两项搬进日常配置, 日常已有的不覆盖。

    日常和切换账号都在加载配置前调用: 切换账号的配置一加载就会丢掉不再声明的旧键,
    不管哪个先加载, 先调用的这次都还能读到旧值。
    """
    folder = folder or Config.config_folder
    old = _read_json(get_relative_path(folder, f"{_SWITCH_CONFIG_NAME}.json")) or {}
    values = {new: old[legacy] for legacy, new in _LEGACY_ACCOUNT_KEYS.items() if legacy in old}
    target = get_relative_path(folder, f"{_DAILY_CONFIG_NAME}.json")
    daily = _read_json(target) or {}
    missing = {key: value for key, value in values.items() if key not in daily}
    if not missing:
        return False
    daily.update(missing)
    try:
        os.makedirs(folder, exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(daily, f, ensure_ascii=False, indent=4)
    except OSError:
        return False
    return True

# What a timed-out wait_until condition was looking for, in words a player understands.
_WAIT_TARGET_NAMES = {
    "find_traval_button": "传送按钮",
    "find_interac": "交互提示",
    "is_in_team": "回到大世界",
    "in_team_and_world": "回到大世界",
    "is_main": "回到主界面",
    "in_combat": "进入战斗",
    "is_boss": "BOSS出现",
    "has_health_bar": "敌人血条",
    "has_claim": "领取按钮",
    "is_claim_btn_ready": "领取按钮",
    "find_exit": "退出按钮",
    "find_sign_in_btn": "签到按钮",
    "find_catch_start_button": "开始按钮",
    "lw_find_dsd_start_button": "开始按钮",
    "lw_find_weekly_entry": "周常入口",
    "has_extract_panel": "提取面板",
    "find_dialog_history": "对话记录",
}


@dataclass(frozen=True)
class DailyRoutineAccountResult:
    account_name: str
    account_uid: str | None
    success: tuple[str, ...]
    failed: tuple[str, ...]
    skipped: tuple[str, ...]
    failure_details: tuple[tuple[str, tuple[str, ...]], ...]
    # 今天无需执行(体力不足、今天已约过等)的原因, 只对 skipped 里的项
    skip_details: tuple[tuple[str, tuple[str, ...]], ...] = ()


# Task messages that explain a failed child run, most specific first.
_FAILURE_MESSAGE_KEYS = (("Error", ""), ("Warning", ""), ("Log", "最后日志: "))
_STATUS_KEYS = ("success", "failed", "skipped")


def status_lists(task_status) -> dict[str, list[str]]:
    """RU ``task_status`` (task id -> status) as the per-status id lists LW progress stores."""

    lists = {key: [] for key in _STATUS_KEYS}
    for task_id, status in (task_status or {}).items():
        key = str(getattr(status, "value", status))
        if key in lists:
            lists[key].append(task_id)
    return lists


class DailyRoutineExtMixin:
    """[lw] Account-aware summaries and targeted retries for the daily routine."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.account_results: list[DailyRoutineAccountResult] = []
        self.task_failure_details: dict[str, list[str]] = {}
        self.task_skip_details: dict[str, list[str]] = {}
        self._retry_plan: tuple[DailyRoutineAccountResult, ...] = ()
        self._retry_return_account: DailyRoutineAccountResult | None = None
        self._retry_home_account: DailyRoutineAccountResult | None = None
        self._active_retry_task_ids: frozenset[str] = frozenset()
        self._current_daily_account_uid: str | None = None
        self._recorded_status_id: int | None = None
        self._progress_round = 0
        self._progress_task_ids: tuple[str, ...] = ()
        # 进度存盘(只有正常构造的任务才有; 测试用 object.__new__ 构造时不读写文件)
        self._lw_progress_store = progress.DailyProgressStore()
        self._lw_clear_round()
        self.account_results = self._lw_results_from_state(self._lw_progress_store.load())

    def load_config(self):
        migrate_account_cycle_config()
        # 在这里声明而不是 __init__: 排在 RU 的日常配置项后面, 显示在日常设置最下面。
        self.default_config.update({CONF_ACCOUNT_CYCLE: False, CONF_SWITCH_BACK: True})
        self.config_description.update(
            {
                CONF_ACCOUNT_CYCLE: "日常跑完自动切到登录器记住的另一个账号, 再跑一轮日常",
                CONF_SWITCH_BACK: "第二轮日常跑完后, 自动切回第一轮所在的账号",
            }
        )
        self.config_type[CONF_ACCOUNT_CYCLE] = {"sub_configs": {True: [CONF_SWITCH_BACK]}}
        super().load_config()

    def lw_begin_daily_run(self):
        self.account_results = []
        self.task_failure_details = {}
        self.task_skip_details = {}
        self._active_retry_task_ids = frozenset()
        self._recorded_status_id = None
        self._progress_round = 0

    def lw_begin_routine_progress(self, task_ids):
        """Start this pass's "进度" row; an account switch or retry starts another pass."""

        self._lw_begin_pass()
        self._progress_round = getattr(self, "_progress_round", 0) + 1
        self._progress_task_ids = tuple(task_ids)
        self.info_set("进度", self._progress_text(0))

    def lw_show_routine_progress(self, task_id):
        """Show which selected item is running and what is still queued after it."""

        self._lw_sync_pass()  # 上一项的结果先存盘
        task_ids = getattr(self, "_progress_task_ids", ())
        position = task_ids.index(task_id) + 1 if task_id in task_ids else 0
        self.info_set("进度", self._progress_text(position))
        queued = [str(self._task_display_name(queued_id)) for queued_id in task_ids[position:]]
        self.info_set("待执行", "、".join(queued) or "无")

    def _lw_finish_routine_progress(self):
        total = len(getattr(self, "_progress_task_ids", ()))
        self.info_set("进度", f"{self._progress_text(total)} 已结束")
        self.info_set("待执行", "无")

    def _progress_text(self, position):
        total = len(getattr(self, "_progress_task_ids", ()))
        progress_round = getattr(self, "_progress_round", 1)
        prefix = f"第{progress_round}轮 " if progress_round > 1 else ""
        return f"{prefix}{position}/{total}"

    def lw_take_retry_plan(self):
        retry_plan = getattr(self, "_retry_plan", ())
        return_account = getattr(self, "_retry_return_account", None)
        self._retry_plan = ()
        self._retry_return_account = None
        self._active_retry_task_ids = frozenset()
        return retry_plan, return_account

    @staticmethod
    def lw_task_start_switch(task) -> None:
        """A fight task run from the routine starts with Zankou on field (user 2026-12-19),
        as its own run() does."""

        switch = getattr(task, "lw_switch_to_zankou_at_task_start", None)
        if callable(switch):
            switch()

    @staticmethod
    def lw_merge_task_config(task, daily_config):
        """A task that needs its own settings in the routine too merges them itself."""

        if callable(getattr(type(task), "lw_daily_config", None)):
            return task.lw_daily_config(daily_config)
        return daily_config

    def lw_is_retrying_task(self, task_id):
        return task_id in getattr(self, "_active_retry_task_ids", frozenset())

    def lw_after_routine_items(self, tasks, *, single_request=None):
        """Store left items unbought (not enough buttons): farm 999, relog to the world, buy again.

        User 2026-12-18: 999 has no shop access; returning to login and logging in again puts
        the character back in the open world (RU WhirlwindTask relogs the same way).
        """
        from src.lw.dsd_loot import CONF_DRY, CONF_TRACE, DEFAULT_DRY
        from src.lw.store_ext import CONF_FARM_ROUNDS

        store = tasks.get("store_purchase")
        left = list(getattr(store, "lw_items_left", None) or [])
        if store is None or not left:
            return
        store.lw_items_left = []
        try:
            settings = self.daily_task_config("store_purchase", store)
            rounds = int(settings.get(CONF_FARM_ROUNDS, 0))
        except (TypeError, ValueError):
            rounds = -1
        if rounds < 0:  # -1 不刷, 0 不限轮数, 仍可按掉落停刷
            self.log_info(f"纽扣不够买完 {left}, 刷 999 轮数设为不刷")
            return
        from src.tasks.onetime.DSDFarmTask import DSDFarmTask

        farm = self.get_task_by_class(DSDFarmTask)
        if farm is None:
            self.log_warning("找不到九百九十九夜任务, 不刷纽扣")
            return
        from src.tasks.daily.DailyRoutineTask import _RoutineStatus

        count = f"{rounds} 轮" if rounds else "不限轮数"
        self.log_info(f"纽扣不够买完 {left}: 刷九百九十九夜 {count}, 再回大世界补买")
        self.info_set("当前任务", f"{store.name} · {farm.name}")
        # The store's page shows the farm live: its row runs and the farm writes into its info.
        self.task_status["store_purchase"] = _RoutineStatus.RUNNING
        store.info_set("阶段", f"纽扣不够, 刷九百九十九夜 {count}")
        farm_info, farm.info = farm.info, store.info
        farm_config = {
            **farm.config,
            farm.CONF_ROUNDS: rounds,
            CONF_DRY: settings.get(CONF_DRY, DEFAULT_DRY),
            CONF_TRACE: settings.get(CONF_TRACE, True),
        }
        try:
            with self._active_task_context("dsd_farm", farm, task_config=farm_config):
                DailyRoutineExtMixin.lw_task_start_switch(farm)
                farm.do_run()
        except TaskDisabledException:
            raise
        except Exception as error:
            store.info_set("刷999失败", str(error).splitlines()[0] if str(error) else type(error).__name__)
            self.log_error("刷九百九十九夜失败, 仍回大世界补买", error)
        finally:
            farm.info = farm_info
        farmed = {k: v for k, v in store.info.items() if k not in ("Log", "Error")}
        try:
            store.info_set("阶段", "返回登录, 重新上线回到大世界")
            self.log_info("刷完九百九十九夜, 返回登录重新上线回到大世界")
            self.back_to_login()
            self.ensure_main()
        except TaskDisabledException:
            raise
        except Exception as error:
            # Stay a failed item the retry button can rerun, not a crashed routine.
            self.task_status["store_purchase"] = _RoutineStatus.FAILED
            store.info_set("阶段", "返回大世界失败, 未补买")
            self.log_error("刷完九百九十九夜后回不到大世界, 未补买", error)
            self.lw_record_task_failure("store_purchase", store, error)
            return
        if single_request is None:
            self._execute_routine_item("store_purchase", store)
        else:
            self._run_routine_task("store_purchase", store, single_request=single_request)
        for key, value in farmed.items():
            store.info.setdefault(key, value)
        stages = {
            _RoutineStatus.SUCCESS: "刷完九百九十九夜, 已补买",
            _RoutineStatus.SKIPPED: "已跳过补买",
            _RoutineStatus.FAILED: "补买失败",
        }
        store.info_set("阶段", stages[self.task_status["store_purchase"]])

    def lw_filter_retry_ids(self, task_ids):
        """Narrow RU's queued batch to the failed items (retry) or the unfinished ones (resume).

        Retried items run even if they were unticked after the failure. ``task_status`` is
        re-queued so RU's progress and report only list the items that really run.
        """

        retry_ids = getattr(self, "_active_retry_task_ids", frozenset())
        resume_ids = getattr(self, "_lw_resume_ids", None)
        if not retry_ids and resume_ids is not None:
            self._lw_resume_ids = None
            wanted = resume_ids
        elif retry_ids:
            self.log_info(f"Retry failed tasks: {sorted(retry_ids)}")
            wanted = retry_ids
        else:
            return task_ids
        from src.tasks.daily.DailyRoutineTask import _RoutineStatus

        selected = [item["id"] for item in self.normalize_items() if item["id"] in wanted]
        self.task_status = dict.fromkeys(selected, _RoutineStatus.PENDING)
        return selected

    def lw_prepare_retry_failed_items(self):
        retry_plan = tuple(result for result in getattr(self, "account_results", ()) if result.failed)
        if not retry_plan or not self.lw_can_retry_failed_items():
            return False
        if len(getattr(self, "account_results", ())) > 1:
            self._retry_home_account = getattr(self, "account_results", ())[0]
        self._retry_plan = retry_plan
        self._retry_return_account = getattr(self, "_retry_home_account", None)
        return True

    def lw_can_retry_failed_items(self):
        retry_results = [result for result in getattr(self, "account_results", ()) if result.failed]
        if not retry_results:
            return False
        if len(getattr(self, "account_results", ())) == 1:
            return True
        return all(
            result.account_uid
            for result in (getattr(self, "account_results", ())[0], *retry_results)
        )

    def lw_can_view_failure_details(self):
        """Return whether the latest run has failures that can be inspected."""

        return any(result.failed for result in getattr(self, "account_results", ()))

    def lw_failure_details_text(self):
        """Build a stable, copyable summary of the latest failed routine items."""

        lines = []
        for result in getattr(self, "account_results", ()):
            if not result.failed:
                continue
            lines.append(f"账号: {result.account_name}")
            details_by_task = dict(result.failure_details)
            for task_id in result.failed:
                details = details_by_task.get(task_id, ())
                reason = "; ".join(details) if details else "任务返回失败, 未记录更具体原因"
                lines.append(f"{self._task_display_name(task_id)}: {reason}")

        return "\n".join(lines) or "当前没有失败项"

    def lw_set_current_daily_account(self, account_uid):
        self._current_daily_account_uid = account_uid or None

    def lw_switch_to_daily_account(self, account_uid):
        if not account_uid or self._current_daily_account_uid == account_uid:
            return

        from src.tasks.SwitchAccountTask import switch_account

        selected_account_uid, _ = switch_account(self, account_uid)
        if selected_account_uid != account_uid:
            raise RuntimeError(f"Switched to unexpected account: {selected_account_uid}")
        self.lw_set_current_daily_account(selected_account_uid)

    def lw_run_retry_plan(self, retry_plan, return_account):
        store = getattr(self, "_lw_progress_store", None)
        self._lw_round = store.load() if store else None
        try:
            for result in retry_plan:
                self.lw_switch_to_daily_account(result.account_uid)
                self._active_retry_task_ids = frozenset(result.failed)
                self._lw_next_pass_index = self._lw_pass_index_for(result)
                try:
                    self.do_run()
                finally:
                    # Keep retry failures associated with the account being retried.
                    self.lw_record_current_routine_result(result.account_name, result.account_uid)
        finally:
            self._active_retry_task_ids = frozenset()
            if return_account is not None:
                self.lw_switch_to_daily_account(return_account.account_uid)

    def lw_prepare_task_retry(self, task):
        prepare_retry = getattr(task, "prepare_retry", None)
        if callable(prepare_retry):
            prepare_retry()

    def lw_capture_routine_failure(self, name):
        """Failure diagnostics must not prevent the next routine item from running."""

        try:
            self.screenshot(name)
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_error("日常失败截图保存失败, 继续后续流程", error)

    def lw_finish_routine_main(self):
        """Keep item outcomes even if returning to the main screen fails at the end."""

        self._lw_sync_pass()
        self._lw_finish_routine_progress()
        try:
            self.ensure_main(check_exit=True)
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_error("日常收尾返回主界面失败, 已保留各项结果", error)
            self.lw_capture_routine_failure("daily_routine_cleanup_fail")

    def lw_begin_task_failure_capture(self, task, task_id):
        """Forget messages from an earlier run so a failure cites only this run."""

        if task_id == "store_purchase":
            task.lw_items_left = []
        info = getattr(task, "info", None)
        if isinstance(info, dict):
            for key, _prefix in _FAILURE_MESSAGE_KEYS:
                info.pop(key, None)
        task.lw_daily_skip_reason = None
        task.lw_today_success_at = self._lw_today_success_at(task_id)

    def lw_record_task_skip(self, task_id, task):
        """子任务认清"今天无需执行"(lw_skip_today)时, 给 RU 记的跳过补上原因。"""

        reason = getattr(task, "lw_daily_skip_reason", None)
        if not reason:
            return False
        if not isinstance(getattr(self, "task_skip_details", None), dict):
            self.task_skip_details = {}
        self.task_skip_details[task_id] = [reason]
        self.log_info(f"今天无需执行: {task.name} ({reason})")
        return True

    def lw_task_reason_text(self, task_id):
        """The LW failure or skip reason of one item for the RU daily report, or None."""

        details = getattr(self, "task_failure_details", {}).get(task_id) or getattr(
            self, "task_skip_details", {}
        ).get(task_id)
        return "; ".join(details) if details else None

    def _task_display_name(self, task_id):
        task = self.task_for_id(task_id)
        if task is None:
            return task_id
        return self.tr(task.name) if getattr(self, "_app", None) is not None else task.name

    def lw_record_task_failure(self, task_id, task, error=None):
        task_details = getattr(task, "failure_details", ())
        details = list(task_details) if isinstance(task_details, (list, tuple)) else []
        info = getattr(task, "info", None)
        ru_reason = info.get(self.INFO_DAILY_FAILURE_REASON) if isinstance(info, dict) else None
        if not details and ru_reason:
            details.append(str(ru_reason))
        if error is not None:
            error_name = type(error).__name__
            error_text = str(error).strip()
            if error_text:
                details.append(f"{error_name}: {error_text}")
            else:
                # A bare exception (e.g. a timed-out wait_until) says nothing by itself:
                # say what was awaited and which step the child was on. The traceback
                # with code locations is already in the log.
                reason = _describe_bare_error(error)
                step = self._lw_bare_error_step(task)
                details.append(f"{reason}，当时在: {step}" if step else reason)
        if not details:
            details.extend(self._lw_logged_failure_reason(task))
        if details:
            self.task_failure_details[task_id] = details

    @staticmethod
    def _lw_bare_error_step(task):
        """The child's own error, else its last step log, tells where a bare exception hit."""

        info = getattr(task, "info", None)
        if not isinstance(info, dict):
            return ""
        for key in ("Error", "Log"):
            message = str(info.get(key) or "").strip()
            if message:
                return message
        return ""

    @staticmethod
    def _lw_logged_failure_reason(task):
        """Use the child's latest error, warning or log message when it gave no details."""

        info = getattr(task, "info", None)
        if not isinstance(info, dict):
            return []
        for key, prefix in _FAILURE_MESSAGE_KEYS:
            message = str(info.get(key) or "").strip()
            if message:
                return [f"{prefix}{message}"]
        return []

    def lw_record_current_routine_result(self, account_name, account_uid=None):
        if self._recorded_status_id == id(self.task_status):
            return
        status_id = id(self.task_status)
        status = status_lists(self.task_status)
        account_pass = self._lw_sync_pass(account_name, account_uid)
        if account_pass is not None:
            # 续跑/重试时这一段之前跑过的项也算进本账号的结果
            self.account_results.append(self._lw_result_from_pass(account_pass))
            self._recorded_status_id = status_id
            return
        details = tuple(
            (task_id, tuple(self.task_failure_details.get(task_id, ())))
            for task_id in status.get("failed", ())
            if self.task_failure_details.get(task_id)
        )
        skip_reasons = getattr(self, "task_skip_details", {})
        skip_details = tuple(
            (task_id, tuple(skip_reasons[task_id]))
            for task_id in status.get("skipped", ())
            if skip_reasons.get(task_id)
        )
        self.account_results.append(
            DailyRoutineAccountResult(
                account_name=account_name or "当前账号",
                account_uid=account_uid,
                success=tuple(status.get("success", ())),
                failed=tuple(status.get("failed", ())),
                skipped=tuple(status.get("skipped", ())),
                failure_details=details,
                skip_details=skip_details,
            )
        )
        self._recorded_status_id = status_id

    def lw_finish_daily_run(self):
        if getattr(self, "task_status", None) is not None:
            self.lw_record_current_routine_result("当前账号")
        if len(self.account_results) <= 1:
            return  # RU's daily report already covers a single account

        summaries = {
            status: "\n".join(
                f"{result.account_name}: {self._daily_result_names(result, status)}"
                for result in self.account_results
            )
            for status in ("success", "failed", "skipped")
        }
        for status, summary in summaries.items():
            self.info_set(status, summary)
        # RU 的日常报告已按每个账号通知; 多个账号时再通知一次汇总
        self.log_info(
            "\n".join(f"{status}: {summary}" for status, summary in summaries.items()),
            notify=True,
        )

    def lw_run_daily(self):
        """Run account summaries and retries around the unchanged RU daily workflow."""

        retry_plan, return_account = self.lw_take_retry_plan()
        if not retry_plan:
            # A full daily run establishes a new account-cycle boundary.
            self._retry_home_account = None
        self.lw_begin_daily_run()
        try:
            if retry_plan:
                self.lw_run_retry_plan(retry_plan, return_account)
            else:
                self._lw_run_round()
            self.lw_finish_daily_run()
        except TaskDisabledException:
            raise
        except Exception as error:
            self.lw_capture_routine_failure("daily_routine_unexpected_exception")
            if self.current_task_key:
                self.info_set("当前失败任务", self.current_task_key)
            self._print_result(interrupted=True)
            self.lw_finish_daily_run()
            self.log_error("DailyRoutineTask error", error)
            raise
        finally:
            self._lw_clear_round()

    # ---- 进度存盘: 重启后接着跑, 失败项重启后仍可重试(规则见 daily_progress) ----

    def _lw_clear_round(self):
        self._lw_round = None
        self._lw_auto_pass = False
        self._lw_pass_index = None
        self._lw_next_pass_index = None
        self._lw_pass_base = None
        self._lw_resume_ids = None

    def _lw_run_round(self):
        """开始: 本轮(同一游戏日)没跑完就接着跑剩下的项, 否则跑新一轮。"""

        store = getattr(self, "_lw_progress_store", None)
        if store is None:
            # Built without the mixin __init__ (no progress file, no account cycle).
            self.do_run()
            return
        cycle = self._lw_cycle_enabled()
        state = store.load() if store else None
        point = None
        if state is not None:
            point = progress.resume_point(state, self._lw_enabled_ids(), cycle)
            # 第二个号跑到一半: 要先切回那个号, 得有它的 UID
            if point and point[0] == 1 and point[1] is not None and not state["passes"][1].get("uid"):
                self.log_warning("第二个账号的 UID 没记下, 无法接着跑, 改跑新一轮")
                point = None
        if point is None:
            previous = state
            state = progress.new_round(cycle) if store else None
            if state is not None and previous is not None:
                state["day_success"] = previous.get("day_success", {})  # 同一游戏日跨轮保留
            self._lw_round = state
            self._lw_auto_pass = True
            if state is not None:
                store.save(state)
            self.do_run()
            self.lw_daily_account_cycle()
        else:
            self._lw_round = state
            self._lw_auto_pass = True
            self._lw_resume_round(*point)
        if state is not None:
            state["finished"] = True
            store.save(state)

    def _lw_resume_round(self, index, pending):
        passes = self._lw_round["passes"]
        if index == 0:
            self._lw_log_resume(passes[0], pending)
            self._lw_resume_ids = frozenset(pending)
            self._lw_next_pass_index = 0
            self.do_run()
            self.lw_daily_account_cycle()
            return
        first = passes[0]
        if pending is None:
            # 第一个号跑完、还没换号就断了: 从换号开始, 第一个号的结果由换号流程记录
            self.log_info("接着本轮进度: 第一个账号已跑完, 换号跑第二个账号", notify=True)
            self.task_status = {}
            self._lw_pass_index = 0
            self._lw_pass_base = copy.deepcopy(first)
            self.lw_daily_account_cycle()
            return
        second = passes[1]
        self.account_results.append(self._lw_result_from_pass(first))
        self._lw_log_resume(second, pending)
        self.lw_switch_to_daily_account(second["uid"])
        self._lw_resume_ids = frozenset(pending)
        self._lw_next_pass_index = 1
        try:
            self.do_run()
        finally:
            self.lw_record_current_routine_result(second.get("name") or "账号 2", second["uid"])
        from src.tasks.SwitchAccountTask import switch_account

        if self.config.get(CONF_SWITCH_BACK):
            self.log_info(f"第二个账号跑完, 切回原账号 {first.get('uid') or '<另一个账号>'}", notify=True)
            if first.get("uid"):
                self.lw_switch_to_daily_account(first["uid"])
            else:
                selected_account_uid, _ = switch_account(self, "")
                self.lw_set_current_daily_account(selected_account_uid)

    def _lw_log_resume(self, account_pass, pending):
        done = len(progress.done_ids(account_pass))
        names = "、".join(str(self._task_display_name(task_id)) for task_id in pending)
        account = f"{account_pass.get('name')} " if account_pass.get("name") else ""
        if not done:
            self.log_info(f"上一轮{account}一项都没跑完, 从头跑: {names}", notify=True)
            return
        self.log_info(f"接着本轮进度: {account}已跑过 {done} 项, 这次跑: {names}", notify=True)

    def _lw_today_success_at(self, task_id):
        """当天记录里当前账号这一项最后一次成功的时间(北京时间 HH:MM), 没有返回 None。"""

        state = getattr(self, "_lw_round", None)
        if state is None or not task_id:
            return None
        index = getattr(self, "_lw_pass_index", None)
        uid = None
        if index is not None and index < len(state.get("passes", ())):
            uid = state["passes"][index].get("uid")
        uid = uid or getattr(self, "_current_daily_account_uid", None)
        return progress.day_success_at(state, uid, task_id)

    def _lw_cycle_enabled(self):
        return bool(self.config.get(CONF_ACCOUNT_CYCLE))

    def _lw_enabled_ids(self):
        return [item["id"] for item in self.normalize_items() if item["enabled"]]

    def _lw_begin_pass(self):
        """do_run 开始一段: 定这段对应本轮第几个账号, 记下开始时已存的结果。"""

        state = getattr(self, "_lw_round", None)
        explicit = getattr(self, "_lw_next_pass_index", None)
        self._lw_next_pass_index = None
        if state is None:
            self._lw_pass_index = None
            return
        if explicit is not None:
            index = explicit
        elif getattr(self, "_lw_auto_pass", False):
            previous = getattr(self, "_lw_pass_index", None)
            index = 0 if previous is None else previous + 1
        else:
            self._lw_pass_index = None
            return
        passes = state["passes"]
        while len(passes) <= index:
            passes.append(progress.new_pass())
        account_pass = passes[index]
        uid = getattr(self, "_current_daily_account_uid", None)
        if index > 0 and uid and not account_pass.get("uid"):
            account_pass["uid"] = uid  # 换号后这段的账号; 第一个号的 UID 在换号时记
        self._lw_pass_index = index
        self._lw_pass_base = copy.deepcopy(account_pass)
        self._lw_progress_store.save(state)

    def _lw_sync_pass(self, account_name=None, account_uid=None):
        """把这段到目前为止的结果写进本轮进度并存盘; 不在记录中返回 None。"""

        state = getattr(self, "_lw_round", None)
        index = getattr(self, "_lw_pass_index", None)
        if state is None or index is None:
            return None
        merged = progress.merge_pass(
            self._lw_pass_base,
            status_lists(getattr(self, "task_status", None)),
            {**getattr(self, "task_skip_details", {}), **getattr(self, "task_failure_details", {})},
        )
        if account_name:
            merged["name"] = account_name
        if account_uid:
            merged["uid"] = account_uid
        state["passes"][index] = merged
        progress.record_day_success(state, merged)
        self._lw_progress_store.save(state)
        return merged

    def _lw_pass_index_for(self, result):
        state = getattr(self, "_lw_round", None)
        if state is None:
            return None
        passes = state["passes"]
        for index, account_pass in enumerate(passes):
            if result.account_uid and account_pass.get("uid") == result.account_uid:
                return index
        for index, account_pass in enumerate(passes):
            if account_pass.get("name") == result.account_name:
                return index
        return 0 if len(passes) == 1 else None

    @staticmethod
    def _lw_result_from_pass(account_pass):
        details = account_pass.get("details", {})
        skipped = account_pass.get("skipped", ())
        return DailyRoutineAccountResult(
            account_name=account_pass.get("name") or "当前账号",
            account_uid=account_pass.get("uid"),
            success=tuple(account_pass.get("success", ())),
            failed=tuple(account_pass.get("failed", ())),
            skipped=tuple(account_pass.get("skipped", ())),
            failure_details=tuple(
                (task_id, tuple(details[task_id]))
                for task_id in account_pass.get("failed", ())
                if details.get(task_id)
            ),
            skip_details=tuple(
                (task_id, tuple(details[task_id])) for task_id in skipped if details.get(task_id)
            ),
        )

    def _lw_results_from_state(self, state):
        """启动时读回今天的结果, 让"重试失败项""查看失败原因"重启后仍可用。"""

        if not state:
            return []
        return [
            self._lw_result_from_pass(account_pass)
            for account_pass in state["passes"]
            if progress.done_ids(account_pass)
        ]

    def _daily_result_names(self, result, status):
        task_ids = getattr(result, status)
        details_by_task = dict(
            result.skip_details if status == "skipped" else result.failure_details
        )
        return [
            self.lw_task_result_display_name_from_details(
                task_id,
                details_by_task.get(task_id, ()),
            )
            for task_id in task_ids
        ]

    def lw_task_result_display_name_from_details(self, task_id, details):
        display_name = self._task_display_name(task_id)
        if not details:
            return display_name
        return f"{display_name} ({'; '.join(details)})"

    def lw_reset_task_failure_details(self):
        self.task_failure_details = {}
        self.task_skip_details = {}


def _describe_bare_error(error):
    """Say in plain words what a message-less exception was waiting for."""

    tb = error.__traceback__
    while tb is not None:
        frame = tb.tb_frame
        if frame.f_code.co_name == "wait_until" and "condition" in frame.f_locals:
            return _describe_wait_condition(frame.f_locals)
        tb = tb.tb_next
    if isinstance(error, WaitFailedException):
        return "等待超时"
    return f"程序异常({type(error).__name__})"


def _describe_wait_condition(local_vars):
    condition = local_vars.get("condition")
    name = getattr(condition, "__name__", "")
    time_out = local_vars.get("time_out")
    seconds = f"{time_out:g}秒内" if isinstance(time_out, (int, float)) and time_out > 0 else ""
    target = _WAIT_TARGET_NAMES.get(name)
    if target:
        return f"{seconds}没等到{target}"
    return f"等待超时({time_out:g}秒)" if seconds else "等待超时"
