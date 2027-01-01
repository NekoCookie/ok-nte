"""[lw] Nitsa main-DPS template: her whole burst in one stay, under the supports' buffs.

The rotation (user 2026-12-27), every round alike: Nitsa fills her thoughts first, overlapping
with Requiem (``nitsa_requiem_axis``) wherever she used to play her normals alone, then Sakiri
Q+E, Requiem Q+E, Nitsa's burst and Q; Haniel comes after it. A video opens with the supports
and Nitsa's Q instead, which delays the first burst (simulated 3.5s slower). Her set needs 100
thoughts first (E 30, five normals 40), then E enters Hyperempathy, three more E give three
layers, the held attack (Checkmate) spends them and strengthens her Q.

What battle reports showed that day:

- The thoughts stay while she is off field, so she fills them before Sakiri's Q and only
  the burst itself (about 8s) runs under the buffs.
- Sakiri's Q is the buff that counts (her attack 2411 -> 3532, 20s); Haniel's adds about 180
  attack and crit damage for 10s, her E about 200 attack for 12s, its clock stopped during
  her Q. Ultimate time stops pause all of them.
- During Hyperempathy no thoughts are gained and the ordinary E only costs time.

The step of the round is derived from what is observable, never stored; every wait is bounded.
"""

from dataclasses import replace
from enum import Enum

from src.char.Nitsa import Nitsa
from src.combat.planner import ActionSlot, ActionTag, FieldClaim, Planner
from src.lw import game_clock
from src.lw.coaxis import coordinated_axis_partners, partner_switch_in_ready
from src.lw.combat_test_policy import LWCombatTestPolicyMixin
from src.lw.gap_fill import choose_filler, own_turn_waits
from src.lw.nitsa_gauge import NitsaGauge, read_nitsa_gauge
from src.lw.nitsa_requiem_axis import (
    FREE_REACTION_FROM,
    FREE_REACTION_UNTIL,
    STRING_KEPT,
    nitsa_fifth_waits,
    nitsa_overlap_partner,
    nitsa_quick_skill,
    nitsa_string,
    switched_in_at,
)
from src.lw.own_health import low_health

SAKIRI_BUFF = 20.0
# Seconds since Sakiri's Q, without ultimate time stops.
REQUIEM_UNTIL = 3.5
REQUIEM_LEAVES = 6.0  # already on field, she still gets her Q out until then
# Sakiri's Q came back after 28s at the earliest (24 fights). Full before this age of it, Nitsa
# bursts at once: waiting cost 13s and a whole burst (live 2026-12-27 06:39:16).
SAKIRI_SOON = 22.0
REACTION_PASSIVE_CD = 18.0  # her passive makes most of a reaction, 300k or more


class Step(Enum):
    OFF = "off"  # no round in this team: she bursts whenever she is full
    IDLE = "idle"  # not full, no support ultimate waiting
    CHARGE = "charge"  # Sakiri's Q waits for her thoughts
    FILL = "fill"  # on field until Requiem can come back for the free reaction
    FREE = "free"  # Requiem comes back for it
    WAIT = "wait"  # full, waiting for Sakiri's Q
    SAKIRI = "sakiri"
    REQUIEM = "requiem"
    BURST = "burst"
    ULTIMATE = "ultimate"  # her kept Q, right after Sakiri's


def team_nitsa(char) -> "NitsaMainDps | None":
    for mate in getattr(getattr(char, "task", None), "chars", None) or ():
        if isinstance(mate, NitsaMainDps) and not getattr(mate, "is_dead", False):
            return mate
    return None


def nitsa_allows_switch_in(char) -> bool:
    """During a round only the character whose step it is comes in."""

    nitsa = team_nitsa(char)
    if nitsa is None or getattr(char, "is_current_char", False):
        return True
    step = nitsa.round_step()
    if char is nitsa:
        return step in (
            Step.OFF, Step.IDLE, Step.CHARGE, Step.FILL, Step.BURST, Step.ULTIMATE
        )  # fmt: skip
    if nitsa.lw_gap_open() and not nitsa.charged and (taker := nitsa.gap_taker()) is not None:
        return char is taker  # the gap is for stealing; ultimates wait for her fifth normal
    if step is Step.SAKIRI:
        return char is nitsa.team_sakiri()
    if step in (Step.REQUIEM, Step.FREE):
        return char is nitsa.team_requiem()
    if step is Step.CHARGE and char is nitsa.team_requiem():
        return nitsa_overlap_partner(char) is nitsa
    if (
        step is not Step.OFF
        and char is nitsa.team_haniel()
        and (nitsa.ring_waits_for_requiem() or nitsa.buff_waits_for_burst())
    ):
        return False
    return step not in (Step.CHARGE, Step.FILL, Step.BURST, Step.ULTIMATE)


