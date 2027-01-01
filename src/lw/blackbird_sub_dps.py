"""[lw] Blackbird sub-DPS template and the ultimate setup of its team.

The ultimate setup ("大招准备", user 2026-12-19; called the Dark Star round before) is
what happens once the leading main DPS ultimate is ready. Stored flame (and Sakiri's Q,
with Sakiri in the team) is required; Dark Star is extra and only opens first when it can
open right away. The name changed because Dark Star no longer leads it.

Team: Sakiri (buff), Blackbird (sub DPS), Requiem and Zankou (main DPS). Reactions follow
the element ring: Zankou/Sakiri -> Requiem trigger Scorch, Requiem <-> Blackbird trigger
Dark Star. Dark Star pays 20% of the damage recorded in its window. Without Requiem the
Daffodill template takes her place in the routing (``team_purple``), not in the ultimates.

Blackbird casts E whenever it is ready (Q1 -> Q2 -> E when her ultimate is up), and Sakiri
casts her Q as soon as it is ready. Only the main DPS ultimates wait. Zankou's (8x
Requiem's, user 2026-11-07) leads the round; Requiem's alone only waits for Sakiri's buff
(no flame, Dark Star is whatever happens to be on). Once Zankou's is ready:

1. FLAME: when Zankou will cast his ultimate without stored flame (awakening 2/4, +150%),
   Zankou joins a Scorch with Requiem first. The first round always takes it from
   Zankou's combat-entry cycle. Only Zankou's ultimate waits for it: the others keep
   their skills, ultimates and overlap (user 2026-12-19).
2. SAKIRI: when Sakiri's buff is off (read as it is now, no lead time), Sakiri comes in
   and casts Q; if Q is not ready yet she normal-attacks and casts E on field until it is.
3. Dark Star last, and only if it can open right away (user 2026-11-07: flame > Sakiri's
   buff > Dark Star): inside a window the ultimates go; OPEN when Blackbird's E can fill
   her ring or Requiem/Blackbird stands on field with a full ring; OPEN_WAIT only while her
   full ring waits for the heavy after a queued A4. Otherwise LATE: the ultimates go.
   The opening setup too (user 2026-12-19).

Requiem's skills and Zankou's gold E wait only for the first Dark Star of a combat
(Zankou's awakening 5 fires once). Waiting for Dark Star is capped by ROUND_SETUP; the
flame and Sakiri's Q only by a program guard (SETUP_GUARD).

The "黑羽副C打法" setting picks the opening (Sakiri first, or Zankou's gold E first) and
Blackbird's turn; the routing above is the same in every mode:

- Q1Q2E: Q1 -> Q2 -> E.
- E + Witch: Q2 first if the Witch form is still up; E unless her cycle is already full
  (a free full cycle); Q1 and a Witch turn until one enhanced E (capped). She leaves in
  Witch form, which pauses off field, and finishes it with Q2 next time.
  With overlap on, Q1 is followed by short Witch-form overlap stints instead (see
  blackbird_coaxis); Q2 comes before the form runs out or ahead of the E that opens Dark Star.
"""

from dataclasses import replace
from enum import Enum

import numpy as np

from src import text_white_color
from src.char.Blackbird import Blackbird
from src.combat.planner import FieldClaim, FollowupStep, Planner
from src.Labels import Labels
from src.lw import blackbird_coaxis, game_clock, nitsa_blackbird_axis
from src.lw.coaxis import (
    ZANKOU_MAIN_DPS_IMPL_ID,
    overlap_stint,
    clear_coaxis_handoff,
    coaxis_idle_allowed,
    coordinated_axis_partners,
)
from src.lw.combat_test_policy import LWCombatTestPolicyMixin
from src.lw.config_group import config_group
from src.utils import clock

MODE = "黑羽副C打法"
MODE_SAKIRI_OPENING = "早雾起手(黑羽Q1Q2E)"
MODE_ZANKOU_OPENING = "残虹黄E起手(黑羽Q1Q2E)"
MODE_SAKIRI_OPENING_WITCH = "早雾起手(黑羽E+魔女强化E)"
MODE_ZANKOU_OPENING_WITCH = "残虹黄E起手(黑羽E+魔女强化E)"
MODES = [
    MODE_SAKIRI_OPENING,
    MODE_ZANKOU_OPENING,
    MODE_SAKIRI_OPENING_WITCH,
    MODE_ZANKOU_OPENING_WITCH,
]
WITCH_MODES = frozenset({MODE_SAKIRI_OPENING_WITCH, MODE_ZANKOU_OPENING_WITCH})
ZANKOU_OPENING_MODES = frozenset({MODE_ZANKOU_OPENING, MODE_ZANKOU_OPENING_WITCH})
DARK_STAR_HOLD = "黯星期间不回黑羽(s)"
ROUND_SETUP = "黯星最多等(s)"
# Keys renamed since, with the name their values were saved under.
RENAMED_KEYS = {"黯星轮准备最长(s)": ROUND_SETUP}
ZANKOU_FLAME = "残虹大招前先拿蓄焰(2觉)"
WITCH_FIELD_LIMIT = "黑羽魔女形态站场上限(s)"
OPENING_Q1_FIRST = "开局黑羽先开大再残虹大招"
KEYS = [
    MODE, OPENING_Q1_FIRST, DARK_STAR_HOLD, ROUND_SETUP, ZANKOU_FLAME, WITCH_FIELD_LIMIT,
]
GROUP = "黑羽副C与黯星协作"
# 黑羽副C配置的唯一默认值来源: 界面默认值和读不到配置时的兜底都读这里。
DEFAULTS = {
    GROUP: False,
    MODE: MODE_ZANKOU_OPENING_WITCH,
    OPENING_Q1_FIRST: False,  # user choice 2026-12-26 after comparing both in battle reports
    DARK_STAR_HOLD: 10.0,
    ROUND_SETUP: 12.0,
    ZANKOU_FLAME: True,
    WITCH_FIELD_LIMIT: 5.0,
}
SAKIRI_BUFF_DURATION = 20.0  # Sakiri Q: team ATK buff for 20s, paused by ultimate time stops


def configure_blackbird_sub_dps(task):
    task.default_config.update(DEFAULTS)
    task.config_type[GROUP] = config_group(KEYS)
    task.config_type[MODE] = {"type": "drop_down", "options": MODES}
    task.config_description.update({
        GROUP: "黑羽副C打法, 黯星保护/准备时长, 残虹蓄焰, 魔女形态站场上限",
        MODE: (
            "切人路线相同, 只有黑羽上场放什么不同: Q1Q2E=Q1->Q2->E; "
            "E+魔女强化E=残留魔女先Q2, 自己环合没满先放普通E, 再Q1+魔女平A+1发强化E, "
            "带着魔女形态离场, 下次上场先Q2; "
            "残虹黄E起手受'开局残虹黄E后切辅助'和'黄E入场小怪也触发'开关控制, "
            "'开局残虹起手方式'选重击时打一轮合轴的重击+普攻, 不等黄E"
        ),
        OPENING_Q1_FIRST: (
            "开=开局黑羽先开大, 再切残虹放大招(黑羽大招辅助残虹); "
            "关=残虹先放大招, 黑羽之后再开大(默认); 只影响开局这一次, 且要黑羽参与合轴"
        ),
        WITCH_FIELD_LIMIT: "E+魔女强化E: 魔女形态里放出1发强化E就走, 放不出来时最多站场这么久",
        DARK_STAR_HOLD: (
            "首轮黑羽Q/E完成后的黯星保护时长(扣除大招时停); "
            "合轴关闭时不回黑羽, 开启时可回场普攻/重击但不重放Q/E; 首轮Q/E仍在早雾Q后执行"
        ),
        ROUND_SETUP: (
            "残虹大招就绪后的大招准备: 蓄焰必须拿, 早雾buff不在就让早雾放Q(没好就攒); "
            "黯星只是锦上添花, 能马上开(黑羽E可用/黑羽或紫色在场环合满)才先开, 开不了不等; "
            "此值是黯星最多等这么久(扣除大招时停); 安魂曲大招只等早雾buff; "
            "蓄焰和早雾Q只受30秒程序保护上限"
        ),
        ZANKOU_FLAME: (
            "开=残虹大招前先让残虹环合安魂曲(浊燃)拿蓄焰(2觉/4觉增伤); 没有2觉就关"
        ),
    })


def renamed_values(saved) -> dict:
    """Values saved under the old key names, keyed by the current names."""

    if not isinstance(saved, dict):
        return {}
    return {
        new: saved[old]
        for old, new in RENAMED_KEYS.items()
        if old in saved and new not in saved
    }


def config_seconds(config, key) -> float:
    value = config.get(key) if config is not None else None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return DEFAULTS[key]


def config_enabled(config, key) -> bool:
    value = config.get(key) if config is not None else None
    return DEFAULTS[key] if value is None else bool(value)


def config_mode(config) -> str:
    value = config.get(MODE) if config is not None else None
    return value if value in MODES else DEFAULTS[MODE]


class SetupStep(Enum):
    INACTIVE = "inactive"  # no Blackbird sub-DPS teammate, or the skill test switch is on
    IDLE = "idle"  # no main DPS ultimate ready; Blackbird casts E whenever it is ready
    FLAME = "flame"
    SAKIRI = "sakiri"  # Sakiri's buff is over: she comes in for Q (charging it if needed)
    OPEN = "open"  # Blackbird E ready: she opens Dark Star now
    OPEN_WAIT = "open_wait"  # waiting for Blackbird's E cooldown, normal axis
    WINDOW = "window"  # inside the Dark Star windows after Blackbird's E
    LATE = "late"  # setup timed out: no holds


