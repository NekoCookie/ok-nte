"""[lw] Nitsa and Requiem overlapping without breaking Nitsa's string.

User 2026-12-27: Nitsa plays three normals with the fourth queued; while that one lands off
field Requiem plays her three ranged normals, the fourth queued; Nitsa comes back into her
fifth normal and E. Requiem's awakening "早起出勤之咏" also gives a free reaction when she comes
back within 5s of her real skill.

Times from the reports of that day, all from the switch key (the game confirms 0.3-0.4s later):

- The seconds only hold while nothing interrupts her, and this boss makes her dodge in about
  every other turn. So she leaves by the sound of her third normal; the seconds are for a
  listener that is off.
- Nitsa's normals hit at 0.53, 1.17 and 1.85s; the third 2.7s after her E icon turns dark.
  The fourth follows the third by 0.92s, off field too if she left 0.33s or more after the
  third (11 of 11; 3 of 6 between 0.11 and 0.30s).
- Back 1.17-1.27s after leaving she went on with the fifth 4 times out of 4; after 1.36s or
  more she started over (2 of 2).
- Requiem's normals hit at 0.68, 0.95 and 1.36s; leaving at 1.17-1.3s the fourth, nearly half
  of the string, still landed in most turns.
- The fifth normal takes 11.75s off Nitsa's E, so E is ready right after it.
- Coming back 3.27-4.45s after Requiem's skill: a free reaction 8 of 8; before 3.2s the game
  refuses.
- G: the kick lands 0.6-0.9s after the key, off field too, and the icon only changes after
  1.2s. So press once and leave; the icon tells on the next entry whether it took.
"""

from src.lw.coaxis import coordinated_axis_partners
from src.lw.sound_cues import NITSA_A3, cue_heard_at

SWITCH_CONFIRM = 0.35
NITSA_THIRD = 1.85  # from the switch key
NITSA_THIRD_AFTER_SKILL = 2.7  # from E going out (its icon turns dark)
NITSA_THIRD_AFTER_DODGE = 2.3
NITSA_LEAVES = 0.35  # after the third
NITSA_FIFTH_DONE = 1.05  # from the switch key; an earlier E would cut the fifth off
NITSA_FIFTH_ALONE = 1.85  # from when she would have left: the fifth hits 2.06s after the third
STRING_KEPT = 1.32  # away longer than this she starts over
REQUIEM_LEAVES = 1.2  # Nitsa's fifth is waiting
REQUIEM_LEAVES_LATE = 1.45  # it is not
REQUIEM_LEAVES_AFTER_INTRO = 1.15  # from the end of the entry, which already pressed normals
DODGE_RESTARTS = 2
THIRD_HEARD_LEAVES = 0.45  # her third normal is heard about 0.15s before it hits
THIRD_UNHEARD_GRACE = 1.5  # past the seconds, for a sound that may still come
THIRD_DEAF_AFTER_SKILL = 1.0
UNHEARD_STRINGS = 2  # so many in a row: the listener is off, go by the seconds
G_LEAVE = 0.1
SKILL_REPEAT = 0.25
SKILL_LIMIT = 1.2
SKILL_LEAVE = 0.3
FREE_REACTION_FROM = 3.25
FREE_REACTION_UNTIL = 4.7


def nitsa_overlap_partner(requiem):
    """The Nitsa this Requiem overlaps with; teams of the older overlaps keep their own play."""

    from src.lw.blackbird_sub_dps import team_blackbird
    from src.lw.nitsa_main_dps import team_nitsa

    nitsa = team_nitsa(requiem)
    if nitsa is None or team_blackbird(nitsa) is not None or coordinated_axis_partners(requiem):
        return None
    return nitsa


def switched_in_at(char) -> float:
    """When the key that brought her in was pressed."""

    now = char.now()
    key = getattr(char, "switch_in_key_at", -1.0)
    return key if 0 <= now - key < 1.0 else now - SWITCH_CONFIRM


def _attack(char, clicked: float) -> float:
    """One normal every 0.1s, reads included."""

    if char.now() - clicked >= 0.1:
        clicked = char.now()
        char.normal_attack()
    char.sleep(0.01)
    return clicked


