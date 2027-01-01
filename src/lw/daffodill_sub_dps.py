"""[lw] Daffodill sub-DPS template: the purple partner of the Blackbird team without Requiem.

Daffodill is not a main DPS (user 2026-11-07): her ultimate goes as soon as it is ready
and she leaves once her actions are done. In a Blackbird sub-DPS team she takes Requiem's
place in the switch routing only (Zankou's Scorch for stored flame, Blackbird's Dark Star,
passing the ultimate setup on); Requiem's own skill rules do not apply to her.

Her arc skill (R) is a weapon skill independent of Q and E: it is pressed whenever its icon
reads ready, between her other inputs. The icon has three looks: locked (grey with purple
chains), ready (bright white) and, after a cast, active (purple light in the middle).
"""

from dataclasses import replace

import cv2
import numpy as np

from src.char.Daffodill import Daffodill
from src.combat.planner import ActionSlot, ActionTag, FieldClaim
from src.lw import game_clock
from src.lw.blackbird_sub_dps import (
    setup_relay,
    perform_setup_relay,
    setup_allows_switch_in,
    team_blackbird,
)
from src.lw.combat_test_policy import LWCombatTestPolicyMixin
from src.lw.ultimate_energy import PURPLE_RING, ultimate_energy

ARC_LOCKED = "locked"
ARC_READY = "ready"
ARC_ACTIVE = "active"


