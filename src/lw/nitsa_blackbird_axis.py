"""[lw] Nitsa fills up in the gaps of Blackbird's Witch form (team with Requiem, no Zankou).

User 2026-12-31: while Blackbird's queued A4 plays out off field somebody else is on field
anyway, so Nitsa's thoughts cost no time of their own. A gap goes to

- Nitsa with a ready E: one normal with E queued behind it;
- otherwise Requiem, when her E waits and Nitsa is not nearly full;
- otherwise Nitsa: normals, the third of them landing off field, which also shorten her E.

Blackbird's full ring waits for the heavy: a ring entry keeps its character on field for more than
2s, which lost A5 7 times out of 7. After the heavy it breaks the string as well (55 of 55), but
only the queued A3 is lost then.

The gap after the heavy, where her queued A3 plays out, is Nitsa's too (user 2027-01-02) unless the
ring is full or Q2 is due. Live 2027-01-02: Blackbird went on 3 times out of 3.

Full, she bursts as soon as Blackbird's heavy is done, before Q2 and the ring (user 2027-01-02).
Live 00:25:57 she was full, and Q2, Requiem's ring turn and Q1 kept her out for 22s. Simulated 1.5s
faster at 5 million health and 5s at 30 million.

A Nitsa who fills up in the gap bursts at once, after E and Q of Haniel if her Q is ready (user
2027-01-01); Blackbird's string starts over then.

Times from the battle reports of 2026-12-31, all from the switch key:

- Blackbird back within 0.7s of A4's hit went on with A5 47 of 51 times, within 1.1s 24 of 32,
  later 0 of 21. That is about 1.8s after she left, 2.2s at the latest.
- One normal, E pressed at 0.65s, out at about 0.83s: E landed 4 of 4, Blackbird back after
  1.5-1.6s. With two normals before E she came back after 1.7-1.8s and lost A5.
- Normals every 0.1s, out at 1.33-1.42s: the third landed off field; out at 1.25s it did not.
- Her normals give 4/6/8/12/10 thoughts, E 30, spread over the next second or two.

11 fights of about 5 million took 44.6-56.5s (median 49.0s), as long as the team with Haniel.
"""

from src.lw import blackbird_coaxis
from src.lw.coaxis import clear_coaxis_handoff, finish_axis_turn
from src.lw.nitsa_requiem_axis import _press_until_dark, switched_in_at

FULL = 100
SKILL_GIVES = 33  # E and the normal before it, once all of it has arrived
SKILL_PRESS = 0.65
SKILL_AGAIN = 0.2
SKILL_REMEMBERED = 8.0  # her cooldown is not seen when she leaves with E still queued
NORMALS_GIVE = 8  # what still arrives after she left
GAPS_LIMIT = 4  # one after the other before the planner has a look
NEARLY_FULL = 92  # two normals more and she bursts: no gap goes to Requiem's E any more
SKILL_PRESS_LIMIT = 1.15  # E that fills her up is watched until its icon is dark
FILL_LIMIT = 2.5  # after that E
SECOND_LOOK = 1.0  # her portrait can read "not ready" right after Checkmate
NORMAL_INTERVAL = 0.1
# The Witch form ends after 15s on field and A5 -> enhanced E -> heavy takes about 2.3s. Q after
# its end opens a new one: live 2026-12-31 (report 373) that one was then closed as the old one.
WITCH_LAST_RETURN = 12.4


def gap_nitsa(blackbird):
    """The Nitsa who fills up in Blackbird's gaps, None in every other team."""

    from src.lw.nitsa_main_dps import team_nitsa

    nitsa = team_nitsa(blackbird)
    if (
        nitsa is None
        or getattr(nitsa, "is_dead", False)
        or blackbird.team_zankou() is not None
        or nitsa.lw_skills_disabled_for_test()
    ):
        return None
    return nitsa


def gap_is_open(task) -> bool:
    """Somebody stands in for Blackbird in such a team while her queued attack plays out."""

    from src.lw.blackbird_sub_dps import BlackbirdSubDps

    for char in getattr(task, "chars", None) or ():
        if isinstance(char, BlackbirdSubDps):
            return (
                not char.is_current_char
                and (blackbird_coaxis.a5_stint_pending(char) or char.gap_leaves_after is not None)
                and gap_nitsa(char) is not None
            )
    return False