def _press_until_dark(char, press, until: float | None = None) -> bool:
    """Press a ready E until its icon is dark; no normals in between, they could displace it."""

    until = char.now() + SKILL_LIMIT if until is None else until
    pressed_at, dark, dodge = -1.0, 0, char.task.last_dodge_time()
    while char.now() < until and char.task.last_dodge_time() == dodge:
        if char.skill_available():
            dark = 0
            if pressed_at < 0 or char.now() - pressed_at >= SKILL_REPEAT:
                press()
                pressed_at = char.now()
        else:
            dark += 1
            if dark >= 2:
                return True
        char.sleep(0.02)
        char.task.next_frame()
    return False


def nitsa_fifth_waits(nitsa) -> bool:
    """Her fourth normal is landing off field and the fifth still goes on from it."""

    return 0 <= nitsa.now() - nitsa.string_left_at < STRING_KEPT


def nitsa_quick_skill(nitsa) -> bool:
    """Her ready E on the way out, without normals."""

    if not nitsa.skill_available() or not _press_until_dark(nitsa, nitsa.press_skill):
        return False
    nitsa.lw_skill_went_out()
    nitsa.sleep(SKILL_LEAVE)
    return True


def nitsa_string(nitsa, *, stop, hand_over=lambda: False, stay=lambda: False) -> str:
    """The fifth normal if her string is still open, E when ready, then three normals and leave.

    Returns how it ended; ``stop`` is asked between the normals and ends it early. After the
    fifth normal ``hand_over`` tells whether a mate's own turn is due (user 2026-12-27: an
    ultimate goes after the string, not into the gap). ``stay`` is asked instead of leaving: she
    then plays the fourth and fifth herself and hands over.
    """

    key = switched_in_at(nitsa)
    goes_on = 0 <= key - nitsa.string_left_at < STRING_KEPT
    nitsa.string_left_at = -1.0
    skill_from = key + NITSA_FIFTH_DONE if goes_on else 0.0
    third = key + NITSA_THIRD
    dodge, restarts, clicked = nitsa.task.last_dodge_time(), 0, -1.0
    tried = cast = False
    asked = not goes_on
    heard_from = nitsa.now()
    grace = THIRD_UNHEARD_GRACE if nitsa.unheard_strings < UNHEARD_STRINGS else 0.0
    while True:
        if stop():
            return "full"
        if not asked and nitsa.now() >= skill_from:
            asked = True
            if hand_over():
                return f"handed over after the fifth, skill {nitsa_quick_skill(nitsa)}"
        # Dodges first: live 2026-12-27 18:03:37 one cut the third normal just heard, and she
        # left for a fourth that never came.
        if nitsa.task.last_dodge_time() != dodge:
            dodge = nitsa.task.last_dodge_time()
            heard_from = nitsa.now()
            if restarts < DODGE_RESTARTS:
                restarts += 1
                skill_from, third = 0.0, nitsa.now() + NITSA_THIRD_AFTER_DODGE
        heard = cue_heard_at(nitsa.task, NITSA_A3)
        if heard > heard_from:
            if nitsa.now() >= heard + THIRD_HEARD_LEAVES:
                nitsa.unheard_strings, how = 0, "heard"
                break
        elif nitsa.now() >= third + NITSA_LEAVES + grace:
            nitsa.unheard_strings, how = nitsa.unheard_strings + 1, "timed"
            break
        # E pressed inside a normal waits for its end, so count from the dark icon.
        ready = not tried and nitsa.now() >= skill_from and nitsa.skill_available()
        if ready and not nitsa.charged:
            tried, cast = True, _press_until_dark(nitsa, nitsa.press_skill)
            if cast:
                nitsa.lw_skill_went_out()
            nitsa.logger.info(f"nitsa E pressed, icon went dark {cast}")
            third = nitsa.now() + (
                NITSA_THIRD_AFTER_SKILL if cast else NITSA_THIRD - SWITCH_CONFIRM
            )
            # Live 2026-12-27 18:34:38: E cut the third normal off right after its sound.
            heard_from = nitsa.now() + (THIRD_DEAF_AFTER_SKILL if cast else 0.0)
            continue
        clicked = _attack(nitsa, clicked)
    if stay():
        return _finish_alone(nitsa, stop=stop, clicked=clicked)
    nitsa.string_left_at = nitsa.now()
    return f"{how}, {'went on' if goes_on else 'from the start'}, skill {cast}, dodges {restarts}"


