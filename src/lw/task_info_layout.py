from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSizePolicy, QTableWidgetItem


# 按翻译前的原始字段名排序。未列出的任务和插件字段保持相对顺序。
_FIRST = (
    "Error", "日常失败原因", "失败原因", "停止原因", "当前失败任务", "刷999失败", "失败目标",
    "当前任务", "当前阶段", "阶段", "状态", "关卡状态", "999 前缀", "当前检测",
    "进度", "Progress", "循环进度", "轮次", "当前目标", "当前站点", "当前半场", "怪物波次",
    "成功次数", "失败次数", "当前次数", "完成次数", "完成轮次", "本周剩余次数", "已打比赛",
    "疑似刷满轮次", "连续无纽扣", "本轮新增纽扣", "纽扣核对", "累计新增纽扣", "背包纽扣", "最后掉纽扣轮次",
    "购买失败", "没买完(纽扣不够)", "已购买", "已售罄", "failed", "success", "skipped",
    "当前体力", "used stamina", "当前积分", "当前代币", "赢球次数", "输球次数",
    "当前金币", "金币", "已买卡牌", "总方斯获取数", "总粉爪币获取数", "待执行",
    "Combat Count", "闪避情况", "活动状态", "Warning", "Log",
)
_PRIORITY = {key: rank for rank, key in enumerate(_FIRST)}
_SETTINGS = {"Skill Key", "Ultimate Key", "Arc Key", "Use QWERTY Physical Keys"}
_DETAILS = {
    "chars", "char elements", "诊断记录", "起始积分", "投币方式", "目标难度",
    "控条模式", "自动补饵卖鱼", "任务类型", "计划站序", "目标路线", "体力消耗目标", "计划次数",
}


def _priority(item):
    key, value = item
    if key in _SETTINGS:
        return len(_FIRST) + 3
    if value is None or (isinstance(value, str) and value.strip() in ("", "无", "[]", "None")):
        return len(_FIRST) + 2
    if key in _DETAILS or (key == "999 前缀" and value == "完成"):
        return len(_FIRST) + 1
    return _PRIORITY.get(key, len(_FIRST))


def fill_task_info(table, info, translate):
    """只排序显示快照, 不改变任务状态或通知使用的原字典。"""
    from ok.ui.qt.widget.UpdateConfigWidgetItem import value_to_string

    rows = sorted(dict(info).items(), key=_priority)
    table.setRowCount(len(rows))
    for row, (key, value) in enumerate(rows):
        for column, text in enumerate((translate(key), translate(value_to_string(value)))):
            item = table.item(row, column)
            if item is None:
                item = QTableWidgetItem()
                table.setItem(row, column, item)
            item.setText(text)
            item.setToolTip(text)


def install_task_info_order():
    from ok.ui.qt.tasks import tasks_page

    def fill_detail(detail):
        info = detail.task.info if detail.task is not None else {}
        fill_task_info(detail.info_table, info, tasks_page._app_tr)

    tasks_page.TaskDetail._fill_info = fill_detail


def calculate_task_info_table_height(
    header_height,
    row_heights,
    frame_width=0,
    scroll_bar_height=0,
):
    return (
        max(0, header_height)
        + sum(max(0, height) for height in row_heights)
        + max(0, frame_width) * 2
        + max(0, scroll_bar_height)
    )


def update_task_info_table_height(task_tab):
    """[lw] Expand the framework task info table to show every row."""
    table = getattr(task_tab, "task_info_table", None)
    if table is None:
        return

    scroll_bar = table.horizontalScrollBar()
    scroll_bar_height = scroll_bar.height() if scroll_bar.isVisible() else 0
    height = calculate_task_info_table_height(
        table.horizontalHeader().height(),
        [table.rowHeight(row) for row in range(table.rowCount())],
        frame_width=table.frameWidth(),
        scroll_bar_height=scroll_bar_height,
    )
    table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    table.setFixedHeight(height)
    table.updateGeometry()

    container = getattr(task_tab, "task_info_container", None)
    if container is not None:
        # Task cards use an expanding vertical policy. Without fixing this outer
        # container, QVBoxLayout gives all spare height to the transparent part
        # below the visible info card and pushes task cards to the page bottom.
        container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        container.updateGeometry()


def install_task_info_layout(main_window):
    """[lw] Show every task info row in framework-created task tabs."""
    task_tabs = [
        getattr(main_window, "trigger_tab", None),
        getattr(main_window, "onetime_tab", None),
        *getattr(main_window, "grouped_task_tabs", []),
    ]
    for task_tab in task_tabs:
        if task_tab is None or getattr(task_tab, "_lw_task_info_layout_callback", None):
            continue

        def update_height(tab=task_tab):
            update_task_info_table_height(tab)

        task_tab._lw_task_info_layout_callback = update_height
        task_tab.timer.timeout.connect(update_height)
        update_height()


def install_trigger_tab_preferences(main_window):
    """[lw] Start on the trigger tab and keep its task info card once shown.

    The framework jumps to the first one-time task tab when the executor starts, and hides
    the info card whenever no trigger task runs, which makes the page jump while editing.
    """
    trigger_tab = getattr(main_window, "trigger_tab", None)
    if trigger_tab is None:
        return
    trigger_tab.keep_info_when_done = True
    main_window.startup_task_tab = lambda: trigger_tab