SETUP_STEPS = frozenset({SetupStep.FLAME, SetupStep.SAKIRI, SetupStep.OPEN, SetupStep.OPEN_WAIT})
ROUTED_STEPS = frozenset({SetupStep.FLAME, SetupStep.SAKIRI, SetupStep.OPEN})


def team_blackbird(char) -> "BlackbirdSubDps | None":
    if isinstance(char, BlackbirdSubDps):
        return char
    for mate in getattr(getattr(char, "task", None), "chars", None) or ():
        if isinstance(mate, BlackbirdSubDps):
            return mate
    return None


def team_mode(char) -> str | None:
    """The configured Blackbird sub-DPS mode, or None without that template in the team."""

    blackbird = team_blackbird(char)
    return None if blackbird is None else config_mode(blackbird._lw_config())


def team_setup_step(char) -> SetupStep:
    blackbird = team_blackbird(char)
    return SetupStep.INACTIVE if blackbird is None else blackbird.setup_step()


def ult_setup_pending(char) -> bool:
    """Whether a main DPS ultimate should wait for stored flame and Dark Star."""

    return team_setup_step(char) in SETUP_STEPS


def requiem_ultimate_held(char) -> bool:
    """Requiem's ultimate only waits for Sakiri's buff (user 2026-11-07): no stored flame,
    and Dark Star is whatever happens to be on. The combat's opening round keeps its tuned
    order, where her ultimate waits for the whole setup."""

    blackbird = team_blackbird(char)
    if blackbird is not None and not blackbird.opening_round_done:
        return ult_setup_pending(char)
    return team_setup_step(char) is SetupStep.SAKIRI


def setup_relay(char) -> bool:
    """A main DPS on field during the ultimate setup passes it on without field time.

    While Zankou still needs stored flame only Zankou relays, once his ring is full, so
    the swap is the Scorch; the others keep their own turns (user 2026-12-19: the flame
    holds only Zankou's ultimate).
    """

    if not getattr(char, "is_current_char", False):
        return False
    blackbird = team_blackbird(char)
    if blackbird is not None and blackbird.a4_partner() is char:
        # Zankou covering Blackbird's queued A4 plays his overlap stint; a relay without
        # field time would bounce the two of them while Sakiri cannot come in (live loop).
        return False
    step = team_setup_step(char)
    if step not in ROUTED_STEPS:
        return False
    if step is SetupStep.FLAME:
        return char is blackbird.team_zankou() and bool(char.is_cycle_full())
    return True


def step_is_open_by_requiem_ring(blackbird) -> bool:
    requiem = blackbird.team_purple()
    return (
        requiem is not None
        and getattr(requiem, "is_current_char", False)
        and blackbird.setup_step() is SetupStep.OPEN
        and bool(requiem.is_cycle_full())
    )


def perform_setup_relay(char) -> bool:
    """Leave right away: the switch cooldown only blocks returning to the char just left."""

    if getattr(char, "impl_id", None) == ZANKOU_MAIN_DPS_IMPL_ID:
        blackbird = team_blackbird(char)
        if blackbird is not None and blackbird.flame_ready_on_field():
            blackbird.drop_a4_for_flame()
    char.logger.info(f"{char} passes the ultimate setup on without field time")
    return True


def opening_burst_held(char) -> bool:
    """Whether Requiem's skills and Zankou's gold E wait for the combat's first Dark Star."""

    blackbird = team_blackbird(char)
    return (
        blackbird is not None
        and (not blackbird.dark_star_opened or not blackbird.opening_turn_complete)
        and blackbird.setup_step() in SETUP_STEPS
    )


def preferred_reaction_target(source):
    """After the first round, Requiem banks Zankou's stored flame with her full cycle.

    Stored flame can be gathered before Zankou's ultimate is ready and one stack is
    enough, so a full Requiem cycle goes to Zankou whenever he has none; while
    Blackbird opens Dark Star the cycle still belongs to Blackbird.
    """

    blackbird = team_blackbird(source)
    if blackbird is source and blackbird.stint_opens_dark_star:
        return blackbird.team_purple()
    if blackbird is not None and source is blackbird.team_zankou():
        # Iroi is next to him on the ring too, but only purple stores the flame.
        from src.lw.iroi_support import team_iroi

        return blackbird.team_purple() if team_iroi(source) is not None else None
    if blackbird is None or source is not blackbird.team_purple():
        return None
    step = blackbird.setup_step()
    if step is SetupStep.SAKIRI:
        # Requiem's full cycle belongs to Blackbird (Dark Star) before Sakiri's Q.
        return blackbird
    if step is SetupStep.OPEN:
        # The ultimates wait for Dark Star (flame and Sakiri done): a full Requiem ring
        # opens it with Blackbird.
        return blackbird
    # First round: Zankou's combat-entry cycle gives the flame, Requiem's goes to Blackbird.
    if not blackbird.dark_star_opened:
        return None
    if step is SetupStep.INACTIVE:
        return None
    if not config_enabled(blackbird._lw_config(), ZANKOU_FLAME):
        return None
    zankou = blackbird.team_zankou()
    if zankou is None or getattr(zankou, "lw_stored_flame", False):
        return None
    return zankou


def setup_allows_switch_in(char) -> bool:
    """Route each setup step to its character; outside a round nothing is restricted."""

    blackbird = team_blackbird(char)
    if blackbird is None or char is blackbird or getattr(char, "is_current_char", False):
        return True
    if blackbird.is_break_caster(char):
        # User 2026-12-26: right before a break Daffodill's Q ranks above everything, also a
        # queued A4 (it plays out off field either way).
        return True
    a4_partner = blackbird.a4_partner()
    if a4_partner is not None:
        # A4 is queued: only Zankou's plain overlap keeps it (user-tested); a ring entry,
        # such as Requiem's Dark Star, breaks it. The rest waits for the E -> heavy.
        return char is a4_partner
    if blackbird.requiem_return_locked():
        # The round cannot move on while the game refuses Requiem: Zankou leads the overlap
        # and supports come in as usual (user 2026-10-18).
        return True
    if (
        blackbird.is_current_char
        and blackbird.stint_opens_dark_star
        and char is blackbird.team_purple()
    ):
        return True
    step = blackbird.setup_step()
    if step not in ROUTED_STEPS:
        return True
    if char is blackbird.team_sakiri():
        # A full Requiem swaps into Blackbird first; switching to Sakiri would spend it.
        return step is SetupStep.SAKIRI and not blackbird.requiem_cycle_full_on_field()
    if step is SetupStep.FLAME:
        # User 2026-12-19: the stored flame only holds Zankou's ultimate, not the others'
        # skills, ultimates and overlap; Zankou rings into purple once his ring is full.
        return True
    if char is blackbird.team_zankou():
        return False
    if char is blackbird.team_purple():
        # Requiem only takes the round from Blackbird when Dark Star opens.
        current = blackbird.team_current()
        return step is SetupStep.OPEN and current is blackbird
    return True