def _finish_alone(nitsa, *, stop, clicked: float) -> str:
    until, dodge = nitsa.now() + NITSA_FIFTH_ALONE, nitsa.task.last_dodge_time()
    while nitsa.now() < until and nitsa.task.last_dodge_time() == dodge:
        if stop():
            return "full"
        clicked = _attack(nitsa, clicked)
    return f"finished alone, skill {nitsa_quick_skill(nitsa)}"


def requiem_quick_skill(requiem) -> bool:
    """Her real skill, counted as cast once its icon is dark.

    The cooldown number shows 1s later; waiting for it cost Nitsa's fifth normal every time
    (2026-12-27 06:16). A cast that failed shows the icon again on her next entry.
    """

    # In Nitsa's gap she is back in time whether the key went through or not.
    until = switched_in_at(requiem) + REQUIEM_LEAVES if _fifth_is_waiting(requiem) else None
    if not _press_until_dark(requiem, lambda: requiem.send_skill_key(down_time=0.05), until):
        return False
    _stay_for_the_fourth(requiem, requiem.now() + SKILL_LEAVE)
    return True


def requiem_leaves_after_dodge(requiem) -> bool:
    """With Nitsa as the main DPS she goes on and leaves in time, without her counter string.

    The string is made for a Requiem who holds the field. Reports of 2026-12-27: its second
    deals about 9k, a second of Nitsa's charging about 40k, and in Nitsa's gap it also cost the
    fifth normal (back within 1.35s after a dodge 6 of 7 went on, later 0 of 11).

    The same while Blackbird's A5 waits: live 2027-01-01 20:20:43 her normals started over after
    a dodge, she stood 2.2s and A5 was lost. The normals under way end at their set time.
    """

    from src.lw.blackbird_coaxis import a5_waits_for

    if a5_waits_for(requiem):
        requiem.logger.info("requiem dodged while blackbird's A5 waits, leaving in time")
        return True
    if nitsa_overlap_partner(requiem) is None:
        return False
    requiem.logger.info("requiem dodged in nitsa's team, no counter string")
    return True


def _fifth_is_waiting(requiem) -> bool:
    nitsa = nitsa_overlap_partner(requiem)
    return nitsa is not None and 0 <= switched_in_at(requiem) - nitsa.string_left_at < 0.5


def _stay_for_the_fourth(requiem, until: float) -> None:
    """Nitsa coming back before her fourth normal landed would cancel it."""

    if _fifth_is_waiting(requiem):
        until = switched_in_at(requiem) + REQUIEM_LEAVES
    wait = until - requiem.now()
    if wait > 0:
        requiem.sleep(wait)


def requiem_overlap_turn(requiem, *, used_ultimate: bool = False) -> bool:
    """G while she is still in the melee style, else three normals and the fourth.

    No G while Nitsa's fifth normal waits: the kick holds the switch back by half a second (live
    2026-12-27 06:34:46) and the melee fourth lands off field as well.
    """

    from src.lw.requiem_g_skill import press_g_once

    if not _fifth_is_waiting(requiem) and press_g_once(requiem):
        requiem.sleep(G_LEAVE)
        return True
    if used_ultimate:
        return True
    key = switched_in_at(requiem)
    if getattr(requiem, "has_intro", False):
        until = requiem.now() + REQUIEM_LEAVES_AFTER_INTRO
    else:
        until = key + (REQUIEM_LEAVES if _fifth_is_waiting(requiem) else REQUIEM_LEAVES_LATE)
    clicked = -1.0
    while requiem.now() < until:
        clicked = _attack(requiem, clicked)
    return True
