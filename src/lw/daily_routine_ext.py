from dataclasses import dataclass
from pathlib import Path

from ok import TaskDisabledException

_SRC_ROOT = Path(__file__).resolve().parents[1]
# Wrappers that only forward a wait; the frame that called them is the useful location.
_WAIT_WRAPPER_NAMES = frozenset({"wait_until", "wait_condition", "_execute_routine_item"})


@dataclass(frozen=True)
class DailyRoutineAccountResult:
    account_name: str
    account_uid: str | None
    success: tuple[str, ...]
    failed: tuple[str, ...]
    skipped: tuple[str, ...]
    failure_details: tuple[tuple[str, tuple[str, ...]], ...]


# Task messages that explain a failed child run, most specific first.
_FAILURE_MESSAGE_KEYS = (("Error", ""), ("Warning", ""), ("Log", "最后日志: "))


class DailyRoutineExtMixin:
    """[lw] Account-aware summaries and targeted retries for the daily routine."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.account_results: list[DailyRoutineAccountResult] = []
        self.task_failure_details: dict[str, list[str]] = {}
        self._retry_plan: tuple[DailyRoutineAccountResult, ...] = ()
        self._retry_return_account: DailyRoutineAccountResult | None = None
        self._retry_home_account: DailyRoutineAccountResult | None = None
        self._active_retry_task_ids: frozenset[str] = frozenset()
        self._current_daily_account_uid: str | None = None
        self._recorded_status_id: int | None = None

    def lw_begin_daily_run(self):
        self.account_results = []
        self.task_failure_details = {}
        self._active_retry_task_ids = frozenset()
        self._recorded_status_id = None

    def lw_take_retry_plan(self):
        retry_plan = self._retry_plan
        return_account = self._retry_return_account
        self._retry_plan = ()
        self._retry_return_account = None
        self._active_retry_task_ids = frozenset()
        return retry_plan, return_account

    def lw_is_retrying_task(self, task_id):
        return task_id in getattr(self, "_active_retry_task_ids", frozenset())

    def lw_filter_retry_items(self, items):
        retry_ids = getattr(self, "_active_retry_task_ids", frozenset())
        if not retry_ids:
            return items
        self.log_info(f"Retry failed tasks: {sorted(retry_ids)}")
        return [
            {"id": item["id"], "enabled": True}
            for item in items
            if item["id"] in retry_ids
        ]

    def lw_prepare_retry_failed_items(self):
        retry_plan = tuple(result for result in self.account_results if result.failed)
        if not retry_plan or not self.lw_can_retry_failed_items():
            return False
        if len(self.account_results) > 1:
            self._retry_home_account = self.account_results[0]
        self._retry_plan = retry_plan
        self._retry_return_account = getattr(self, "_retry_home_account", None)
        return True

    def lw_start_retry_failed_items(self, start_controller):
        """Start a targeted retry without exposing LW retry state to RU helpers."""

        if not self.lw_prepare_retry_failed_items():
            return False
        if start_controller.do_start(self):
            return True
        self._retry_plan = ()
        self._retry_return_account = None
        return False

    def lw_can_retry_failed_items(self):
        retry_results = [result for result in self.account_results if result.failed]
        if not retry_results:
            return False
        if len(self.account_results) == 1:
            return True
        return all(
            result.account_uid
            for result in (self.account_results[0], *retry_results)
        )

    def lw_can_view_failure_details(self):
        """Return whether the latest run has failures that can be inspected."""

        return any(result.failed for result in self.account_results)

    def lw_failure_details_text(self):
        """Build a stable, copyable summary of the latest failed routine items."""

        lines = []
        for result in self.account_results:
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
        try:
            for result in retry_plan:
                self.lw_switch_to_daily_account(result.account_uid)
                self._active_retry_task_ids = frozenset(result.failed)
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

        try:
            self.ensure_main()
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_error("日常收尾返回主界面失败, 已保留各项结果", error)
            self.lw_capture_routine_failure("daily_routine_cleanup_fail")

    def lw_begin_task_failure_capture(self, task):
        """Forget messages from an earlier run so a failure cites only this run."""

        info = getattr(task, "info", None)
        if isinstance(info, dict):
            for key, _prefix in _FAILURE_MESSAGE_KEYS:
                info.pop(key, None)

    def lw_record_task_failure(self, task_id, task, error=None):
        task_details = getattr(task, "failure_details", ())
        details = list(task_details) if isinstance(task_details, (list, tuple)) else []
        if error is not None:
            error_name = type(error).__name__
            error_text = str(error).strip()
            if error_text:
                details.append(f"{error_name}: {error_text}")
            else:
                # A bare exception (e.g. a timed-out wait_until) says nothing by itself.
                details.append(_describe_bare_error(error))
                details.extend(self._lw_bare_error_context(task))
        if not details:
            details.extend(self._lw_logged_failure_reason(task))
        if details:
            self.task_failure_details[task_id] = details

    @staticmethod
    def _lw_bare_error_context(task):
        """The child's own error, else its last step log, explains a bare exception."""

        info = getattr(task, "info", None)
        if not isinstance(info, dict):
            return []
        for key, prefix in (("Error", ""), ("Log", "最后日志: ")):
            message = str(info.get(key) or "").strip()
            if message:
                return [f"{prefix}{message}"]
        return []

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

    def lw_task_result_display_name(self, task_id, display_name):
        details = self.task_failure_details.get(task_id, ())
        if not details:
            return display_name
        return f"{display_name} ({'; '.join(details)})"

    def lw_record_current_routine_result(self, account_name, account_uid=None):
        if self._recorded_status_id == id(self.task_status):
            return
        status = self.task_status
        details = tuple(
            (task_id, tuple(self.task_failure_details.get(task_id, ())))
            for task_id in status.get("failed", ())
            if self.task_failure_details.get(task_id)
        )
        self.account_results.append(
            DailyRoutineAccountResult(
                account_name=account_name or "当前账号",
                account_uid=account_uid,
                success=tuple(status.get("success", ())),
                failed=tuple(status.get("failed", ())),
                skipped=tuple(status.get("skipped", ())),
                failure_details=details,
            )
        )
        self._recorded_status_id = id(status)

    def lw_finish_daily_run(self):
        if getattr(self, "task_status", None) is not None:
            self.lw_record_current_routine_result("当前账号")
        if not self.account_results:
            return

        summaries = {
            status: "\n".join(
                f"{result.account_name}: {self._daily_result_names(result, status)}"
                for result in self.account_results
            )
            for status in ("success", "failed", "skipped")
        }
        for status, summary in summaries.items():
            self.info_set(status, summary)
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
                self.do_run()
                self.lw_daily_account_cycle()
            self.lw_finish_daily_run()
        except TaskDisabledException:
            raise
        except Exception as error:
            self.lw_capture_routine_failure("daily_routine_unexpected_exception")
            if self.current_task_key:
                self.info_set("当前失败任务", self.current_task_key)
            self._print_result()
            self.lw_finish_daily_run()
            self.log_error("DailyRoutineTask error", error)
            raise

    def _daily_result_names(self, result, status):
        task_ids = getattr(result, status)
        details_by_task = dict(result.failure_details)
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


