"""[lw] Planner behaviour added by LW: preemptive field claims, entry lead actions,
temporary lockout and strict-route completion. Fixtures come from the RU planner tests."""

import unittest

from src.combat.planner import (  # noqa: F401
    NEVER_EXPIRES,
    ActionIntent,
    ActionReservation,
    ActionResult,
    ActionSlot,
    ActionTag,
    CombatPlan,
    CombatPlanner,
    ExpectedEntry,
    FieldClaim,
    FieldPreference,
    FollowupStep,
    Planner,
    Role,
    RoleProfile,
    SwitchDecision,
    SwitchInGuard,
)
from src.lw.field_claim_ext import is_lw_preemptive_field_claim, lw_preemptive_field_claim
from tests.TestCombatPlanner import FakeChar, FakeTask, _PlannerTestCase  # noqa: F401


class TestLwCombatPlanner(_PlannerTestCase):
    def _action(
        self,
        name,
        tags,
        slot=None,
        calls=None,
        success=True,
        priority_ready=None,
        can_execute=None,
    ):
        def execute(_):
            if calls is not None:
                calls.append(name)
            return ActionResult(
                name=name,
                success=success,
                tags=set(tags),
                slot=slot,
            )

        return ActionIntent(
            name=name,
            tags=set(tags),
            slot=slot,
            execute=execute,
            reason=f"{name} ready",
            priority_ready=priority_ready,
            can_execute=can_execute,
        )

    def test_temporary_character_lockout_excludes_planner_switch_candidate(self):
        current = FakeChar(0, "current")
        blocked = FakeChar(1, "blocked")
        fallback = FakeChar(2, "fallback")
        blocked.lw_can_switch_in = lambda: False
        planner = self._planner([current, blocked, fallback])

        decision = planner.decide_switch(current)

        self.assertIs(decision.target, fallback)

    def test_preemptive_field_claim_runs_before_automatic_element_reaction(self):
        current = FakeChar(0, "current", cycle_full=True)
        reaction = FakeChar(1, "reaction")
        support = FakeChar(
            2,
            "support",
            claims=[lw_preemptive_field_claim("confirmed buff resource")],
        )
        planner = self._planner([current, reaction, support])
        planner.task.reaction_target = reaction

        decision = planner.decide_switch(current)

        self.assertEqual(decision.target, support)
        self.assertEqual(decision.priority, 999600)
        self.assertIn("preemptive field claim", decision.reason)
        self.assertFalse(decision.has_intro)
        self.assertTrue(is_lw_preemptive_field_claim(list(support.combat_plan().claims)[0]))

    def test_preemptive_field_claim_keeps_intro_when_it_is_the_ring_target(self):
        current = FakeChar(0, "current", cycle_full=True)
        support = FakeChar(
            1,
            "support",
            claims=[lw_preemptive_field_claim("confirmed buff resource")],
        )
        other = FakeChar(2, "other")
        planner = self._planner([current, support, other])
        planner.task.reaction_target = support

        decision = planner.decide_switch(current)

        self.assertEqual(decision.target, support)
        self.assertTrue(decision.has_intro)

    def test_require_intro_skips_preemptive_target_outside_the_ring(self):
        current = FakeChar(0, "current", cycle_full=True)
        reaction = FakeChar(1, "reaction")
        support = FakeChar(
            2,
            "support",
            claims=[lw_preemptive_field_claim("confirmed buff resource")],
        )
        planner = self._planner([current, reaction, support])
        planner.task.reaction_target = reaction

        decision = planner.decide_switch(current, require_intro=True)

        self.assertEqual(decision.target, reaction)
        self.assertTrue(decision.has_intro)

    def test_strict_route_preempts_preemptive_field_claim(self):
        source = FakeChar(0, "source")
        route_target = FakeChar(1, "route_target", tags={ActionTag.SKILL_ACTION})
        support = FakeChar(
            2,
            "support",
            claims=[lw_preemptive_field_claim("confirmed buff resource")],
        )
        planner = self._planner([source, route_target, support])
        self._publish(
            planner,
            source,
            lambda context: context.request_route(
                [FollowupStep.for_action(route_target, ActionSlot.SKILL, reason="required E")],
                reason="hard route",
            ),
        )

        decision = planner.decide_switch(source)

        self.assertEqual(decision.target, route_target)
        self.assertEqual(decision.priority, 999999)

    def test_normal_field_claim_does_not_preempt_automatic_element_reaction(self):
        current = FakeChar(0, "current", cycle_full=True)
        reaction = FakeChar(1, "reaction")
        claimed = FakeChar(2, "claimed", claims=[FieldClaim.critical("ordinary claim")])
        planner = self._planner([current, reaction, claimed])
        planner.task.reaction_target = reaction

        decision = planner.decide_switch(current)

        self.assertEqual(decision.target, reaction)
        self.assertEqual(decision.reason, "element reaction")

    def test_combat_start_uses_preemptive_claim_without_explicit_start_target(self):
        current = FakeChar(0, "current")
        support = FakeChar(
            1,
            "support",
            claims=[lw_preemptive_field_claim("opening buff ready")],
        )
        planner = self._planner([current, support])

        decision = planner.decide_combat_start_char(current)

        self.assertEqual(decision.target, support)
        self.assertIn("preemptive field claim", decision.reason)

    def test_combat_start_keeps_current_support_with_another_support_claim(self):
        current = FakeChar(0, "current support", field_preference=FieldPreference.SUPPORT)
        other_support = FakeChar(
            1,
            "other support",
            field_preference=FieldPreference.SUPPORT,
            claims=[lw_preemptive_field_claim("opening buff ready")],
        )
        planner = self._planner([current, other_support])

        decision = planner.decide_combat_start_char(current)

        self.assertEqual(decision.target, current)
        self.assertEqual(decision.reason, "no combat start target")

    def test_explicit_combat_start_priority_preempts_opening_support_claim(self):
        current = FakeChar(0, "current")
        explicit = FakeChar(1, "explicit", combat_start_priority=100)
        support = FakeChar(
            2,
            "support",
            claims=[lw_preemptive_field_claim("opening buff ready")],
        )
        planner = self._planner([current, explicit, support])

        decision = planner.decide_combat_start_char(current)

        self.assertEqual(decision.target, explicit)
        self.assertEqual(decision.reason, "combat start priority")

    def test_opening_support_does_not_store_return_to_previous_char(self):
        ready = {"support": True}
        previous = FakeChar(0, "previous")
        support = FakeChar(
            1,
            "support",
            claims=lambda _: (
                [lw_preemptive_field_claim("opening buff ready")] if ready["support"] else []
            ),
        )
        next_best = FakeChar(2, "next_best", tags={ActionTag.ULTIMATE_ACTION})
        planner = self._planner([previous, support, next_best])

        opening = planner.decide_combat_start_char(previous)
        self.assertEqual(opening.target, support)

        ready["support"] = False
        following = planner.decide_switch(support)

        self.assertEqual(following.target, next_best)
        self.assertNotEqual(following.target, previous)

    def test_expected_entry_can_run_before_intro_and_replay_into_entry_flow(self):
        calls = []
        ultimate = self._action(
            "fadia_ultimate",
            {ActionTag.ULTIMATE_ACTION},
            ActionSlot.ULTIMATE,
            calls,
        )
        skill = self._action(
            "fadia_skill",
            {ActionTag.SKILL_ACTION},
            ActionSlot.SKILL,
            calls,
        )

        def entry():
            if (yield ultimate):
                yield skill

        char = FakeChar(0, "fadia", plan_items=lambda _: CombatPlan([ultimate, skill], entry=entry))
        planner = self._planner([char])
        planner.state.set_pending_entry_expectation(char, ExpectedEntry(slot=ActionSlot.ULTIMATE))

        pre_entry = planner.perform_entry_lead_action(char)
        result = planner.perform_current_char(char)

        self.assertEqual(pre_entry.name, "fadia_ultimate")
        self.assertEqual(calls, ["fadia_ultimate", "fadia_skill"])
        self.assertEqual(result.name, "fadia_skill")

    def test_entry_lead_action_preserves_skill_then_ultimate_order(self):
        calls = []
        setup_calls = []
        skill = self._action(
            "iroi_skill",
            {ActionTag.SKILL_ACTION},
            ActionSlot.SKILL,
            calls,
        )
        ultimate = self._action(
            "iroi_ultimate",
            {ActionTag.ULTIMATE_ACTION},
            ActionSlot.ULTIMATE,
            calls,
        )

        def entry():
            setup_calls.append("entry_started")
            skill_result = yield skill
            if skill_result:
                yield ultimate

        char = FakeChar(0, "iroi", plan_items=lambda _: CombatPlan([skill, ultimate], entry=entry))
        planner = self._planner([char])

        lead_result = planner.perform_entry_lead_action(char)
        result = planner.perform_current_char(char)

        self.assertEqual(lead_result.name, "iroi_skill")
        self.assertEqual(result.name, "iroi_ultimate")
        self.assertEqual(calls, ["iroi_skill", "iroi_ultimate"])
        self.assertEqual(setup_calls, ["entry_started"])

    def test_entry_lead_action_preserves_ultimate_then_skill_order(self):
        calls = []
        ultimate = self._action(
            "support_ultimate",
            {ActionTag.ULTIMATE_ACTION},
            ActionSlot.ULTIMATE,
            calls,
        )
        skill = self._action(
            "support_skill",
            {ActionTag.SKILL_ACTION},
            ActionSlot.SKILL,
            calls,
        )
        char = FakeChar(
            0,
            "support",
            plan_items=lambda _: CombatPlan([ultimate, skill]),
        )
        planner = self._planner([char])

        lead_result = planner.perform_entry_lead_action(char)
        result = planner.perform_current_char(char)

        self.assertEqual(lead_result.name, "support_ultimate")
        self.assertEqual(result.name, "support_skill")
        self.assertEqual(calls, ["support_ultimate", "support_skill"])

    def test_entry_lead_action_keeps_explicit_expected_entry_authoritative(self):
        calls = []
        skill = self._action(
            "skill_first",
            {ActionTag.SKILL_ACTION},
            ActionSlot.SKILL,
            calls,
        )
        ultimate = self._action(
            "forced_ultimate",
            {ActionTag.ULTIMATE_ACTION},
            ActionSlot.ULTIMATE,
            calls,
        )
        char = FakeChar(0, "forced", plan_items=lambda _: CombatPlan([skill, ultimate]))
        planner = self._planner([char])
        planner.state.set_pending_entry_expectation(char, ExpectedEntry(slot=ActionSlot.ULTIMATE))

        lead_result = planner.perform_entry_lead_action(char)
        planner.perform_current_char(char)

        self.assertEqual(lead_result.name, "forced_ultimate")
        self.assertEqual(calls, ["forced_ultimate", "skill_first"])

    def test_entry_lead_action_skips_unavailable_skill_before_ready_ultimate(self):
        calls = []
        skill = self._action(
            "unavailable_skill",
            {ActionTag.SKILL_ACTION},
            ActionSlot.SKILL,
            calls,
            can_execute=lambda _: False,
        )
        ultimate = self._action(
            "ready_ultimate",
            {ActionTag.ULTIMATE_ACTION},
            ActionSlot.ULTIMATE,
            calls,
        )
        char = FakeChar(0, "fallback", plan_items=lambda _: CombatPlan([skill, ultimate]))
        planner = self._planner([char])

        lead_result = planner.perform_entry_lead_action(char)
        planner.perform_current_char(char)

        self.assertEqual(lead_result.name, "ready_ultimate")
        self.assertEqual(calls, ["ready_ultimate"])

    def test_entry_lead_action_stops_before_non_ability_followup(self):
        calls = []
        ultimate = self._action(
            "unavailable_ultimate",
            {ActionTag.ULTIMATE_ACTION},
            ActionSlot.ULTIMATE,
            calls,
            can_execute=lambda _: False,
        )
        axis = self._action(
            "coordinated_axis",
            {ActionTag.LEGACY_COMBO},
            ActionSlot.LEGACY_COMBO,
            calls,
        )
        char = FakeChar(0, "zankou", plan_items=lambda _: CombatPlan([ultimate, axis]))
        planner = self._planner([char])

        planner.perform_entry_lead_action(char)

        self.assertEqual(calls, [])

        result = planner.perform_current_char(char)

        self.assertEqual(result.name, "coordinated_axis")
        self.assertEqual(calls, ["coordinated_axis"])

    def test_strict_route_can_complete_after_switching_to_its_target(self):
        source = FakeChar(0, "source")
        target = FakeChar(1, "target")
        planner = self._planner([source, target])
        self._publish(
            planner,
            source,
            lambda context: context.request_route(
                [FollowupStep.for_switch(target, reason="fixed target", wait_for_turn=False)],
                reason="fixed switch route",
            ),
        )

        decision = planner.decide_switch(source)

        self.assertEqual(decision.target, target)
        self.assertIsNone(decision.expected_entry)
        planner.record_switch(target)
        self.assertIsNone(planner.state.locked_route)


if __name__ == "__main__":
    unittest.main()
