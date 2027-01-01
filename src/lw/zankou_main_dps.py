"""[lw] Zankou main-DPS template backed by the current RU implementation."""

from dataclasses import replace

from src.char.BaseChar import _AvailableActionStatus
from src.char.Zankou import Zankou
from src.combat.planner import ActionSlot, ActionTag, FieldClaim, SwitchInGuard
from src.lw import game_clock
from src.lw.blackbird_sub_dps import (
    SetupStep,
    setup_relay,
    ult_setup_pending,
    perform_setup_relay,
    setup_allows_switch_in,
    team_setup_step,
)
from src.lw.coaxis import (
    clear_coaxis_handoff,
    coaxis_handoff_pending,
    coaxis_idle_allowed,
    coordinated_axis_partner,
)
from src.lw.combat_test_policy import LWCombatTestPolicyMixin
from src.lw.early_heavy import HOLD_AFTER_KEY, release_early_heavy
from src.lw.nitsa_main_dps import zankou_overlap_claims
from src.lw.requiem_zankou_axis import (
    GOLD_SKILL_COOLDOWN,
    TAIL_PLAYS_FOR,
    coordinated_axis_settings,
    heavy_tail_left,
    note_ring_entry,
    note_ultimate_over,
    perform_zankou_combat_axis,
)
from src.lw.zankou_iroi_team import iroi_team, zankou_claims, zankou_waits_for_flame
from src.utils import clock


