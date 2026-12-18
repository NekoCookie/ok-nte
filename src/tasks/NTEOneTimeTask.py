from ok import PostMessageInteraction, TaskDisabledException
from ok.device.intercation import PynputInteraction


class NTEOneTimeTask:
    def run(self, *args, **kwargs):
        job = self.executor.current_job
        mcp_run = job is not None and (job.owner or "").startswith("mcp:")
        if not self.executor.connected() or (not mcp_run and not self.scene.game_capture_ready()):
            self.log_warning("Game launch or capture initialization is incomplete; skipping task")
            raise TaskDisabledException("Game capture is not ready")
        if isinstance(self.executor.interaction, PostMessageInteraction):
            self.executor.interaction.activate()
        elif isinstance(self.executor.interaction, PynputInteraction):
            self.bring_to_front()
        self.sleep(0.5)
        self.set_check_monthly_card()
        lw_switch = getattr(self, "lw_switch_to_zankou_at_task_start", None)  # [lw]
        if callable(lw_switch):  # [lw] 战斗任务开始时切残虹
            lw_switch()  # [lw]
        return super().run(*args, **kwargs)