def perform_axis(blackbird, context):
    """Blackbird's next stint, with Nitsa in the gaps after it, then the planner has its turn.

    The planner does not see Nitsa in Blackbird's team (``rides_along``). Every gap she did not
    get went to Requiem, E or not: 12 times on 2027-01-02, 2.5s each and mostly for nothing
    (reported by the user). Left to the planner, a string queued again broke as well (00:45:17).
    """

    done = blackbird_coaxis.perform_blackbird_axis(blackbird, context)
    nitsa = gap_nitsa(blackbird)
    if nitsa is None:
        return done
    after_heavy = False
    for _ in range(GAPS_LIMIT):
        if done and _a4_gap_is_hers(blackbird, nitsa):
            leaves_after = None  # timed by the queued A4
        elif done and _burst_is_due(blackbird, nitsa, context):
            return _burst_after_heavy(blackbird, nitsa)
        elif done and _heavy_gap_is_hers(blackbird, nitsa, context, again=after_heavy):
            leaves_after, after_heavy = blackbird_coaxis.HEAVY_STAND_IN_LEAVES, True
        elif not done and _broken_gap_is_hers(blackbird, nitsa, context):
            leaves_after = blackbird_coaxis.STAND_IN_LEAVES  # nothing waits: her own two normals
        else:
            break
        blackbird.gap_leaves_after = leaves_after
        try:
            done = _gap(blackbird, nitsa, context)
        finally:
            blackbird.gap_leaves_after = None
    else:
        if done and _burst_is_due(blackbird, nitsa, context):
            return _burst_after_heavy(blackbird, nitsa)
    return done


def _burst_is_due(blackbird, nitsa, context) -> bool:
    """She left her last gap full and no A5 waits."""

    return (
        nitsa.gap_points >= FULL
        and blackbird.is_current_char
        and not blackbird_coaxis.a5_stint_pending(blackbird)
        and not (context is not None and context.has_strict_route())
    )


def _burst_after_heavy(blackbird, nitsa) -> bool:
    back = _burst_returns_to(blackbird)
    clear_coaxis_handoff(blackbird)
    blackbird_coaxis.mark_stint_end(blackbird)
    nitsa.logger.info("nitsa is full: burst right after blackbird's heavy")
    if not _switch(blackbird.task, nitsa, attack=True):
        return True
    if _normals_until_full(nitsa):
        _burst_turn(blackbird, nitsa, back)
    else:  # what she hit off field was less than expected
        gauge = nitsa._look()
        nitsa.gap_points = gauge.points if gauge is not None else 0
        _switch_back(blackbird)
    return True


def _burst_returns_to(blackbird) -> bool:
    """Blackbird has something to do right after Nitsa's burst: her full ring or Q2.

    Otherwise the planner goes on from Nitsa. Live 2027-01-02 01:06:26 and 01:09:37 she came in
    only to leave for Requiem's ready ultimate, 0.6s each (seen by the user).
    """

    return bool(blackbird.is_cycle_full() or blackbird.witch_q2_goes_next())


def _burst_turn(blackbird, nitsa, back: bool) -> None:
    """Full and on field: her burst, then Blackbird or whoever the planner wants."""

    nitsa.gap_points = 0
    # The burst outlasts A5, so she waits for it no longer: until then every teammate's Q is
    # reserved, and Nitsa's went out in 2 of 30 fights (2026-12-31 to 2027-01-01).
    if blackbird.witch_axis_stage is not None:
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
    if _buff_before_burst(nitsa):
        _burst(nitsa)
    if back and _switch_back(blackbird):
        finish_axis_turn(blackbird, reason="nitsa burst in blackbird's gap")


def _gap(blackbird, nitsa, context) -> bool:
    """Nitsa in, and Blackbird's stint after it."""

    done = True
    back = _burst_returns_to(blackbird)
    clear_coaxis_handoff(blackbird)
    blackbird_coaxis.mark_stint_end(blackbird)
    if not _switch(blackbird.task, nitsa, attack=not _skill_ready(nitsa)):
        return done
    if _fill_up(nitsa):
        _burst_turn(blackbird, nitsa, back)
        return True
    if not _switch_back(blackbird, attack=True):
        return done
    if blackbird.witch_field_time() > WITCH_LAST_RETURN:
        blackbird.logger.info(
            f"blackbird witch form used {blackbird.witch_field_time():.1f}s; no A5 before Q2"
        )
        blackbird.witch_axis_stage = blackbird_coaxis.STAGE_FIRST
        finish_axis_turn(blackbird, reason="blackbird closes the witch form in time")
        return True
    blackbird.gap_leaves_after = None  # she is back: her own stint has its own rules
    return blackbird_coaxis.perform_blackbird_axis(blackbird, context)


