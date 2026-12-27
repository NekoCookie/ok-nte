"""[lw] CombatPlanner policy extensions kept outside the RU planner contract."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.lw.field_claim_ext import is_lw_preemptive_field_claim

if TYPE_CHECKING:
    from src.char.BaseChar import BaseChar
    from src.combat.planner.context import CombatContext
    from src.combat.planner.types import SwitchDecision


class CombatPlannerExtMixin:
    """LW switch policy using the stable RU CombatPlan and FieldClaim contracts."""

    def lw_can_switch_to(self, char: "BaseChar") -> bool:
        """Allow a character to defer planner re-entry during a local action window."""

        can_switch_in = getattr(char, "lw_can_switch_in", None)
        if not callable(can_switch_in):
            return True
        try:
            return bool(can_switch_in())
        except (AttributeError, RuntimeError, TypeError):
            return True

    def lw_gap_fill_plan(self, char: "BaseChar"):
        """The short stay of whoever fills a mate's gap, None for the character's own plan."""

        from src.lw.gap_fill import gap_fill_plan

        return gap_fill_plan(char)

    def lw_ignores_switch_cooldown(self, current_char, target) -> bool:
        """A finished overlap turn exempts enabled partners from the planner cooldown."""

        from src.lw.coaxis import coaxis_handoff_pending, coordinated_axis_partners

        return coaxis_handoff_pending(current_char) and any(
            mate is target for mate in coordinated_axis_partners(current_char)
        )

    def lw_switch_target_has_intro(self, current_char, target, intro_available: bool) -> bool:
        """Return whether this target is the current element-ring entry target."""

        if not intro_available or target is None:
            return False
        find_target = getattr(self.task, "find_element_reaction_target", None)
        if not callable(find_target):
            return False
        try:
            return find_target(current_char) is target
        except (AttributeError, RuntimeError, TypeError):
            return False

    def lw_preemptive_field_claim_decision(
        self,
        current_char: "BaseChar",
        context: "CombatContext",
        has_intro: bool,
    ) -> "SwitchDecision | None":
        """Choose an LW resource claim that must run before automatic reactions."""

        from src.combat.planner.types import FIELD_CLAIM_SCORES, SwitchDecision

        candidates = []
        for char in self.state.chars:
            if char == current_char or not self._can_switch_to(char):
                continue
            claims = [
                claim
                for claim in self._claims_for(char)
                if claim.matches_char(char) and is_lw_preemptive_field_claim(claim)
            ]
            if not claims:
                continue
            claim = max(claims, key=lambda item: FIELD_CLAIM_SCORES.get(item.level, 0))
            candidates.append(
                (
                    FIELD_CLAIM_SCORES.get(claim.level, 0),
                    -getattr(char, "last_perform", 0),
                    -getattr(char, "index", 0),
                    char,
                    claim,
                )
            )

        if not candidates:
            return None
        _, _, _, target, claim = max(candidates, key=lambda item: item[:3])
        return SwitchDecision(
            target=target,
            reason=f"preemptive field claim: {claim.reason}",
            priority=999600,
            has_intro=has_intro,
            expected_entry=claim.expected_entry,
        )

    def lw_combat_start_preemptive_decision(
        self, current_char: "BaseChar | None", role_profile=None
    ) -> "SwitchDecision | None":
        """Allow confirmed LW support resources to prepare before regular combat starts."""

        if current_char is None:
            return None
        from src.combat.planner.types import Role

        if role_profile is None:
            role_profile = self._describe_role(current_char)
        if role_profile.role == Role.SUPPORT:
            return None
        return self.lw_preemptive_field_claim_decision(
            current_char,
            self.context_for(current_char),
            has_intro=False,
        )

    # [lw] 入场提前执行技能/大招 (安魂曲合轴配置"入场提前执行技能大招").
    def lw_clear_pre_entry_sessions(self) -> None:
        self._lw_pre_entry_sessions = {}
        self._lw_leave_before_action = []

    def lw_leave_before_action(self, handle) -> None:
        """Mark a ``return_to_source`` route whose target goes back before any action."""

        if handle is None:
            return
        marked = getattr(self, "_lw_leave_before_action", None)
        if marked is None:
            marked = self._lw_leave_before_action = []
        marked.append(handle)

    def lw_return_to_requester_before_action(self, current_char: "BaseChar") -> bool:
        """A marked, fulfilled ``return_to_source`` route sends its target straight back.

        RU before 212d7d86 did this for every such route; RU now lets the target act and
        only scores the requester higher afterwards, which stays the default. Blackbird's
        first Dark Star (user 2026-11-07) needs Requiem's ring entry only, then straight
        back for E -> Q1, so that route is marked with ``lw_leave_before_action``.
        """

        from src.combat.planner.requests import request_fulfilled

        marked = getattr(self, "_lw_leave_before_action", None)
        if not marked or self.state.locked_route is not None:
            return False
        return any(
            request.return_to_source
            and request_fulfilled(request)
            and current_char.index != request._source
            and any(request.handle is handle for handle in marked)
            for request in self.state.active_requests
        )

    def lw_take_pre_entry_session(self, char: "BaseChar"):
        """Return the entry session an early ability already used, so it is not repeated."""

        sessions = getattr(self, "_lw_pre_entry_sessions", None)
        if not sessions:
            return None
        return sessions.pop(char.index, None)

    def perform_entry_lead_action(self, current_char: "BaseChar"):
        """Run one E/Q action during the intro wait without changing the entry contract.

        A pending ``ExpectedEntry`` stays authoritative. Otherwise the character's declared
        E/Q actions are tried in plan order until one succeeds. The session is kept for the
        following ``perform_current_char()``: legacy generator entries receive the recorded
        result instead of executing that action again; registered-method entries simply find
        the ability on cooldown. Strict routes and blocked entries are left to the RU flow.
        """

        from src.combat.planner.types import ActionSlot

        if self.state.locked_route is not None or self._ordinary_entry_blocked(current_char):
            return None
        session = self._entry_session_for(current_char)
        result = None
        with self._entry_execution(session):
            expected = self._entry_expected_action(current_char)
            if expected is not None:
                candidates = [expected]
            else:
                ability_slots = {ActionSlot.SKILL, ActionSlot.ULTIMATE}
                candidates = [
                    action
                    for action in self._plan_snapshot_for(current_char).actions
                    if action.slot in ability_slots
                ]
            for action in candidates:
                if not self._action_allowed(current_char, action):
                    continue
                result = self._attempt_entry_action(session, action)
                if result.success or not self._should_continue_entry(current_char, result):
                    break
        if session.steps:
            if not hasattr(self, "_lw_pre_entry_sessions"):
                self.lw_clear_pre_entry_sessions()
            self._lw_pre_entry_sessions[current_char.index] = session
        return result