class BlackbirdSubDps(LWCombatTestPolicyMixin, Blackbird):
    """Short Blackbird turns that open Dark Star for the main DPS ultimates."""

    en_name = "Blackbird Sub DPS"
    cn_name = "黑羽副C"
    gap_leaves_after = None  # s Nitsa stands in while no A4 is queued (nitsa_blackbird_axis)
    SECOND_ULTIMATE_WAIT = 1.5
    SECOND_ULTIMATE_POLL_INTERVAL = 0.1
    DARK_STAR_REACTION_WAIT = 3.0
    SKILL_COOLDOWN = 16.0
    WITCH_Q1_FREEZE = 2.6  # RU Blackbird's Q1 unfreeze wait, still recorded as the freeze
    MAIN_ULT_GONE_CONFIRM = 1.0  # a round ends once its ultimates read gone this long
    # A program guard, not a game value: a Scorch never recognised or a Sakiri who cannot
    # come in must not hold the ultimates for good.
    SETUP_GUARD = 30.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._reset_dark_star_state()

    def describe_role(self):
        profile = super().describe_role()
        if not coaxis_idle_allowed(self):
            return replace(profile, max_field_time=0)
        if coordinated_axis_partners(self):
            if (
                getattr(self, "witch_axis_stage", None) is None
                and not self.requiem_return_locked()
            ):
                # Her overlap is a Witch-form rotation; outside it she only enters for resources.
                return replace(profile, max_field_time=0)
            # Equal fallback preference lets ordinary planner tie-breaking serve all participants.
            return replace(
                profile, field_preference=Planner.FieldPreference.MAIN_DPS, max_field_time=0
            )
        return profile

    def combat_plan(self):
        # [lw] RU binds it for each planner cycle; None only in offline plan checks.
        context = self._combat_context
        # The combat her state belongs to; a later combat does not inherit it.
        self.state_session = getattr(self.task, "combat_session", None)
        coaxis_enabled = bool(coordinated_axis_partners(self, context))
        q1_follows_q2 = False  # this entry closed the Witch form and goes on to E -> Q1

        def resource_turn_allowed(_):
            if self.lw_skills_disabled_for_test():
                return False
            if coaxis_enabled and (q1_follows_q2 or self.q1_goes_now()):
                # She is a main DPS too: E (when ready) -> Q1 is not held back by the Dark
                # Star window or any round step (user rule: her Q1, enhanced E and Q2 matter
                # more than Q1 catching Sakiri's buff).
                return True
            step = self.setup_step()
            # User 2026-12-19: Zankou's stored flame does not hold her Q and E.
            return step is not SetupStep.SAKIRI and not (coaxis_enabled and step is SetupStep.WINDOW)

        ultimate = self.click_ultimate_action(
            can_execute=lambda ctx: resource_turn_allowed(ctx)
            and (self.in_ult or not self.q1_held_after_no_effect()),
        )
        # Unlike RU, a full cycle does not hold E back: E also marks the target, and the
        # full cycle swaps to the reaction teammate either way.
        # While the game refuses Requiem her E still goes (user 2026-10-18): the ring stays
        # full for the Dark Star switch later and the cooldown starts earlier.
        skill = self.click_skill_action(
            add_tags=Planner.ActionTag.HIGH_PRIORITY,
            can_execute=resource_turn_allowed,
        )
        # Q2 of an overlap Witch form: due by its own clock, not by the round's Q/E holds.
        close_witch = self.click_ultimate_action(
            name=f"{self}_witch_q2",
            reason="blackbird closes the witch form",
            can_execute=lambda _: self.witch_q2_wanted() and not self.lw_skills_disabled_for_test(),
        )
        relay = self.planner_action(
            tags={Planner.ActionTag.LEGACY_COMBO},
            slot=Planner.ActionSlot.LEGACY_COMBO,
            execute=lambda _: perform_setup_relay(self),
            name=f"{self}_setup_relay",
            reason="blackbird passes the round on to sakiri",
            priority_ready=lambda _: False,
        )
        claims = []
        opens_dark_star_now = (
            coaxis_enabled
            and not self.is_current_char
            and self.dark_star_ring_kept_for_zankou()
        )
        if (
            coaxis_enabled
            and not self.is_current_char
            and blackbird_coaxis.a5_stint_pending(self)
            and not self.flame_ready_on_field()
            and not self.daffodill_breaks_boss()
        ):
            # A4 is queued: the next switch decision, after one partner stint, is hers.
            claims.append(FieldClaim.strict(reason="blackbird A4 queued, back for A5"))
        elif not self.is_current_char and self.opening_q1_goes_first():
            claims.append(FieldClaim.strict(reason="blackbird opening Q1 before zankou"))
        elif not self.is_current_char and self.q1_before_zankou():
            claims.append(FieldClaim.strict(reason="blackbird Q1 before zankou's ultimate"))
        elif (
            coaxis_enabled
            and not self.is_current_char
            and self.q1_goes_now()
        ):
            # Her Q1 is main DPS damage (Zankou > Blackbird > Requiem): come in for it.
            claims.append(FieldClaim.high(reason="blackbird Q1 ready"))
        elif opens_dark_star_now:
            # Her full ring was kept for Zankou's ultimate: come in and open Dark Star.
            claims.append(FieldClaim.high(reason="blackbird opens dark star for zankou"))
        elif self.skill_available() and resource_turn_allowed(context):
            claims.append(FieldClaim.normal(reason="sub dps dark star cycle"))
        coaxis_tags = {Planner.ActionTag.DAMAGE, Planner.ActionTag.FIELD_TIME}
        if coaxis_enabled and not self.is_current_char and blackbird_coaxis.a3_continues(self):
            # User 2026-11-07: with nobody holding resources, her queued A3 string is kept
            # (one plain stand-in, then her). +10 wins the tie with a partner's plain overlap
            # (195 each) and stays below every resource action (Requiem's real skill 230, an
            # ultimate, a claimed support turn, a strict route such as Dark Star).
            coaxis_tags.add(Planner.ActionTag.DEFAULT_ACTION)
        coaxis = self.planner_action(
            tags=coaxis_tags,
            slot=Planner.ActionSlot.LEGACY_COMBO,
            execute=lambda ctx: nitsa_blackbird_axis.perform_axis(self, ctx),
            name=f"{self}_coordinated_axis",
            reason="blackbird witch form overlap",
            can_execute=lambda ctx: bool(coordinated_axis_partners(self, ctx)),
            priority_ready=lambda _: coaxis_enabled
            and (self.witch_axis_stage is not None or self.requiem_return_locked()),
        )

        def coaxis_after_q1():
            # A new Witch form in the entry that closed the last one: the planner took this stint
            # for the one already done and skipped it 121 times out of 121 (logs to 2027-01-02).
            # Her full ring then went to Requiem while A4 was queued and A5 was lost.
            if nitsa_blackbird_axis.gap_nitsa(self) is not None:
                return coaxis.repeat_for_entry()
            return coaxis

        def quick_turn():
            # Q1 -> Q2 -> E: the Witch form only lingers when Q2 did not come out, which
            # the turn remembers; the entry checks the memory against the Q icon.
            if not self.in_ult and (yield ultimate):
                self.in_ult = True
                self._wait_for_second_ultimate()
            if self.in_ult and (yield ultimate.repeat_for_entry()):
                self.in_ult = False
            if (yield skill):
                self.stint_opens_dark_star = True

        def witch_turn():
            if self.in_ult and (yield ultimate):
                self.end_witch_axis()  # Q2 closes the Witch form kept from last time
            cycle_full = self.is_cycle_full()
            # A refused E is not yielded: while a request blocks the entry flow (the return
            # from the first Dark Star) a failed action would end the entry before Q1.
            skill_allowed = context is None or context.is_action_allowed(self, skill)
            if cycle_full and not coaxis_enabled:
                self.stint_opens_dark_star = True  # E would only refill a full cycle
            elif (skill_allowed and (yield skill)) or cycle_full:
                # Overlap keeps the Witch form long: E is back long before Q2, so a full
                # cycle does not hold it (user rule).
                self.stint_opens_dark_star = True
            if coaxis_enabled and not self.in_ult and self.sakiri_q_goes_now():
                self.logger.info("sakiri's ready ultimate goes before blackbird's Q1")
                return
            if coaxis_enabled and not self.in_ult:
                self._wait_for_q1_cooldown()
            if not self.in_ult and (yield from witch_q1()) and not coaxis_enabled:
                self.perform_in_ult(context, skill)

        def witch_q1():
            # An overlap Q1 sends its scheme's attacks in place of RU's unfreeze attacks.
            self.witch_q1_pending = coaxis_enabled
            self.witch_q1_casting = True  # the portrait changes before in_ult is set
            try:
                opened = yield ultimate.repeat_for_entry()
            finally:
                self.witch_q1_casting = False
                self.witch_q1_pending = False
            if opened:
                self.in_ult = True
                if coaxis_enabled:
                    # The Witch form is spent in overlap stints instead of one long stand.
                    self.start_witch_axis()
            return bool(opened)

        def q1_for_zankou_turn():
            # User 2026-12-26: her Q1 supports Zankou's ultimate, so it goes right before it.
            opening = "" if self.opening_turn_complete else "opening "
            self.logger.info(f"blackbird {opening}Q1 goes before zankou's ultimate")
            # E first when it is ready: coming back for it costs more (user 2026-12-26).
            if (context is None or context.is_action_allowed(self, skill)) and (yield skill):
                self.dark_star_after_heavy = True  # the ring it filled waits for his ultimate
            opened = yield from witch_q1()
            self.opening_turn_complete = True
            if opened:
                self.opening_q1_at = self._stamp()
                if self.witch_q1_tail_stage is None:
                    # His ultimate breaks the string A4 was queued for: no A5 return, her
                    # next stint starts at A1.
                    self.witch_q1_tail_stage = blackbird_coaxis.STAGE_FIRST
            yield coaxis

        def entry():
            nonlocal q1_follows_q2
            if (
                self.stint_opens_dark_star
                and context is not None
                and context.has_strict_route()
            ):
                self._attack_while_dark_star_ring_fills(context)
                return
            self.stint_opens_dark_star = False
            self.sync_witch_form_with_screen(coaxis_enabled)
            # She is a main DPS too: a ready Q1 is not held back by the Dark Star window.
            q1_now = coaxis_enabled and self.q1_goes_now()
            in_witch_overlap = coaxis_enabled and self.witch_axis_stage is not None
            if self.setup_step() is SetupStep.SAKIRI and not q1_now and not in_witch_overlap:
                # Entered on Requiem's cycle: Q/E wait until Sakiri's buff is up.
                yield relay
                return
            if self.opening_q1_goes_first() or self.q1_before_zankou():
                yield from q1_for_zankou_turn()
                return
            if (
                coaxis_enabled
                and self.dark_star_ring_kept_for_zankou()
                and self.open_dark_star_with_requiem(context)
            ):
                # User 2026-11-07: Dark Star for Zankou's ultimate opens on entry, not after
                # one more enhanced E -> heavy (live 14:06:40 cost about 2s).
                self.logger.info("blackbird opens dark star for zankou's ultimate on entry")
                self.dark_star_after_heavy = False
                return
            if coaxis_enabled and self.witch_axis_stage is not None:
                self.witch_stint_start = self._stamp()
                if self._string_goes_before_q2() or not self.witch_q2_wanted():
                    yield coaxis
                    # Off field after Nitsa's burst: her Q key would be somebody else's.
                    if not self.is_current_char or not self.witch_q2_right_after_heavy():
                        return
                    # User: Q2 due once the heavy is done goes out now, not after a round trip.
                    clear_coaxis_handoff(self)
                    self.logger.info("blackbird stays on field for Q2 right after the heavy")
                opens_dark_star = self.setup_step() is SetupStep.OPEN
                self.logger.info(
                    f"blackbird witch Q2 after {self.witch_field_time():.2f}s on field and "
                    f"{getattr(self, 'witch_heavy_rounds', 0)} enhanced E -> heavy rounds "
                    f"(Q1 ready in {self.q1_cooldown_left():.1f}s, "
                    f"dark star opening {opens_dark_star})"
                )
                if self.witch_form_on_screen(confirm_wait=self.WITCH_FORM_CONFIRM_WAIT) is False:
                    # Live 2027-01-02 00:38:31: it had run out, this Q opened the next form and
                    # was taken for the Q2 that closes one.
                    self.logger.info("blackbird witch form ran out before Q2")
                else:
                    yield close_witch
                self.end_witch_axis()
                if self.sakiri_q_goes_now():
                    self.logger.info("sakiri's ready ultimate goes before blackbird's E and Q1")
                    yield relay
                    return
                if self.q1_before_zankou():
                    yield from q1_for_zankou_turn()
                    return
                # Out of the Witch form her plain E can open Dark Star right away now.
                opens_dark_star = opens_dark_star or self.setup_step() is SetupStep.OPEN
                # Asked again: q1_now is from her entry, when the form was still on. Live
                # 2027-01-02 01:51:49 the Dark Star window sent her off with Q1 lit.
                q1_follows_q2 = q1_now = self.q1_goes_now() or self._q1_ready_after_skill()
                if not (opens_dark_star or q1_now):
                    # Q1 still charging after Q2; leave instead of trying it.
                    yield coaxis
                    return
                # Q1 refilled (it can be cast right away, user-confirmed): open the next form.
            # During the protected window, attack overlap does not replay Q/E setup.
            if coaxis_enabled and self.setup_step() is SetupStep.WINDOW and not q1_now:
                yield coaxis
                return
            if coaxis_enabled and self.lw_skills_disabled_for_test():
                yield coaxis
                return
            if coaxis_enabled and self.first_dark_star_before_q1(context):
                # User 2026-11-07: her ring full on entry before her first Q1 of the combat
                # (after Sakiri's Q): ring-switch to purple for Dark Star and come straight
                # back for E -> Q1, since an E now would only overfill it. A ring not full
                # goes straight to E -> Q1: overlap triggers Dark Star later anyway.
                self.first_dark_star_tried = True
                self.logger.info(
                    "blackbird full ring opens dark star before her first Q1 "
                    f"(dark star opened before {self.dark_star_opened})"
                )
                if self.open_dark_star_with_requiem(context, return_to_source=True):
                    return
            yield from (witch_turn() if self.witch_mode() else quick_turn())
            self.opening_turn_complete = True
            if self.stint_opens_dark_star and context is not None:
                if (
                    coaxis_enabled
                    and self.witch_axis_stage == blackbird_coaxis.STAGE_OPENED
                    and blackbird_coaxis.stage_after_q1(self) == blackbird_coaxis.STAGE_SECOND
                ):
                    # The Q1 stint queued A4 and Requiem's ring entry would break it:
                    # Zankou's overlap first, Dark Star after the enhanced E and heavy.
                    self.stint_opens_dark_star = False
                    self.dark_star_after_heavy = True
                    yield coaxis_after_q1()
                    return
                if self.open_dark_star_with_requiem(context):
                    return
            if coaxis_enabled:
                yield coaxis_after_q1()

        return self.plan(skill, ultimate, close_witch, coaxis, claims=claims, entry=entry)

    def intro_motion_freeze_duration(self) -> float:
        if coordinated_axis_partners(self):
            return blackbird_coaxis.seconds(self, blackbird_coaxis.INTRO_DURATION)
        return super().intro_motion_freeze_duration()

    def wait_intro(self, time_out=-1, click=True):
        """Keep overlap entry silent, otherwise cast Q1 right after the ring entry."""

        if self.has_intro and coordinated_axis_partners(self):
            # A real ring entry plays its entry silently, A5 return or not (user 2026-11-07).
            # Zankou -> Blackbird is no ring entry at all: only adjacent elements count
            # (planner, 1f057368), which is what the 2026-10-18 idle A5 return really was.
            duration = blackbird_coaxis.seconds(self, blackbird_coaxis.INTRO_DURATION)
            self.sleep(duration if time_out < 0 else min(time_out, duration))
            return
        if self.has_intro and not self.is_dead and not self.lw_skills_disabled_for_test():
            self.logger.info("blackbird ring entry goes straight to ultimate")
            return
        super().wait_intro(time_out=time_out, click=click)

    def witch_mode(self) -> bool:
        return config_mode(self._lw_config()) in WITCH_MODES

    def perform_in_ult(self, context, skill):
        """Witch turn: normal attacks until one enhanced E, capped.

        RU gates the enhanced E with the instant-cycle rule, so with a full cycle it never
        fires and Blackbird attacked for the whole Witch duration. The enhanced E is only
        test-mode gated here.
        """

        enhanced_skill = self.click_skill_action(
            name=f"{self}_witch_skill",
            add_tags=Planner.ActionTag.HIGH_PRIORITY,
            reason="blackbird witch enhanced skill",
            can_execute=lambda _: not self.lw_skills_disabled_for_test(),
        )
        limit = min(config_seconds(self._lw_config(), WITCH_FIELD_LIMIT), self.ULT_DURATION)
        self.logger.info(f"blackbird witch turn start, limit {limit:.1f}s")
        start = self.now()
        while (elapsed := self.now() - start) < limit:
            if elapsed > 1 and not self.ultimate_available(False):
                break
            if context.is_action_allowed(self, enhanced_skill) and self.click_skill():
                break
            self.normal_attack()
            self.sleep(0.1)
        self.logger.info(f"blackbird witch turn end {self.now() - start:.2f}s")

    def _wait_for_second_ultimate(self) -> bool:
        deadline = self.now() + self.SECOND_ULTIMATE_WAIT
        while not self.ultimate_available():
            if self.now() >= deadline:
                self.logger.info("blackbird second ultimate unavailable; continuing with skill")
                return False
            self.normal_attack()
            self.sleep(self.SECOND_ULTIMATE_POLL_INTERVAL)
        return True

    def lw_can_switch_in(self):
        """E whenever it is ready, except inside Dark Star and while the round is routed."""

        if self.is_current_char:
            return True
        if coordinated_axis_partners(self) and self.q1_goes_now():
            # Overlap: her Q1 is not held back by the Dark Star window or any round step.
            return True
        if step_is_open_by_requiem_ring(self):
            # The ultimates wait for Dark Star and a full Requiem on field opens it with her.
            return True
        if coordinated_axis_partners(self) and blackbird_coaxis.a5_stint_pending(self):
            # A4 is queued: her return comes before any round step (live: the Flame step
            # refused her while she had to come back).
            return True
        step = self.setup_step()
        if step is SetupStep.INACTIVE:
            return True
        if step is SetupStep.SAKIRI:
            # Take a full Requiem's cycle (Dark Star) before Sakiri's Q.
            return self.requiem_cycle_full_on_field()
        if (
            coordinated_axis_partners(self)
            and self.witch_axis_stage is not None
            and step in (SetupStep.IDLE, SetupStep.WINDOW, SetupStep.OPEN_WAIT, SetupStep.OPEN, SetupStep.LATE)
        ):
            return True
        return step in (SetupStep.IDLE, SetupStep.FLAME, SetupStep.OPEN, SetupStep.LATE) and bool(
            self.skill_available()
        )

    def lw_ultimate_stop(self, measured: float) -> float:
        return game_clock.BLACKBIRD_Q2_STOP if self.in_ult else game_clock.BLACKBIRD_Q1_STOP

    def lw_skill_cooldown_hint(self):
        """Her plain E; the Witch form's enhanced one has no cooldown of its own."""

        return None if self.in_ult else self.SKILL_COOLDOWN

    def _wait_ultimate_unfreeze(self, start, click=True):
        """Q1 opening an overlap Witch form: the Q1 stint inputs replace RU's attacks."""

        if self.in_ult:
            return self._wait_q2_unfreeze(start, click)
        if not self.witch_q1_pending:
            return super()._wait_ultimate_unfreeze(start, click)
        self.witch_q1_pending = False
        self.witch_stint_start = self._stamp()
        freeze_end = self.witch_stint_start + self.WITCH_Q1_FREEZE
        blackbird_coaxis.run_q1_stint(self, self.witch_stint_start - start)
        duration = min(self._stamp(), freeze_end) - start
        self.add_freeze_duration(start, duration)
        self.lw_note_ultimate_stop(start, duration)
        return duration

    def _wait_q2_unfreeze(self, start, click):
        """RU waits up to 6s for the ultimate to go on cooldown, attacking meanwhile; after
        Q2 the Q1 energy can already be full, so a lit icon ends the wait as well."""

        self.logger.info("waiting for Q2 unfreeze")
        self.task.wait_until(
            lambda: self.has_cd("ultimate") or self.ultimate_available(),
            post_action=lambda: click and self._click_during_ultimate_unfreeze(),
            time_out=2,
        )
        duration = clock.now() - start
        self.task.lw_add_freeze_duration(start, duration, cause="ultimate")
        self.lw_note_ultimate_stop(start, duration)
        return duration

    WITCH_FORM_CONFIRM_WAIT = 0.5  # RU's Witch-form detection wait on entry

    def witch_form_on_screen(self, confirm_wait: float = 0.0) -> bool | None:
        """Whether the Witch-form Q2 icon shows; None without a frame to read.

        Without ``confirm_wait`` one frame decides; with it a missing icon is looked for
        again for that long, attacking meanwhile as RU did.
        """

        task = self.task
        if not isinstance(getattr(task, "frame", None), np.ndarray):
            return None

        def seen():
            return task.find_one(Labels.blackbird_ult_2) is not None

        if seen():
            return True
        if confirm_wait <= 0:
            return False
        return bool(
            task.wait_until(seen, post_action=self.click_with_interval, time_out=confirm_wait)
        )

    def sync_witch_form_with_screen(self, coaxis_enabled: bool) -> None:
        """Correct the remembered Witch form from the Q icon on entry.

        Live 2026-11-04 (abyss floor change): a teammate still taken for the previous team
        cast her Q1, the new Blackbird took her Q2 for a Q1 and then waited in a Witch form
        that was gone. The icon read costs one frame when it agrees with the memory.
        """

        remembered = bool(self.in_ult) or self.witch_axis_stage is not None
        # A frame from just before the switch can still show the previous HUD, so only a
        # missing icon gets a second look.
        on_screen = self.witch_form_on_screen(
            confirm_wait=self.WITCH_FORM_CONFIRM_WAIT if remembered else 0.0
        )
        if on_screen is None or on_screen == remembered:
            return
        if not on_screen:
            self.logger.info("blackbird witch form remembered but not on screen; dropping it")
            self.end_witch_axis()
            return
        self.logger.info("blackbird witch form on screen but not remembered; taking it over")
        self.in_ult = True
        if coaxis_enabled:
            # Overlap stints from A1; Q2 timing counts from now as its start is unknown.
            self.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
            self.witch_field_used = 0.0
            self.witch_heavy_rounds = 0
            self.witch_q1_at = -1.0

    def close_leftover_witch_form(self) -> bool:
        """Q2 for a Witch form the last fight left behind; returns whether it went out."""

        remembered = self.in_ult
        self.in_ult = True  # Q2's own unfreeze wait, not Q1's
        if not self.click_ultimate():
            self.in_ult = remembered  # her next entry reads the icon and takes the form over
            return False
        self.end_witch_axis()
        return True

    def start_witch_axis(self):
        self.witch_axis_stage = blackbird_coaxis.STAGE_OPENED
        self.witch_field_used = 0.0
        self.witch_heavy_rounds = 0
        self.witch_q1_at = self._stamp()
        if self.witch_stint_start < 0:
            self.witch_stint_start = self._stamp()
        self.logger.info("blackbird witch form overlap start")

    def end_witch_axis(self):
        self.in_ult = False
        self.witch_axis_stage = None
        self.witch_field_used = 0.0
        self.witch_heavy_rounds = 0
        self.witch_stint_start = -1.0
        self.witch_q1_tail_stage = None
        self.dark_star_after_heavy = False
        self.a3_left_at = -1.0

    def first_dark_star_before_q1(self, context) -> bool:
        """Her ring is full on field before her first Q1 of the combat; tried once.

        Whether a Dark Star already happened does not matter (live 22:42:47: a full purple
        ring opened one before Sakiri's Q, then her full ring was overfilled by E).
        """

        requiem = self.team_purple()
        return (
            context is not None
            and not context.has_strict_route()
            and not self.requiem_return_locked()
            and not self.first_dark_star_tried
            and requiem is not None
            and not getattr(requiem, "is_dead", False)
            and self.is_current_char
            and bool(self.is_cycle_full())
        )

    def open_dark_star_with_requiem(self, context, return_to_source=False) -> bool:
        """Route Requiem's ring entry from Blackbird, which opens Dark Star.

        With ``return_to_source`` Requiem leaves before any action once the ring entry
        landed, and Blackbird comes back.
        """

        requiem = self.team_purple()
        if requiem is None or context is None:
            return False
        if self.requiem_return_locked():
            # A strict route to a refused switch target expires at once (planner: dead target).
            self.logger.info("dark star waits: the game refuses Requiem after her real skill")
            return False
        if self.opening_round_done and self.setup_step() is SetupStep.SAKIRI:
            # User 2026-11-07: Sakiri's buff before Dark Star; her full ring is kept for
            # after Sakiri's Q. Zankou's stored flame no longer keeps it (user 2026-12-19:
            # Dark Star is not tied to his ultimate, and the flame holds only his ultimate).
            self.logger.info("dark star waits for sakiri's buff")
            self.stint_opens_dark_star = False
            if self.witch_axis_stage is not None:
                self.dark_star_after_heavy = True
            return False
        started = self._stamp()
        self.stint_opens_dark_star = True
        route_over = self._dark_star_route_over = (
            lambda: self._elapsed(started) >= self.DARK_STAR_REACTION_WAIT
        )
        handle = context.request_route(
            [FollowupStep.for_entry_reaction(requiem)],
            reason="blackbird cycle opens dark star with requiem",
            until=route_over,
            return_to_source=return_to_source,
            on_finish=self._finish_dark_star_relay,
        )
        if return_to_source:
            # Requiem only lands the ring entry, then Blackbird is back for E -> Q1.
            planner = getattr(self.task, "combat_planner", None)
            mark = getattr(planner, "lw_leave_before_action", None)
            if callable(mark):
                mark(handle)
        return True

    def witch_q1_ready(self) -> bool:
        """Out of the Witch form with Q1 ready (overlap Witch-form modes only)."""

        return (
            self.witch_mode()
            and not self.in_ult
            and self.witch_axis_stage is None
            and not self.q1_held_after_no_effect()
            and bool(self.ultimate_available())
        )

    # User 2026-10-18: Q1 pressed right after Q2 can show no effect with its icon lit; RU
    # kept pressing for 2.3s. Five presses (RU repeats the key every 0.15s) without a
    # cutscene give up, and Q1 waits a moment before the planner tries it again.
    ULTIMATE_NO_EFFECT_GIVE_UP = 0.6
    Q1_RETRY_AFTER_NO_EFFECT = 1.5

    def lw_action_gives_up(self, action_type, result, now) -> bool:
        if action_type != "ultimate" or not result.sent or result.animation_start:
            return False
        # RU's result is a slots dataclass; the per-press state lives here, keyed by it.
        press = getattr(self, "_lw_q_press", None)
        if press is None or press[0] is not result:
            diag_start = getattr(self.task, "lw_stint_diag_start", None)
            label = "q2 press" if self.in_ult else "q1 press"
            diag = diag_start(self, label) if callable(diag_start) else None
            press = self._lw_q_press = (result, result.action_time or now, diag)
        _result, first, diag = press
        if diag is not None:
            diag.capture(getattr(self.task, "frame", None), "ultimate_press")
        if now - first < self.ULTIMATE_NO_EFFECT_GIVE_UP - 1e-9:
            return False
        self.logger.info(
            f"blackbird ultimate pressed {now - first:.2f}s without effect; trying later"
        )
        if not self.in_ult:
            self.q1_retry_after = self._stamp() + self.Q1_RETRY_AFTER_NO_EFFECT
            self._lw_q1_no_effect = result
        return True

    def _finish_ultimate_action(self, result, send_click):
        """A Q1 given up on was never cast: no stint, no Witch form (live 2026-12-26 02:20: it
        counted as cast and she stood 5.4s waiting for an enhanced E that could not light)."""

        if getattr(self, "_lw_q1_no_effect", None) is result:
            self._lw_q1_no_effect = None
            self.logger.info("blackbird Q1 did not go out; no witch form")
            return False
        return super()._finish_ultimate_action(result, send_click)

    def q1_held_after_no_effect(self) -> bool:
        return self._stamp() < getattr(self, "q1_retry_after", -1.0)

    def q1_goes_now(self) -> bool:
        """Her Q1 goes out now: ready, and not behind a Sakiri Q that is ready itself.

        User rule: she never waits for Sakiri's Q to charge, but a ready Sakiri Q still
        goes first so her ultimate gets the buff.
        """

        if not self.witch_q1_ready():
            return False
        if self.setup_step() is not SetupStep.SAKIRI:
            return True
        sakiri = self.team_sakiri()
        return sakiri is None or not self.sakiri_ultimate_ready(sakiri)

    def sakiri_q_goes_now(self) -> bool:
        """Sakiri's Q is ready and nothing of Blackbird's is queued: her turn ends for it.

        User 2026-12-26: a ready Sakiri Q goes at once, only a running overlap string holds
        it. Blackbird's heavy -> Q2 -> E -> Q1 is one turn (live 05:29:27, 12s on field), so
        Sakiri's own request for the field was not heard until it was over.
        """

        sakiri = self.team_sakiri()
        return (
            sakiri is not None
            and self.a4_partner() is None
            and setup_allows_switch_in(sakiri)
            and bool(sakiri.ultimate_buff_pending())
        )

    def sakiri_q_before_zankou(self) -> bool:
        """Zankou's ultimate would only wait for the buff Sakiri can give right now. The
        setup step does not show it while Blackbird is on field."""

        return self._sakiri_buff_short() and self.sakiri_q_goes_now()

    def opening_q1_goes_first(self) -> bool:
        """The opening: Blackbird's Q1, then Zankou's ultimate, which it supports (user
        2026-12-26), with or without Sakiri in the team.

        Only her first turn of the combat, with her Q1 ready and Zankou's ultimate the next
        thing to go. Whatever still comes before his ultimate (stored flame, Sakiri's Q, a
        Dark Star that can open now) keeps its own order. OPENING_Q1_FIRST off, the
        default: his ultimate goes first.
        """

        zankou = self.team_zankou()
        return (
            not self.opening_turn_complete
            and config_enabled(self._lw_config(), OPENING_Q1_FIRST)
            and not getattr(self, "is_dead", False)
            and zankou is not None
            and bool(coordinated_axis_partners(self))
            and self.q1_goes_now()
            and zankou.ultimate_ready_in_round()
        )

    def _zankou_follows_opening_q1(self) -> bool:
        """Her opening Q1 is out and Zankou has not cast the ultimate it goes before."""

        zankou = self.team_zankou()
        return (
            self.opening_q1_at >= 0
            and zankou is not None
            and getattr(zankou, "last_ultimate_time", -1.0) < self.opening_q1_at
            and self._elapsed(self.opening_q1_at) < self.SETUP_GUARD
        )

    def sakiri_ultimate_ready(self, sakiri) -> bool:
        """Sakiri's off-field Q, kept ready from a ready read until she casts it.

        Live logs: mid-combat her ready icon reads 0.62-0.68 against RU's 0.7 threshold
        and she casts the Q right after such a miss; so one ready read in this combat
        counts until her next cast.
        """

        return self._ultimate_seen_ready(sakiri, "sakiri_ult_seen")

    def zankou_ultimate_ready(self) -> bool:
        """Zankou's Q, kept ready the same way (live 05:55:28: read 0.66 with full energy).
        On field his own icon decides."""

        zankou = self.team_zankou()
        if zankou is None:
            return False
        if getattr(zankou, "is_current_char", False) and not zankou.ultimate_available():
            self.zankou_ult_seen = None
            return False
        return self._ultimate_seen_ready(zankou, "zankou_ult_seen")

    def _ultimate_seen_ready(self, char, memory: str) -> bool:
        session = getattr(self.task, "combat_session", None)
        if bool(char.ultimate_available()):
            setattr(self, memory, (session, self._stamp()))
            return True
        seen = getattr(self, memory, None)
        return (
            seen is not None
            and seen[0] is session
            and seen[1] > getattr(char, "last_ultimate_time", -1.0)
        )

    def zankou_ultimate_next(self) -> bool:
        """After the opening, Zankou's ultimate is ready: the team works for it.

        User 2026-12-26: his way to the stored flame is part of that ultimate then, not a
        flame gathered for later. Live 05:55:17-45 it queued as one, behind Daffodill's Q and
        Blackbird's E, Q2 and Q1, for 28s.
        """

        zankou = self.team_zankou()
        return (
            zankou is not None
            and self.opening_turn_complete
            and not self.lw_skills_disabled_for_test()
            and not zankou.ultimate_claim_paused()
            and self.zankou_ultimate_ready()
        )

    def goes_before_zankou(self) -> bool:
        """What may still go before that ultimate: Sakiri's buff, Blackbird's Q1 outside the
        Witch form (its time stop costs no game time) and Daffodill's Q right before a
        break (user 2026-12-26)."""

        return (
            self.sakiri_q_before_zankou()
            or self.q1_before_zankou()
            or self.daffodill_breaks_boss()
        )

    def q1_before_zankou(self) -> bool:
        return (
            not getattr(self, "is_dead", False)
            and bool(coordinated_axis_partners(self))
            and self.zankou_ultimate_next()
            and not self.daffodill_breaks_boss()
            and self.q1_goes_now()
        )

    def daffodill_breaks_boss(self) -> bool:
        from src.lw.daffodill_sub_dps import DaffodillSubDps

        daffodill = self._alive_mate(DaffodillSubDps)
        return daffodill is not None and daffodill.ultimate_breaks_boss()

    def is_break_caster(self, char) -> bool:
        from src.lw.daffodill_sub_dps import DaffodillSubDps

        return isinstance(char, DaffodillSubDps) and self.daffodill_breaks_boss()

    def drop_a4_for_break(self) -> None:
        """Daffodill's Q and E outlast the string: the next stint starts from A1 and still
        casts an enhanced E that lights early."""

        if blackbird_coaxis.a5_stint_pending(self):
            self.logger.info("blackbird A4 plays out behind Daffodill's Q; next stint from A1")
            self.witch_axis_stage = blackbird_coaxis.STAGE_FIRST

    def a4_partner(self):
        """Zankou while A4 waits for the A5 stint: the only partner that keeps it."""

        if not blackbird_coaxis.a5_stint_pending(self) or self.flame_ready_on_field():
            return None
        zankou = self.team_zankou()
        partners = coordinated_axis_partners(self)
        return zankou if any(mate is zankou for mate in partners) else None

    def flame_ready_on_field(self) -> bool:
        """Zankou stands in the flame step with a full ring: his Scorch with Requiem comes
        before her queued A4 (user 2026-11-07: stored flame is the core; live 14:06:27 her
        A4 return took him off a full ring and the A5 never lit)."""

        if not self.opening_round_done:
            return False
        zankou = self.team_zankou()
        return (
            zankou is not None
            and getattr(zankou, "is_current_char", False)
            and self.setup_step() is SetupStep.FLAME
            and bool(zankou.is_cycle_full())
        )

    def dark_star_ring_kept_for_zankou(self) -> bool:
        """Her full ring, kept for after the flame and Sakiri's Q, is what the round now
        waits on (later rounds only; a queued A4 still plays out first)."""

        return (
            self.opening_round_done
            and getattr(self, "dark_star_after_heavy", False)
            and not blackbird_coaxis.a5_stint_pending(self)
            and self.setup_step() in (SetupStep.OPEN, SetupStep.OPEN_WAIT)
        )

    def drop_a4_for_flame(self) -> None:
        if blackbird_coaxis.a5_stint_pending(self):
            self.logger.info("blackbird A4 dropped for zankou's stored flame; next stint from A1")
            self.witch_axis_stage = blackbird_coaxis.STAGE_FIRST

    def witch_field_time(self) -> float:
        used = self.witch_field_used
        if self.witch_stint_start >= 0:
            used += self._elapsed(self.witch_stint_start)
        return used

    def witch_form_ran_out(self) -> bool:
        return self.witch_field_time() >= self.ULT_DURATION

    def q1_cooldown_left(self) -> float:
        """Until Q1 is off cooldown; infinite when nobody saw it go out."""

        if self.witch_q1_at < 0:
            return float("inf")
        since = self.task.lw_game_seconds_since(self.witch_q1_at)
        return blackbird_coaxis.Q1_COOLDOWN - since

    def _q1_ready_after_skill(self) -> bool:
        return (
            self.q1_cooldown_left() <= blackbird_coaxis.Q1_AFTER_SKILL
            and bool(self.skill_available())
        )

    def _wait_for_q1_cooldown(self) -> None:
        """Normals for the rest of it after her E, when that is all Q1 still waits for."""

        left = self.q1_cooldown_left()
        if not 0 < left <= blackbird_coaxis.Q1_AFTER_SKILL:
            return
        until = self.now() + left + 0.3
        while self.now() < until and not self.ultimate_available():
            self.continues_normal_attack(0.1)

    def witch_q2_due(self) -> bool:
        """Q1 can go out again right after Q2 and E, or no other round fits into the form.

        User 2027-01-02: three rounds done quickly closed the form 1-3s before Q1 was ready,
        and she left without it. A fixed number of rounds says nothing about that.
        """

        if self._witch_form_is_ending():
            return True
        return (
            getattr(self, "witch_heavy_rounds", 0) > 0
            and self._q1_has_energy()
            and self.q1_cooldown_left() <= blackbird_coaxis.Q1_AFTER_SKILL
        )

    def _q1_has_energy(self) -> bool:
        """By the time the form was on field; its Q icon shows Q2, not Q1's energy."""

        return self.witch_field_time() >= blackbird_coaxis.Q1_ENERGY_AT

    def _witch_form_is_ending(self) -> bool:
        return self.witch_field_time() >= blackbird_coaxis.WITCH_Q2_AT

    def _string_goes_before_q2(self) -> bool:
        """What she left queued plays out first; only the end of the form cuts it off."""

        return not self._witch_form_is_ending() and (
            blackbird_coaxis.a5_stint_pending(self) or blackbird_coaxis.a3_continues(self)
        )

    def witch_q2_right_after_heavy(self) -> bool:
        """The stint just ended on a heavy (no A4 queued) and Q2 is due: cast it on the spot.

        Not when that heavy handed the field to a locked route (Dark Star with Requiem).
        """

        if not self.is_current_char or self.witch_axis_stage not in (
            blackbird_coaxis.STAGE_FIRST,
            blackbird_coaxis.STAGE_A3_QUEUED,
        ):
            return False
        planner = getattr(self.task, "combat_planner", None)
        has_route = getattr(planner, "has_strict_route", None)
        if callable(has_route) and has_route(self):
            return False
        return self.witch_q2_goes_next()

    def witch_q2_goes_next(self) -> bool:
        if not self.witch_q2_due() or self.sakiri_q_goes_now() or self.daffodill_breaks_boss():
            return False
        # Zankou's ultimate goes next and her Witch form supports it: Q2 would close it.
        return self._sakiri_buff_short() or not self.zankou_ultimate_next()

    def witch_q2_wanted(self) -> bool:
        """Q2 by her own clock (Q1's cooldown or the end of the form).

        An ultimate setup waiting for her E does not cut the form short: the overlap goes
        first (user rule), and on 2026-10-18 that cut fired Q2 on the A5 return, wasting the
        queued A4 and every enhanced E. Nor does it cut off the A5 of a string that broke and
        was left on its new A3.
        """

        if self.witch_axis_stage is None or not self.witch_q2_due():
            return False
        return not (
            getattr(self, "a5_owed_before_q2", False)
            and self.witch_axis_stage == blackbird_coaxis.STAGE_SECOND
            and self.witch_field_time() <= blackbird_coaxis.RESTARTED_FINISH_UNTIL
        )

    def lw_sound_dodge_block_reason(self):
        return blackbird_coaxis.dodge_block_reason(self)

    def lw_sound_dodge_delay(self):
        return blackbird_coaxis.dodge_delay(self)

    def prepare_for_sound_dodge(self):
        if getattr(self, "_coaxis_heavy_held", False):
            self.task.mouse_up()
            self._coaxis_heavy_held = False

    def requiem_cycle_full_on_field(self) -> bool:
        requiem = self.team_purple()
        return (
            requiem is not None
            and getattr(requiem, "is_current_char", False)
            and bool(requiem.is_cycle_full())
        )

    def wait_switch_cd(self):
        """The game only blocks switching back to the char just left; a relay leaves now."""

        if getattr(self, "_coaxis_switch_pending", False):
            return
        if self.is_current_char and self.setup_step() is SetupStep.SAKIRI:
            return
        super().wait_switch_cd()

    def switch_next_char(self, post_action=None, free_intro=False):
        on_field = None if self.is_current_char else self.task.get_current_char()
        if on_field is not None:  # Nitsa burst in her gap: the next switch is from Nitsa
            on_field.switch_next_char(post_action=post_action, free_intro=free_intro)
            return
        super().switch_next_char(post_action=post_action, free_intro=free_intro)
        if self.is_current_char:
            clear_coaxis_handoff(self)

    def setup_step(self) -> SetupStep:
        """Current step of the team's ultimate setup, derived from what is observable.

        Each change is logged once, so a round's path is in the log (user 2026-12-19).
        """

        step = self._derive_setup_step()
        if step is not getattr(self, "_logged_step", None):
            previous = getattr(self, "_logged_step", None)
            self._logged_step = step
            if previous is not None:
                self.logger.info(f"ultimate setup step {previous.value} -> {step.value}")
        return step

    def _derive_setup_step(self) -> SetupStep:
        if (
            getattr(self, "is_dead", False)
            or self.lw_skills_disabled_for_test()
            or self.team_purple() is None
        ):
            return SetupStep.INACTIVE
        config = self._lw_config()
        # Coaxis re-entry does not end the window or restart the burst setup.
        in_window = (
            self.left_field_time >= 0
            and (not self.is_current_char or bool(coordinated_axis_partners(self)))
            and self._elapsed(self.left_field_time) < config_seconds(config, DARK_STAR_HOLD)
        )
        opening_buff_pending = not self.opening_turn_complete and self._sakiri_buff_short()
        if (
            self.is_current_char
            and self.round_start < 0
            and not in_window
            and not opening_buff_pending
        ):
            return SetupStep.IDLE
        # User 2026-11-07: Zankou's ultimate (8x Requiem's) leads the round. Requiem's own
        # only needs Sakiri's buff: no flame, and Dark Star is whatever happens to be on.
        lead_ready, requiem_ready = self._round_ultimates_ready()
        if not self.opening_round_done:
            # Opening round as tuned: either main DPS ultimate keeps it going (Zankou's
            # off-field ultimate is not reliably read right after the combat starts).
            lead_ready = lead_ready or requiem_ready
        requiem_waits_for_sakiri = (
            not lead_ready and requiem_ready and self._sakiri_buff_short()
        )
        if lead_ready or opening_buff_pending or requiem_waits_for_sakiri:
            self.main_ult_missing_since = -1.0
        else:
            if self.round_start < 0 or self._main_ult_gone():
                if self.round_start >= 0 and self.opening_turn_complete:
                    self.opening_round_done = True
                self.round_start = -1.0
                self.main_ult_missing_since = -1.0
            # Not yet confirmed gone: the round keeps its timer but routes nothing meanwhile.
            return SetupStep.WINDOW if in_window and self.opening_turn_complete else SetupStep.IDLE
        if self.round_start < 0:
            self.round_start = self._stamp()
            self.logger.info("ultimate setup start")
        # User 2026-11-07: stored flame is the core, Sakiri's buff comes next, Dark Star is
        # extra. The flame and Sakiri's Q are waited for, up to a program guard; the buff is
        # read as it is now, so the read right before the cast decides.
        elapsed = self._elapsed(self.round_start)
        guarded = elapsed < self.SETUP_GUARD
        if requiem_waits_for_sakiri and not opening_buff_pending:
            if guarded:
                return SetupStep.SAKIRI
            self._log_guard_once("sakiri ultimate")
            return SetupStep.LATE
        if config_enabled(config, ZANKOU_FLAME) and self._flame_needed():
            if guarded:
                return SetupStep.FLAME
            self._log_guard_once("stored flame")
        if self._sakiri_buff_short():
            if guarded:
                return SetupStep.SAKIRI
            self._log_guard_once("sakiri ultimate")
        if in_window and self.opening_turn_complete:
            return SetupStep.WINDOW
        if elapsed >= config_seconds(config, ROUND_SETUP) or self._round_missed_its_window(config):
            return SetupStep.LATE
        if self._zankou_follows_opening_q1():
            return SetupStep.LATE  # no further Dark Star between her Q1 and his ultimate
        # Dark Star last, and only when it can open right away: Blackbird's E fills her
        # ring, or a ring already known full (on field, or hers kept for after the heavy).
        # The opening round too (user 2026-12-19: Dark Star never holds Zankou's ultimate;
        # it opens first only when it can open now).
        # In the Witch form her entries play its stints, not the plain E (live 23:55: Zankou's
        # ultimate waited the full 12s for a Dark Star nobody opened, Sakiri's buff ran out
        # and the round started over).
        in_witch_form = bool(self.in_ult) or self.witch_axis_stage is not None
        if (self.skill_available() and not in_witch_form) or self._dark_star_ring_on_field():
            return SetupStep.OPEN
        if getattr(self, "dark_star_after_heavy", False):
            return SetupStep.OPEN_WAIT  # her full ring opens it right after the heavy
        return SetupStep.LATE

    def _dark_star_ring_on_field(self) -> bool:
        """Requiem or Blackbird on field with a full ring: the next switch opens Dark Star."""

        requiem = self.team_purple()
        for char in (requiem, self):
            if char is not None and getattr(char, "is_current_char", False):
                return bool(char.is_cycle_full())
        return False

    def _log_guard_once(self, what: str) -> None:
        if getattr(self, "guard_logged_round", None) == self.round_start:
            return
        self.guard_logged_round = self.round_start
        self.logger.info(
            f"ultimate setup: still no {what} after {self.SETUP_GUARD:.0f}s (program guard); "
            "the ultimates go without it"
        )

    def _round_missed_its_window(self, config) -> bool:
        """The round's ultimates were ready inside a Dark Star window whose time ran out.

        Live 2026-11-04 23:45: Zankou's Q, ready since the window, came in 0.5s after its
        10s and waited 42s for the next round's setup. Only ultimates that turn ready after
        a window wait for the next Dark Star.
        """

        if self.left_field_time < 0 or self.round_start < self.left_field_time:
            return False
        hold = config_seconds(config, DARK_STAR_HOLD)
        if self._elapsed(self.left_field_time) < hold:
            return False
        round_began_after = self._elapsed(self.left_field_time) - self._elapsed(self.round_start)
        return round_began_after < hold

    def _main_ult_gone(self) -> bool:
        """A main DPS ultimate read as not ready for a while, not just one frame.

        Live 2026-11-04: single misread frames (0.70, 0.69 for a ready ultimate) ended
        the round twice, so its ROUND_SETUP cap restarted and never came.
        """

        if self.main_ult_missing_since < 0:
            self.main_ult_missing_since = self._stamp()
        return self._stamp() - self.main_ult_missing_since >= self.MAIN_ULT_GONE_CONFIRM

    def _sakiri_buff_short(self) -> bool:
        """Whether Sakiri's ATK buff is off now (user 2026-11-07: it is there or not at the
        cast; no lead time is guessed)."""

        sakiri = self.team_sakiri()
        if sakiri is None:
            return False
        if (
            self.opening_turn_complete
            and nitsa_blackbird_axis.gap_nitsa(self) is not None
            and not sakiri.ultimate_available()
        ):
            # Report 367, 2026-12-31: she stood 13.8s to charge it and dealt 0.21 million.
            return False
        remaining = SAKIRI_BUFF_DURATION - self.task.lw_game_seconds_since(
            getattr(sakiri, "last_ultimate_time", -1.0)
        )
        return remaining <= 0

    def _flame_needed(self) -> bool:
        """Whether this round stops for Zankou's stored flame.

        The first round always takes it: Zankou's combat-entry cycle makes it one swap,
        and his off-field ultimate is not reliably readable right after combat starts.
        Later rounds only stop for it when Zankou casts his ultimate in the round.
        """

        zankou = self.team_zankou()
        if zankou is None or getattr(zankou, "lw_stored_flame", False):
            return False
        return not self.dark_star_opened or self.zankou_ultimate_ready()

    def _round_ultimates_ready(self) -> tuple[bool, bool]:
        """(the leading ultimate, Requiem's): Zankou's leads; without Zankou, Requiem's.

        The round is evaluated many times per planner pass; read the portraits once a frame.
        """

        frame = getattr(self.task, "frame", None)
        if frame is not None and frame is self._main_ult_frame:
            return self._main_ult_ready

        def ready(char):
            return char is not None and not getattr(char, "is_dead", False) and bool(
                char.ultimate_available()
            )

        zankou, requiem = self.team_zankou(), self.team_requiem()
        requiem_ready = ready(requiem)
        lead_ready = self.zankou_ultimate_ready() if zankou is not None else requiem_ready
        self._main_ult_frame = frame
        self._main_ult_ready = (lead_ready, requiem_ready)
        return self._main_ult_ready

    def _alive_mate(self, cls):
        for char in getattr(self.task, "chars", None) or ():
            if isinstance(char, cls) and char is not self and not getattr(char, "is_dead", False):
                return char
        return None

    def team_sakiri(self):
        from src.lw.combat_templates import SakiriBuffSupport

        return self._alive_mate(SakiriBuffSupport)

    def team_zankou(self):
        from src.lw.zankou_main_dps import ZankouMainDps

        return self._alive_mate(ZankouMainDps)

    def team_requiem(self):
        from src.char.Requiem import Requiem

        return self._alive_mate(Requiem)

    def team_purple(self):
        """The purple partner of the round's ring reactions (Zankou's Scorch, Dark Star).

        Requiem, or without her the Daffodill template (user 2026-11-07: same switch routing).
        Only the routing follows this partner; main DPS ultimate rules stay Requiem's.
        """

        from src.lw.daffodill_sub_dps import DaffodillSubDps

        return self.team_requiem() or self._alive_mate(DaffodillSubDps)

    def requiem_return_locked(self) -> bool:
        """The game refuses a switch back to Requiem right after her real skill."""

        requiem = self.team_requiem()
        locked = getattr(requiem, "real_skill_return_locked", None)
        return callable(locked) and locked() is True

    def team_current(self):
        for char in getattr(self.task, "chars", None) or ():
            if char is not None and getattr(char, "is_current_char", False):
                return char
        return None

    def lw_portrait_unreliable(self) -> bool:
        # The Witch form redraws her team portrait (slot score about 0.45 in game logs),
        # already during the Q1 that opens it.
        return bool(self.in_ult) or self.witch_q1_casting

    def lw_skill_on_cd(self) -> bool:
        return bool(self.task.has_cd("skill"))

    def click_ultimate(self, *args, **kwargs):
        """An overlap Q1 (press, cutscene and Q1 stint) plays out without combat checks."""

        if not self.witch_q1_pending:
            return super().click_ultimate(*args, **kwargs)
        with overlap_stint(self):
            return super().click_ultimate(*args, **kwargs)

    def lw_skill_icon_ratio(self) -> float:
        """White share of the skill box, 0 while it shows a cooldown number."""

        if self.lw_skill_on_cd():
            return 0.0
        return self._skill_icon_white()

    def _skill_icon_white(self) -> float:
        task = self.task
        return task.calculate_color_percentage(text_white_color, task.get_box_by_name("box_skill"))

    DARK_STAR_WAIT_ATTACK_INTERVAL = 0.1

    def lw_strict_route_wait(self) -> bool:
        """RU waits a route on her ring with 0.15s of normals per loop; hers runs to the end."""

        context = self._combat_context
        if not self.stint_opens_dark_star or context is None:
            return False
        self._attack_while_dark_star_ring_fills(context)
        return True

    def _attack_while_dark_star_ring_fills(self, context) -> None:
        """Normals every 0.1s while the Dark Star route waits for her full ring.

        User 2026-11-17: a wait in combat attacks. It used to return at once, leaving one
        normal per combat loop (about 0.55s: 5 normals in a 3s wait). Ends once the ring
        reads full (the planner then switches to Requiem), the route is gone (fulfilled or
        expired), or she cannot attack (switched out, animation, out of the team).
        """
        from src.lw.dark_star_ring_diag import RingWaitDiag

        diag = RingWaitDiag(self)
        # Program guard over the route's own 3s: the loop never outlives a route it lost.
        deadline = self._stamp() + self.DARK_STAR_REACTION_WAIT + 0.5
        # RU expires the route only when the planner settles; its deadline is checked here.
        route_over = getattr(self, "_dark_star_route_over", None) or (lambda: False)
        while context.has_strict_route() and not route_over() and self._stamp() < deadline:
            tick = self._stamp()
            self.task.next_frame()
            ring_full = bool(self.is_cycle_full())
            diag.tick(ring_full)
            if ring_full or not self.fill_idle_attack(self.DARK_STAR_WAIT_ATTACK_INTERVAL):
                return
            self.sleep(max(0.0, self.DARK_STAR_WAIT_ATTACK_INTERVAL - (self._stamp() - tick)))

    @staticmethod
    def _stamp() -> float:
        # Same clock as the freeze records behind time_elapsed_accounting_for_freeze.
        return clock.now()

    def _elapsed(self, since: float) -> float:
        return self.time_elapsed_accounting_for_freeze(since)

    def switch_out(self):
        clear_coaxis_handoff(self)
        self.q1_switch_out_pending = False
        if self.witch_axis_stage is not None and self.witch_stint_start >= 0:
            on_field = self._elapsed(self.witch_stint_start)
            if self.witch_stint_end >= self.witch_stint_start:
                # Stop at her last input: a slow switch afterwards is not Witch time.
                hand_off = self._elapsed(self.witch_stint_end)
                if hand_off >= 1.0:
                    self.logger.info(
                        f"blackbird witch time excludes a {hand_off:.2f}s hand-off"
                    )
                on_field -= hand_off
            self.witch_field_used += max(0.0, on_field)
            self.witch_stint_start = -1.0
            if self.witch_axis_stage == blackbird_coaxis.STAGE_OPENED:
                # The Q1 stint left on the Dark Star route without its hand-off stint.
                self.witch_axis_stage = blackbird_coaxis.stage_after_q1(self)
        if self.witch_axis_stage == blackbird_coaxis.STAGE_A3_QUEUED:
            self.a3_left_at = self._stamp()  # the stand-in is on field from now
        super().switch_out()
        self._finish_dark_star_relay()

    def _finish_dark_star_relay(self):
        self.stint_opens_dark_star = False

    def lw_switch_in_started(self):
        """The switch back to her starts: the stand-in's field time ends here."""

        super().lw_switch_in_started()
        self.switch_in_requested_at = self._stamp()

    def lw_on_element_reaction(self, other):
        """Open the window only after a confirmed ring reaction with Requiem."""

        if other is not self.team_purple():
            return
        self.left_field_time = self._stamp()
        self.round_start = -1.0
        # Dark Star is open now, whichever switch made the ring reaction. Live 2026-11-13
        # 23:49 and 11-17 01:32: a dodge broke her A5 string, RU's element reaction took her
        # full ring to Requiem, and the Dark Star still owed after her next heavy waited 3s
        # for a ring that was spent.
        self.dark_star_after_heavy = False
        if not self.dark_star_opened:
            self.logger.info("first dark star of the combat opened")
        self.dark_star_opened = True

    def reset_state(self):
        super().reset_state()
        self._reset_dark_star_state()

    _COMBAT_STATE_FIELDS = (
        "left_field_time",
        "round_start",
        "opening_round_done",
        "dark_star_opened",
        "first_dark_star_tried",
        "a3_left_at",
        "in_ult",
        "opening_turn_complete",
        "opening_q1_at",
        "witch_axis_stage",
        "witch_field_used",
        "witch_heavy_rounds",
        "witch_q1_at",
    )

    def lw_export_combat_state(self) -> dict:
        state = {name: getattr(self, name) for name in self._COMBAT_STATE_FIELDS}
        state["session"] = getattr(self, "state_session", None)
        return state

    def lw_import_combat_state(self, state: dict) -> None:
        """Carry the state over a team reload inside the same combat only.

        RU resets only the character on field at combat end, so after a restarted fight
        an off-field Blackbird would bring her Witch form and its used time along.
        """

        if state.get("session") is not getattr(self.task, "combat_session", None):
            if state.get("in_ult") or state.get("witch_axis_stage") is not None:
                self.logger.info("blackbird state from an earlier combat dropped")
            return
        for name in self._COMBAT_STATE_FIELDS:
            if name in state:
                setattr(self, name, state[name])

    def on_combat_end(self, chars):
        super().on_combat_end(chars)
        self._reset_dark_star_state()

    def _reset_dark_star_state(self):
        clear_coaxis_handoff(self)
        self._coaxis_heavy_held = False
        self.in_ult = False
        self.left_field_time = -1.0
        self.round_start = -1.0
        self.opening_round_done = False
        self.main_ult_missing_since = -1.0
        self.stint_opens_dark_star = False
        self.dark_star_opened = False
        self.first_dark_star_tried = False
        self.a3_left_at = -1.0
        self.gap_leaves_after = None
        self.switch_in_requested_at = -1.0
        self.q1_retry_after = -1.0
        self.q1_switch_out_pending = False
        self.opening_turn_complete = False
        self.opening_q1_at = -1.0
        self.witch_axis_stage = None
        self.witch_field_used = 0.0
        self.witch_heavy_rounds = 0
        self.witch_q1_at = -1.0
        self.witch_stint_start = -1.0
        self.witch_q1_tail_stage = None
        self.witch_stint_end = -1.0
        self.heavy_tail_running = False
        self.enhanced_skill_key_at = None
        self.dark_star_after_heavy = False
        self.witch_q1_pending = False
        self.witch_q1_casting = False
        self.sakiri_ult_seen = None
        self._main_ult_frame = None
        self._main_ult_ready = (False, False)
        self._logged_step = None

    def _lw_config(self):
        get_task_by_class = getattr(getattr(self, "task", None), "get_task_by_class", None)
        if not callable(get_task_by_class):
            return None

        from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask

        try:
            config_task = get_task_by_class(RequiemCombatConfigTask)
        except (LookupError, RuntimeError, TypeError):
            return None
        config = getattr(config_task, "config", None)
        return config if hasattr(config, "get") else None
