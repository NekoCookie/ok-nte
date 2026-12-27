from ok.core.ui_config import resolve_ui_config
from ok.util.process import parse_arguments_to_map

from src.patches.bot_notification_patch import install_bot_notification_patch
from src.patches.i18n_patch import install_i18n_patch
from src.patches.plugin_repository_patch import install_plugin_repository_patch
from src.patches.task_group_filter_patch import install_task_group_filter_patch
from src.patches.theme_patch import install_theme_patch


def install_startup_patches():
    from src.config import config
    install_i18n_patch()
    if config.get("debug"):
        run_code_tab = ["src.ui.RunCodeTab", "RunCodeTab"]
        custom_tabs = config.setdefault("custom_tabs", [])
        if run_code_tab not in custom_tabs:
            custom_tabs.append(run_code_tab)

    use_gui = resolve_ui_config(config) is not None and not parse_arguments_to_map()["headless"]
    install_bot_notification_patch(use_gui=use_gui)
    from src.lw.task_preempt import install_task_preempt_patch  # [lw] 新任务启动时停掉旧任务

    install_task_preempt_patch()  # [lw]
    from src.lw.stop_signal import install_stop_signal_patch  # [lw] 停止信号被吞掉时重发

    install_stop_signal_patch()  # [lw]
    from src.lw.city_delivery_patch import install_city_delivery_patch  # [lw] 运通全城插件外部补丁

    install_city_delivery_patch()  # [lw]
    if use_gui:
        install_task_group_filter_patch()
        install_theme_patch()
        from src.lw.config_group_ui import install_config_group_widgets  # [lw] 分组可展开

        install_config_group_widgets()  # [lw]
        from src.lw.window_screen_patch import install_window_screen_patch  # [lw] 回到关闭时的屏幕

        install_window_screen_patch()  # [lw]
        from src.lw.task_selection_patch import install_task_selection_patch  # [lw] 重启后选中上次的任务

        install_task_selection_patch()  # [lw]
        from src.lw.task_info_layout import install_task_info_order  # [lw]

        install_task_info_order()  # [lw] 普通任务和触发任务共用信息页
        from src.lw.touch_scroll_patch import install_touch_scroll_patch  # [lw] 主窗口创建慢一倍

        install_touch_scroll_patch()  # [lw]
        if config.get("plugin"):
            install_plugin_repository_patch(config.get("plugin_repositories", ()))
