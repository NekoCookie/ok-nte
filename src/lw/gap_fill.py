"""[lw] Any mate steals damage and energy while a queued normal plays out off field.

User 2026-12-27: overlapping is free damage, so whenever a character can leave with a normal
queued somebody should come in, not only the one tuned partner; a support hits weakly, but her
normals charge her ultimate.

The owner of the string answers ``lw_gap_filler()`` (who comes in, None for nobody or while a
tuned overlap takes the gap), ``lw_gap_open()`` (the queued normal is on its way) and
``lw_gap_closes_at()`` (back later than this, the string is lost). The
planner asks here for every character's plan; the filler gets the plan below instead of her
own, so nothing in the characters has to know about it.
"""

from src.combat.planner import ActionSlot, ActionTag, FieldClaim

# Normals can stop at any moment, so the stay ends by the owner's clock: this long before her
# string would be lost, enough to decide the switch and press the key. A fixed 1.2s from the
# filler's own switch lost it (live 2026-12-27 18:39:51, back after 1.41s).
BACK_BEFORE_LOST = 0.18
NORMAL_INTERVAL = 0.1
SHORTEST_DODGE_WAIT = 0.2


def gap_owner(char):
    """The mate whose gap this character fills."""

    for mate in getattr(getattr(char, "task", None), "chars", None) or ():
        if mate is None or mate is char or getattr(mate, "is_dead", False):
            continue
        filler = getattr(mate, "lw_gap_filler", None)
        if callable(filler) and filler() is char:
            return mate
    return None


def dodge_wait(task, seconds: float) -> float:
    """How long to wait for the sound of a perfect dodge: not past the end of an open gap.

    A mate's dodge does not break the owner's string, coming back late does (2026-12-27: 6 of 7
    went on when she was back within 1.35s, 0 of 11 later). Blackbird's gap has no time for it at
    all: her string is lost 2.2s after she left (2026-12-31).
    """

    from src.lw.nitsa_blackbird_axis import gap_is_open

    if gap_is_open(task):
        return 0.0
    for mate in getattr(task, "chars", None) or ():
        is_open = getattr(mate, "lw_gap_open", None)
        if callable(is_open) and is_open():
            left = mate.lw_gap_closes_at() - BACK_BEFORE_LOST - mate.now()
            return min(seconds, max(SHORTEST_DODGE_WAIT, left))
    return seconds


def own_turn_waits(mate) -> bool:
    """She has an ultimate or a longer E to cast. That takes a turn of her own, never a gap: it
    would cost the owner's string (user 2026-12-27)."""

    if mate.ultimate_available():
        return True
    if callable(getattr(mate, "lw_gap_skill", None)):
        return False
    ready = getattr(mate, "has_skill_resource", mate.skill_available)
    return bool(ready())


def choose_filler(owner, ultimate_ready, allowed=lambda mate: True):
    """A quick ready E first, then who still needs the energy, then the longest off field.

    Everybody can fill: one with her ultimate ready attacks as well and casts it after the
    owner's string.
    """

    candidates = []
    for mate in getattr(owner.task, "chars", None) or ():
        if mate is None or mate is owner or getattr(mate, "is_dead", False):
            continue
        if not allowed(mate) or not getattr(mate, "lw_can_fill_gap", lambda: True)():
            continue
        quick = callable(getattr(mate, "lw_gap_skill", None)) and bool(mate.skill_available())
        rank = (
            not quick,
            bool(ultimate_ready(mate)),
            getattr(mate, "last_perform", 0),
            mate.index,
        )
        candidates.append((rank, mate))
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def gap_fill_plan(char):
    """The short stay of a filler, or None for the character's own plan.

    Before the gap opens the plan asks for nothing: a ready E on its own would bring her in
    early (live 2026-12-27 18:29:27).
    """

    owner = gap_owner(char)
    if owner is None or char.lw_skills_disabled_for_test():
        return None
    if not owner.lw_gap_open() and (not owner.is_current_char or own_turn_waits(char)):
        return None
    fill = char.planner_action(
        tags={ActionTag.LEGACY_COMBO, ActionTag.DAMAGE},
        slot=ActionSlot.LEGACY_COMBO,
        execute=lambda _: _fill(char, owner),
        name=f"{char}_gap_fill",
        reason=f"fills {owner}'s gap",
        priority_ready=lambda _: False,
    )
    claims = []
    if owner.is_current_char and owner.lw_gap_open():
        claims.append(FieldClaim.normal(reason=f"fills {owner}'s gap"))

    def entry():
        yield fill

    return char.plan(fill, claims=claims, entry=entry)


def _fill(char, owner) -> bool:
    until = owner.lw_gap_closes_at() - BACK_BEFORE_LOST
    skill = getattr(char, "lw_gap_skill", None)
    cast = bool(callable(skill) and char.skill_available() and skill(until))
    normals = 0
    while char.now() < until:
        tick = char.now()
        char.normal_attack()
        normals += 1
        char.sleep(max(0.01, NORMAL_INTERVAL - (char.now() - tick)))
    char.logger.info(f"gap filled: skill {cast}, {normals} clicks")
    return True
