from src.char.BaseChar import BaseChar
from src.combat.planner import (
    Planner,
    RoleProfile,
)
from src.lw.nanally_ext import NanallyExtMixin  # [lw]


class Nanally(NanallyExtMixin, BaseChar):  # [lw]
    cn_name = "娜娜莉"
    element = BaseChar.ElementType.GREEN

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def describe_role(self):
        return RoleProfile(
            role=Planner.Role.MAIN_DPS,
            max_field_time=1.5,
        )

    def combat_plan(self):
        plan = self.plan()
        self.register_skill(plan)
        self.register_ultimate(plan)
        plan.entry = self.perform_entry
        return plan

    def perform_entry(self):
        self.click_skill()
        ult_was_available = self.ultimate_available()  # [lw]
        ultimate_result = self.click_ultimate()
        if self.lw_ultimate_action_landed(ultimate_result, ult_was_available):  # [lw]
            self.perform_in_ult()

    def perform_in_ult(self):
        start = self.clock.now()
        skill_used = False
        while (elapsed := self.clock.now() - start) < 6:
            if not self.lw_should_continue_ultimate_field(elapsed):  # [lw] 站满 RU 6 秒大招窗口
                break
            if not skill_used:
                skill_used = self.click_skill()
            self.normal_attack()
            self.sleep(0.2)
        return skill_used

    def on_combat_end(self, chars):
        self.switch_other_char()