def nitsa_holds_ultimate(char) -> bool:
    """The supports' and Requiem's Q belong to the round."""

    nitsa = team_nitsa(char)
    if nitsa is None or char is nitsa:
        return False
    if char is nitsa.team_sakiri():
        return nitsa.round_step() not in (Step.OFF, Step.SAKIRI)
    if char is nitsa.team_haniel():
        # Her ready Q asks for the field ahead of an element reaction, so it stays hidden until
        # Nitsa has handed her full ring to Requiem (300k or more each time).
        step = nitsa.round_step()
        if step is Step.OFF:
            return False
        return (
            step not in (Step.IDLE, Step.WAIT)
            or nitsa.ring_waits_for_requiem()
            or nitsa.buff_waits_for_burst()
        )
    return nitsa_keeps_requiem_for_buff(char)


def nitsa_keeps_requiem_for_buff(char) -> bool:
    """While Nitsa fills up with Sakiri's Q ready, Requiem only overlaps; her Q and E come next."""

    nitsa = nitsa_overlap_partner(char)
    if nitsa is None or char is not nitsa.team_requiem():
        return False
    step = nitsa.round_step()
    # Sakiri may also be called for Nitsa's kept Q, before the thoughts are full.
    return step is Step.CHARGE or (step is Step.SAKIRI and not nitsa.charged)


def nitsa_skips_sakiri_skill(char) -> bool:
    """In the opening Sakiri only brings her Q: her E would take the time of Nitsa's own E."""

    nitsa = team_nitsa(char)
    return nitsa is not None and nitsa.opening_runs()


def requiem_overlap_claims(requiem) -> list:
    """Requiem's turn in the round, or her next stint of the overlap."""

    nitsa = nitsa_overlap_partner(requiem)
    if nitsa is None or requiem.is_current_char:
        return []
    step = nitsa.round_step()
    if step in (Step.REQUIEM, Step.FREE):
        return [FieldClaim.strict(reason=f"nitsa {step.value}")]
    if nitsa.is_current_char and step in (Step.OFF, Step.IDLE, Step.CHARGE):
        return [FieldClaim.normal(reason="requiem overlaps with nitsa")]
    return []


def zankou_overlap_claims(zankou) -> list:
    """His heavy after each short stay of hers; a full Nitsa bursts first."""

    nitsa = team_nitsa(zankou)
    if (
        nitsa is None
        or zankou.is_current_char
        or not nitsa.is_current_char
        or not nitsa.overlaps_with_zankou()
    ):
        return []
    return [FieldClaim.normal(reason="zankou overlaps with nitsa")]


def nitsa_wants_field(char) -> bool:
    """Whether another main DPS should not stay on field by default."""

    nitsa = team_nitsa(char)
    if nitsa is None or nitsa is char or nitsa.rides_along():
        return False
    return nitsa.round_step() is not Step.WAIT


