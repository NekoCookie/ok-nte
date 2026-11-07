"""[lw] Daffodill sub-DPS template: the purple partner of the Blackbird team without Requiem.

Daffodill is not a main DPS (user 2026-11-07): her ultimate goes as soon as it is ready
and she leaves once her actions are done. In a Blackbird sub-DPS team she takes Requiem's
place in the switch routing only (Zankou's Scorch for stored flame, Blackbird's Dark Star,
passing the round setup on); Requiem's own skill rules do not apply to her.

Her arc skill (R) is cast whenever its icon reads ready. The icon has three looks: locked
(grey with purple chains), ready (bright white) and, after a cast, active (purple light in
the middle).
"""

from dataclasses import replace

import cv2
import numpy as np

from src.char.Daffodill import Daffodill
from src.combat.planner import ActionSlot, ActionTag
from src.lw.blackbird_sub_dps import (
    dark_star_relay,
    perform_dark_star_relay,
    round_allows_switch_in,
)
from src.lw.combat_test_policy import LWCombatTestPolicyMixin

ARC_LOCKED = "locked"
ARC_READY = "ready"
ARC_ACTIVE = "active"


class DaffodillSubDps(LWCombatTestPolicyMixin, Daffodill):
    """RU Daffodill with Requiem's routing role in a Blackbird team and a checked R."""

    en_name = "Daffodill Sub DPS"
    cn_name = "达芙蒂尔副C"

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
    ARC_MAX_INPUTS = 3
    ARC_CONFIRM_POLLS = 3
    ARC_CONFIRM_INTERVAL = 0.1

    _arc_templates = None
    _arc_templates_loaded = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # R is cast only after its icon reads ready, not by RU's blind press on every entry.
        self.planner_handles_arc = True

    def describe_role(self):
        # Not a main DPS: no field-time fallback keeps her on field after her actions.
        return replace(super().describe_role(), max_field_time=0)

    def combat_plan(self, context):
        def skills_allowed(_):
            return not self.lw_skills_disabled_for_test()

        ultimate = self.click_ultimate_action(can_execute=skills_allowed)
        skill = self.click_skill_action(can_execute=skills_allowed)
        relay = self.planner_action(
            tags={ActionTag.LEGACY_COMBO},
            slot=ActionSlot.LEGACY_COMBO,
            execute=self._execute_dark_star_relay,
            name=f"{self}_dark_star_relay",
            reason="daffodill relays the dark star round",
            priority_ready=lambda _: False,
        )
        claims = self.set_claims()

        def entry():
            if dark_star_relay(self):
                # Blackbird team round setup: pass it on without field time, as Requiem does.
                yield relay
                return
            self.trigger_ready_arc()
            if self.lw_skills_disabled_for_test():
                return
            if (yield ultimate):
                self._perform_burst(context, skill)
                return
            yield skill

        return self.plan(ultimate, skill, claims=claims, entry=entry)

    def _execute_dark_star_relay(self, context=None):
        self.trigger_ready_arc()
        return perform_dark_star_relay(self)

    def lw_can_switch_in(self):
        return round_allows_switch_in(self)

    def wait_intro(self, time_out=-1, click=True):
        """A relay entry keeps the ring reaction but skips the intro normal attacks."""

        if self.has_intro and dark_star_relay(self):
            duration = self.intro_motion_freeze_duration() if time_out < 0 else time_out
            self.logger.info(f"daffodill relay waits intro {duration:.2f}s without attacks")
            self.sleep(duration)
            return
        super().wait_intro(time_out=time_out, click=click)

    def wait_switch_cd(self):
        """The game only blocks switching back to the char just left; a relay leaves now."""

        if dark_star_relay(self):
            return
        super().wait_switch_cd()

    # R (arc skill)

    def trigger_ready_arc(self) -> bool:
        """Cast R when its icon reads ready; True once the icon turned active (or locked).

        Inputs are bounded: an icon that stays ready is pressed again up to
        ``ARC_MAX_INPUTS`` times, an unreadable icon after a press stops the retries.
        """

        if not self._arc_input_allowed():
            return False
        self.task.next_frame()
        if self.arc_state() != ARC_READY:
            return False
        state = ARC_READY
        for attempt in range(1, self.ARC_MAX_INPUTS + 1):
            self.send_arc_key()
            for _ in range(self.ARC_CONFIRM_POLLS):
                self.sleep(self.ARC_CONFIRM_INTERVAL)
                self.task.next_frame()
                state = self.arc_state()
                if state in (ARC_ACTIVE, ARC_LOCKED):
                    self.logger.info(f"daffodill arc cast (press {attempt}, icon {state})")
                    return True
            if state != ARC_READY or not self._arc_input_allowed():
                break
        self.logger.info(f"daffodill arc not confirmed after {attempt} presses (icon {state})")
        return False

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
