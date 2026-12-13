"""[lw] Daily-routine UI extensions."""

from ok import og
from ok.gui.Communicate import communicate
from ok.gui.tasks.TaskCard import TaskCard
from ok.ui.qt.common.design_system import DesignToken
from ok.ui.qt.tasks.TaskTab import TaskTab
from ok.ui.qt.tasks.TooltipTableWidget import TooltipTableWidget
from ok.ui.qt.widget.Card import Card
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer
from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon, PushButton, ToolButton

from src.lw.task_info_layout import update_task_info_table_height
from src.tasks.SwitchAccountTask import SwitchAccountTask
from src.ui.foundation.dialogs import show_dialog_and_wait


class RoutineTaskInfoCard(QObject):
    """The framework task-tab info card, for a custom tab that has none.

    Shows the running task's title, elapsed time and info rows exactly like the trigger
    tab. The refresh logic is the framework's own ``TaskTab`` code; it only touches the
    attributes set up here.
    """

    update_info_table = TaskTab.update_info_table
    update_task_info = TaskTab.update_task_info
    close_task_info = TaskTab.close_task_info
    uneditable_item = TaskTab.uneditable_item
    time_elapsed = staticmethod(TaskTab.time_elapsed)

    def __init__(self, tasks_provider, parent):
        super().__init__(parent)
        self._tasks_provider = tasks_provider
        self.keep_info_when_done = True
        self.current_task_name = ""
        self.last_task = None
        self.current_info_run = None
        self.dismissed_info_run = None
        self.task_info_table = TooltipTableWidget(width_percentages=[0.3, 0.7])
        self.task_info_table.setColumnCount(2)
        self.task_info_table.setHorizontalHeaderLabels([self.tr("Info"), self.tr("Value")])
        self.task_info_container = Card(self.tr("Choose Window"), self.task_info_table)
        close_button = ToolButton(FluentIcon.CLOSE, self.task_info_container)
        close_button.setFixedSize(28, 28)
        close_button.setToolTip(self.tr("Close"))
        close_button.clicked.connect(self.close_task_info)
        self.task_info_container.add_top_widget(close_button)
        self.task_info_container.hide()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)

    @staticmethod
    def tr(text):
        return QCoreApplication.translate("TaskTab", text)

    def in_current_list(self, task):
        return task in self._tasks_provider()

    def refresh(self):
        self.update_info_table()
        update_task_info_table_height(self)


class _BottomPanelPlacer(QObject):
    """把底部面板贴在页面底部; 页面改尺寸、面板内容变高变矮(切换账号卡展开收起)时重新贴,
    并让滚动区让出面板的高度。"""

    def __init__(self, page, panel):
        super().__init__(page)
        self._page = page
        self._panel = panel
        page.installEventFilter(self)
        panel.installEventFilter(self)
        self.place()

    def place(self):
        height = self._panel.sizeHint().height()
        self._page.setViewportMargins(0, 0, 0, height)
        self._panel.setGeometry(0, self._page.height() - height, self._page.width(), height)
        self._panel.raise_()

    def eventFilter(self, watched, event):
        if watched is self._page and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.place()
        elif watched is self._panel and event.type() == QEvent.Type.LayoutRequest:
            QTimer.singleShot(0, self.place)
        return False


class DailyRoutineTabExtMixin:
    """Attach LW controls to the RU daily-routine tab through explicit hooks."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lw_switch_account_card = None
        self.lw_install_task_info_card()

    def lw_install_task_info_card(self):
        """Show the running routine's progress at the top of the page, like the trigger tab."""

        info_card = RoutineTaskInfoCard(self.lw_task_info_tasks, self)
        margin = DesignToken.PAGE_MARGIN
        info_card.task_info_container.setContentsMargins(margin, margin, margin, 0)
        self.vBoxLayout.insertWidget(0, info_card.task_info_container)
        self._lw_task_info_card = info_card

    def lw_float_action_bar(self):
        """底部面板固定在页面底部, 不放进滚动内容里: 上面是切换账号卡, 下面是底栏
        (全选/展开/重试/开始)。

        整页本身是滚动区域: 顶部信息卡、设置卡加起来超过窗口高度时整页会滚, 底栏原来在
        内容最下面, 会被滚出去。现在面板挂在页面上, 滚动区让出面板的高度。
        """

        panel = QWidget(self)
        panel.setObjectName("dailyRoutineBottomPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._lw_switch_account_slot = QVBoxLayout()
        margin = DesignToken.PAGE_MARGIN
        self._lw_switch_account_slot.setContentsMargins(margin, margin // 2, margin, 0)
        layout.addLayout(self._lw_switch_account_slot)
        self.action_bar.setParent(panel)
        layout.addWidget(self.action_bar)
        panel.show()
        self._lw_bottom_panel = panel
        self._lw_bottom_panel_placer = _BottomPanelPlacer(self, panel)

    def lw_task_info_tasks(self):
        if self.executor is None:
            return ()
        return (self._routine_task(), self.get_task(SwitchAccountTask))

    def lw_install_switch_account_card(self):
        if self._lw_switch_account_card is not None:
            return

        switch_account_task = self.get_task(SwitchAccountTask)
        if switch_account_task is None:
            return

        card = TaskCard(switch_account_task, True)
        # 放在底部固定面板里、底栏上面, 一起固定不随滚动
        card.setParent(self._lw_bottom_panel)
        self._lw_switch_account_slot.addWidget(card)
        card.show()
        self._lw_switch_account_card = card

    def lw_install_retry_button(self, action_layout):
        self.retry_button = PushButton(FluentIcon.SYNC, self.tr("重试失败项"), self.action_bar)
        self.retry_button.setEnabled(False)
        action_layout.addWidget(self.retry_button)
        self.retry_button.clicked.connect(self.lw_retry_failed_items)

        self.failure_details_button = PushButton(
            FluentIcon.INFO,
            self.tr("查看失败原因"),
            self.action_bar,
        )
        self.failure_details_button.setEnabled(False)
        action_layout.addWidget(self.failure_details_button)
        self.failure_details_button.clicked.connect(self.lw_show_failure_details)
        communicate.task.connect(self.lw_sync_retry_button)

    def lw_retry_button_enabled(self, routine_task=None):
        routine_task = routine_task or self._routine_task()
        return bool(
            routine_task
            and not routine_task.enabled
            and routine_task.lw_can_retry_failed_items()
        )

    def lw_retry_failed_items(self):
        routine_task = self._routine_task()
        if routine_task is None:
            return
        if routine_task.lw_start_retry_failed_items(self.lw_retry_start_controller()):
            self.retry_button.setEnabled(False)

    def lw_show_failure_details(self):
        routine_task = self._routine_task()
        if routine_task is None or not routine_task.lw_can_view_failure_details():
            return
        show_dialog_and_wait(
            self.tr("失败原因详情"),
            routine_task.lw_failure_details_text(),
            parent=self,
            rich_text=False,
            open_external_links=False,
        )

    def lw_retry_start_controller(self):
        return og.app.start_controller

    def lw_sync_retry_button(self, task=None):
        if task is None or task is self._routine_task():
            routine_task = self._routine_task()
            self.retry_button.setEnabled(self.lw_retry_button_enabled(routine_task))
            self.failure_details_button.setEnabled(
                bool(
                    routine_task
                    and not routine_task.enabled
                    and routine_task.lw_can_view_failure_details()
                )
            )
