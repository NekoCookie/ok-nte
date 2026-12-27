"""[lw] Daily-routine page additions: retry failed items and failure details."""

from ok.ui.qt.kit import Button
from ok.ui.qt.tasks.tasks_page import start_task
from PySide6.QtCore import QEvent

from src.ui.foundation.dialogs import show_dialog_and_wait


class DailyRoutineTabExtMixin:
    """Attach LW controls to the RU daily-routine tab through explicit hooks.

    The RU page already shows the running routine's info and keeps the action bar at the
    bottom, so only the LW-specific buttons are added. The account-switch settings are
    the routine's own config and show in its form.
    """

    # 行高在这个范围内随列表高度变化, 尽量让全部项目不用滚动; 字号不变。上限是 RU 的行高。
    ROW_HEIGHT_RANGE = (32, 50)

    retry_button = None
    failure_details_button = None

    def lw_install_action_buttons(self, action_layout):
        self.retry_button = Button(self.tr("重试失败项"), icon="refresh", variant="secondary")
        self.retry_button.setEnabled(False)
        self.retry_button.clicked.connect(self.lw_retry_failed_items)
        action_layout.addWidget(self.retry_button)

        self.failure_details_button = Button(self.tr("查看失败原因"), icon="info", variant="secondary")
        self.failure_details_button.setEnabled(False)
        self.failure_details_button.clicked.connect(self.lw_show_failure_details)
        action_layout.addWidget(self.failure_details_button)

    def lw_fit_rows_on_resize(self, watched, event):
        if event.type() == QEvent.Type.Resize and watched is self.list_scroll.viewport():
            self.lw_fit_routine_rows()

    def lw_fit_routine_rows(self):
        """Share the list height between the rows; a wrapped name still gets the room it needs."""
        if not self.rows:
            return
        gaps = self.list_layout.spacing() * (len(self.rows) - 1)
        low, high = self.ROW_HEIGHT_RANGE
        share = (self.list_scroll.viewport().height() - gaps) // len(self.rows)
        for row in self.rows.values():
            row.setMinimumHeight(max(low, min(high, share)))

    def lw_retry_failed_items(self):
        routine_task = self.task
        if routine_task is None or self._routine_is_active():
            return
        if not routine_task.lw_prepare_retry_failed_items():
            return
        self.retry_button.setEnabled(False)
        start_task(routine_task, self)
        self._refresh_state()

    def lw_show_failure_details(self):
        routine_task = self.task
        if routine_task is None or not routine_task.lw_can_view_failure_details():
            return
        show_dialog_and_wait(
            self.tr("失败原因详情"),
            routine_task.lw_failure_details_text(),
            parent=self,
            rich_text=False,
            open_external_links=False,
        )

    def lw_sync_action_buttons(self, task, active):
        if self.retry_button is None:
            return
        idle = task is not None and not active
        self.retry_button.setEnabled(bool(idle and task.lw_can_retry_failed_items()))
        self.failure_details_button.setEnabled(bool(idle and task.lw_can_view_failure_details()))
