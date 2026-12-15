"""[lw] Globals lifecycle extensions."""

from src.lw.task_info_layout import install_task_info_layout, install_trigger_tab_preferences


class GlobalsExtMixin:
    """Install LW UI layout behavior after the framework creates its main window."""

    def lw_on_show_main_window(self, main_window):
        """Called once from RU Globals.on_show_main_window after its own handlers."""
        install_task_info_layout(main_window)
        install_trigger_tab_preferences(main_window)
        main_window.setMinimumSize(1200, 800)