def _describe_bare_error(error):
    """Name what a message-less exception was waiting for and where in project code."""

    error_name = type(error).__name__
    condition_text = None
    project_frames = []
    tb = error.__traceback__
    while tb is not None:
        frame = tb.tb_frame
        code = frame.f_code
        if condition_text is None and code.co_name == "wait_until":
            condition_text = _describe_wait_condition(frame.f_locals)
        try:
            in_project = Path(code.co_filename).resolve().is_relative_to(_SRC_ROOT)
        except (OSError, ValueError):
            in_project = False
        if in_project and code.co_name not in _WAIT_WRAPPER_NAMES:
            project_frames.append(f"{Path(code.co_filename).stem}.{code.co_name}:{tb.tb_lineno}")
        tb = tb.tb_next

    parts = [f"{error_name}: {condition_text}" if condition_text else error_name]
    if project_frames:
        parts.append(f"位置: {' → '.join(project_frames[-3:])}")
    return ", ".join(parts)


def _describe_wait_condition(local_vars):
    condition = local_vars.get("condition")
    if condition is None:
        return None
    name = getattr(condition, "__name__", None) or type(condition).__name__
    time_out = local_vars.get("time_out")
    seconds = f"({time_out:g}秒)" if isinstance(time_out, (int, float)) and time_out > 0 else ""
    if name == "<lambda>":
        return f"等待条件超时{seconds}"
    return f"等待 {name} 超时{seconds}"