class ZankouMainDps(LWCombatTestPolicyMixin, Zankou):
    """Expose RU Zankou as a separately selectable main-DPS template."""

    en_name = "Zankou Main DPS"
    cn_name = "残虹主C"
    SKILL_COOLDOWN = GOLD_SKILL_COOLDOWN
    # Program guard: after an entry where the round let his ultimate go but it did not
    # (portrait ready, HUD not), the claim below rests instead of pulling him back at once.
    ULTIMATE_CLAIM_PAUSE = 5.0
    # Every logged cutscene of his took 2.06-3.28s (more than 100 casts).
    ULTIMATE_CUTSCENE_MIN = 1.5
    ULTIMATE_CUTSCENE_START_LIMIT = 0.3

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        clear_coaxis_handoff(self)
        self._coaxis_heavy_held = False
        # Awakening 2: joining a Scorch stores flame for the next ultimate (+150%).
        self.lw_stored_flame = False
        self.lw_gold_skill_cast_at = -1.0  # clock.now() of the last confirmed gold E

    def describe_role(self):
        profile = super().describe_role()
        return profile if coaxis_idle_allowed(self) else replace(profile, max_field_time=0)

    def lw_on_element_reaction(self, other):
        """Record stored flame from a Scorch (curse + dark) this character joined."""

        if getattr(other, "element", None) == self.ElementType.PURPLE:
            if not self.lw_stored_flame:
                self.logger.info(f"zankou stored flame from scorch with {other}")
            self.lw_stored_flame = True
            # The ring swap broke Blackbird's queued string: no A5 return before his ultimate.
            from src.lw.blackbird_sub_dps import team_blackbird

            blackbird = team_blackbird(self)
            if blackbird is not None:
                blackbird.drop_a4_for_flame()
        elif getattr(other, "element", None) == self.ElementType.GREEN and iroi_team(self):
            self.logger.info(f"zankou stored flame with {other}")
            self.lw_stored_flame = True

    def lw_can_switch_in(self):
        return setup_allows_switch_in(self)

    def lw_export_combat_state(self) -> dict:
        return {
            "lw_stored_flame": self.lw_stored_flame,
            "lw_gold_skill_cast_at": getattr(self, "lw_gold_skill_cast_at", -1.0),
        }

    def lw_import_combat_state(self, state: dict) -> None:
        self.lw_stored_flame = bool(state.get("lw_stored_flame", self.lw_stored_flame))
        self.lw_gold_skill_cast_at = max(
            getattr(self, "lw_gold_skill_cast_at", -1.0),
            state.get("lw_gold_skill_cast_at", -1.0),
        )

    def _has_coordinated_axis_partner(self):
        return coordinated_axis_partner(
            self,
            None,
        ) is not None

    def intro_motion_freeze_duration(self) -> float:
        if self._has_coordinated_axis_partner():
            return coordinated_axis_settings(self).zankou_intro_wait_duration
        return super().intro_motion_freeze_duration()

    def add_intro_motion_freeze(self, start):
        """The entry stops the cooldowns as long as anyone's, however soon he attacks."""

        self.task.lw_add_freeze_duration(
            start, super().intro_motion_freeze_duration(), freeze_time=-100, cause="intro/entry"
        )

    def wait_intro(self, time_out=-1, click=True):
        """Keep Zankou's coordinated-axis entry silent until its heavy attack.

        The heavy goes down in the entry (user 2027-01-01: as early as everyone's Q and E)."""

        if self.has_intro and setup_relay(self):
            self.logger.info("zankou relay entry skips intro wait")
            return
        if not self._has_coordinated_axis_partner():
            return super().wait_intro(time_out=time_out, click=click)
        if not self.has_intro:
            return
        duration = self.intro_motion_freeze_duration() if time_out < 0 else time_out
        note_ring_entry(self)
        self.logger.info(f"zankou coordinated axis wait intro {duration:.2f}s without attack")
        self.sleep(duration)
        self.logger.info("zankou coordinated axis wait intro end")

    def switch_in_guard(self, from_char, has_intro):
        """A heavy pressed in his last tail is lost: the mate fights on until he can press it.

        User 2027-01-01: better than he standing idle. Someone whose string is queued leaves at
        once; he waits on field then."""

        if (
            has_intro
            or coaxis_handoff_pending(from_char)
            or heavy_tail_left(self) <= HOLD_AFTER_KEY
            or self.ultimate_available()
        ):
            return super().switch_in_guard(from_char, has_intro)
        return SwitchInGuard.delay_until_ready(
            lambda: heavy_tail_left(self) <= HOLD_AFTER_KEY,
            timeout=TAIL_PLAYS_FOR,
            reason="zankou's tail still plays",
            poll_interval=0.025,
        )

    def should_force_off_field(self):
        return bool(getattr(self, "_coaxis_switch_pending", False))

    def wait_switch_cd(self):
        """The game only blocks switching back to the char just left; a relay leaves now."""

        if (
            setup_relay(self)
            or getattr(self, "_coaxis_switch_pending", False)
            or self._opening_q1_goes_first()
        ):
            return
        super().wait_switch_cd()

    def switch_out(self):
        clear_coaxis_handoff(self)
        super().switch_out()

    def click_ultimate(self, *args, **kwargs):
        release_early_heavy(self, "ultimate goes first")
        cast = super().click_ultimate(*args, **kwargs)
        if cast:
            note_ultimate_over(self)
        return cast

    def switch_next_char(self, post_action=None, free_intro=False):
        release_early_heavy(self, "leaving without the heavy")
        super().switch_next_char(post_action=post_action, free_intro=free_intro)
        if self.is_current_char:
            clear_coaxis_handoff(self)

    def reset_state(self):
        super().reset_state()
        clear_coaxis_handoff(self)

    def on_combat_end(self, chars):
        super().on_combat_end(chars)
        clear_coaxis_handoff(self)

    def prepare_for_sound_dodge(self):
        """Release a coordinated-axis heavy input before dodge handling continues."""

        if not getattr(self, "_coaxis_heavy_held", False):
            return
        self.task.mouse_up()
        self._coaxis_heavy_held = False

    def _wait_ultimate_unfreeze(self, start, click=True):
        """Keep Q settlement silent so queued normals cannot contaminate the next heavy."""

        if self._has_coordinated_axis_partner():
            click = False
        return super()._wait_ultimate_unfreeze(start=start, click=click)

    def _finish_ultimate_action(self, result, send_click):
        """Treat a consumed Q whose animation was not observed as a cast.

        A combat re-check right after the Q input can block (boss HUD hidden by the
        cutscene triggers retargeting) for the whole animation. RU then sees the team
        HUD back with Q unavailable and reports "released", which skipped the awakened
        second Q. Q only becomes unavailable after the key was sent, so finish it
        through the normal cast settlement instead.

        That needs the time of a cutscene. Live 2026-12-26 04:25:42 Q read ready right after
        his switch-in and on cooldown 0.2s after the key: nothing was cast (battle report),
        yet he waited 3s for the awakened second Q with bare normals.
        """

        if result.status is _AvailableActionStatus.RELEASED and result.sent:
            if (
                clock.now() - result.action_time < self.ULTIMATE_CUTSCENE_MIN
                and not self._ultimate_cutscene_starts()
            ):
                self.logger.info("zankou ultimate was not ready after all; nothing was cast")
                return False
            self.logger.warning(
                "zankou ultimate consumed without an observed animation; treating as cast"
            )
            result = replace(
                result,
                status=_AvailableActionStatus.ANIMATION,
                animation_start=result.action_time or clock.now(),
            )
        return super()._finish_ultimate_action(result, send_click)

    def _ultimate_cutscene_starts(self) -> bool:
        timer = self.clock.timer(timeout=self.ULTIMATE_CUTSCENE_START_LIMIT)
        while self.task.is_in_team():
            if timer.expired():
                return False
            self.sleep(0.05, checks=self.SleepChecks.NONE)
            self.task.next_frame()
        return True

    def wait_second_ultimate(self):
        ready = super().wait_second_ultimate()
        self._second_ultimate_seen_at = clock.now() if ready else -1.0
        return ready

    def lw_ultimate_stop(self, measured: float) -> float:
        pressed_at = clock.now() - measured
        if abs(pressed_at - getattr(self, "_second_ultimate_seen_at", -99.0)) < 2.0:
            return game_clock.ZANKOU_SECOND_STOP
        if measured < game_clock.ZANKOU_LAST_SEEN_BY:
            return game_clock.ZANKOU_LAST_STOP
        return game_clock.ZANKOU_STOP

    def _wait_for_awakened_second_ultimate(self) -> bool:
        """RU Zankou's own second-Q wait (normal attacks meanwhile), so the two stay in step."""

        if self.wait_second_ultimate():
            self.logger.info("zankou awakened second ultimate available")
            return True
        self.logger.info("zankou awakened second ultimate unavailable; continuing axis")
        return False

    def combat_plan(self):
        # [lw] RU binds it for each planner cycle; None only in offline plan checks.
        context = self._combat_context
        partner = coordinated_axis_partner(
            self,
            context,
        )
        if partner is None:
            if self.lw_skills_disabled_for_test():
                return self._combat_test_normal_attack_plan()
            return super().combat_plan()

        # The first ultimate waits for Blackbird's Dark Star; the awakened second one
        # always follows the first.
        ultimate = self.click_ultimate_action(
            reason="zankou coordinated-axis ultimate",
            can_execute=lambda _: (
                not self.lw_skills_disabled_for_test()
                and not ult_setup_pending(self)
                and not zankou_waits_for_flame(self)
            ),
        )
        second_ultimate = replace(
            ultimate,
            can_execute=lambda _: (
                not self.lw_skills_disabled_for_test() and self.ultimate_available()
            ),
        )
        coaxis = self.planner_action(
            tags={ActionTag.LEGACY_COMBO, ActionTag.DAMAGE, ActionTag.FIELD_TIME},
            slot=ActionSlot.LEGACY_COMBO,
            execute=lambda axis_context: perform_zankou_combat_axis(
                self,
                axis_context,
                partner,
            ),
            name=f"{self}_coordinated_axis",
            reason="zankou coordinated axis field time",
            can_execute=lambda ctx: coordinated_axis_partner(self, ctx) is not None,
            priority_ready=lambda _: False,
        )

        relay = self.planner_action(
            tags={ActionTag.LEGACY_COMBO},
            slot=ActionSlot.LEGACY_COMBO,
            execute=lambda _: perform_setup_relay(self),
            name=f"{self}_setup_relay",
            reason="zankou passes the ultimate setup on",
            priority_ready=lambda _: False,
        )
        claims = []
        if not getattr(self, "is_current_char", False) and team_setup_step(self) is SetupStep.FLAME:
            if self.flame_is_for_ultimate():
                reason = "stored flame for zankou's ready ultimate"
                claims.append(FieldClaim.strict(source=self, reason=reason))
            else:
                claims.append(FieldClaim.high(source=self, reason="ultimate setup stored flame"))
        elif not getattr(self, "is_current_char", False) and self.ultimate_due_in_round():
            claims.append(FieldClaim.strict(source=self, reason="zankou ultimate due"))
        else:
            claims.extend(zankou_claims(self) or zankou_overlap_claims(self))

        def entry():
            if setup_relay(self) or self._opening_q1_goes_first():
                yield relay
                return
            if not self.lw_skills_disabled_for_test():
                ultimate_result = yield ultimate
                if ultimate_result:
                    self.lw_stored_flame = False
                    self.logger.info("zankou first ultimate complete; checking awakened second")
                    if self._wait_for_awakened_second_ultimate():
                        yield second_ultimate.repeat_for_entry()
                elif self._round_lets_ultimate_go():
                    self._ultimate_claim_paused_until = clock.now() + self.ULTIMATE_CLAIM_PAUSE
            yield coaxis

        return self.plan(ultimate, coaxis, claims=claims, entry=entry)

    def _round_lets_ultimate_go(self) -> bool:
        """A Blackbird team whose round does not hold his ultimate, and no A4 stand-in."""

        from src.lw import blackbird_coaxis
        from src.lw.blackbird_sub_dps import team_blackbird

        blackbird = team_blackbird(self)
        return (
            blackbird is not None
            and team_setup_step(self) is not SetupStep.INACTIVE
            and not self.lw_skills_disabled_for_test()
            and not ult_setup_pending(self)
            # Standing in for her queued A4 his ultimate is reserved: it would reset her string.
            and not blackbird_coaxis.a5_stint_pending(blackbird)
        )

    def ultimate_claim_paused(self) -> bool:
        return clock.now() < getattr(self, "_ultimate_claim_paused_until", 0.0)

    def flame_is_for_ultimate(self) -> bool:
        """His ultimate is ready and only waits for the flame: the way there has its rank."""

        from src.lw import blackbird_coaxis
        from src.lw.blackbird_sub_dps import team_blackbird

        blackbird = team_blackbird(self)
        return (
            blackbird is not None
            and not blackbird_coaxis.a5_stint_pending(blackbird)
            and blackbird.zankou_ultimate_next()
            and not blackbird.goes_before_zankou()
        )

    def ultimate_ready_in_round(self) -> bool:
        from src.lw.blackbird_sub_dps import team_blackbird

        return (
            not self.ultimate_claim_paused()
            and self._round_lets_ultimate_go()
            and bool(self.ultimate_available() or team_blackbird(self).zankou_ultimate_ready())
        )

    def ultimate_due_in_round(self) -> bool:
        """User 2026-11-07: a ready ultimate the round lets go is the next switch. It hits 8x
        Requiem's, so it beats ring reactions, Sakiri and Blackbird's Q1 (live 23:55:52: a
        ring switch to Daffodill took the slot inside a running Dark Star). In the opening
        her Q1 goes first; later see goes_before_zankou (user 2026-12-26)."""

        from src.lw.blackbird_sub_dps import team_blackbird

        return (
            self.ultimate_ready_in_round()
            and not self._opening_q1_goes_first()
            and not team_blackbird(self).goes_before_zankou()
        )

    def leaves_to_opening_q1(self) -> bool:
        return self._opening_q1_goes_first()

    def _opening_q1_goes_first(self) -> bool:
        from src.lw.blackbird_sub_dps import team_blackbird

        blackbird = team_blackbird(self)
        return blackbird is not None and blackbird.opening_q1_goes_first()

    def _combat_test_normal_attack_plan(self):
        normal_attack = self.planner_action(
            tags={ActionTag.LEGACY_COMBO, ActionTag.DAMAGE, ActionTag.FIELD_TIME},
            slot=ActionSlot.LEGACY_COMBO,
            execute=lambda _: self.continues_normal_attack(1.5),
            name=f"{self}_test_normal_attacks",
            reason="zankou combat test normal attacks",
            can_execute=lambda _: coaxis_idle_allowed(self),
            priority_ready=lambda _: False,
        )

        def entry():
            yield normal_attack

        return self.plan(normal_attack, entry=entry)
