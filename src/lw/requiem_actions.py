"""[lw] Resource-action handoff state, independent of idle attack overlap."""


class RequiemActionsMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lw_clear_resource_handoff()

    def lw_clear_resource_handoff(self):
        self._free_skill_switch_pending = False