class NitsaMainDps(LWCombatTestPolicyMixin, Nitsa):
    en_name = "Nitsa Main DPS"
    cn_name = "妮夏主C"

    CHARGE_LIMIT = 8.0  # one stay; E, five normals and E take about 7.5s
    SKILL_COOLDOWN = 16.0
    LW_ULTIMATE_STOP = game_clock.NITSA_STOP
    CHARGE_GUARD = 15.0  # Sakiri's ready Q waits no longer than this for her
    WAIT_LIMIT = 5.0  # full for this long without Sakiri's Q: burst without it
    SKILL_CD = 16.0
    INPUT_INTERVAL = 0.15
    ENTER_LIMIT = 2.5
    STAGES_LIMIT = 6.0
    CHECKMATE_LIMIT = 8.0
    CHECKMATE_STARTS = 1.5  # the heart lights about 0.5s into a hold that took
    CHECKMATE_WHOLE = 3.3  # with the heart lit already, only its end can be seen
    CHECKMATE_LAST_HIT = 1.9  # after the heart lights; the last hit is most of its damage
    LOST_CONFIRM = 0.6
    OPENING_LIMIT = 8.0
    MATES_QUIET = 1.0  # Blackbird and Zankou without an ultimate for this long: her turn
    # The third stage starts about 1.2s after the second layer; its layer lights at once and
    # its hit follows 0.9s later.
    THIRD_STAGE_FROM = 1.1
    THIRD_STAGE_LATEST = 2.6
    THIRD_STAGE_HIT = 1.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._reset_round()

    def reset_state(self):
        super().reset_state()
        self._reset_round()

    def _reset_round(self):
        self.charged = False
        self.charged_at = -1.0
        self.sakiri_waits_since = -1.0
        self._logged_step = None
        self._opening_at = None  # -1: this combat starts without the opening
        self._opening_done = False
        self._heart_kept = False  # Checkmate strengthened her Q and it has not gone out yet
        self._second_layer_at = self._third_layer_at = -1.0
        self._ready_frame = None
        self._ready = {}
        self.switch_in_key_at = -1.0
        self.string_left_at = -1.0
        self._gap_filler = None
        self.unheard_strings = 0
        self.last_reaction_at = -1.0
        self.last_burst_at = -1.0
        self.mates_busy_at = -1.0
        self.gap_points = 0  # with Blackbird (nitsa_blackbird_axis): off field, not readable

    # With Blackbird

    def rides_along(self) -> bool:
        """In Blackbird's team she stays off field while the others have their ultimates.

        One fight each on 2026-12-27 with Zankou, Blackbird and Daffodill: a 17s stay of hers
        and Blackbird's Witch form in its place dealt about the same without ultimate time
        stops (30s and 31s); her ultimate's stop made the fight 6s longer to watch.

        Outside the Abyss a fight can start with nobody's ultimate ready (user 2026-12-27).
        Then she fills up and bursts, which charges the others too: simulated 25s instead of
        30s for 2 million health. A portrait misread for a moment does not call her in.
        """

        from src.lw.blackbird_sub_dps import team_blackbird

        blackbird = team_blackbird(self)
        if blackbird is None or getattr(blackbird, "is_dead", False):
            return False
        now = self.now()
        if self._mates_have_ultimates(blackbird) or self.mates_busy_at < 0:
            self.mates_busy_at = now
        return now - self.mates_busy_at < self.MATES_QUIET

    def overlaps_with_zankou(self) -> bool:
        """Filling up while nobody has an ultimate, she and Zankou take turns.

        User 2026-12-27: Blackbird has no overlap outside her Witch form, so the gap in Zankou's
        axis is Nitsa's. Simulated 53s instead of 58s alone for 5 million health.
        """

        from src.lw.blackbird_sub_dps import team_blackbird

        blackbird = team_blackbird(self)
        zankou = None if blackbird is None else blackbird.team_zankou()
        return (
            zankou is not None
            and bool(coordinated_axis_partners(zankou))
            and not self.rides_along()
        )

    def lw_gap_filler(self):
        """Who comes in while her fourth normal lands off field (``gap_fill``).

        Reports of 2026-12-27: with a mate in between, the fifth normal comes 2.20s after the
        third instead of 2.06s. Requiem and Zankou have their own overlap with her; while the
        game refuses Requiem after her real skill (3.2s) anybody else may come in.

        With a full ring only somebody who does not react with her (user 2026-12-27): the ring
        stays for Requiem after the fifth normal, and the entry of a reaction is too long here.
        """

        if not self.is_current_char:
            # Settled when she left: the filler's cast must not change who fills this gap.
            return self._gap_filler if self.lw_gap_open() else None
        ring = self._ring_is_ready()
        if (
            self.charged
            or self.round_step() not in (Step.OFF, Step.IDLE, Step.CHARGE)
            or (self._overlap_requiem() is not None and not ring)
            or self._blackbird() is not None
        ):
            self._gap_filler = None
        else:
            self._gap_filler = choose_filler(
                self,
                self._ultimate_on_screen,
                allowed=lambda mate: not (ring and self.task.can_element_react(self, mate)),
            )
        return self._gap_filler

    def _overlap_requiem(self):
        """Requiem while she overlaps with her and the game lets her come."""

        requiem = self.team_requiem()
        if (
            requiem is None
            or nitsa_overlap_partner(requiem) is not self
            or requiem.real_skill_return_locked()
        ):
            return None
        return requiem

    def gap_taker(self):
        return self.lw_gap_filler() or self._overlap_requiem()

    def _ring_is_ready(self) -> bool:
        """The next switch is a ring reaction. Its entry alone takes a second, too long for the
        gap: 13 of 81 on 2026-12-27 came in that way, each cost her fifth normal.

        Not asked: may the mate come in now. That question ends up here again.
        """

        return self.is_cycle_full() and any(
            self.task.can_element_react(self, mate)
            for mate in self.task.chars
            if mate is not None and mate is not self and not getattr(mate, "is_dead", False)
        )

    def _plays_the_fifth_herself(self) -> bool:
        return self._ring_is_ready() and self.lw_gap_filler() is None

    def _mate_turn_waits(self) -> bool:
        """After her fifth normal: somebody comes in for a reaction, an ultimate or a longer E."""

        if self._kept_ultimate_step():
            return True
        if self.is_cycle_full() and self.task.find_element_reaction_target(self) is not None:
            return True
        requiem = self._overlap_requiem()
        for mate in self.task.chars:
            if mate is None or mate is self or getattr(mate, "is_dead", False):
                continue
            # Requiem's skills go out in the gap itself, only her Q takes a turn.
            waits = mate.ultimate_available() if mate is requiem else own_turn_waits(mate)
            if waits and partner_switch_in_ready(mate):
                return True
        return False

    def lw_gap_open(self) -> bool:
        return nitsa_fifth_waits(self)

    def lw_gap_closes_at(self) -> float:
        return self.string_left_at + STRING_KEPT

    def _blackbird(self):
        from src.lw.blackbird_sub_dps import team_blackbird

        return team_blackbird(self)

    def _mates_have_ultimates(self, blackbird) -> bool:
        return bool(
            blackbird.in_ult
            or blackbird.round_start >= 0
            or self._ultimate_on_screen(blackbird)
            or blackbird.zankou_ultimate_ready()
        )

    def describe_role(self):
        profile = super().describe_role()
        if not self.rides_along():
            return profile
        return replace(
            profile,
            field_preference=Planner.FieldPreference.SETUP_ONLY,
            max_field_time=0,
        )

    def _ride_along_plan(self):
        """No claim on the field; when she is on it, her ready Q and nothing else.

        Blackbird's second ultimate is not held for a burst that does not come.
        """

        plan = self.plan()
        self.register_ultimate(plan, can_execute=lambda: self.is_current_char)
        return plan

    # Round

    def _mate(self, cls):
        for char in getattr(self.task, "chars", None) or ():
            if isinstance(char, cls) and not getattr(char, "is_dead", False):
                return char
        return None

    def team_sakiri(self):
        from src.lw.combat_templates import SakiriBuffSupport

        return self._mate(SakiriBuffSupport)

    def team_haniel(self):
        """The other buff support, whoever it is."""

        from src.lw.combat_templates import BuffSupport, SakiriBuffSupport

        for char in getattr(self.task, "chars", None) or ():
            if (
                isinstance(char, BuffSupport)
                and not isinstance(char, SakiriBuffSupport)
                and not getattr(char, "is_dead", False)
            ):
                return char
        return None

    def team_requiem(self):
        from src.char.Requiem import Requiem

        return self._mate(Requiem)

    def _elapsed(self, start) -> float:
        return self.task.time_elapsed_accounting_for_freeze(start)

    def _ultimate_on_screen(self, char) -> bool:
        """The mate's Q as shown, ignoring that the round holds it back."""

        frame = getattr(self.task, "frame", None)
        # In a tuple: plan.register() compares every attribute of hers with a method, and a bare
        # frame made that raise (live 2026-12-27 08:12:46, the auto combat stopped).
        if frame is None or self._ready_frame is None or frame is not self._ready_frame[0]:
            self._ready_frame, self._ready = (frame,), {}
        if char.index not in self._ready:
            if char.is_current_char:
                ready = self.task.available("ultimate")
            else:
                ready = self.task.ultimate_available(char.index)
            self._ready[char.index] = bool(ready)
        return self._ready[char.index]

    def round_step(self) -> Step:
        step = self._derive_step()
        if step is not self._logged_step:
            previous, self._logged_step = self._logged_step, step
            if previous is not None:
                self.logger.info(f"nitsa round {previous.value} -> {step.value}")
        return step

    def _derive_step(self) -> Step:
        from src.lw.blackbird_sub_dps import team_blackbird

        sakiri = self.team_sakiri()
        if (
            getattr(self, "is_dead", False)
            or self.lw_skills_disabled_for_test()
            or sakiri is None
            or team_blackbird(self) is not None  # that team runs its own ultimate setup
        ):
            return Step.OFF
        sakiri_ready = self._ultimate_on_screen(sakiri)
        requiem = self.team_requiem()
        overlap = requiem is not None and nitsa_overlap_partner(requiem) is self
        if overlap:
            step = self._opening_step(requiem, sakiri, sakiri_ready)
            if step or (step := self._free_reaction_step(requiem)):
                return step
        if not self.lw_gap_open() and (step := self._kept_ultimate_step(sakiri_ready)):
            return step
        buff_age = self._buff_age(sakiri)
        on_field = requiem is not None and requiem.is_current_char
        if (
            buff_age < (REQUIEM_LEAVES if on_field else REQUIEM_UNTIL)
            and not (self.charged and self.is_current_char)  # do not send her off again
            and self._requiem_ready()
        ):
            return Step.REQUIEM
        if not self.charged:
            if not sakiri_ready:
                self.sakiri_waits_since = -1.0
                return Step.IDLE
            if self.sakiri_waits_since < 0:
                self.sakiri_waits_since = self.now()
            waited = self._elapsed(self.sakiri_waits_since)
            return Step.CHARGE if waited < self.CHARGE_GUARD else Step.OFF
        self.sakiri_waits_since = -1.0
        if buff_age < SAKIRI_SOON:
            return Step.BURST
        if sakiri_ready:
            return Step.SAKIRI
        return Step.WAIT if self._elapsed(self.charged_at) < self.WAIT_LIMIT else Step.BURST

    def _kept_ultimate_step(self, sakiri_ready: bool | None = None) -> Step | None:
        """A burst without Sakiri's buff keeps the strengthened Q; her Q then comes at once.

        Damage in the reports of 2026-12-27: 249k without the buff, 389k with it, 546k with it
        after a second Checkmate. Waiting for that second one held a ready Q for about 30s, and
        live 21:25:08 the boss was dead by then. Her energy is back one burst later (79 of 85),
        so two are worth more than one stronger. If she fills up before Sakiri is ready the
        second Checkmate comes first, as before.
        """

        if self.charged or not self._heart_kept or not self._ultimate_on_screen(self):
            return None
        if self.buffed():
            return Step.ULTIMATE
        if sakiri_ready is None:
            sakiri = self.team_sakiri()
            sakiri_ready = sakiri is not None and self._ultimate_on_screen(sakiri)
        return Step.SAKIRI if sakiri_ready else None

    def opening_runs(self) -> bool:
        at = self._opening_at
        return at is not None and at >= 0 and self._elapsed(at) < self.OPENING_LIMIT

    def _opening_step(self, requiem, sakiri, sakiri_ready: bool) -> Step | None:
        """Requiem's real skill, Sakiri's Q, Nitsa's E, then Requiem's free reaction with her Q.

        Otherwise her real skill first goes out right before a burst, too late for the free
        reaction: none in 9 fights on the evening of 2026-12-27. Two fights with this opening had
        72 and 81 (x10k) damage after 10s against 14 to 22 before.
        """

        if self._opening_at is None:
            ready = (
                sakiri_ready
                and not self.charged
                and requiem.real_skill_cast_at() < 0
                and requiem.skill_available()
            )
            self._opening_at = self.now() if ready else -1.0
        if self._opening_done or not self.opening_runs():
            return None
        cast_at = requiem.real_skill_cast_at()
        if not self.charged:
            if cast_at < self._opening_at:
                return Step.REQUIEM
            if sakiri.last_ultimate_time < cast_at:
                return Step.SAKIRI
        self._opening_done = True  # the free reaction step takes over
        return None

    def _requiem_ready(self) -> bool:
        requiem = self.team_requiem()
        return (
            requiem is not None
            and not requiem.real_skill_return_locked()
            and (self._ultimate_on_screen(requiem) or requiem.skill_available())
        )

    def _free_reaction_step(self, requiem) -> Step | None:
        """Between Requiem's real skill and her return for the free reaction."""

        cast_at = requiem.real_skill_cast_at()
        if cast_at < 0 or requiem.last_perform > cast_at:
            return None  # she has been back already
        age = self._elapsed(cast_at)
        back_at = max(0.0, FREE_REACTION_FROM - age)
        if self.charged or self._elapsed(self.last_reaction_at) + back_at < REACTION_PASSIVE_CD:
            return None  # a burst is worth more; without her passive the reaction is weak
        if requiem.is_current_char or age < FREE_REACTION_FROM:
            return Step.FILL
        return Step.FREE if age < FREE_REACTION_UNTIL else None

    def lw_on_element_reaction(self, other):
        self.last_reaction_at = self.now()

    def ring_waits_for_requiem(self) -> bool:
        """Nitsa on field with a full ring that Requiem can come in on."""

        requiem = self.team_requiem()
        return (
            self.is_current_char
            and requiem is not None
            and not requiem.real_skill_return_locked()
            and self.is_cycle_full()
        )

    def buffed(self) -> bool:
        sakiri = self.team_sakiri()
        return sakiri is not None and self._buff_age(sakiri) < SAKIRI_BUFF

    def _buff_age(self, sakiri) -> float:
        return self.task.lw_game_seconds_since(sakiri.last_ultimate_time)

    def buff_waits_for_burst(self) -> bool:
        """Sakiri's buff is running and Nitsa has not burst under it yet."""

        return self.buffed() and self.last_burst_at < self.team_sakiri().last_ultimate_time

    def lw_can_switch_in(self):
        return nitsa_allows_switch_in(self)

    def lw_sound_dodge_block_reason(self):
        """No automatic dodge while the third stage is on its way to hit.

        Reports of 2026-12-27: a dodge there cost the stage 5 times out of 5 (about 150k each),
        and none of the 21 bursts without one missed it.
        """

        now = self.now()
        if self._third_layer_at >= 0:
            blocked = now - self._third_layer_at < self.THIRD_STAGE_HIT
        else:
            since = now - self._second_layer_at
            blocked = (
                self._second_layer_at >= 0
                and self.THIRD_STAGE_FROM <= since < self.THIRD_STAGE_LATEST
            )
        # Live 2026-12-27 18:23:00: with 355 health left the hit she did not dodge killed her.
        return "nitsa third stage" if blocked and not low_health(self.task.frame) else None

    # Plan

    def combat_plan(self):
        if self.lw_skills_disabled_for_test():
            return self.plan()
        if self.rides_along():
            return self._ride_along_plan()
        turn = self.planner_action(
            tags={ActionTag.LEGACY_COMBO, ActionTag.DAMAGE, ActionTag.FIELD_TIME},
            slot=ActionSlot.LEGACY_COMBO,
            execute=lambda _: self._turn(),
            name=f"{self}_turn",
            reason="nitsa fills her thoughts or bursts",
        )
        claims = []
        if not self.is_current_char:
            step = self.round_step()
            if step in (Step.BURST, Step.CHARGE, Step.FILL, Step.ULTIMATE):
                claims.append(FieldClaim.strict(reason=f"nitsa {step.value}"))
            elif step in (Step.IDLE, Step.OFF) and nitsa_fifth_waits(self):
                # Live 2026-12-27 17:54:14: 0.03s short of her switch cooldown, Sakiri's E took
                # the slot and the string was lost. A strict claim waits for her.
                claims.append(FieldClaim.strict(reason="nitsa's fifth normal waits"))
            elif step is not Step.WAIT:
                claims.append(FieldClaim.normal(reason="nitsa fills her thoughts"))

        def entry():
            yield turn

        return self.plan(turn, claims=claims, entry=entry)

    def _turn(self) -> bool:
        bursted = False
        step = self.round_step()
        if step is Step.FILL:
            self._fill()
            return True
        if step is Step.ULTIMATE:
            cast = bool(self.click_ultimate())
            self._heart_kept = False  # not cast: the next burst brings it, no second try here
            self.logger.info(f"nitsa kept ultimate {cast}, sakiri buff {self.buffed()}")
            return True
        if step in (Step.SAKIRI, Step.REQUIEM, Step.FREE):
            return self._pass_the_time()  # a teammate's turn
        gauge = self._look()
        in_burst = gauge is not None and (gauge.hyper or gauge.flames > 0)
        if not in_burst and self.round_step() is Step.WAIT:
            return self._pass_the_time()
        if not self.charged and not in_burst:
            requiem = self.team_requiem()
            overlaps = requiem is not None and nitsa_overlap_partner(requiem) is self
            goes_on = 0 <= switched_in_at(self) - self.string_left_at < STRING_KEPT
            if (
                overlaps
                or goes_on
                or self.overlaps_with_zankou()
                or self.lw_gap_filler() is not None
            ):
                self._overlap_stint()
            else:
                in_burst = self._charge()
        ready = self.charged and self.round_step() in (Step.BURST, Step.OFF)
        if in_burst or (ready and not self.rides_along()):
            bursted = self._burst()
        self._sync_blackbird_ult(release=bursted)
        return True

    def _pass_the_time(self) -> bool:
        """Normals until someone else can come in; they carry the sound dodges.

        Live 2026-12-27 18:22:51: full and waiting for Sakiri her turns ended without a sleep, two
        dodges were dropped and three hits took more than half of her health.
        """

        self.continues_normal_attack(0.1)
        return True

    def switch_next_char(self, post_action=None, free_intro=False):
        free_intro = free_intro or self.round_step() is Step.FREE
        super().switch_next_char(post_action=post_action, free_intro=free_intro)

    # Overlap with a teammate

    def _fill(self) -> None:
        """E and normals until Requiem can come back.

        Her E did not come out in 3 openings of 2026-12-27 (reports 245, 249, 250), about 27
        thoughts each. The log tells a cooldown, a dark icon and a misread full gauge apart, and
        nitsa_string logs the press.
        """

        self._look()
        self.logger.info(f"nitsa fill starts: {self._skill_state()}")

        def back():
            self._look()
            return self.round_step() is not Step.FILL

        nitsa_string(self, stop=back)
        self.string_left_at = -1.0  # she stays: no gap, Requiem comes back with her Q as well
        while self.round_step() is Step.FILL:
            self.continues_normal_attack(0.1)
        self._look()
        self.logger.info(f"nitsa fill ends: {self._skill_state()}")

    def _skill_state(self) -> str:
        lit = bool(self.task.box_highlighted("skill"))
        return f"E lit {lit}, cooldown {self.task.get_cd('skill'):.1f}s, full {self.charged}"

    def _overlap_stint(self) -> None:
        """Fifth normal, E and three more, the fourth landing off field; ends once full."""

        gauge = self._look()
        before = gauge.points if gauge else -1

        def full():
            self._look()
            return self.charged or self.rides_along()

        ended = nitsa_string(
            self, stop=full, hand_over=self._mate_turn_waits, stay=self._plays_the_fifth_herself
        )
        gauge = self._look()
        self.logger.info(
            f"nitsa overlap stint: thoughts {before:.0f} -> "
            f"{gauge.points if gauge else -1:.0f}, {ended}"
        )

    # Reading

    def _look(self) -> NitsaGauge | None:
        """Read the display in a fresh frame and remember whether she is full."""

        self.task.next_frame()
        if not self.is_current_char or self.task.in_animation or not self.task.is_in_team():
            return None
        gauge = read_nitsa_gauge(self.task.frame)
        if gauge is None:
            return None
        if gauge.full and not self.charged:
            self.charged_at = self.now()
        self.charged = gauge.full
        return gauge

    # Inputs

    def press_skill(self) -> None:
        self.send_skill_key(down_time=0.05)
        self.last_skill_time = self.now()

    def _charge(self) -> bool:
        """E and normals until she is full. True when the display shows a burst already on."""

        start = self.now()
        pressed_at = float("-inf")
        first = last = None
        while self.now() - start < self.CHARGE_LIMIT:
            gauge = self._look()
            if gauge is not None:
                first = gauge if first is None else first
                last = gauge
                if gauge.full:
                    break
                if gauge.hyper:
                    return True
            if self.rides_along():
                break  # an ultimate came back; her thoughts stay while she is off field
            # Her own press, not click_skill(): the thoughts from E can light the icon again,
            # and a retry would then enter Hyperempathy before the buffs.
            if self.now() - pressed_at > 0.4 and self.skill_available():
                self.press_skill()
                pressed_at = self.now()
                self.sleep(0.1)
                continue
            self.continues_normal_attack(0.1)
        points = [f"{g.points:.0f}" if g else "?" for g in (first, last)]
        self.logger.info(
            f"nitsa thoughts {points[0]} -> {points[1]} in {self.now() - start:.1f}s"
        )
        return False

    def _burst(self) -> bool:
        start = self.now()
        buffed = self.buffed()
        spend_ultimate = buffed or self.round_step() is Step.OFF
        flames = self._empathy()
        entered = self.now() - start
        self.charged = False
        if not flames:
            self.logger.info(f"nitsa burst broke off after {entered:.1f}s without a layer")
            return False
        self.last_burst_at = start
        checkmate = self._checkmate()
        ultimate = False
        sakiri = self.team_sakiri()
        buff_age = ""
        if sakiri is not None:
            buff_age = f", sakiri's Q {self._buff_age(sakiri):.1f}s before hers"
        if spend_ultimate and self.ultimate_available():
            ultimate = bool(self.click_ultimate())
        self._heart_kept = not ultimate and (checkmate or self._heart_kept)
        # User 2026-12-27: a ready skill goes before she leaves; it also starts the next bar.
        skill = nitsa_quick_skill(self)
        self.logger.info(
            f"nitsa burst: {flames} layers after {entered:.1f}s, checkmate {checkmate}, "
            f"ultimate {ultimate}, sakiri buff {buffed}, skill {skill}"
            f"{buff_age}"
        )
        return True

    def _empathy(self) -> int:
        """Enter Hyperempathy and play its three stages; returns the layers gained."""

        start = self.now()
        flames, seen_hyper, lost_at = 0, False, None
        self._second_layer_at = self._third_layer_at = -1.0
        while self.now() - start < self.ENTER_LIMIT + self.STAGES_LIMIT:
            gauge = self._look()
            if gauge is not None:
                flames = max(flames, gauge.flames)
                if flames >= 2 and self._second_layer_at < 0:
                    self._second_layer_at = self.now()
                if flames >= 3 and self._third_layer_at < 0:
                    self._third_layer_at = self.now()
                if flames >= 3:
                    break
                if gauge.hyper:
                    seen_hyper, lost_at = True, None
                elif seen_hyper or not gauge.full:
                    lost_at = self.now() if lost_at is None else lost_at
                    if self.now() - lost_at > self.LOST_CONFIRM:
                        break
                if not seen_hyper and self.now() - start > self.ENTER_LIMIT:
                    break
                if gauge.hyper or gauge.full:
                    self.press_skill()
            self.sleep(self.INPUT_INTERVAL)
        return flames

    def _checkmate(self) -> bool:
        """Hold attack until Checkmate's last hit.

        A sound dodge lets go of the button, and a press during the dodge can be lost (live
        2026-12-27 04:13:45: held for 4.5s after two dodges and nothing came), so press again
        after each dodge and whenever the hold shows no result in time.
        """

        gauge = self._look()
        heart = heart_before = gauge is not None and gauge.heart
        begun, spent = None, 0
        dodged_at = self.task.last_dodge_time()
        self.check_combat()
        start = held_from = self.now()
        try:
            self.task.mouse_down()
            while self.now() - start < self.CHECKMATE_LIMIT:
                self.sleep(0.05)
                patience = self.CHECKMATE_WHOLE if heart else self.CHECKMATE_STARTS
                dodged = self.task.last_dodge_time() != dodged_at
                if dodged or self.now() - held_from > patience:
                    dodged_at = self.task.last_dodge_time()
                    self.task.mouse_up()
                    self.sleep(0.1)
                    self.task.mouse_down()
                    # Cut off or not, only the layers tell now if the heart is lit already.
                    held_from, begun, heart_before = self.now(), None, heart
                gauge = self._look()
                if gauge is not None:
                    heart = gauge.heart
                    if heart and not heart_before and begun is None:
                        begun = self.now()
                    spent = 0 if gauge.flames else spent + 1
                    if spent >= 3:
                        begun = start if begun is None else begun
                        break  # the layers are gone: Checkmate is over
                if begun is not None and self.now() - begun >= self.CHECKMATE_LAST_HIT:
                    break
        finally:
            self.task.mouse_up()
        if begun is not None:  # its time stop ends with the last hits
            self.task.lw_game_clock().add_stop(
                self.now() - game_clock.CHECKMATE_STOP, game_clock.CHECKMATE_STOP
            )
        self.sleep(0.01)
        return begun is not None
