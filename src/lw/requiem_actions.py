"""[lw] Resource-action handoff state, independent of idle attack overlap."""


class RequiemActionsMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lw_clear_resource_handoff()
        self._g_intro_perform = None
        self._g_intro_attempted = False

    def lw_perform_relay_intro_g(self):
        from src.lw.requiem_g_skill import trigger_ready_g

        self.add_intro_motion_freeze(self.last_perform)
        started_at = getattr(self, "lw_entry_started_at", -1.0)
        if started_at < 0:
            started_at = self.last_perform
        deadline = started_at + self.intro_motion_freeze_duration()
        self._g_intro_attempted = trigger_ready_g(self, not_before=deadline)
        self._g_intro_perform = self.last_perform

    def lw_clear_resource_handoff(self):
        self._free_skill_switch_pending = False