def _a4_gap_is_hers(blackbird, nitsa) -> bool:
    if not blackbird.is_current_char or not blackbird_coaxis.a5_stint_pending(blackbird):
        return False
    if _skill_ready(nitsa) or nitsa.gap_points >= NEARLY_FULL:
        return True
    if blackbird.is_cycle_full():
        return True  # Requiem could only come in with the ring now
    requiem = blackbird.team_requiem()
    return requiem is None or not requiem.skill_available()


def _heavy_gap_is_hers(blackbird, nitsa, context, again: bool) -> bool:
    """Hers once; ``again`` in the same turn only when nobody else has something to do."""

    return (
        blackbird.witch_axis_stage == blackbird_coaxis.STAGE_A3_QUEUED
        and _witch_goes_on(blackbird, context)
        and not (again and _mate_is_ready(blackbird, nitsa))
    )


def _broken_gap_is_hers(blackbird, nitsa, context) -> bool:
    """A dodge broke the string: nothing is queued and the next one starts at A1."""

    return (
        blackbird.witch_axis_stage == blackbird_coaxis.STAGE_FIRST
        and _witch_goes_on(blackbird, context)
        and not _mate_is_ready(blackbird, nitsa)
    )


def _witch_goes_on(blackbird, context) -> bool:
    return not (
        not blackbird.is_current_char
        or blackbird.is_cycle_full()
        or (context is not None and context.has_strict_route())
        or blackbird.witch_q2_goes_next()
        or blackbird.witch_field_time() > WITCH_LAST_RETURN
    )


def _mate_is_ready(blackbird, nitsa) -> bool:
    """Requiem's E or ultimate or Haniel's ultimate: the planner's turn."""

    requiem, haniel = blackbird.team_requiem(), nitsa.team_haniel()
    return bool(
        (requiem is not None and (requiem.skill_available() or requiem.ultimate_available()))
        or (haniel is not None and haniel.ultimate_buff_pending())
    )


def _skill_ready(nitsa) -> bool:
    return nitsa.now() - nitsa.gap_skill_at > SKILL_REMEMBERED and bool(nitsa.skill_available())


def _switch(task, target, attack=False) -> bool:
    """A direct switch: a planner round in between would cost part of the gap."""

    from src.lw import requiem_zankou_axis as axis

    current = task.get_current_char(raise_exception=False)
    if current is target:
        return True
    ring = bool(
        current is not None and current.is_cycle_full() and task.can_element_react(current, target)
    )
    axis._opening_switcher(task._switch_to_char)(
        target,
        current_char=current,
        has_intro=ring,
        log_prefix="nitsa gap",
        send_switch_attack=attack,
    )
    if task.get_current_char(raise_exception=False) is not target:
        return False
    if ring:
        axis._consume_opening_intro(target)
    return True


def _switch_back(blackbird, attack=False) -> bool:
    """Her entry flow does not run here, so the clock of the Witch form starts again by hand.

    ``attack``: normals through the switch, for Nitsa's queued third and Blackbird's A5.
    """

    if not _switch(blackbird.task, blackbird, attack=attack):
        return False
    if blackbird.witch_axis_stage is not None and blackbird.witch_stint_start < 0:
        blackbird.witch_stint_start = blackbird._stamp()
    return True


def _is_full(nitsa) -> bool:
    gauge = nitsa._look()
    return gauge is not None and gauge.full


def _fill_up(nitsa) -> bool:
    """Her part of the gap. True when she is full: she stays on field then."""

    key = switched_in_at(nitsa)
    gauge = nitsa._look()
    for _ in range(5):  # the display can be missing in the first frames
        if gauge is not None:
            break
        nitsa.sleep(0.03)
        gauge = nitsa._look()
    if gauge is not None and gauge.full:
        return True
    before = gauge.points if gauge is not None else -1
    nitsa.normal_attack()
    if not nitsa.skill_available():
        how, gives, full = "normals", NORMALS_GIVE, _normals(nitsa)
    elif before + SKILL_GIVES < FULL:
        cast, full = _queue_skill(nitsa, key), False
        how, gives = ("E queued", SKILL_GIVES) if cast else ("E did not go out", 0)
    else:
        how, gives, full = "E to the full", SKILL_GIVES, _skill_until_full(nitsa, key)
    gauge = None if full else nitsa._look()
    full = full or (gauge is not None and gauge.full)
    after = FULL if full else gauge.points if gauge is not None else before
    nitsa.gap_points = after + gives
    nitsa.logger.info(
        f"nitsa gap: {how}, thoughts {before:.0f} -> {after:.0f}, {nitsa.now() - key:.2f}s"
    )
    return full