class DaffodillSubDps(LWCombatTestPolicyMixin, Daffodill):
    """RU Daffodill with Requiem's routing role in a Blackbird team and a checked R."""

    en_name = "Daffodill Sub DPS"
    cn_name = "达芙蒂尔副C"
    SKILL_COOLDOWN = 16.0
    LW_ULTIMATE_STOP = game_clock.DAFFODILL_STOP

    ARC_TEMPLATE_PATHS = {
        ARC_LOCKED: "assets/images/daffodill_arc_locked.png",
        ARC_READY: "assets/images/daffodill_arc_ready.png",
        ARC_ACTIVE: "assets/images/daffodill_arc_active.png",
    }
    ARC_TEMPLATE_HEIGHT = 1080  # templates are cut at this screen height
    # The R icon with some room around it; the templates are its inner part, so a small
    # HUD offset still matches.
    ARC_SEARCH_BOX = (0.773, 0.842, 0.837, 0.956)
    ARC_MIN_CONF = 0.6  # best state below this: icon not read (covered, HUD hidden)
    ARC_MARGIN = 0.15  # best state must beat the next one by this, otherwise unclear
    # R is a weapon skill, independent of Q and E (user 2026-11-07): it is pressed between
    # them without waiting for its icon. The first press can be eaten like RU's skill input
    # (input mode switch), so a still-ready icon gets another press after the interval.
    ARC_MAX_INPUTS = 4  # per entry
    ARC_RETRY_INTERVAL = 0.25
    ARC_FINISH_LIMIT = 0.6  # end of the entry: how long a still-ready R keeps her on field
    ARC_POLL_INTERVAL = 0.05
    BREAK_CLAIM_PAUSE = 3.0  # her Q did not go out: no strict claim right away again
    # Her normals bring about 4 of the 120 energy a second (battle report 06:40:01): from this
    # share on the stay below fills her Q, or nearly so.
    CHARGE_FROM = 0.95
    CHARGE_LIMIT = 1.3

    _arc_templates = None
    _arc_templates_loaded = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # R is cast only after its icon reads ready, not by RU's blind press on every entry.
        self.planner_handles_arc = True
        self._arc_entry_start()

    def describe_role(self):
        # Not a main DPS: no field-time fallback keeps her on field after her actions.
        return replace(super().describe_role(), max_field_time=0)

    def lw_zankou_ultimate_claims(self):
        """RU's Daffodill claim: come in when her Q is ready and Zankou is on the team.

        User 2026-12-26: her Q belongs right before a break. It marks the boss for 45s, and
        a break in that time takes an extra hit of hers. Nearly broken it goes before Zankou's
        ultimate, which it does not support otherwise; a refilling bar keeps it.
        """

        if not self.ultimate_available() or not self.break_mark_useful():
            return []
        if self.ultimate_breaks_boss():
            return [FieldClaim.strict(reason="Daffodill ultimate before the boss breaks")]
        if self._zankou_ultimate_next():
            return []
        from src.char.Zankou import Zankou

        if self.get_teammate_by_class(Zankou)[0] is None:
            return []
        return [FieldClaim.high(reason="Daffodill ultimate ready with Zankou teammate")]

    def ultimate_available(self, check_color=True):
        ready = super().ultimate_available(check_color=check_color)
        if ready and self.is_current_char and self.task.lw_cooled_without_energy(self.index):
            return False
        return ready

    def _zankou_ultimate_next(self) -> bool:
        from src.lw.zankou_iroi_team import iroi_team

        team = iroi_team(self)
        if team is not None:
            return team.ultimate_ready_on_arrival()
        blackbird = team_blackbird(self)
        return blackbird is not None and blackbird.zankou_ultimate_next()

    def _blackbird_opening_running(self) -> bool:
        """Blackbird's opening places her Q itself. Nothing else about a break depends on the
        team (user 2027-01-02): it is her own mark that the break pays out."""

        blackbird = team_blackbird(self)
        return blackbird is not None and not blackbird.opening_turn_complete

    def break_mark_useful(self) -> bool:
        useful = getattr(self.task, "lw_break_mark_useful", None)
        return self._blackbird_opening_running() or not callable(useful) or useful()

    def charge_for_break(self) -> bool:
        """Stay on normals while her Q lacks a last bit and the boss heads for a break.

        Live 06:40:41 she left at 117 of 120 and the boss broke 13s later without her mark.
        Zankou's ready ultimate goes first unless the boss is nearly broken: then her Q ranks
        above it (user 2026-12-26). True once her Q is ready.
        """

        heads_for_break = getattr(self.task, "lw_boss_heads_for_break", None)
        if (
            self._blackbird_opening_running()
            or not callable(heads_for_break)
            or not heads_for_break()
            or self.lw_ultimate_held()
        ):
            return False
        if self.ultimate_available():
            return True  # her E filled it
        nearly_broken = self.task.lw_boss_nearly_broken()
        energy = ultimate_energy(self.task.frame, PURPLE_RING)
        shown = "unclear" if energy is None else f"{energy:.0%}"
        self.logger.info(f"daffodill ultimate energy {shown}, boss nearly broken: {nearly_broken}")
        if energy is None or energy < self.CHARGE_FROM or self.has_cd("ultimate"):
            return False
        if self._zankou_ultimate_next() and not nearly_broken:
            return False
        start = self.now()
        while self.now() - start < self.CHARGE_LIMIT and heads_for_break():
            self.continues_normal_attack(0.1)
            if self.ultimate_available():
                self.logger.info(f"daffodill charged her ultimate in {self.now() - start:.2f}s")
                return True
        self.logger.info("daffodill leaves without her ultimate: not charged in time")
        return False

    def ultimate_breaks_boss(self) -> bool:
        nearly_broken = getattr(self.task, "lw_boss_nearly_broken", None)
        return (
            not self._blackbird_opening_running()
            and callable(nearly_broken)
            and self.now() >= getattr(self, "_break_paused_until", 0.0)
            and not self.lw_skills_disabled_for_test()
            and nearly_broken()
            and bool(self.ultimate_available())
        )

    def combat_plan(self):
        def skills_allowed(_):
            return not self.lw_skills_disabled_for_test()

        ultimate = self.click_ultimate_action(
            can_execute=lambda ctx: skills_allowed(ctx) and self.break_mark_useful()
        )
        skill = self.click_skill_action(can_execute=skills_allowed)
        relay = self.planner_action(
            tags={ActionTag.LEGACY_COMBO},
            slot=ActionSlot.LEGACY_COMBO,
            execute=self._execute_setup_relay,
            name=f"{self}_setup_relay",
            reason="daffodill passes the ultimate setup on",
            priority_ready=lambda _: False,
        )
        claims = self.lw_zankou_ultimate_claims()

        def entry():
            self._arc_entry_start()
            breaks_boss = self.ultimate_breaks_boss()
            if breaks_boss:
                if (blackbird := team_blackbird(self)) is not None:
                    blackbird.drop_a4_for_break()
            elif setup_relay(self):
                # Blackbird team ultimate setup: pass it on without field time, as Requiem does.
                yield relay
                return
            # On field she casts what is ready, also on the way to Zankou's ultimate: another
            # visit for it costs more (user 2026-12-26).
            self.arc_tick()
            if not self.lw_skills_disabled_for_test():
                # User 2026-11-07: Q then E right away, no normal attacks in between (RU
                # attacks for 1.5s after Q and tries E once meanwhile).
                used = yield ultimate
                if used:
                    self.arc_tick()
                yield skill
                if not used and self.charge_for_break():
                    used = yield ultimate
                if breaks_boss and not used:
                    self._break_paused_until = self.now() + self.BREAK_CLAIM_PAUSE
            self.arc_finish()

        return self.plan(ultimate, skill, claims=claims, entry=entry)

    def perform_opening_turn(self) -> None:
        """User 2026-11-07: Zankou's gold E opening rings into her for Q, E and R first."""

        self._arc_entry_start()
        self.arc_tick()
        if not self.lw_skills_disabled_for_test():
            if self.ultimate_available() and self.click_ultimate():
                self.arc_tick()
            if self.skill_available():
                self.click_skill()
        self.arc_finish()

    def _execute_setup_relay(self, context=None):
        self.arc_finish()
        return perform_setup_relay(self)

    def lw_can_switch_in(self):
        return setup_allows_switch_in(self)

    def wait_intro(self, time_out=-1, click=True):
        """A relay entry keeps the ring reaction but skips the intro normal attacks."""

        if self.has_intro and setup_relay(self):
            duration = self.intro_motion_freeze_duration() if time_out < 0 else time_out
            self.logger.info(f"daffodill relay waits intro {duration:.2f}s without attacks")
            self.sleep(duration)
            return
        super().wait_intro(time_out=time_out, click=click)

    def wait_switch_cd(self):
        """The game only blocks switching back to the char just left; a relay leaves now."""

        if setup_relay(self):
            return
        super().wait_switch_cd()

    # R (arc skill)

    def _arc_entry_start(self) -> None:
        self._arc_presses = 0
        self._arc_pressed_at = float("-inf")
        self._arc_cast_logged = False

    def arc_tick(self) -> str | None:
        """Read R once and press it if ready and the retry interval passed; never waits."""

        if not self._arc_input_allowed():
            return None
        self.task.next_frame()
        state = self.arc_state()
        presses = self._arc_presses
        if state == ARC_READY:
            if (
                presses < self.ARC_MAX_INPUTS
                and self.now() - self._arc_pressed_at >= self.ARC_RETRY_INTERVAL
            ):
                self.send_arc_key()
                self._arc_presses = presses + 1
                self._arc_pressed_at = self.now()
        elif presses and state in (ARC_ACTIVE, ARC_LOCKED) and not self._arc_cast_logged:
            self._arc_cast_logged = True
            self.logger.info(f"daffodill arc cast (press {presses}, icon {state})")
        return state

    def arc_finish(self) -> None:
        """End of the entry: a still-ready R keeps getting pressed for a moment (bounded)."""

        deadline = self.now() + self.ARC_FINISH_LIMIT
        state = self.arc_tick()
        while state == ARC_READY and self.now() < deadline:
            self.sleep(self.ARC_POLL_INTERVAL)
            state = self.arc_tick()
        if state == ARC_READY and self._arc_presses:
            confs = self.arc_confs() or {}
            scores = ", ".join(f"{name} {conf:.2f}" for name, conf in confs.items())
            self.logger.info(
                f"daffodill arc still ready after {self._arc_presses} presses ({scores})"
            )

    def _arc_input_allowed(self) -> bool:
        task = self.task
        return (
            self.is_current_char
            and not getattr(self, "is_dead", False)
            and not task.in_animation
            and task.is_in_team()
        )

    def arc_state(self) -> str | None:
        """The R icon's look in the current frame, or None when it cannot be told."""

        confs = self.arc_confs()
        if not confs:
            return None
        ranked = sorted(confs.items(), key=lambda item: item[1], reverse=True)
        (best, best_conf), (_, second_conf) = ranked[0], ranked[1]
        if best_conf < self.ARC_MIN_CONF or best_conf - second_conf < self.ARC_MARGIN:
            return None
        return best

    def arc_confs(self) -> dict[str, float] | None:
        templates = self._load_arc_templates()
        frame = getattr(self.task, "frame", None)
        if templates is None or frame is None:
            return None
        crop = self.task.box_of_screen(*self.ARC_SEARCH_BOX).crop_frame(frame)
        if crop is None or crop.size == 0:
            return None
        scale = self.ARC_TEMPLATE_HEIGHT / frame.shape[0]
        if scale != 1:
            crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        return {
            state: _match(crop, template)
            for state, template in templates.items()
            if crop.shape[0] >= template.shape[0] and crop.shape[1] >= template.shape[1]
        } or None

    @classmethod
    def _load_arc_templates(cls):
        if not cls._arc_templates_loaded:
            cls._arc_templates_loaded = True
            loaded = {state: cv2.imread(path) for state, path in cls.ARC_TEMPLATE_PATHS.items()}
            if all(template is not None for template in loaded.values()):
                cls._arc_templates = loaded
        return cls._arc_templates


def _match(crop, template) -> float:
    result = cv2.matchTemplate(
        crop.astype(np.float32), template.astype(np.float32), cv2.TM_CCOEFF_NORMED
    )
    return float(result.max())
