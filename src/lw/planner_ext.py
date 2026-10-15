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
                for claim in self._claims_for(char, context)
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
        self, current_char: "BaseChar | None"
    ) -> "SwitchDecision | None":
        """Allow confirmed LW support resources to prepare before regular combat starts."""

        if current_char is None:
            return None
        from src.combat.planner.types import Role

        if current_char.describe_role().role == Role.SUPPORT:
            return None
        return self.lw_preemptive_field_claim_decision(
            current_char,
            self.context_for(current_char, {}),
            has_intro=False,
        )
