"""[lw] Iroi support template: her E as the team buff, her Q for the long shooting.

Her E heals, which starts everything she gives the team for 20s: attack +234 (20% of her base),
5% of the defense ignored, and 15% damage from her arc. Zankou's double ultimate went from 940k
to 1140k with it (battle reports 260 and 261, 2026-12-28). RU casts it whenever it is ready:
after that ultimate, and again after 12s although the buff lasts 20.

Her Q opens the dream; holding attack in it plays Daydream (5 hits) and then, still held, Lucid
Dream: 35 shots that go on off field for 6s, 0.77 ultimate energy each to her, about six tenths
of that to every teammate, and 6.5 of the boss' 50 break points in all. The user wants her for
that energy. RU lets go 0.7s after the Q, which gave the shots in 2 fights of 10; held 1.2s to
1.5s they came 5 times out of 5, with 16 reverie as with 32 (tests of 2026-12-28).

With Zankou, Blackbird and Daffodill (simulated 9% faster, live 10% more damage after 20s and
25s, two fights each): E in the opening between Daffodill's turn and Blackbird's Dark Star,
then again only when the buff runs out, now with her Q: in the opening everybody is full and
the energy is lost (simulated 3% slower). Right before Zankou's ultimate is too late: the second
it takes pushed that ultimate out of the Dark Star twice out of twice.
"""

from src.char.Iroi import Iroi
from src.char.Support import Support
from src.combat.planner import Planner
from src.lw import game_clock
from src.lw.combat_test_policy import LWCombatTestPolicyMixin
from src.lw.own_health import low_health
from src.lw.zankou_iroi_team import iroi_claims


def team_iroi(char) -> "IroiSupport | None":
    for mate in getattr(getattr(char, "task", None), "chars", None) or ():
        if isinstance(mate, IroiSupport) and not getattr(mate, "is_dead", False):
            return mate
    return None


class IroiSupport(LWCombatTestPolicyMixin, Iroi):
    en_name = "Iroi Support"
    cn_name = "伊洛伊辅助"

    BUFF = 20.0
    SKILL_COOLDOWN = 12.0
    LW_ULTIMATE_STOP = game_clock.IROI_STOP
    RENEW_FROM = 1.0  # seconds of the buff left
    SKILL_TO_ULTIMATE = 0.8
    SHOOTING_HOLD = 1.5  # after the Q is seen over
    # The shots go on for 5.7s. Her E ended them after 20 of 35; without it all 35 came in each
    # of 10 fights (2026-12-29).
    SHOOTING_REST = 5.0  # after the hold

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._session = None
        self._buff_at = None
        self._shooting_at = None

    # What this combat has seen

    def _sync_session(self) -> None:
        session = getattr(self.task, "combat_session", None)
        if session is not self._session:
            self._session, self._buff_at, self._shooting_at = session, None, None

    def buff_left(self) -> float:
        self._sync_session()
        if self._buff_at is None:
            return 0.0
        return self.BUFF - self.task.lw_game_seconds_since(self._buff_at)

    def shooting(self) -> bool:
        """Her shots are still on their way; her E would end them."""

        self._sync_session()
        return (
            self._shooting_at is not None
            and self.time_elapsed_accounting_for_freeze(self._shooting_at) < self.SHOOTING_REST
        )

    def buffs_zankou(self):
        """Zankou of the team whose rotation places her E, or None."""

        from src.lw.blackbird_sub_dps import team_blackbird
        from src.lw.daffodill_sub_dps import DaffodillSubDps

        blackbird = team_blackbird(self)
        if blackbird is None or getattr(blackbird, "is_dead", False):
            return None
        if not isinstance(blackbird.team_purple(), DaffodillSubDps):
            return None
        return blackbird.team_zankou()

    # Planner

    def lw_can_switch_in(self) -> bool:
        if getattr(self, "is_current_char", False):
            return True
        zankou = self.buffs_zankou()
        if zankou is None:
            return True
        if getattr(zankou, "is_current_char", False) and zankou.is_cycle_full():
            return False  # his ring stores the flame with Daffodill, with her it is spent
        return self.buff_left() < self.RENEW_FROM

    def combat_plan(self):
        plan = self.plan()
        if self.lw_skills_disabled_for_test():
            return plan
        self.register_skill(plan, add_tags=Planner.ActionTag.TEAM_BUFF)
        self.register_ultimate(plan)
        plan.claims = [*plan.claims, *iroi_claims(self)]
        plan.entry = self.perform_entry
        return plan

    def perform_entry(self):
        if self.click_skill() and self.ultimate_available():
            self.sleep(self.SKILL_TO_ULTIMATE)
        self.click_ultimate()

    def perform_opening_skill(self) -> bool:
        """Her E alone in the scripted opening: her Q would only delay the Dark Star."""

        return not self.lw_skills_disabled_for_test() and bool(self.click_skill())

    # Inputs

    def skill_available(self, *args, **kwargs):
        return not self.shooting() and super().skill_available(*args, **kwargs)

    def click_skill(self, *args, **kwargs):
        cast = super().click_skill(*args, **kwargs)
        if cast:
            self._sync_session()
            self._buff_at = self.last_skill_time
        return cast

    def click_ultimate(self, send_click=True, wait_if_no_cd=0):
        try:
            cast = Support.click_ultimate(
                self, send_click=send_click, wait_if_no_cd=wait_if_no_cd
            )
            if cast:
                held = self._hold_for_shooting()
                self._sync_session()
                self._shooting_at = self.now() if held else None
                self.logger.info(f"iroi Q held for the shooting: {held}")
            return cast
        finally:
            if self._mouse_pressed:
                self.task.mouse_up()
            self._mouse_pressed = False

    def lw_sound_dodge_block_reason(self):
        """No automatic dodge while the button is held for the shooting, unless she is low.

        Tests of 2026-12-28: a dodge ended the hold for good, pressing again fired nothing 5
        times out of 5. Her riposte first and the button after it brought the shots once, 3s
        later, for a riposte of 11k. A hit does not break the hold (4 times out of 4), takes
        5k of her 24k, and her dream heals meanwhile.
        """

        if self._mouse_pressed and not low_health(self.task.frame):
            return "iroi holds for her shooting"
        return None

    def _hold_for_shooting(self) -> bool:
        """Keep the button down until the shots are on their way; False once a dodge ended it."""

        dodged = self.task.last_dodge_time()
        until = self.now() + self.SHOOTING_HOLD
        while self.now() < until:
            self.sleep(0.03)
            if self.task.last_dodge_time() != dodged:
                return False
        return True
