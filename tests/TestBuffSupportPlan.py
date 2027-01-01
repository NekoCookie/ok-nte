"""LW 主C/辅助模板的 CombatPlan 结构与执行回归测试。"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.char.BaseChar import BaseChar
from src.combat.BaseCombatTask import BaseCombatTask
from src.combat.planner import (
    ActionIntent,
    ActionSlot,
    ActionTag,
    CombatPlan,
    CombatPlanner,
    FieldClaimLevel,
    FieldPreference,
    RoleProfile,
)
from src.combat.planner import Role as PlannerRole
from src.lw.combat_templates import (
    BuffSupport,
    HealSupport,
    MainDps,
    SakiriBuffSupport,
)
from src.lw.resource_support import ResourceSupportMixin
from src.lw.field_claim_ext import is_lw_preemptive_field_claim
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask
from tests.lw_planner_context import bind_plan  # [lw] bind the context like a planner cycle


def make_buff(main_dps=True, ult_ready=False, skill_ready=True, buff_pending=False):
    c = BuffSupport.__new__(BuffSupport)
    c.index = 1  # FieldClaim.high(source=self) 读 self.index
    c.team_has_main_dps = lambda: main_dps
    c.ultimate_ready_now = lambda: ult_ready
    c.recently_used_resource = lambda: False
    c.has_confirmed_resource = lambda: ult_ready
    c.has_skill_resource = lambda: skill_ready
    c.ultimate_buff_pending = lambda: buff_pending
    c.needs_resource_probe = lambda: False
    c.skill_available = lambda: skill_ready
    c.ultimate_available = lambda: ult_ready
    return c


def actions_by_slot(plan):
    return {a.slot: a for a in plan.actions}


class PlannerStubChar:
    def __init__(self, index, role, preference, actions=(), max_field_time=1.5):
        self.index = index
        self.name = f"stub-{index}"
        self.is_dead = False
        self.last_switch_time = 0.0
        self.last_perform = 0.0
        self._profile = RoleProfile(
            role=role,
            field_preference=preference,
            max_field_time=max_field_time,
        )
        self._actions = list(actions)

    def __str__(self):
        return self.name

    def describe_role(self):
        return self._profile

    def combat_plan(self):
        return CombatPlan(self._actions)

    def combat_policies(self):
        return None

    @property
    def combat_context(self):
        return self._combat_context

    def is_cycle_full(self):
        return False

    def time_elapsed_accounting_for_freeze(self, _start):
        return 100.0


def make_planner_buff(index, task, skill_ready=False, needs_probe=False):
    c = BuffSupport.__new__(BuffSupport)
    c.index = index
    c.task = task
    c.is_dead = False
    c.last_switch_time = 0.0
    c.last_perform = 0.0
    c.ultimate_ready_now = lambda: False
    c.recently_used_resource = lambda: False
    c.has_skill_resource = lambda: skill_ready
    c.ultimate_buff_pending = lambda: False
    c.needs_resource_probe = lambda: needs_probe
    c.skill_available = lambda: skill_ready
    c.ultimate_available = lambda: False
    return c


def make_planner_heal(index, task, skill_ready=False):
    c = HealSupport.__new__(HealSupport)
    c.index = index
    c.task = task
    c.is_dead = False
    c.last_switch_time = 0.0
    c.last_perform = 0.0
    c.ultimate_ready_now = lambda: False
    c.recently_used_resource = lambda: False
    c.has_skill_resource = lambda: skill_ready
    c.needs_resource_probe = lambda: False
    c.skill_available = lambda: skill_ready
    c.ultimate_available = lambda: False
    return c


class TestBuffSupportPlannerMigration(unittest.TestCase):
    def test_describe_role_is_support(self):
        c = make_buff()
        self.assertEqual(c.describe_role().role, PlannerRole.SUPPORT)

    def test_no_resource_support_has_no_idle_field_time(self):
        c = make_buff(ult_ready=False, skill_ready=False, buff_pending=False)
        self.assertEqual(c.describe_role().max_field_time, 0)

    def test_combat_plan_splits_ultimate_and_skill_actions(self):
        # ru 风格: 大招/技能各是独立声明动作(planner 能分别评分), 不是笼统一个
        c = make_buff(ult_ready=True, buff_pending=True)
        plan = bind_plan(c, None)
        by_slot = actions_by_slot(plan)
        self.assertIn(ActionSlot.ULTIMATE, by_slot)
        self.assertIn(ActionSlot.SKILL, by_slot)
        self.assertIn(ActionTag.ULTIMATE_ACTION, by_slot[ActionSlot.ULTIMATE].tags)
        self.assertIn(ActionTag.SKILL_ACTION, by_slot[ActionSlot.SKILL].tags)

    def test_combat_plan_ultimate_buff_pending_claims_high(self):
        c = make_buff(ult_ready=True, buff_pending=True)
        claims = list(bind_plan(c, None).claims)
        self.assertTrue(claims and claims[0].level == FieldClaimLevel.HIGH)
        self.assertTrue(is_lw_preemptive_field_claim(claims[0]))
        self.assertEqual(claims[0].expected_entry.slot, ActionSlot.ULTIMATE)

    def test_combat_plan_without_ready_resource_has_no_claim(self):
        c = make_buff(ult_ready=False, skill_ready=False, buff_pending=False)
        self.assertEqual(list(bind_plan(c, None).claims), [])

    def test_skill_resource_claims_high(self):
        c = make_buff(ult_ready=False, skill_ready=True, buff_pending=False)
        c.task = mock.MagicMock()
        c.task.get_task_by_class.return_value = mock.Mock(
            config={"辅助技能就绪是否切人": True, "辅助E是否提权": True}
        )
        claims = list(bind_plan(c, None).claims)
        self.assertTrue(claims and claims[0].level == FieldClaimLevel.HIGH)
        self.assertTrue(is_lw_preemptive_field_claim(claims[0]))
        self.assertEqual(claims[0].expected_entry.slot, ActionSlot.SKILL)

    def test_support_switches_fall_back_to_config_defaults_without_task(self):
        c = make_buff(ult_ready=False, skill_ready=True, buff_pending=False)
        claims = list(bind_plan(c, None).claims)
        defaults = RequiemCombatConfigTask.DEFAULT_CONFIG

        self.assertTrue(claims and claims[0].level == FieldClaimLevel.HIGH)
        self.assertEqual(
            is_lw_preemptive_field_claim(claims[0]),
            defaults[RequiemCombatConfigTask.CONF_SUPPORT_SKILL_PREEMPTION],
        )

    def test_due_resource_probe_claims_high_and_enables_skill(self):
        c = make_buff(ult_ready=False, skill_ready=False, buff_pending=False)
        c.needs_resource_probe = lambda: True
        plan = bind_plan(c, None)
        self.assertEqual(list(plan.claims)[0].level, FieldClaimLevel.HIGH)
        self.assertFalse(is_lw_preemptive_field_claim(list(plan.claims)[0]))
        self.assertTrue(actions_by_slot(plan)[ActionSlot.SKILL].priority_ready(None))

    def test_combat_start_resource_observation_preserves_unknown_diamond(self):
        c = make_buff(ult_ready=False, skill_ready=False, buff_pending=False)
        c.is_current_char = False
        c.task = mock.MagicMock()
        c.task.off_field_ultimate_ready.return_value = None

        self.assertIsNone(c.combat_start_resource_observation())

    def test_combat_start_resource_observation_accepts_confirmed_skill(self):
        c = make_buff(ult_ready=False, skill_ready=True, buff_pending=False)
        c.is_current_char = False
        c.task = mock.MagicMock()

        self.assertTrue(c.combat_start_resource_observation())
        c.task.off_field_ultimate_ready.assert_not_called()

    def test_ultimate_priority_ready_uses_diamond(self):
        # 大招切人评分统一走 RU ultimate_ready_now。
        c = make_buff(ult_ready=True)
        ult = actions_by_slot(bind_plan(c, None))[ActionSlot.ULTIMATE]
        self.assertTrue(ult.priority_ready(None))
        c2 = make_buff(ult_ready=False)
        ult2 = actions_by_slot(bind_plan(c2, None))[ActionSlot.ULTIMATE]
        self.assertFalse(ult2.priority_ready(None))

    def test_combat_plan_no_main_dps_delegates_super(self):
        c = make_buff(main_dps=False)
        with mock.patch.object(BaseChar, "combat_plan", return_value="base-default"):
            self.assertEqual(bind_plan(c, None), "base-default")

    def test_skill_execute_anchors_cd_after_common_click_flow(self):
        # 闪避打断恢复已由 BaseChar.click_skill 统一处理；资源模板只负责精确锚 CD。
        c = make_buff()
        c.SKILL_COOLDOWN = 20.0
        c.click_skill = mock.MagicMock(return_value=True)
        c.logger = mock.MagicMock()
        c.task = mock.MagicMock()
        self.assertTrue(c._execute_support_skill(None))
        c.task.note_skill_on_cd.assert_called_once_with(1, cd=20.0)
        c.click_skill.assert_called_once_with(down_time=0.05)  # shorter than a frame is lost

    def test_skill_execute_falls_back_to_about_ready(self):
        c = make_buff()
        c.SKILL_DOWN_TIME = 0.01
        c.click_skill = mock.MagicMock(return_value=False)
        c._cast_skill_if_about_ready = mock.MagicMock(return_value=True)
        self.assertTrue(c._execute_support_skill(None))
        c._cast_skill_if_about_ready.assert_called_once()

    def _probe_candidate(self, has_record, ult_ready=False):
        c = BuffSupport.__new__(BuffSupport)
        c.index = 1
        c.team_has_main_dps = lambda: True
        c.lw_skills_disabled_for_test = lambda: False
        c.is_current_char = False
        c.recently_used_resource = lambda: False
        c.has_confirmed_resource = lambda: ult_ready
        c.has_cd_cache = lambda: has_record
        c.last_resource_probe = 0.0  # 新一场战斗新建角色, 从未探测过
        return c

    def test_resource_probe_only_runs_before_the_skill_has_a_cd_record(self):
        # 开局还没见过技能: 探测, 保证辅助没大招也会上场放技能。
        self.assertTrue(ResourceSupportMixin.needs_resource_probe(self._probe_candidate(False)))
        # 已有 CD 记录: 交给推算与"技能就绪"诉求, 不再周期盲探。
        self.assertFalse(ResourceSupportMixin.needs_resource_probe(self._probe_candidate(True)))
        # 大招就绪: 走大招诉求, 不需要探测。
        self.assertFalse(
            ResourceSupportMixin.needs_resource_probe(self._probe_candidate(False, ult_ready=True))
        )

    def test_resource_decision_diag_logs_ready_off_field_skill_once_per_interval(self):
        c = make_buff(skill_ready=True)
        c.is_current_char = False
        c.has_cd_cache = lambda: True
        c.should_switch_for_ready_skill = lambda: True
        c.task = mock.MagicMock()
        c.task.SKILL_CD_TRUTH_DIAG = True
        c.task.get_cd.return_value = -4.6
        c.logger = mock.MagicMock()

        c._log_resource_decision_diag(False, [])
        message = c.logger.info.call_args.args[0]
        self.assertIn("skill_est=-4.6", message)
        self.assertIn("skill_resource=True", message)
        self.assertIn("claim=none", message)

        c.logger.info.reset_mock()
        c._log_resource_decision_diag(False, [])
        c.logger.info.assert_not_called()

    def test_skill_action_runs_on_field_when_skill_is_about_ready(self):
        # 在场差不到 1s: 技能动作要执行, 才能进入 _cast_skill_if_about_ready 留场等放。
        c = make_buff(skill_ready=False)
        c.needs_resource_probe = mock.MagicMock(return_value=False)
        c.is_current_char = True
        c.task = mock.MagicMock()
        c.lw_skills_disabled_for_test = lambda: False
        c.task.get_cd = mock.MagicMock(return_value=0.6)
        skill = actions_by_slot(bind_plan(c, None))[ActionSlot.SKILL]

        self.assertTrue(skill.can_execute(None))
        c.task.get_cd.return_value = 1.5
        self.assertFalse(skill.can_execute(None))
        c.task.get_cd.return_value = 0.6
        c.is_current_char = False
        self.assertFalse(skill.can_execute(None))

    def test_disabled_support_skill_preemption_keeps_normal_claim(self):
        c = make_buff(ult_ready=False, skill_ready=True, buff_pending=False)
        c.task = mock.MagicMock()
        c.task.get_task_by_class.return_value = mock.Mock(
            config={"辅助E是否提权": False, "辅助Q是否提权": True}
        )

        claim = list(bind_plan(c, None).claims)[0]

        self.assertEqual(claim.level, FieldClaimLevel.HIGH)
        self.assertFalse(is_lw_preemptive_field_claim(claim))

    def test_disabled_support_skill_switch_keeps_skill_without_switch_intent(self):
        c = make_buff(ult_ready=False, skill_ready=True, buff_pending=False)
        c.task = mock.MagicMock()
        c.task.get_task_by_class.return_value = mock.Mock(
            config={"辅助技能就绪是否切人": False}
        )

        plan = bind_plan(c, None)
        skill = actions_by_slot(plan)[ActionSlot.SKILL]

        self.assertEqual(list(plan.claims), [])
        self.assertFalse(skill.priority_ready(None))
        self.assertTrue(skill.can_execute(None))

    def test_disabled_support_ultimate_preemption_keeps_normal_claim(self):
        c = make_buff(ult_ready=True, skill_ready=False, buff_pending=True)
        c.task = mock.MagicMock()
        c.task.get_task_by_class.return_value = mock.Mock(
            config={"辅助E是否提权": True, "辅助Q是否提权": False}
        )

        claim = list(bind_plan(c, None).claims)[0]

        self.assertEqual(claim.level, FieldClaimLevel.HIGH)
        self.assertFalse(is_lw_preemptive_field_claim(claim))

    def test_test_switch_disables_e_q_for_buff_heal_and_sakiri_templates(self):
        config_task = mock.Mock(
            config={RequiemCombatConfigTask.CONF_DISABLE_SKILLS: True}
        )
        for support_cls in (BuffSupport, HealSupport, SakiriBuffSupport):
            support = support_cls.__new__(support_cls)
            support.task = mock.MagicMock()
            support.task.get_task_by_class.return_value = config_task

            plan = bind_plan(support, None)

            self.assertEqual(list(plan.actions), [])
            self.assertEqual(list(plan.claims), [])


class TestBuffSupportMixedTeamScoring(unittest.TestCase):
    def _task(self):
        task = mock.MagicMock()
        task.find_element_reaction_target.return_value = None
        task.time_elapsed_accounting_for_freeze.return_value = 10.0
        return task

    def _decision(self, support, *others):
        task = support.task
        current = PlannerStubChar(
            0,
            PlannerRole.SUB_DPS,
            FieldPreference.SUB_DPS,
            max_field_time=0,
        )
        task.chars = [current, support, *others]
        planner = CombatPlanner(task)
        planner.reset(task.chars)
        return planner.decide_switch(current)

    def test_formal_ru_main_dps_role_activates_lw_support_plan(self):
        task = self._task()
        support = make_planner_buff(1, task, skill_ready=True)
        ru_main = PlannerStubChar(2, PlannerRole.MAIN_DPS, FieldPreference.MAIN_DPS)
        task.chars = [support, ru_main]
        self.assertTrue(support.team_has_main_dps())

    def test_ready_support_skill_beats_ru_main_dps_field_time(self):
        task = self._task()
        support = make_planner_buff(1, task, skill_ready=True)
        ru_main = PlannerStubChar(2, PlannerRole.MAIN_DPS, FieldPreference.MAIN_DPS)
        decision = self._decision(support, ru_main)
        self.assertIs(decision.target, support)
        self.assertEqual(decision.priority, 999600)

    def test_disabled_ready_support_skill_does_not_switch_to_support(self):
        task = self._task()
        task.get_task_by_class.return_value = mock.Mock(
            config={"辅助技能就绪是否切人": False}
        )
        support = make_planner_buff(1, task, skill_ready=True)
        ru_main = PlannerStubChar(2, PlannerRole.MAIN_DPS, FieldPreference.MAIN_DPS)

        decision = self._decision(support, ru_main)

        self.assertIsNot(decision.target, support)

    def test_due_probe_beats_ru_main_dps_field_time(self):
        task = self._task()
        support = make_planner_buff(1, task, needs_probe=True)
        ru_main = PlannerStubChar(2, PlannerRole.MAIN_DPS, FieldPreference.MAIN_DPS)
        decision = self._decision(support, ru_main)
        self.assertIs(decision.target, support)
        self.assertEqual(decision.priority, 500)

    def test_lw_support_probe_beats_ru_ready_ultimate(self):
        task = self._task()
        support = make_planner_buff(1, task, needs_probe=True)
        ultimate = ActionIntent(
            name="ru_ultimate",
            tags={ActionTag.ULTIMATE_ACTION},
            slot=ActionSlot.ULTIMATE,
            execute=lambda _context: True,
        )
        ru_main_dps = PlannerStubChar(
            2,
            PlannerRole.MAIN_DPS,
            FieldPreference.MAIN_DPS,
            actions=[ultimate],
        )
        decision = self._decision(support, ru_main_dps)
        self.assertIs(decision.target, support)
        self.assertEqual(decision.priority, 500)

    def test_confirmed_support_resource_preempts_ru_element_reaction(self):
        task = self._task()
        support = make_planner_buff(1, task, skill_ready=True)
        reaction = PlannerStubChar(2, PlannerRole.MAIN_DPS, FieldPreference.MAIN_DPS)
        current = PlannerStubChar(
            0,
            PlannerRole.SUB_DPS,
            FieldPreference.SUB_DPS,
            max_field_time=0,
        )
        current.is_cycle_full = lambda: True
        task.chars = [current, support, reaction]
        task.find_element_reaction_target.return_value = reaction
        planner = CombatPlanner(task)
        planner.reset(task.chars)

        decision = planner.decide_switch(current)

        self.assertIs(decision.target, support)
        self.assertIn("preemptive field claim", decision.reason)

    def test_unknown_support_probe_does_not_preempt_ru_element_reaction(self):
        task = self._task()
        support = make_planner_buff(1, task, needs_probe=True)
        reaction = PlannerStubChar(2, PlannerRole.MAIN_DPS, FieldPreference.MAIN_DPS)
        current = PlannerStubChar(
            0,
            PlannerRole.SUB_DPS,
            FieldPreference.SUB_DPS,
            max_field_time=0,
        )
        current.is_cycle_full = lambda: True
        task.chars = [current, support, reaction]
        task.find_element_reaction_target.return_value = reaction
        planner = CombatPlanner(task)
        planner.reset(task.chars)

        decision = planner.decide_switch(current)

        self.assertIs(decision.target, reaction)
        self.assertEqual(decision.reason, "element reaction")

    def test_heal_resource_only_beats_idle_main_dps_as_fallback(self):
        task = self._task()
        heal = make_planner_heal(1, task, skill_ready=True)
        ru_main = PlannerStubChar(2, PlannerRole.MAIN_DPS, FieldPreference.MAIN_DPS)
        decision = self._decision(heal, ru_main)
        self.assertIs(decision.target, heal)
        self.assertEqual(decision.priority, 200)

    def test_two_supports_then_main_resources_then_heal(self):
        task = self._task()
        support_states = [{"ready": True}, {"ready": True}]
        supports = []
        for index, state in enumerate(support_states, start=1):
            support = make_planner_buff(index, task)
            support.has_confirmed_resource = lambda state=state: state["ready"]
            support.has_skill_resource = lambda state=state: state["ready"]
            support.skill_available = lambda state=state: state["ready"]
            support.last_perform = float(index - 1)
            supports.append(support)

        main_state = {"ultimate": True, "skill": True}
        main_ultimate = ActionIntent(
            name="main_ultimate",
            tags={ActionTag.ULTIMATE_ACTION},
            slot=ActionSlot.ULTIMATE,
            execute=lambda _context: True,
            can_execute=lambda _context: main_state["ultimate"],
            priority_ready=lambda _context: main_state["ultimate"],
        )
        main_skill = ActionIntent(
            name="main_skill",
            tags={ActionTag.SKILL_ACTION},
            slot=ActionSlot.SKILL,
            execute=lambda _context: True,
            can_execute=lambda _context: main_state["skill"],
            priority_ready=lambda _context: main_state["skill"],
        )
        main = PlannerStubChar(
            3,
            PlannerRole.MAIN_DPS,
            FieldPreference.MAIN_DPS,
            actions=[main_ultimate, main_skill],
        )
        main.skill_available = lambda: main_state["skill"]
        main.ultimate_available = lambda: main_state["ultimate"]

        heal_state = {"ready": True}
        heal = make_planner_heal(4, task)
        heal.has_skill_resource = (
            lambda: heal_state["ready"] and not heal._higher_priority_busy()
        )
        heal.skill_available = lambda: heal_state["ready"]

        current = PlannerStubChar(
            0,
            PlannerRole.SUB_DPS,
            FieldPreference.SUB_DPS,
            max_field_time=0,
        )
        task.chars = [current, *supports, main, heal]
        planner = CombatPlanner(task)
        planner.reset(task.chars)

        first = planner.decide_switch(current)
        self.assertIs(first.target, supports[0])
        support_states[0]["ready"] = False

        second = planner.decide_switch(supports[0])
        self.assertIs(second.target, supports[1])
        support_states[1]["ready"] = False

        third = planner.decide_switch(supports[1])
        self.assertIs(third.target, main)
        main_state.update(ultimate=False, skill=False)

        fourth = planner.decide_switch(main)
        self.assertIs(fourth.target, heal)


class TestResourceSupportHierarchy(unittest.TestCase):
    def test_buff_and_heal_are_sibling_resource_templates(self):
        self.assertIn(BaseChar, BuffSupport.__bases__)
        self.assertIn(BaseChar, HealSupport.__bases__)
        self.assertTrue(issubclass(BuffSupport, BaseChar))
        self.assertTrue(issubclass(HealSupport, BaseChar))
        self.assertTrue(issubclass(BuffSupport, ResourceSupportMixin))
        self.assertTrue(issubclass(HealSupport, ResourceSupportMixin))
        self.assertFalse(issubclass(HealSupport, BuffSupport))

    def test_entry_commit_guard_checks_capability_not_role_parent(self):
        task = BaseCombatTask.__new__(BaseCombatTask)

        self.assertTrue(task.lw_is_committing_to_ready_support(BuffSupport.__new__(BuffSupport)))
        self.assertTrue(task.lw_is_committing_to_ready_support(HealSupport.__new__(HealSupport)))
        self.assertFalse(task.lw_is_committing_to_ready_support(MainDps.__new__(MainDps)))


class TestHealSupportResourcePlan(unittest.TestCase):
    """治疗与 BuffSupport 平级，共用 ResourceSupportMixin 的 planner 计划骨架。"""

    def _heal(self, higher_busy, ult_ready=True, skill_ready=True):
        c = HealSupport.__new__(HealSupport)
        c.index = 2
        c.team_has_main_dps = lambda: True
        c._higher_priority_busy = lambda: higher_busy
        c.recently_used_resource = lambda: False
        c.ultimate_ready_now = lambda: ult_ready
        c.skill_available = lambda: skill_ready
        c.ultimate_available = lambda: ult_ready
        # ResourceSupportMixin 公共资源判定（治疗 override 加了 _higher_priority_busy 门）
        c.has_cd_cache = lambda: True
        c.is_current_char = False
        c.resource_cache_confirmed = False
        c.last_resource_probe = 0.0
        c.needs_resource_probe = lambda: False

        def off_field_ult(idx):
            return ult_ready

        c.task = mock.MagicMock()
        c.task.off_field_ultimate_ready = off_field_ult
        return c

    def test_describe_role_has_no_idle_field_time(self):
        c = self._heal(higher_busy=False)
        role = c.describe_role()
        self.assertEqual(role.role, PlannerRole.SUPPORT)
        self.assertEqual(role.field_preference, FieldPreference.SUPPORT)
        self.assertEqual(role.max_field_time, 0, "治疗无资源时不参与普通驻场")

    def test_priority_ready_false_when_higher_priority_busy(self):
        # 主C/别的辅助有资源时, 治疗的技能 action priority_ready=False(不抢切人)
        c = self._heal(higher_busy=True)
        skill = actions_by_slot(bind_plan(c, None))[ActionSlot.SKILL]
        self.assertFalse(skill.priority_ready(None), "有更高优先级时治疗不吸引切人")

    def test_skill_resource_claims_low(self):
        c = self._heal(higher_busy=False, ult_ready=False, skill_ready=True)
        claims = list(bind_plan(c, None).claims)
        self.assertEqual(claims[0].level, FieldClaimLevel.LOW)

    def test_ultimate_does_not_publish_buff_claim(self):
        # 治疗大招靠自身动作参与评分，不发布 BuffSupport 专属的高强度铺 buff claim。
        c = self._heal(higher_busy=False, ult_ready=True, skill_ready=False)
        self.assertEqual(list(bind_plan(c, None).claims), [])


class TestSakiriSupportInheritsBuffPlan(unittest.TestCase):
    def test_with_main_dps_uses_buff_plan_with_long_press(self):
        # 有主C: super()=BuffSupport ru 风格; 技能 execute 用 SakiriBuffSupport 的长按 SKILL_DOWN_TIME
        c = SakiriBuffSupport.__new__(SakiriBuffSupport)
        c.index = 1
        c.team_has_main_dps = lambda: True
        c.ultimate_ready_now = lambda: True
        c.recently_used_resource = lambda: False
        c.has_skill_resource = lambda: True
        c.ultimate_buff_pending = lambda: False
        c.needs_resource_probe = lambda: False
        c.skill_available = lambda: True
        c.ultimate_available = lambda: True
        plan = bind_plan(c, None)
        by_slot = actions_by_slot(plan)
        self.assertIn(ActionSlot.SKILL, by_slot)
        self.assertIn(ActionSlot.ULTIMATE, by_slot)
        # 长按常量: 早雾 0.25s(vs 普通辅助 0.01)
        self.assertEqual(SakiriBuffSupport.SKILL_DOWN_TIME, 0.25)

    def test_a_held_ultimate_does_not_end_the_wait_for_her_time_stop(self):
        # User 2026-12-28: in Nitsa's team her Q is held again right after the cast. Read as
        # "Q gone" that ended the wait after 0.1s, and the held E came out as the tap.
        for held in (True, False):
            with self.subTest(held=held):
                now = [100.0]
                c = SakiriBuffSupport.__new__(SakiriBuffSupport)
                c.index = 1
                c.logger = mock.Mock()
                c.clock = mock.Mock(now=lambda now=now: now[0])
                c.has_cd = lambda name: True
                c.click_with_interval = mock.Mock()
                c.lw_ultimate_held = lambda held=held: held
                task = c.task = mock.Mock()
                task.available.return_value = True
                c.available = lambda name, check_cd=True, held=held: not held
                task.find_one = lambda *_a, now=now, **_k: now[0] < 101.2  # stop ends, cd runs

                def wait_until(condition, time_out, now=now, **_):
                    end = now[0] + time_out
                    while not (done := condition()) and now[0] < end:
                        now[0] += 0.05
                    return done

                task.wait_until = wait_until
                with mock.patch("src.char.BaseChar.gf.isolate_text_to_black"):
                    self.assertAlmostEqual(c._wait_ultimate_unfreeze(100.0), 1.2, delta=0.06)

    def test_her_skill_in_a_gap_is_pressed_once_and_never_overstays(self):
        # Live 2026-12-27 18:52:47: a second press kept her 1.8s and cost Nitsa's fifth normal.
        for dark_at, cast in ((0.45, True), (9.0, False)):
            with self.subTest(cast=cast):
                now, keys = [0.0], []
                c = SakiriBuffSupport.__new__(SakiriBuffSupport)
                c.index = 1
                c.task = mock.Mock()
                c.now = lambda now=now: now[0]
                c.sleep = lambda sec, now=now, **_: now.__setitem__(0, now[0] + sec)
                c.send_skill_key = lambda down_time, now=now, keys=keys: (
                    keys.append(down_time), now.__setitem__(0, now[0] + down_time)
                )
                c.skill_available = lambda now=now, at=dark_at: now[0] < at
                c.update_resource_after_perform = mock.Mock()
                self.assertEqual(c.lw_gap_skill(0.8), cast)
                self.assertEqual(keys, [SakiriBuffSupport.SKILL_DOWN_TIME])
                self.assertAlmostEqual(now[0], 0.8, delta=0.05)
                self.assertEqual(c.task.note_skill_on_cd.called, cast)

    def test_without_main_dps_delegates_ru_sakiri(self):
        from src.char.Sakiri import Sakiri

        c = SakiriBuffSupport.__new__(SakiriBuffSupport)
        c.team_has_main_dps = lambda: False
        with mock.patch.object(Sakiri, "combat_plan", return_value="ru-sakiri") as m:
            self.assertEqual(bind_plan(c, "ctx"), "ru-sakiri")
        m.assert_called_once_with(c)


class TestMainDpsPlannerMigration(unittest.TestCase):
    """主C模板迁 planner: 大招/技能独立 action + idle 平A 用 LEGACY_COMBO 槽, entry 编排。"""

    def _main(self, ult=True, skill=True):
        c = MainDps.__new__(MainDps)
        c.ultimate_available = lambda: ult
        c.skill_available = lambda: skill
        c.idle_normal_attack = lambda: None
        return c

    def test_describe_role_main_dps(self):
        role = self._main().describe_role()
        self.assertEqual(role.role, PlannerRole.MAIN_DPS)
        self.assertEqual(role.field_preference, FieldPreference.MAIN_DPS)

    def test_combat_plan_ultimate_skill_idle_actions(self):
        by_slot = actions_by_slot(self._main().combat_plan(None))
        self.assertIn(ActionSlot.ULTIMATE, by_slot)
        self.assertIn(ActionSlot.SKILL, by_slot)
        self.assertIn(ActionSlot.LEGACY_COMBO, by_slot)
        self.assertIn(ActionTag.LEGACY_COMBO, by_slot[ActionSlot.LEGACY_COMBO].tags)

    def test_idle_combo_not_priority_ready(self):
        # idle 不主动抢切人(靠 field_time 站场), priority_ready=False
        idle = actions_by_slot(self._main().combat_plan(None))[ActionSlot.LEGACY_COMBO]
        self.assertFalse(idle.priority_ready(None))

    def test_test_switch_disables_e_q_and_keeps_main_dps_normal_attacks(self):
        c = self._main()
        c.task = mock.MagicMock()
        c.task.get_task_by_class.return_value = mock.Mock(
            config={RequiemCombatConfigTask.CONF_DISABLE_SKILLS: True}
        )

        plan = bind_plan(c, None)
        actions = actions_by_slot(plan)

        self.assertFalse(actions[ActionSlot.ULTIMATE].can_execute(None))
        self.assertFalse(actions[ActionSlot.SKILL].can_execute(None))
        self.assertEqual(next(plan.entry()).name, "MainDps_idle_combo")

if __name__ == "__main__":
    unittest.main()