def _queue_skill(nitsa, key: float) -> bool:
    """E pressed inside the first normal goes out behind it, off field as well.

    True once its icon is dark, within 0.1s of the key in both casts of 2027-01-01 20:53. Still
    lit, a hit took the press (20:37:20): it is pressed again until Blackbird has to come back.
    """

    nitsa.sleep(max(0.0, key + SKILL_PRESS - nitsa.now()))
    dodged_at = nitsa.task.last_dodge_time()
    if dodged_at > key:  # the dodge took the normal
        nitsa.normal_attack()
        nitsa.sleep(max(0.0, min(dodged_at + 0.35, key + 1.1) - nitsa.now()))
    pressed_at, dark = float("-inf"), 0
    while nitsa.now() < _leave_at(nitsa, key + blackbird_coaxis.STAND_IN_LEAVES):
        if not dark and nitsa.now() - pressed_at >= SKILL_AGAIN:
            pressed_at = nitsa.now()
            nitsa.press_skill()
        nitsa.task.next_frame()
        dark = 0 if nitsa.skill_available() else dark + 1
        if dark >= 2:
            nitsa.gap_skill_at = nitsa.now()
            return True
        nitsa.sleep(0.02)
    return False


def _skill_until_full(nitsa, key: float) -> bool:
    """User 2026-12-31: when this E fills her up she waits for it and bursts."""

    nitsa.sleep(max(0.0, key + SKILL_PRESS - nitsa.now()))
    if _is_full(nitsa):  # that normal did it: another E would already enter Hyperempathy
        return True
    if not _press_until_dark(nitsa, nitsa.press_skill, until=key + SKILL_PRESS_LIMIT):
        return False
    return _normals_until_full(nitsa)


def _normals_until_full(nitsa) -> bool:
    until = nitsa.now() + FILL_LIMIT
    while nitsa.now() < until:
        if _is_full(nitsa):
            return True
        nitsa.normal_attack()
        nitsa.sleep(NORMAL_INTERVAL)
    return False


def _leave_at(nitsa, otherwise: float) -> float:
    until = blackbird_coaxis.stand_in_until(nitsa)
    return otherwise if until is None else until


def _normals(nitsa) -> bool:
    """Pressed until Blackbird has to come back."""

    while nitsa.now() < (leave := _leave_at(nitsa, 0.0)) - 0.06:
        nitsa.normal_attack()
        if _is_full(nitsa):
            return True
        left = leave - nitsa.now()
        again = nitsa.now() + (left if left < 1.6 * NORMAL_INTERVAL else NORMAL_INTERVAL)
        nitsa.sleep(0.01)
        while nitsa.now() < min(again, _leave_at(nitsa, 0.0)):  # A4 heard: out at once
            nitsa.sleep(0.02)
    return False


def _buff_before_burst(nitsa) -> bool:
    """Haniel's ready Q goes first. True when Nitsa is on field to burst.

    Simulated 2027-01-01, 200 fights each with Haniel opening: 5 million in 51.6s instead of
    53.8s, 10 million in 100.7s instead of 104.7s. Finishing A5 before that gained nothing.
    """

    haniel = nitsa.team_haniel()
    if haniel is None or not haniel.ultimate_buff_pending():
        return True
    cast = _switch(nitsa.task, haniel) and bool(haniel.click_ultimate())  # her E goes before Q
    nitsa.logger.info(f"haniel before nitsa's burst: ultimate {cast}")
    return _switch(nitsa.task, nitsa)


def _burst(nitsa) -> None:
    """Her Q goes at once, buff or not: nobody calls her back for a kept one in this team.

    One failure does not end the second look.
    """

    if not nitsa._burst():
        return
    until = nitsa.now() + SECOND_LOOK
    while nitsa._heart_kept and nitsa.is_current_char and nitsa.now() < until:
        if nitsa.ultimate_available():
            nitsa._heart_kept = not nitsa.click_ultimate()
            nitsa.logger.info(f"nitsa ultimate on a second look: {not nitsa._heart_kept}")
            if not nitsa._heart_kept:
                return
        nitsa.normal_attack()
        nitsa.sleep(NORMAL_INTERVAL)
