"""[lw] Requiem and Zankou coordinated-axis testing and combat integration."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Callable, Protocol

from src.Labels import Labels
from src.lw.char_ext import CharExtMixin
from src.lw.coaxis import (
    COAXIS_NORMAL_ATTACK_INTERVAL,
    ZANKOU_MAIN_DPS_IMPL_ID,
    combat_config_task,
    coordinated_axis_partner,
    finish_axis_turn,
    overlap_stint_scope,
    partner_switch_in_ready,
    sleep_to_beat,
)
from src.lw.early_heavy import release_early_heavy, take_early_heavy
from src.lw.sound_cues import PARRY, cue_heard_at
from src.lw.zankou_iroi_team import iroi_team, play_opening
from src.utils import clock

if TYPE_CHECKING:
    from src.char.BaseChar import BaseChar
    from src.combat.planner import CombatContext
    from src.lw.sound_ext import SoundDodgeOutcome


PARRY_IN_AXIS = 1.5  # from the switch to the end of his overlap stint
GOLD_SKILL_CONFIRM_TIMEOUT = 0.35
# After a dodge a waiting Blackbird's attack string runs out meanwhile. Logs 2026-12-25/26:
# all 91 confirmed gold E took 0.18s at most, the failed ones after a dodge 0.41-0.43s.
POST_DODGE_GOLD_SKILL_CONFIRM_TIMEOUT = 0.2
GOLD_SKILL_CONFIRM_INTERVAL = 0.02
GOLD_SKILL_INPUT_RETRY_INTERVAL = 0.1
GOLD_SKILL_COOLDOWN = 5.0  # in game, after any E of his
GOLD_SKILL_COOLING_MIN = 0.1
OPENING_GOLD_SKILL_DETECT_TIMEOUT = 0.4
# His counter after a perfect dodge, from its first tap: it lands after about 0.55s and his next
# normal 0.7s later. Battle reports 2026-12-27/28: held 0.8s from about 0.6s on, 0 of 12
# heavies came out. Tested 2026-12-28 with the hold ending 0.8s after: 0.70 brings the
# tail 1 of 3 times, 0.75 heavy and tail 11 of 11 times.
COUNTER_PLAYS_FOR = 0.75
COUNTER_ON_ENTRY = 0.6  # a perfect dodge this recent is still waiting for its counter
COUNTER_TAP_DELAY = 0.05  # usual time from the perfect dodge sound to that first tap
OPENING_DODGE_HEAVY_RETRIES = 2  # heavies repeated after ordinary dodges broke them
# Zankou stays away this long after the opening's gold E, so that it plays out off field.
OPENING_GOLD_SKILL_COVER = 1.0
OPENING_HEAVY_MAX_RESTARTS = 2  # program guard for the heavy opening's dodge restarts
# Daffodill's ring read before the switch back to Zankou: her Q/E/R effects make a single
# frame unreliable (live 00:57:24: read as not full, the ring entry ate Zankou's heavy).
OPENING_RING_READS = 4
OPENING_SWITCH_CONFIRM = 0.35  # usual time from the switch key to the confirmed switch
OPENING_SWITCH_SLOW = 0.5  # a switch not shown by then: attack while the key repeats
OPENING_SWITCH_GAP = 1.0  # the game refuses a switch this soon after the last one (BaseChar)
OPENING_RING_READ_INTERVAL = 0.05
OPENING_HANDED_OVER = object()  # the scripted opening is done; the planner goes on from here
GOLD_SKILL_AFTER_SAKIRI_ULTIMATE = 2  # user 2026-11-07: after Sakiri's second ultimate


@dataclass(frozen=True, slots=True)
class CoordinatedAxisSettings:
    """Axis settings read from the character config; build with axis_settings_from_config()."""

    trigger_key: str
    requiem_switch_key: str
    zankou_switch_key: str
    requiem_attack_duration: float
    requiem_free_skill_attack_duration: float
    zankou_switch_delay: float
    zankou_intro_wait_duration: float
    zankou_gold_skill_interrupt: bool
    zankou_gold_skill_once_per_bar: bool
    opening_zankou_gold_skill: bool
    opening_zankou_gold_skill_non_boss: bool
    opening_zankou_heavy_only: bool
    zankou_hold_duration: float
    zankou_normal_attack_duration: float
    zankou_dodge_normal_attack_duration: float
    requiem_real_skill_switch_slot: int


@dataclass(slots=True)
class _GoldSkillAttempt:
    attempted: bool = False
    finished: bool = False
    confirmation_deadline: float = 0.0
    next_retry_at: float = 0.0
    input_count: int = 0


def axis_settings_from_config(config_task) -> CoordinatedAxisSettings:
    """Read axis settings from the character config task; missing or invalid values (or no task)
    fall back to RequiemCombatConfigTask.DEFAULT_CONFIG, the single source of defaults."""

    from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask as Conf

    config = getattr(config_task, "config", None)

    def value(key):
        default = Conf.DEFAULT_CONFIG[key]
        return config.get(key, default) if hasattr(config, "get") else default

    def number(key):
        try:
            result = float(value(key))
            return max(0.0, result) if math.isfinite(result) else float(Conf.DEFAULT_CONFIG[key])
        except (TypeError, ValueError):
            return float(Conf.DEFAULT_CONFIG[key])

    def boolean(key):
        result = value(key)
        if isinstance(result, str):
            return result.strip().lower() in {"1", "true", "yes", "on"}
        return bool(result)

    def key_name(key):
        return str(value(key) or "").strip() or str(Conf.DEFAULT_CONFIG[key])

    def switch_slot(key):
        try:
            slot = int(str(value(key) or "关闭").strip())
        except (TypeError, ValueError):
            return 0
        return slot if 1 <= slot <= 4 else 0

    return CoordinatedAxisSettings(
        trigger_key=key_name(Conf.CONF_COAXIS_TRIGGER_KEY),
        requiem_switch_key=key_name(Conf.CONF_COAXIS_REQUIEM_SWITCH_KEY),
        zankou_switch_key=key_name(Conf.CONF_COAXIS_ZANKOU_SWITCH_KEY),
        requiem_attack_duration=number(Conf.CONF_COAXIS_REQUIEM_DURATION),
        requiem_free_skill_attack_duration=number(
            Conf.CONF_COAXIS_REQUIEM_FREE_SKILL_ATTACK_DURATION
        ),
        zankou_switch_delay=number(Conf.CONF_COAXIS_ZANKOU_SWITCH_DELAY),
        zankou_intro_wait_duration=number(Conf.CONF_COAXIS_ZANKOU_INTRO_WAIT_DURATION),
        zankou_gold_skill_interrupt=boolean(Conf.CONF_COAXIS_ZANKOU_GOLD_SKILL_INTERRUPT),
        zankou_gold_skill_once_per_bar=boolean(
            Conf.CONF_COAXIS_ZANKOU_GOLD_SKILL_ONCE_PER_BAR
        ),
        opening_zankou_gold_skill=boolean(Conf.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL),
        opening_zankou_gold_skill_non_boss=boolean(
            Conf.CONF_COAXIS_OPENING_ZANKOU_GOLD_SKILL_NON_BOSS
        ),
        opening_zankou_heavy_only=(
            value(Conf.CONF_COAXIS_OPENING_ZANKOU_STYLE) == Conf.OPENING_ZANKOU_HEAVY
        ),
        zankou_hold_duration=number(Conf.CONF_COAXIS_ZANKOU_HOLD_DURATION),
        zankou_normal_attack_duration=number(Conf.CONF_COAXIS_ZANKOU_NORMAL_DURATION),
        zankou_dodge_normal_attack_duration=number(Conf.CONF_COAXIS_ZANKOU_DODGE_NORMAL_DURATION),
        requiem_real_skill_switch_slot=switch_slot(
            Conf.CONF_COAXIS_REQUIEM_REAL_SKILL_SWITCH_SLOT
        ),
    )


def coordinated_axis_settings(char: "BaseChar") -> CoordinatedAxisSettings:
    """Read the shared test/combat timings from the character config."""

    return axis_settings_from_config(combat_config_task(char))


def _run_combat_normal_attacks(
    char: "BaseChar",
    duration: float,
    interval: float,
    *,
    stop_when: Callable[[], bool] | None = None,
) -> bool:
    deadline = char.now() + duration
    while char.now() < deadline:
        tick = char.now()
        if stop_when is not None and stop_when():
            return True
        char.normal_attack()
        sleep_to_beat(char, tick, interval, deadline)
    return bool(stop_when is not None and stop_when())


def last_sound_dodge_time(char: "BaseChar") -> float:
    """Read the last completed sound-triggered dodge without coupling to trigger internals."""

    getter = getattr(getattr(char, "task", None), "last_dodge_time", None)
    if not callable(getter):
        return 0.0
    try:
        return max(0.0, float(getter()))
    except (TypeError, ValueError):
        return 0.0


def last_sound_dodge_outcome(char: "BaseChar") -> "SoundDodgeOutcome | None":
    getter = getattr(getattr(char, "task", None), "last_sound_dodge_outcome", None)
    return getter() if callable(getter) else None


def _flush_pending_sound_dodge(char: "BaseChar") -> None:
    """Execute a queued sound action so a phase-boundary dodge is visible immediately."""

    flush_pending_dodge = getattr(getattr(char, "task", None), "flush_pending_dodge", None)
    if callable(flush_pending_dodge):
        flush_pending_dodge()


def _sound_dodge_since(
    char: "BaseChar",
    recorded_at: float,
) -> tuple[bool, float, "SoundDodgeOutcome | None"]:
    _flush_pending_sound_dodge(char)
    current_at = last_sound_dodge_time(char)
    dodged = current_at > recorded_at
    outcome = last_sound_dodge_outcome(char) if dodged else None
    return dodged, max(recorded_at, current_at), outcome


def _gold_skill_held_for_dark_star(char: "BaseChar") -> bool:
    """Keep the first gold E (awakening 5 fires once) for the combat's first Dark Star."""

    from src.lw.blackbird_sub_dps import opening_burst_held

    return opening_burst_held(char)


def _note_gold_skill_cast(char: "BaseChar") -> None:
    char.lw_gold_skill_cast_at = clock.now()  # same clock as last_ultimate_time
    task = getattr(char, "task", None)
    note = getattr(task, "lw_note_gold_skill", None)
    nullable_frame = getattr(getattr(task, "executor", None), "nullable_frame", None)
    if callable(note) and callable(nullable_frame):
        note(nullable_frame())


def _gold_skill_cooling(char: "BaseChar") -> bool:
    """His icon also turns gold while E cools down, over the number (user 2026-12-26 found it;
    logs: 0 of 73 presses in that state went out, and some cost the normal after the heavy).
    So the number read before the icon turned counts down; without one the icon decides."""

    read = getattr(getattr(char, "task", None), "lw_skill_cd_from_number", None)
    left = read(char.index, GOLD_SKILL_COOLDOWN + 0.5) if callable(read) else None
    return left is not None and left > GOLD_SKILL_COOLING_MIN


def _gold_skill_lit(char: "BaseChar", find_one) -> bool:
    return bool(find_one(Labels.zankou_skill_gold)) and not _gold_skill_cooling(char)


def _gold_skill_spent(char: "BaseChar", settings: CoordinatedAxisSettings) -> bool:
    """User 2026-12-26: one gold E per boss health bar breaks it; more in the overlap only cost
    Zankou the queued normal after his heavy. That goes for the one after Sakiri's second
    ultimate too: live 06:40:53 it took the last of the white bar before Daffodill's mark."""

    if not settings.zankou_gold_skill_once_per_bar:
        return False
    spent = getattr(getattr(char, "task", None), "lw_gold_skill_spent", None)
    return callable(spent) and spent() is True


def gold_skill_due_after_sakiri(char: "BaseChar") -> bool:
    """User 2026-11-07: Zankou's first axis after Sakiri's second ultimate of the combat
    casts his gold E. Due until a gold E is confirmed after that ultimate (it may not light
    up in that very turn); later ultimates do not make it due again."""

    from src.lw.combat_templates import SakiriBuffSupport

    sakiri = next(
        (
            mate
            for mate in getattr(getattr(char, "task", None), "chars", None) or ()
            if isinstance(mate, SakiriBuffSupport)
        ),
        None,
    )
    if sakiri is None:
        return False
    times = sakiri.lw_ultimate_times()
    if len(times) < GOLD_SKILL_AFTER_SAKIRI_ULTIMATE:
        return False
    due_since = times[GOLD_SKILL_AFTER_SAKIRI_ULTIMATE - 1]
    return getattr(char, "lw_gold_skill_cast_at", -1.0) < due_since


def _try_zankou_gold_skill_interrupt(
    char: "BaseChar",
    context: "CombatContext",
    partner: "BaseChar",
    settings: CoordinatedAxisSettings,
    attempt: _GoldSkillAttempt,
    phase_deadline: float,
) -> bool:
    """Try yellow E between normal attacks without blocking the active axis."""

    if attempt.finished or not settings.zankou_gold_skill_interrupt:
        return False
    find_one = getattr(getattr(char, "task", None), "find_one", None)
    if not callable(find_one):
        return False

    logger = getattr(char, "logger", None)
    log_info = getattr(logger, "info", None)
    next_frame = getattr(getattr(char, "task", None), "next_frame", None)
    if callable(next_frame):
        next_frame()
    now = char.now()
    if not attempt.attempted:
        if not _gold_skill_lit(char, find_one) or _gold_skill_held_for_dark_star(char):
            return False
        if _gold_skill_spent(char, settings):
            attempt.finished = True
            if callable(log_info := getattr(logger, "info", None)):
                log_info("zankou gold skill kept: it already broke the boss on this health bar")
            return False
        attempt.attempted = True
        attempt.confirmation_deadline = min(now + GOLD_SKILL_CONFIRM_TIMEOUT, phase_deadline)
        attempt.next_retry_at = now + GOLD_SKILL_INPUT_RETRY_INTERVAL
        attempt.input_count = 1
        action_name = "zankou_gold_skill"
        if callable(log_info):
            log_info("zankou coordinated axis gold skill detected; attempting input")
    else:
        if not find_one(Labels.zankou_skill_gold):
            if callable(log_info):
                log_info("zankou coordinated axis gold skill confirmed")
            _note_gold_skill_cast(char)
            _finish_zankou_axis(char, partner, reason="zankou gold skill complete")
            return True
        if now >= attempt.confirmation_deadline:
            attempt.finished = True
            if callable(log_info):
                log_info("zankou coordinated axis gold skill not confirmed; continuing axis")
            return False
        if now < attempt.next_retry_at:
            return False
        attempt.input_count += 1
        attempt.next_retry_at += GOLD_SKILL_INPUT_RETRY_INTERVAL
        action_name = f"zankou_gold_skill_retry_{attempt.input_count}"
        if callable(log_info):
            log_info(
                "zankou coordinated axis gold skill unchanged; "
                f"retrying input {attempt.input_count}"
            )

    send_skill_key = getattr(char, "send_skill_key", None)
    if not callable(send_skill_key) or send_skill_key(
        down_time=0.05,
        interval=0.25 if attempt.input_count == 1 else -1,
        action_name=action_name,
    ) is False:
        attempt.finished = True
        log_warning = getattr(logger, "warning", None)
        if callable(log_warning):
            log_warning("zankou coordinated axis gold skill input was not sent")
        return False

    if callable(next_frame):
        next_frame()
    if not find_one(Labels.zankou_skill_gold):
        if callable(log_info):
            log_info("zankou coordinated axis gold skill confirmed")
        _note_gold_skill_cast(char)
        _finish_zankou_axis(char, partner, reason="zankou gold skill complete")
        return True
    return False


def _send_zankou_gold_skill_until_confirmed(
    char: "BaseChar",
    find_one,
    *,
    phase_deadline: float,
    action_name: str,
) -> bool:
    """Send Zankou's gold skill until it is confirmed or the bounded window ends."""

    logger = getattr(char, "logger", None)
    log_info = getattr(logger, "info", None)
    if callable(log_info):
        log_info("zankou coordinated axis gold skill detected; attempting input")
    send_skill_key = getattr(char, "send_skill_key", None)
    if not callable(send_skill_key):
        log_warning = getattr(logger, "warning", None)
        if callable(log_warning):
            log_warning("zankou coordinated axis gold skill input was not sent")
        return False

    confirmation_deadline = min(char.now() + GOLD_SKILL_CONFIRM_TIMEOUT, phase_deadline)
    next_retry_at = char.now() + GOLD_SKILL_INPUT_RETRY_INTERVAL
    input_count = 1
    if send_skill_key(
        down_time=0.05,
        interval=0.25,
        action_name=action_name,
    ) is False:
        log_warning = getattr(logger, "warning", None)
        if callable(log_warning):
            log_warning("zankou coordinated axis gold skill input was not sent")
        return False

    while True:
        next_frame = getattr(getattr(char, "task", None), "next_frame", None)
        if callable(next_frame):
            next_frame()
        if not find_one(Labels.zankou_skill_gold):
            if callable(log_info):
                log_info("zankou coordinated axis gold skill confirmed")
            _note_gold_skill_cast(char)
            return True
        remaining = confirmation_deadline - char.now()
        if remaining <= 0:
            if callable(log_info):
                log_info("zankou coordinated axis gold skill not confirmed; continuing axis")
            return False
        if char.now() >= next_retry_at:
            input_count += 1
            if callable(log_info):
                log_info(
                    "zankou coordinated axis gold skill unchanged; "
                    f"retrying input {input_count}"
                )
            if send_skill_key(
                down_time=0.05,
                action_name=f"{action_name}_retry_{input_count}",
            ) is False:
                log_warning = getattr(logger, "warning", None)
                if callable(log_warning):
                    log_warning("zankou coordinated axis gold skill retry input was not sent")
            next_retry_at += GOLD_SKILL_INPUT_RETRY_INTERVAL
            continue
        retry_remaining = next_retry_at - char.now()
        char.sleep(min(GOLD_SKILL_CONFIRM_INTERVAL, remaining, retry_remaining))


def _try_zankou_gold_skill_after_dodge(
    char: "BaseChar",
    context: "CombatContext",
    partner: "BaseChar",
    settings: CoordinatedAxisSettings,
) -> bool:
    """Consume an already-lit gold E after dodge recovery before restarting heavy.

    User 2026-10-18: "gold E interrupts the overlap" only governs the overlap itself; the
    gold E after a dodge goes out either way.
    """

    task = getattr(char, "task", None)
    find_one = getattr(task, "find_one", None)
    if not callable(find_one):
        return False
    next_frame = getattr(task, "next_frame", None)
    if callable(next_frame):
        next_frame()
    if not _gold_skill_lit(char, find_one) or _gold_skill_held_for_dark_star(char):
        return False

    logger = getattr(char, "logger", None)
    log_info = getattr(logger, "info", None)
    if callable(log_info):
        log_info("zankou post-dodge gold skill detected; attempting before heavy restart")
    if not _send_zankou_gold_skill_until_confirmed(
        char,
        find_one,
        phase_deadline=char.now() + POST_DODGE_GOLD_SKILL_CONFIRM_TIMEOUT,
        action_name="zankou_post_dodge_gold_skill",
    ):
        if callable(log_info):
            log_info("zankou post-dodge gold skill not confirmed; restarting original axis")
        return False

    _finish_zankou_axis(char, partner, reason="zankou gold skill complete")
    return True


def _wait_for_zankou_gold_skill(char: "BaseChar", timeout: float) -> object | None:
    """Wait briefly for the gold E template after the opening switch settles."""

    find_one = getattr(getattr(char, "task", None), "find_one", None)
    if not callable(find_one):
        return None
    deadline = char.now() + timeout
    while True:
        next_frame = getattr(getattr(char, "task", None), "next_frame", None)
        if callable(next_frame):
            next_frame()
        if _gold_skill_lit(char, find_one):
            return find_one
        remaining = deadline - char.now()
        if remaining <= 0:
            return None
        char.sleep(min(GOLD_SKILL_CONFIRM_INTERVAL, remaining))


def _opening_switcher(task_switch_to_char):
    """Adapt fixed opening switches to RU ``_switch_to_char(decision, ...)``.

    The opening sequence chooses its own targets, so each switch is an explicit decision
    without planner retargeting (``retry_intro`` stays False in RU).
    """

    def scripted_switch(*args, **kwargs):
        task = getattr(task_switch_to_char, "__self__", None)
        if task is None:
            return task_switch_to_char(*args, **kwargs)
        task._lw_scripted_opening_switch = True
        try:
            return task_switch_to_char(*args, **kwargs)
        finally:
            task._lw_scripted_opening_switch = False

    def switch_to_char(target, *, current_char, has_intro, log_prefix, send_switch_attack=True):
        from src.combat.planner import SwitchDecision

        decision = SwitchDecision(target, log_prefix, 0, has_intro)
        return scripted_switch(
            decision,
            current_char=current_char,
            log_prefix=log_prefix,
            send_switch_attack=send_switch_attack,
        )

    return switch_to_char


def _opening_switch_has_intro(planner, current_char: "BaseChar", target: "BaseChar") -> bool:
    """Return whether the opening switch consumes the current ring entry."""

    is_cycle_full = getattr(current_char, "is_cycle_full", None)
    target_has_intro = getattr(planner, "lw_switch_target_has_intro", None)
    if not callable(is_cycle_full) or not callable(target_has_intro):
        return False
    try:
        intro_available = bool(is_cycle_full())
        return bool(target_has_intro(current_char, target, intro_available))
    except (AttributeError, RuntimeError, TypeError):
        return False


def _consume_opening_intro(char: "BaseChar", ability_next: bool = False) -> None:
    """Consume a ring intro during the opening before the next scripted input.

    With ``ability_next`` a Q, an E or Zankou's heavy follows: it is tried as early as in any
    other ring entry (``BaseChar.perform_intro``).
    """

    if not bool(getattr(char, "has_intro", False)):
        return
    char.add_intro_motion_freeze(clock.now())
    # The opening waits for the entry even when ordinary relay skips it.
    duration = char.intro_motion_freeze_duration()
    if ability_next:
        duration = min(duration, CharExtMixin.INTRO_ENTRY_ABILITY_DELAY)
    duration = max(0.0, duration - _entry_played_in_dodge(char))
    char.logger.info(f"combat opening waits for {char} ring entry {duration:.2f}s")
    note_ring_entry(char)
    char.sleep(duration)
    char.has_intro = False


def _entry_played_in_dodge(char: "BaseChar") -> float:
    """Seconds of the entry that went by while a dodge held up the switch confirmation.

    Live 2026-12-28 03:32:53: Zankou dodged 0.1s after the switch key, Daffodill's entry hit
    on time (0.88s after the key), but the switch was confirmed after 0.8s instead of 0.35s
    and the full wait started only then (user: she stood idle before her Q).
    """

    key_at = getattr(char, "switch_in_key_at", None)
    if key_at is None or last_sound_dodge_time(char) < key_at:
        return 0.0
    return max(0.0, char.now() - key_at - OPENING_SWITCH_CONFIRM)


def _opening_ring_target(task, planner, source: "BaseChar") -> "BaseChar | None":
    """Return the teammate that would trigger a ring reaction when leaving ``source``."""

    is_cycle_full = getattr(source, "is_cycle_full", None)
    find_target = getattr(task, "find_element_reaction_target", None)
    if not callable(is_cycle_full) or not callable(find_target):
        return None
    try:
        if not is_cycle_full():
            return None
        target = find_target(source)
    except (AttributeError, RuntimeError, TypeError):
        return None
    if target is None or target is source or bool(getattr(target, "is_dead", False)):
        return None
    can_switch_to = getattr(planner, "lw_can_switch_to", None)
    if callable(can_switch_to) and not can_switch_to(target):
        return None
    return target


def run_zankou_opening_gold_skill(task) -> bool:
    """Insert Zankou's yellow E (or only his heavy attack) before the ordinary opening.

    Both styles hand off the same way afterwards (user 2026-11-07): a full ring switches
    to the purple partner.
    """

    get_current_char = getattr(task, "get_current_char", None)
    task_switch_to_char = getattr(task, "_switch_to_char", None)
    planner = getattr(task, "combat_planner", None)
    if not callable(get_current_char) or not callable(task_switch_to_char) or planner is None:
        return False
    switch_to_char = _opening_switcher(task_switch_to_char)
    current_char = get_current_char(raise_exception=False)
    if current_char is None:
        return False
    zankou = next(
        (
            char
            for char in getattr(task, "chars", ())
            if char is not None
            and not bool(getattr(char, "is_dead", False))
            and str(getattr(char, "impl_id", "")) == ZANKOU_MAIN_DPS_IMPL_ID
        ),
        None,
    )
    if zankou is None:
        return False
    settings = coordinated_axis_settings(zankou)
    if not settings.opening_zankou_gold_skill:
        return False
    is_boss = getattr(task, "is_boss", None)
    if not settings.opening_zankou_gold_skill_non_boss and (
        not callable(is_boss) or not is_boss()
    ):
        logger = getattr(task, "logger", None)
        log_info = getattr(logger, "info", None)
        if callable(log_info):
            log_info("combat opening zankou gold skill skipped outside a boss fight")
        return False
    partner = coordinated_axis_partner(
        zankou,
        None,
    )
    if partner is None:
        return False
    from src.lw.blackbird_sub_dps import ZANKOU_OPENING_MODES, SetupStep, team_setup_step, team_mode

    mode = team_mode(zankou)
    if mode is not None and mode not in ZANKOU_OPENING_MODES:
        log_info = getattr(getattr(task, "logger", None), "info", None)
        if callable(log_info):
            log_info(f"combat opening zankou gold skill skipped: {mode}")
        return False
    # A Blackbird sub-DPS team leaves the rest of the opening to its ultimate setup.
    dark_star_team = team_setup_step(zankou) is not SetupStep.INACTIVE

    confirm = getattr(task, "lw_confirm_field_char", None)
    if current_char is not zankou and callable(confirm):
        # Live 2026-12-26: Zankou was on field, but a teammate's portrait kept the on-field ring.
        current_char = confirm(current_char)
    opening_decision = planner.decide_combat_start_char(current_char)
    opening_target = opening_decision.target
    if opening_target is None or opening_target is zankou:
        opening_target = current_char
    logger = getattr(task, "logger", None)
    log_info = getattr(logger, "info", None)
    if callable(log_info):
        log_info("combat opening inserts zankou gold skill before ordinary opening target")
    zankou_switched_at = None
    if current_char is not zankou:
        zankou_has_intro = _opening_switch_has_intro(planner, current_char, zankou)
        record = getattr(task, "lw_record_opening_field_char", None)
        if callable(record):
            record(current_char)
        # Live 2026-12-26 00:39/00:42: this switch showed only after 1.3-2.0s and the
        # character on field stood idle; a wait in combat attacks (user rule). A usual switch
        # shows in 0.3-0.5s and stays clean for his heavy, and so does a ring entry.
        task._lw_opening_switch_attack_at = zankou.now() + OPENING_SWITCH_SLOW
        try:
            switch_to_char(
                zankou,
                current_char=current_char,
                has_intro=zankou_has_intro,
                log_prefix="lw opening zankou gold skill",
                send_switch_attack=not zankou_has_intro,
            )
        finally:
            task._lw_opening_switch_attack_at = None
        zankou_switched_at = zankou.now()
    if get_current_char(raise_exception=False) is not zankou:
        return False

    _consume_opening_intro(zankou, ability_next=True)
    iroi_mates = None if settings.opening_zankou_heavy_only else iroi_team(zankou)
    if iroi_mates is not None and iroi_mates.all_alive():
        return _opening_iroi_team(
            task, iroi_mates, settings, switch_to_char, zankou_switched_at
        )
    daffodill = None
    if dark_star_team and not settings.opening_zankou_heavy_only:
        daffodill = _team_daffodill(zankou)
    if daffodill is not None:
        # User 2026-11-07: with Daffodill the gold E opening rings into her for Q, E and R,
        # then Blackbird for a Dark Star, then back to Zankou for the usual heavy -> gold E.
        # User 2026-12-28: Zankou always plays one overlap turn first. World bosses only
        # count as a fight once hit: before that his ring is not restored and a switch
        # triggers no reaction. Simulated total damage is the same as ringing at once.
        _run_opening_heavy_axis(zankou, settings)
        if zankou_switched_at is not None:  # the game's switch gap
            _attack_until(zankou, zankou_switched_at + OPENING_SWITCH_GAP)
        # User 2026-12-19: the opening prepares the gold E, so Daffodill's Q, E and R and
        # Blackbird's Dark Star come first with or without Zankou's ring; without it the
        # switch to her is an ordinary one (no Scorch, no stored flame).
        ring = _opening_ring_target(task, planner, zankou) is daffodill
        return _opening_daffodill_turn(
            task, planner, zankou, daffodill, switch_to_char, get_current_char, ring=ring
        )
    gold_skill_cast = False
    if settings.opening_zankou_heavy_only:
        _run_opening_heavy_axis(zankou, settings)
        if callable(log_info):
            log_info("combat opening zankou heavy axis done; gold skill not waited for")
    else:
        gold_skill_cast = _opening_heavy_then_gold_skill(zankou, settings)

    if dark_star_team:
        ring_target = _opening_ring_target(task, planner, zankou)
        if ring_target is not None:
            if callable(log_info):
                log_info(
                    f"combat opening zankou gold skill triggers ring reaction on {ring_target}; "
                    "ultimate setup continues"
                )
            switch_to_char(
                ring_target,
                current_char=zankou,
                has_intro=True,
                log_prefix="lw opening zankou gold skill ring",
                send_switch_attack=False,
            )
        elif gold_skill_cast:
            _opening_cover_gold_skill(task, planner, zankou, switch_to_char, get_current_char)
        return True

    # Zankou-started openings only need to leave Zankou; the Requiem fallback
    # is dropped when a ring switch already does that.
    fallback_target = None
    zankou_handoff = opening_target is zankou
    if zankou_handoff:
        decide_switch = getattr(planner, "decide_switch", None)
        handoff_decision = decide_switch(zankou) if callable(decide_switch) else None
        planned_target = getattr(handoff_decision, "target", None)
        if planned_target is not None and planned_target is not zankou:
            opening_target = planned_target
        else:
            opening_target = None
            fallback_target = partner

    # The ring switch follows Zankou's opening whether or not yellow E came out.
    handoff_source = zankou
    ring_target = _opening_ring_target(task, planner, zankou)
    if ring_target is not None and ring_target is not opening_target:
        if callable(log_info):
            log_info(f"combat opening zankou gold skill triggers ring reaction on {ring_target}")
        switch_to_char(
            ring_target,
            current_char=zankou,
            has_intro=True,
            log_prefix="lw opening zankou gold skill ring",
            send_switch_attack=False,
        )
        if get_current_char(raise_exception=False) is not ring_target:
            return False
        _consume_opening_intro(ring_target)
        if opening_target is None:
            return True
        handoff_source = ring_target
    elif opening_target is None:
        opening_target = fallback_target

    if zankou_handoff and callable(log_info):
        log_info(f"combat opening zankou gold skill hands off to {opening_target}")
    switch_to_char(
        opening_target,
        current_char=handoff_source,
        has_intro=_opening_switch_has_intro(planner, handoff_source, opening_target),
        log_prefix="lw opening zankou gold skill return",
        send_switch_attack=False,
    )
    return get_current_char(raise_exception=False) is opening_target


def _team_blackbird(zankou: "BaseChar") -> "BaseChar | None":
    from src.lw.blackbird_sub_dps import team_blackbird

    return team_blackbird(zankou)


def _team_daffodill(zankou: "BaseChar") -> "BaseChar | None":
    """The Daffodill template when she is the purple partner of the Blackbird team."""

    from src.lw.blackbird_sub_dps import team_blackbird
    from src.lw.daffodill_sub_dps import DaffodillSubDps

    blackbird = team_blackbird(zankou)
    purple = None if blackbird is None else blackbird.team_purple()
    return purple if isinstance(purple, DaffodillSubDps) else None


def _opening_heavy_then_gold_skill(
    zankou: "BaseChar", settings: CoordinatedAxisSettings, heavies: int = 1
) -> bool:
    """The gold E opening: a heavy brings the gold E, which is cast once it lights; with
    ``heavies`` > 1 a heavy that brought none is tried again. Returns whether it was cast.

    A sound dodge in the heavy recovers as in the overlap and casts the counter, itself a
    gold E (user 2026-11-07). An ordinary dodge has no counter: the heavy it broke is played
    again (user 2026-12-25: Zankou went on to his ultimate without the gold E).
    """

    log_info = getattr(getattr(zankou, "logger", None), "info", None)
    find_one = None
    heavy = dodge_retries = 0
    while heavy < heavies:
        dodged, dodge_at, outcome = run_coaxis_heavy_until_sound_dodge(
            zankou, settings.zankou_hold_duration, last_sound_dodge_time(zankou)
        )
        if dodged:
            perfect = bool(getattr(outcome, "perfect_dodge", False))
            if _opening_dodge_counter(
                zankou,
                settings,
                dodge_at,
                outcome,
                keep_first_for_dark_star=False,
                detect_timeout=OPENING_GOLD_SKILL_DETECT_TIMEOUT if perfect else 0.0,
            ):
                return True
            if dodge_retries >= OPENING_DODGE_HEAVY_RETRIES:
                return False
            dodge_retries += 1
            if callable(log_info):
                log_info(
                    "combat opening zankou heavy broken by a dodge without a gold skill; "
                    f"heavy again {dodge_retries}/{OPENING_DODGE_HEAVY_RETRIES}"
                )
            continue
        heavy += 1
        find_one = _wait_for_zankou_gold_skill(zankou, OPENING_GOLD_SKILL_DETECT_TIMEOUT)
        if find_one is not None:
            break
        if heavy < heavies and callable(log_info):
            log_info("combat opening zankou gold skill not lit after the heavy; one more heavy")
    if find_one is None:
        if callable(log_info):
            log_info(
                "combat opening zankou gold skill was not detected; returning to ordinary opening"
            )
        return False
    return _send_zankou_gold_skill_until_confirmed(
        zankou,
        find_one,
        phase_deadline=zankou.now() + GOLD_SKILL_CONFIRM_TIMEOUT,
        action_name="zankou_opening_gold_skill",
    )


def _opening_cover_gold_skill(
    task, planner, zankou: "BaseChar", switch_to_char, get_current_char
) -> None:
    """Leave right after the opening's gold E, then come back for his ultimate.

    User 2026-12-25 (tested): the gold E still breaks the boss when Zankou switches out
    after it, while his ultimate cast right after it cuts it off. Blackbird covers: blue
    and red make no ring reaction. Her Q1 supports his ultimate (user 2026-12-26), so with
    Q1 ready she stays and her own turn casts it at once: battle reports of 2026-12-25 show
    the break inside a teammate's cutscene all the same. Without Q1 she only attacks.
    """

    from src.lw.blackbird_sub_dps import setup_relay, ult_setup_pending

    if setup_relay(zankou):
        return  # the round needs someone else first (Sakiri's Q): he leaves by himself
    log_info = getattr(getattr(task, "logger", None), "info", None)
    blackbird = _team_blackbird(zankou)
    mates = [blackbird, *(getattr(task, "chars", None) or ())]
    cover = next(
        (
            mate
            for mate in mates
            if mate is not None and mate is not zankou and not getattr(mate, "is_dead", False)
        ),
        None,
    )
    if cover is None:
        if callable(log_info):
            log_info("combat opening gold skill has no teammate to cover it")
        return
    # Read on field: his off-field icon is not reliable this early in a combat.
    ultimate_ready = bool(zankou.ultimate_available())
    if callable(log_info):
        log_info(f"combat opening {cover} covers zankou's gold skill before his ultimate")
    switch_to_char(
        cover,
        current_char=zankou,
        has_intro=_opening_switch_has_intro(planner, zankou, cover),
        log_prefix="lw opening zankou gold skill cover",
        send_switch_attack=False,
    )
    if get_current_char(raise_exception=False) is not cover:
        return
    arrived = cover.now()
    _consume_opening_intro(cover)
    while cover.now() < arrived + OPENING_GOLD_SKILL_COVER:
        if cover is blackbird and blackbird.opening_q1_goes_first():
            return  # her turn casts Q1 and hands over to his ultimate
        tick = cover.now()
        cover.normal_attack()
        sleep_to_beat(cover, tick, deadline=arrived + OPENING_GOLD_SKILL_COVER)
    if not ultimate_ready or ult_setup_pending(zankou):
        return  # nothing to come back for yet: the planner goes on from here
    switch_to_char(
        zankou,
        current_char=cover,
        has_intro=_opening_switch_has_intro(planner, cover, zankou),
        log_prefix="lw opening back to zankou for his ultimate",
        send_switch_attack=False,
    )
    if get_current_char(raise_exception=False) is zankou:
        _consume_opening_intro(zankou, ability_next=True)


def _opening_iroi_team(
    task, team, settings: CoordinatedAxisSettings, switch_to_char, zankou_switched_at
) -> bool:
    def heavy():
        _run_opening_heavy_axis(team.zankou, settings)
        if zankou_switched_at is not None:  # the game's switch gap
            _attack_until(team.zankou, zankou_switched_at + OPENING_SWITCH_GAP)

    def enter(char, ring=False):
        current = task.get_current_char(raise_exception=False)
        if current is char:
            return True
        switch_to_char(
            char,
            current_char=current,
            has_intro=ring and bool(current.is_cycle_full()),
            log_prefix="lw opening iroi team",
            send_switch_attack=False,
        )
        if task.get_current_char(raise_exception=False) is not char:
            return False
        _consume_opening_intro(char, ability_next=True)
        return True

    return play_opening(
        team, enter, heavy, lambda: _opening_heavy_then_gold_skill(team.zankou, settings, heavies=2)
    )


def _opening_daffodill_turn(
    task,
    planner,
    zankou: "BaseChar",
    daffodill: "BaseChar",
    switch_to_char,
    get_current_char,
    *,
    ring: bool = True,
) -> bool:
    """Daffodill's Q, E and R, Blackbird's Dark Star, Zankou's gold E, covered off field.

    With ``ring`` Zankou rings into her (Scorch, stored flame); otherwise the switch to her
    is an ordinary one.
    """

    log_info = getattr(getattr(task, "logger", None), "info", None)
    if callable(log_info):
        how = "ring" if ring else "ordinary switch (no ring)"
        log_info(f"combat opening zankou {how} into {daffodill} for her Q, E and R")
    switch_to_char(
        daffodill,
        current_char=zankou,
        has_intro=ring,
        log_prefix=f"lw opening zankou {'ring' if ring else 'switch'} to daffodill",
        send_switch_attack=False,
    )
    if get_current_char(raise_exception=False) is not daffodill:
        return False
    _consume_opening_intro(daffodill, ability_next=True)
    daffodill.perform_opening_turn()
    last = _opening_blackbird_dark_star(
        task, planner, zankou, daffodill, switch_to_char, get_current_char
    )
    if last is None:
        return False
    if last is OPENING_HANDED_OVER:
        return True
    ring_full = bool(last.is_cycle_full())  # one look, as in the fight (user 2026-12-28)
    has_intro = _switch_target_has_intro(planner, last, zankou, ring_full)
    if callable(log_info):
        log_info(f"combat opening {last} ring full {ring_full}; back to zankou")
    switch_to_char(
        zankou,
        current_char=last,
        has_intro=has_intro,
        log_prefix=f"lw opening {_opening_role(last, daffodill)} back to zankou",
        send_switch_attack=False,
    )
    if get_current_char(raise_exception=False) is not zankou:
        return False
    _consume_opening_intro(zankou, ability_next=True)
    # This gold E is the one that breaks the boss (user 2026-11-07): a heavy lost to an
    # unnoticed entry gets one more try.
    if _opening_heavy_then_gold_skill(zankou, coordinated_axis_settings(zankou), heavies=2):
        _opening_cover_gold_skill(task, planner, zankou, switch_to_char, get_current_char)
    return True


def _opening_blackbird_dark_star(
    task, planner, zankou: "BaseChar", daffodill: "BaseChar", switch_to_char, get_current_char
) -> "BaseChar | None":
    """Daffodill -> Blackbird so a Dark Star covers the breaking gold E (user 2026-11-07:
    that hit outdoes Zankou's ultimate, so the Dark Star goes to it).

    Daffodill's full ring opens it on Blackbird's entry, which stays silent; otherwise
    Blackbird fills her ring (normal E, unless already full) and rings straight back into
    Daffodill. Returns who is on field for the switch to Zankou, None when a switch failed.

    A boss that respawns in place meets Blackbird still in the last fight's Witch form, where
    her normal E does not go out. User 2026-12-28: her Q2 closes it and the opening goes on.
    Overlapping instead brought the breaking gold E 12s later, at the end of the Dark Star.
    """

    blackbird = _team_blackbird(zankou)
    if blackbird is None or bool(getattr(blackbird, "is_dead", False)):
        return daffodill
    log_info = getattr(getattr(task, "logger", None), "info", None)
    daffodill_full = bool(daffodill.is_cycle_full())
    source = daffodill
    if not daffodill_full:  # a full ring opens the Dark Star with Blackbird right away
        source = _opening_iroi_skill(daffodill, switch_to_char, get_current_char)
        if source is None:
            return None
    has_intro = _switch_target_has_intro(planner, source, blackbird, daffodill_full)
    if callable(log_info):
        log_info(f"combat opening daffodill ring full {daffodill_full}; to blackbird")
    switch_to_char(
        blackbird,
        current_char=source,
        has_intro=has_intro,
        log_prefix="lw opening daffodill to blackbird",
        send_switch_attack=False,
    )
    if get_current_char(raise_exception=False) is not blackbird:
        return None
    arrived = blackbird.now()
    if has_intro:
        _consume_opening_intro(blackbird)
        _attack_until(blackbird, arrived + OPENING_SWITCH_GAP)
        return blackbird

    blackbird_full = bool(blackbird.is_cycle_full())
    skills_disabled = getattr(blackbird, "lw_skills_disabled_for_test", None)
    if not blackbird_full and not (callable(skills_disabled) and skills_disabled()):
        blackbird_full = _blackbird_e_fills_her_ring(blackbird, log_info)
        if blackbird_full is None:
            return OPENING_HANDED_OVER
    _attack_until(blackbird, arrived + OPENING_SWITCH_GAP)
    if not blackbird_full:
        # No Dark Star without her ring: Daffodill would only stand there for the switch gap.
        if callable(log_info):
            log_info("combat opening blackbird ring not full; no dark star, back to zankou")
        return blackbird
    back_intro = _switch_target_has_intro(planner, blackbird, daffodill, blackbird_full)
    if callable(log_info):
        log_info(f"combat opening blackbird ring full {blackbird_full}; back to daffodill")
    switch_to_char(
        daffodill,
        current_char=blackbird,
        has_intro=back_intro,
        log_prefix="lw opening blackbird back to daffodill",
        send_switch_attack=False,
    )
    if get_current_char(raise_exception=False) is not daffodill:
        return None
    arrived = daffodill.now()
    if daffodill.has_intro:
        # Nothing to wait for: her entry hits 0.9s after the key, inside the switch gap below.
        daffodill.add_intro_motion_freeze(clock.now())
        daffodill.has_intro = False
    _attack_until(daffodill, arrived + OPENING_SWITCH_GAP)
    return daffodill


def _blackbird_e_fills_her_ring(blackbird: "BaseChar", log_info) -> bool | None:
    """Her normal E, after Q2 closed a Witch form left from the last fight. Returns whether
    the ring is full, None when the Witch form stays: the planner overlaps with it then.

    One look at the Q icon on the frame already there comes before E. The second round is for
    an E that did not fill the ring because that look missed the icon.
    """

    witch_form_shows = getattr(blackbird, "witch_form_on_screen", None)
    for attempt in range(2):
        if callable(witch_form_shows) and witch_form_shows():
            closed = blackbird.close_leftover_witch_form()
            if callable(log_info):
                log_info(
                    "combat opening blackbird is still in her witch form; "
                    + ("Q2 closed it" if closed else "Q2 did not go out, overlap takes over")
                )
            if not closed:
                return None
        elif attempt:
            return False
        if callable(log_info):
            log_info("combat opening blackbird normal E fills her ring for the dark star")
        blackbird.click_skill()
        if _ring_full_in_a_few_frames(blackbird):
            return True
    return False


def _opening_iroi_skill(
    daffodill: "BaseChar", switch_to_char, get_current_char
) -> "BaseChar | None":
    """Iroi's team buff before the Dark Star opens, so Zankou's ultimate gets both.

    Returns who is on field afterwards, None when the switch failed.
    """

    from src.lw.iroi_support import team_iroi

    iroi = team_iroi(daffodill)
    if iroi is None or not iroi.skill_available():
        return daffodill
    switch_to_char(
        iroi,
        current_char=daffodill,
        has_intro=False,
        log_prefix="lw opening daffodill to iroi",
        send_switch_attack=False,
    )
    if get_current_char(raise_exception=False) is not iroi:
        return None
    iroi.perform_opening_skill()
    return iroi


def _switch_target_has_intro(planner, current: "BaseChar", target: "BaseChar", full) -> bool:
    """Whether this scripted switch is a ring reaction.

    The game does not ask whom the planner would send in. With Sakiri in the team the setup
    step allowed only her, so Blackbird's ring into Daffodill, a Dark Star in 6 of 6 reports,
    went unrecorded and the combat's "first" one came 15-40s later (2026-12-25 to 2027-01-01).
    """

    target_has_intro = getattr(planner, "lw_switch_target_has_intro", None)
    if callable(target_has_intro) and target_has_intro(current, target, full):
        return True
    can_react = getattr(getattr(current, "task", None), "can_element_react", None)
    return bool(full) and callable(can_react) and can_react(current, target) is True


def _opening_role(char: "BaseChar", daffodill: "BaseChar") -> str:
    return "daffodill" if char is daffodill else "blackbird"


def _attack_until(char: "BaseChar", until: float) -> None:
    """Normal attacks until ``until`` (a wait in combat attacks, user rule)."""

    while char.now() < until:
        tick = char.now()
        char.normal_attack()
        sleep_to_beat(char, tick, deadline=until)


def _ring_full_in_a_few_frames(char: "BaseChar") -> bool:
    """Right after a cast the ring needs a moment to show full. Anywhere else one look decides:
    logs 2026-12-21~28, it was not full in 95% of the openings and only cost 0.2s each time."""

    next_frame = getattr(getattr(char, "task", None), "next_frame", None)
    for read in range(OPENING_RING_READS):
        if read:
            char.sleep(OPENING_RING_READ_INTERVAL)
        if callable(next_frame):
            next_frame()
        if char.is_cycle_full():
            return True
    return False


def _run_opening_heavy_axis(zankou: "BaseChar", settings: CoordinatedAxisSettings) -> None:
    """Zankou's overlap heavy and normals for the heavy opening (user 2026-11-07).

    Same inputs as one combat axis turn: the dodge-aware hold, then normals for the
    configured time, restarted after a sound dodge's recovery. Without the axis' gold E and
    hand-off: the opening switches on by itself afterwards.
    """

    plain = replace(settings, zankou_gold_skill_interrupt=False)
    dodge_at = last_sound_dodge_time(zankou)
    for _ in range(OPENING_HEAVY_MAX_RESTARTS + 1):
        dodged, dodge_at, outcome = run_coaxis_heavy_until_sound_dodge(
            zankou, plain.zankou_hold_duration, dodge_at
        )
        if not dodged:
            deadline = zankou.now() + plain.zankou_normal_attack_duration
            dodged, _, dodge_at, outcome = _run_normal_attacks_until_sound_dodge(
                zankou,
                deadline,
                COAXIS_NORMAL_ATTACK_INTERVAL,
                dodge_at,
                None,
                None,
                plain,
                _GoldSkillAttempt(),
            )
            if not dodged:
                return
        if _opening_dodge_counter(
            zankou, plain, dodge_at, outcome, keep_first_for_dark_star=True
        ):
            return
        if _counter_playing(zankou):
            # User 2026-12-28: the counter has hit the boss, so the fight is on and the ring
            # works; simulated, one more overlap here costs more than it deals.
            zankou.logger.info("combat opening zankou countered; no overlap again before leaving")
            return
        dodge_at = last_sound_dodge_time(zankou)
    zankou.logger.info("combat opening zankou heavy restarted after every dodge; moving on")


def _opening_dodge_counter(
    zankou: "BaseChar",
    settings: CoordinatedAxisSettings,
    dodge_at: float,
    outcome: "SoundDodgeOutcome | None",
    *,
    keep_first_for_dark_star: bool,
    detect_timeout: float = OPENING_GOLD_SKILL_DETECT_TIMEOUT,
) -> bool:
    """A sound dodge in the opening: the overlap's dodge recovery (a perfect dodge taps
    twice, which brings the counter gold E), then that gold E if it lights. Returns whether
    one was cast. ``keep_first_for_dark_star`` applies the overlap's hold of the combat's
    first gold E for the first Dark Star; the gold E opening casts it anyway."""

    _log_zankou_sound_dodge_recovery(zankou, settings.zankou_dodge_normal_attack_duration, outcome)
    held = keep_first_for_dark_star and _gold_skill_held_for_dark_star(zankou)
    _run_zankou_dodge_recovery(zankou, settings, dodge_at, outcome, leaves=held)
    if held:
        return False
    find_one = _wait_for_zankou_gold_skill(zankou, detect_timeout)
    log_info = getattr(getattr(zankou, "logger", None), "info", None)
    if find_one is None:
        if callable(log_info):
            log_info("combat opening zankou counter gold skill was not detected")
        return False
    return _send_zankou_gold_skill_until_confirmed(
        zankou,
        find_one,
        phase_deadline=zankou.now() + GOLD_SKILL_CONFIRM_TIMEOUT,
        action_name="zankou_opening_counter_gold_skill",
    )


def _run_normal_attacks_until_sound_dodge(
    char: "BaseChar",
    deadline: float,
    interval: float,
    dodge_at: float,
    context: "CombatContext",
    partner: "BaseChar",
    settings: CoordinatedAxisSettings,
    gold_skill_attempt: _GoldSkillAttempt,
) -> tuple[bool, bool, float, object | None]:
    while char.now() < deadline:
        tick = char.now()
        if _try_zankou_gold_skill_interrupt(
            char,
            context,
            partner,
            settings,
            gold_skill_attempt,
            deadline,
        ):
            return False, True, dodge_at, None
        char.normal_attack()
        dodged, dodge_at, dodge_outcome = _sound_dodge_since(char, dodge_at)
        if dodged:
            return True, False, dodge_at, dodge_outcome
        if _try_zankou_gold_skill_interrupt(
            char,
            context,
            partner,
            settings,
            gold_skill_attempt,
            deadline,
        ):
            return False, True, dodge_at, None
        if deadline - char.now() > 0:
            sleep_to_beat(char, tick, interval, deadline)
            dodged, dodge_at, dodge_outcome = _sound_dodge_since(char, dodge_at)
            if dodged:
                return True, False, dodge_at, dodge_outcome
    return False, False, dodge_at, None


HOLD_WAIT_POLL = 0.025  # the sound listener's own step
# Battle reports 2027-01-01, ring entries: he takes no input for about 1.46s from the switch key,
# but a button held in it is remembered. Held until 2.05s after the key: heavy and whole tail 4
# of 4, 0.4s sooner than waiting 1.3s and holding 0.8s; until 1.9s none of 4, 2.0s 1 of 2.
RING_ENTRY_PLAYS_FOR = 1.5
# After his ultimate the heavy's first hit comes about 0.12s later than usual (41 of them):
# held 0.56s from the end of it, one of three lost the tail (live 2027-01-01 18:59:55).
ULTIMATE_RECOVERY = 0.15


def run_coaxis_heavy_until_sound_dodge(
    char: "BaseChar",
    duration: float,
    dodge_at: float,
    still_waiting=None,
) -> tuple[bool, float, "SoundDodgeOutcome | None"]:
    """Hold attack while polling sound outcomes; release immediately when dodge input starts.

    After ``duration`` the hold goes on as long as ``still_waiting()`` says so. Pressed before
    he is on field, in his ring entry, right after his ultimate or in his counter, the charge
    only begins once that is over: ``duration`` counts from there."""

    task = getattr(char, "task", None)
    mouse_down = getattr(task, "mouse_down", None)
    mouse_up = getattr(task, "mouse_up", None)
    if not callable(mouse_down) or not callable(mouse_up):
        char.heavy_attack(duration=duration)
        dodged, dodge_at, dodge_outcome = _sound_dodge_since(char, dodge_at)
        return dodged, dodge_at, dodge_outcome

    held_at = take_early_heavy(char)
    if held_at is None:
        held_at = char.now()
        mouse_down()
    char.lw_heavy_from = max(held_at, _charges_from(char), _counter_over_at(char))
    deadline = char.lw_heavy_from + max(0.0, duration)
    char._coaxis_heavy_held = True
    try:
        while (left := deadline - char.now()) > 0 or (still_waiting and still_waiting()):
            step = min(COAXIS_NORMAL_ATTACK_INTERVAL, left) if left > 0 else HOLD_WAIT_POLL
            char.sleep(step)
            dodged, dodge_at, dodge_outcome = _sound_dodge_since(char, dodge_at)
            if dodged:
                return True, dodge_at, dodge_outcome
            if not getattr(char, "_coaxis_heavy_held", False):
                # The accepted cue released the hold, but the dodge input itself failed.
                # Resume the original charge instead of idling until its old deadline.
                mouse_down()
                char._coaxis_heavy_held = True
    finally:
        if getattr(char, "_coaxis_heavy_held", False):
            mouse_up()
            char._coaxis_heavy_held = False

    char.sleep(0.01)
    dodged, dodge_at, dodge_outcome = _sound_dodge_since(char, dodge_at)
    return dodged, dodge_at, dodge_outcome


def note_ring_entry(char: "BaseChar") -> None:
    """Called in a ring entry: a hold pressed in it is taken, and charges once it is over."""

    key_at = getattr(char, "switch_in_key_at", None)
    if isinstance(key_at, float):
        char.lw_charges_from = key_at + RING_ENTRY_PLAYS_FOR


def note_ultimate_over(char: "BaseChar") -> None:
    """His ultimate just ended; a hold charges a moment later."""

    char.lw_charges_from = char.now() + ULTIMATE_RECOVERY


def _charges_from(char: "BaseChar") -> float:
    """From when a hold charges: he is on field, out of his ring entry and his ultimate."""

    times = (getattr(char, "lw_entry_started_at", 0.0), getattr(char, "lw_charges_from", 0.0))
    return max((at for at in times if isinstance(at, float)), default=0.0)


def _counter_over_at(char: "BaseChar") -> float:
    """When his last counter ends, on the ``char.now()`` clock; 0 without one."""

    over_at = getattr(char, "lw_counter_over_at", 0.0)
    return over_at if isinstance(over_at, float) else 0.0


def _counter_playing(char: "BaseChar") -> bool:
    return _counter_over_at(char) > char.now()


def _perfect_dodge_on_entry(char: "BaseChar") -> "SoundDodgeOutcome | None":
    """His own perfect dodge while the switch to him was being confirmed.

    Its counter comes with his next attack input, so the heavy of the stint was lost in it
    (battle reports 2026-12-27/28: 8 of 8). The mate who just left may have dodged as well;
    that counter is not his and his heavy came out (2 of 2)."""

    key_at = getattr(char, "switch_in_key_at", None)
    dodge_at = last_sound_dodge_time(char)
    if not isinstance(key_at, float) or dodge_at <= key_at:
        return None
    outcome = last_sound_dodge_outcome(char)
    if not bool(getattr(outcome, "perfect_dodge", False)):
        return None
    anchor = getattr(outcome, "anchor_monotonic", 0.0)
    if not 0.0 <= char.now() - anchor < COUNTER_ON_ENTRY or _counter_over_at(char) > anchor:
        return None  # long over, or countered already
    return outcome


def _leaves_with_the_counter(char: "BaseChar", dodges: int) -> bool:
    """Blackbird waits and the counter brings no gold E to stay for."""

    return _blackbird_waits(char, dodges) is not None and (
        _gold_skill_held_for_dark_star(char) or _gold_skill_cooling(char)
    )


def _run_zankou_dodge_recovery(
    char: "BaseChar",
    settings: CoordinatedAxisSettings,
    dodge_at: float,
    dodge_outcome: "SoundDodgeOutcome | None",
    *,
    leaves: bool = False,
) -> float:
    """Perfect: tap twice then wait from its sound; ordinary already finished its global wait.

    ``leaves``: he goes right after the taps. The counter still lands (tested 2026-12-28, the
    switch key 0.03-0.26s before it: 3 of 3, the ring reaction as well)."""

    while True:
        if not bool(getattr(dodge_outcome, "perfect_dodge", False)):
            char.lw_counter_over_at = 0.0  # the dodge cut the counter off
            return dodge_at

        # On entry the first tap comes late; the counter lands that much later.
        anchor = getattr(dodge_outcome, "anchor_monotonic", char.now())
        anchor = max(anchor, char.now() - COUNTER_TAP_DELAY)
        char.lw_counter_over_at = char.now() + COUNTER_PLAYS_FOR
        deadline = anchor + settings.zankou_dodge_normal_attack_duration
        restart = False

        for attack_index in range(2):
            tick = char.now()
            char.normal_attack()
            dodged, dodge_at, next_outcome = _sound_dodge_since(char, dodge_at)
            if dodged:
                dodge_outcome = next_outcome
                restart = True
                break
            if attack_index == 0:
                sleep_to_beat(char, tick)
                dodged, dodge_at, next_outcome = _sound_dodge_since(char, dodge_at)
                if dodged:
                    dodge_outcome = next_outcome
                    restart = True
                    break
        if restart:
            continue

        if leaves:
            deadline = 0.0
        # Keep the next held attack away from the second click even when the configured
        # sound-anchored recovery window has already elapsed due to scheduling jitter.
        deadline = max(deadline, char.now() + COAXIS_NORMAL_ATTACK_INTERVAL)
        while char.now() < deadline:
            char.sleep(min(COAXIS_NORMAL_ATTACK_INTERVAL, deadline - char.now()))
            dodged, dodge_at, next_outcome = _sound_dodge_since(char, dodge_at)
            if dodged:
                dodge_outcome = next_outcome
                restart = True
                break
        if not restart:
            return dodge_at


def _log_zankou_sound_dodge_recovery(
    char: "BaseChar",
    duration: float,
    outcome: "SoundDodgeOutcome | None",
) -> None:
    logger = getattr(char, "logger", None)
    log_info = getattr(logger, "info", None)
    if callable(log_info):
        action = (
            "2 normal attacks then wait"
            if getattr(outcome, "perfect_dodge", False)
            else "global wait complete; no normal attack"
        )
        log_info(
            "zankou coordinated axis interrupted by sound dodge; "
            f"result={getattr(outcome, 'result', 'unknown')}; {action}; "
            f"restart window={duration:.2f}s"
        )


# While Blackbird's A5 waits, from the switch key: her fourth normal is queued after 1.2-1.4s, and
# stand-ins of 1.2-1.35s kept A5 47 times out of 53. Her set time only started once the switch
# showed: 1.63s on field, A5 lost (live 2027-01-01 20:33:35).
REQUIEM_LEAVES_A5_GAP = 1.3


def _requiem_field_time(char: "BaseChar", duration: float) -> float:
    from src.lw.blackbird_coaxis import a5_waits_for

    key_at = getattr(char, "switch_in_key_at", None)
    if not isinstance(key_at, float) or not a5_waits_for(char):
        return duration
    return min(duration, max(0.0, key_at + REQUIEM_LEAVES_A5_GAP - char.now()))


@overlap_stint_scope
def perform_requiem_combat_axis(
    char: "BaseChar",
    context: "CombatContext",
    partner: "BaseChar",
) -> bool:
    """Run Requiem's no-resource field time, then request Zankou."""

    settings = coordinated_axis_settings(char)
    interrupted = _run_combat_normal_attacks(
        char,
        _requiem_field_time(char, settings.requiem_attack_duration),
        COAXIS_NORMAL_ATTACK_INTERVAL,
        stop_when=lambda: _requiem_axis_interrupt_pending(char),
    )
    if interrupted:
        return _resume_requiem_axis_after_interrupt(char, context, partner)

    finish_axis_turn(
        char,
        reason="requiem coordinated axis complete",
    )
    return True


def _requiem_axis_interrupt_pending(char: "BaseChar") -> bool:
    return bool(
        getattr(char, "_pending_double_4a", None) is not None
        or getattr(char, "_coaxis_ordinary_dodge_restart_pending", False)
    )


def _consume_requiem_ordinary_dodge_restart(char: "BaseChar") -> bool:
    if not getattr(char, "_coaxis_ordinary_dodge_restart_pending", False):
        return False
    char._coaxis_ordinary_dodge_restart_pending = False
    return True


def _resume_requiem_axis_after_interrupt(
    char: "BaseChar",
    context: "CombatContext",
    partner: "BaseChar",
) -> bool:
    if getattr(char, "_pending_double_4a", None) is not None:
        return perform_requiem_double_4a_coaxis(char, context, partner)
    if getattr(char, "_coaxis_ordinary_dodge_restart_pending", False):
        return perform_requiem_ordinary_dodge_coaxis(char, context, partner)
    return True


@overlap_stint_scope
def perform_requiem_ordinary_dodge_coaxis(
    char: "BaseChar",
    context: "CombatContext",
    partner: "BaseChar",
) -> bool:
    """Restart one complete plain-normal axis after Requiem's ordinary-dodge wait."""

    settings = coordinated_axis_settings(char)
    _consume_requiem_ordinary_dodge_restart(char)
    logger = getattr(char, "logger", None)
    log_info = getattr(logger, "info", None)
    while True:
        if callable(log_info):
            log_info(
                "requiem ordinary dodge starts full coordinated-axis normals; "
                f"duration={settings.requiem_attack_duration:.2f}s"
            )
        interrupted = _run_combat_normal_attacks(
            char,
            settings.requiem_attack_duration,
            COAXIS_NORMAL_ATTACK_INTERVAL,
            stop_when=lambda: _requiem_axis_interrupt_pending(char),
        )
        if not interrupted:
            break
        if getattr(char, "_pending_double_4a", None) is not None:
            return perform_requiem_double_4a_coaxis(char, context, partner)
        if _consume_requiem_ordinary_dodge_restart(char):
            continue
        break

    finish_axis_turn(
        char,
        reason="requiem ordinary-dodge coordinated axis complete",
    )
    return True


@overlap_stint_scope
def perform_requiem_double_4a_coaxis(
    char: "BaseChar",
    context: "CombatContext",
    partner: "BaseChar",
) -> bool:
    """Finish a sound-triggered double-4A, then end this coordinated-axis turn."""

    run_continuation = getattr(char, "_run_double_4a_outside", None)
    if callable(run_continuation):
        while getattr(char, "_pending_double_4a", None) is not None:
            run_continuation()
    if getattr(char, "_coaxis_ordinary_dodge_restart_pending", False):
        logger = getattr(char, "logger", None)
        log_info = getattr(logger, "info", None)
        if callable(log_info):
            log_info("requiem double-4a interrupted by ordinary dodge; restarting plain axis")
        return perform_requiem_ordinary_dodge_coaxis(char, context, partner)
    logger = getattr(char, "logger", None)
    log_info = getattr(logger, "info", None)
    if callable(log_info):
        log_info("requiem perfect-dodge double-4a complete; ending axis turn")
    finish_axis_turn(
        char,
        reason="requiem perfect-dodge double-4a complete",
    )
    return True


@overlap_stint_scope
def perform_requiem_free_skill_followup(
    char: "BaseChar",
    context: "CombatContext",
    partner: "BaseChar | None" = None,
) -> bool:
    """Finish the skill's attack tail and yield, regardless of idle overlap settings."""

    settings = coordinated_axis_settings(char)
    interrupted = _run_combat_normal_attacks(
        char,
        settings.requiem_free_skill_attack_duration,
        COAXIS_NORMAL_ATTACK_INTERVAL,
        stop_when=lambda: _requiem_axis_interrupt_pending(char),
    )
    if interrupted and partner is not None:
        result = _resume_requiem_axis_after_interrupt(char, context, partner)
    else:
        result = True
    char._free_skill_switch_pending = True
    if partner is not None:
        finish_axis_turn(char, reason="requiem free skill followup complete")
    return result


def _zankou_should_yield_to_planner(char: "BaseChar") -> bool:
    is_cycle_full = getattr(char, "is_cycle_full", None)
    if callable(is_cycle_full) and is_cycle_full():
        return True
    should_yield_to_support = getattr(char, "should_yield_to_support", None)
    return bool(callable(should_yield_to_support) and should_yield_to_support())


def _blackbird_waits(char: "BaseChar", dodges: int) -> "BaseChar | None":
    from src.lw import blackbird_coaxis
    from src.lw.blackbird_sub_dps import team_blackbird

    blackbird = team_blackbird(char) if dodges == 1 else None
    if blackbird is None or getattr(blackbird, "is_dead", False):
        return None
    waits = blackbird_coaxis.a5_stint_pending(blackbird) or blackbird_coaxis.a3_continues(blackbird)
    return blackbird if waits else None


def _hand_back_to_waiting_blackbird(char: "BaseChar", dodges: int) -> bool:
    """User 2026-10-18: a dodge in Zankou's stint while Blackbird waits for her A5 (or her
    A3 string is still going) sends him back to her instead of restarting his heavy; after
    a second dodge her string is lost either way and he plays his stint out."""

    blackbird = _blackbird_waits(char, dodges)
    if blackbird is None:
        return False
    log_info = getattr(getattr(char, "logger", None), "info", None)
    if callable(log_info):
        log_info("zankou hands back to the waiting Blackbird after the dodge")
    _finish_zankou_axis(char, blackbird, reason="zankou dodge hand-back to blackbird")
    return True


def _finish_zankou_axis(
    char: "BaseChar",
    partner: "BaseChar",
    *,
    reason: str,
) -> None:
    """End Zankou's axis turn: he leaves instead of standing on field alone.

    User 2026-12-19: Zankou's lone normal attacks hit less than the overlap and fill his
    ring more slowly, so a blocked partner no longer keeps him attacking (it used to, up to
    3s). An overlap partner able to come in takes the next turn; otherwise the planner
    picks from the others (a full ring rings into purple, then ready skills and ultimates).

    Only Requiem's real-skill handoff still waits: her skill plays off field until a known
    end, and Zankou's normals are the overlap that covers it (bounded, as before).
    """

    log_info = getattr(getattr(char, "logger", None), "info", None)
    deadline = char.now() + REAL_SKILL_HANDOFF_WAIT
    logged = False
    while (
        not partner_switch_in_ready(partner)
        and _real_skill_handoff_running(char, partner)
        and not _zankou_should_yield_to_planner(char)
        and char.now() < deadline
    ):
        if not logged and callable(log_info):
            log_info("zankou axis covers requiem's real skill handoff with normal attacks")
            logged = True
        tick = char.now()
        char.normal_attack()
        sleep_to_beat(char, tick)
    if not partner_switch_in_ready(partner):
        alternative = coordinated_axis_partner(char)
        if alternative is not None and partner_switch_in_ready(alternative):
            partner = alternative
    if partner_switch_in_ready(partner):
        finish_axis_turn(char, reason=reason)
        return
    if callable(log_info):
        ring = "full" if _zankou_should_yield_to_planner(char) else "not full"
        log_info(
            f"{reason}; overlap partner {partner} cannot come in (ring {ring}), "
            "planner picks another teammate"
        )


REAL_SKILL_HANDOFF_WAIT = 3.0  # program cap on covering Requiem's real-skill handoff


def _real_skill_handoff_running(char: "BaseChar", partner: "BaseChar") -> bool:
    """Requiem's real skill handed the field to Zankou and still plays off field."""

    until = getattr(partner, "_coaxis_real_skill_handoff_until", 0.0)
    return isinstance(until, (int, float)) and char.now() < until


# Battle reports 2026-12-26/27: his tail plays on for 1.5-2.0s after the end of his stint. When
# nobody else can come in he goes on at once, but a hold begun in the tail is not taken: only
# normals came after it, heavy and tail were lost (live 23:54:26, 00:10:36; at 00:53:43 it was
# held 1.47s, 0.7s past the tail, and still gave none). So it goes down when the tail is over.
# No normals until then: one of them would come between the tail and the heavy.
# Back within the tail it is the same (live 2027-01-01 18:55:28: pressed 0.14s before the
# tail's last hit, no heavy; 0.15s after it 12 of 12). That hit comes 2.76s after the heavy's
# press (114 stints), and the fastest two heavies that both played whole were 2.8-2.9s apart.
# Pressed 0.15-0.3s after the last hit he still recovers: the heavy came 0.2s late, and let go
# after 0.55s as usual it lost its tail (19:06:37, 19:08:09; held 0.8s it did not).
# All from the moment the heavy charges:
TAIL_COVER_UNTIL = 1.6  # a stint begun sooner than this only covers the tail
TAIL_PLAYS_FOR = 2.85
TAIL_RECOVERED_AT = 3.0
TAIL_WAIT_POLL = 0.05


def _tail_playing_for(char: "BaseChar", dodge_at: float) -> float | None:
    """Seconds since the heavy of his last whole stint while its tail still plays."""

    played = getattr(char, "lw_axis_played", None)
    if played is None:
        return None
    played_at, dodge_then = played
    came_back = getattr(char, "lw_entry_started_at", -1.0) > played_at
    if dodge_then != dodge_at and not came_back:  # a mate's dodge does not end his tail
        return None
    since = char.now() - played_at
    return since if since < TAIL_RECOVERED_AT else None


def heavy_tail_left(char: "BaseChar") -> float:
    """Seconds until his last tail is over and a hold is taken again."""

    since = _tail_playing_for(char, last_sound_dodge_time(char))
    return 0.0 if since is None else max(0.0, TAIL_PLAYS_FOR - since)


@overlap_stint_scope
def perform_zankou_combat_axis(
    char: "BaseChar",
    context: "CombatContext",
    partner: "BaseChar",
) -> bool:
    """Run Zankou's field time; recover from a sound dodge by restarting the axis."""

    settings = coordinated_axis_settings(char)
    if not settings.zankou_gold_skill_interrupt and gold_skill_due_after_sakiri(char):
        char.logger.info("zankou gold skill due: first axis after sakiri's second ultimate")
        settings = replace(settings, zankou_gold_skill_interrupt=True)
    dodge_at = last_sound_dodge_time(char)
    dodges = 0
    tail_for = _tail_playing_for(char, dodge_at)
    covers_tail = tail_for is not None and tail_for < TAIL_COVER_UNTIL
    if tail_for is not None and not covers_tail:
        char.logger.info(f"zankou on field {tail_for:.2f}s after his heavy; waits for its tail")
        tail_over = char.now() + TAIL_PLAYS_FOR - tail_for
        recovered_at = char.now() + TAIL_RECOVERED_AT - tail_for
        char.lw_charges_from = max(_charges_from(char), recovered_at)
        while (left := tail_over - char.now()) > 0 and last_sound_dodge_time(char) == dodge_at:
            char.sleep(min(TAIL_WAIT_POLL, left))
    entry_dodge = _perfect_dodge_on_entry(char)
    while True:
        # Entry timing is handled before this action. The combat axis always begins
        # with heavy attack, while the standalone tester keeps its own switch delay.
        if entry_dodge is not None:
            release_early_heavy(char, "counter first")
            dodged, dodge_outcome, entry_dodge = True, entry_dodge, None
        else:
            dodged, dodge_at, dodge_outcome = run_coaxis_heavy_until_sound_dodge(
                char,
                settings.zankou_hold_duration,
                dodge_at,
            )
        if dodged:
            covers_tail = False  # the dodge ended the tail
            dodges += 1
            _log_zankou_sound_dodge_recovery(
                char,
                settings.zankou_dodge_normal_attack_duration,
                dodge_outcome,
            )
            first_dodge_at = dodge_at
            dodge_at = _run_zankou_dodge_recovery(
                char,
                settings,
                dodge_at,
                dodge_outcome,
                leaves=_leaves_with_the_counter(char, dodges),
            )
            dodges += dodge_at != first_dodge_at  # another dodge chained in the recovery
            if _try_zankou_gold_skill_after_dodge(char, context, partner, settings):
                return True
            if _hand_back_to_waiting_blackbird(char, dodges):
                return True
            continue
        normal_deadline = char.now() + settings.zankou_normal_attack_duration
        gold_skill_attempt = _GoldSkillAttempt()
        if _try_zankou_gold_skill_interrupt(
            char,
            context,
            partner,
            settings,
            gold_skill_attempt,
            normal_deadline,
        ):
            return True
        dodged, dodge_at, dodge_outcome = _sound_dodge_since(char, dodge_at)
        if not dodged:
            dodged, skill_interrupted, dodge_at, dodge_outcome = (
                _run_normal_attacks_until_sound_dodge(
                    char,
                    normal_deadline,
                    COAXIS_NORMAL_ATTACK_INTERVAL,
                    dodge_at,
                    context,
                    partner,
                    settings,
                    gold_skill_attempt,
                )
            )
            if skill_interrupted:
                return True
        if not dodged:
            parried_ago = clock.now() - cue_heard_at(getattr(char, "task", None), PARRY)
            if parried_ago <= PARRY_IN_AXIS:
                # His heavy becomes the counter then (battle reports 2026-12-26, 6 rounds).
                char.logger.info(f"zankou parried {parried_ago:.2f}s ago; the heavy may be lost")
            if not covers_tail:
                char.lw_axis_played = (getattr(char, "lw_heavy_from", char.now()), dodge_at)
            _finish_zankou_axis(char, partner, reason="zankou coordinated axis complete")
            return True

        covers_tail = False
        dodges += 1
        _log_zankou_sound_dodge_recovery(
            char,
            settings.zankou_dodge_normal_attack_duration,
            dodge_outcome,
        )
        first_dodge_at = dodge_at
        dodge_at = _run_zankou_dodge_recovery(
            char,
            settings,
            dodge_at,
            dodge_outcome,
            leaves=_leaves_with_the_counter(char, dodges),
        )
        dodges += dodge_at != first_dodge_at  # another dodge chained in the recovery
        if _try_zankou_gold_skill_after_dodge(char, context, partner, settings):
            return True
        if _hand_back_to_waiting_blackbird(char, dodges):
            return True


class CoordinatedAxisIO(Protocol):
    def enabled(self) -> bool: ...

    def trigger_pressed(self, key: str) -> bool: ...

    def send_key(self, key: str) -> bool: ...

    def tap_attack(self) -> None: ...

    def attack_down(self) -> None: ...

    def attack_up(self) -> None: ...

    def log(self, message: str) -> None: ...


class RequiemZankouAxisTester:
    """Run a repeatable two-character input loop without using the combat planner."""

    POLL_INTERVAL = 0.02
    SWITCH_SETTLE_SECONDS = 0.15
    RELEASE_STABLE_SECONDS = 0.10

    def __init__(self, io: CoordinatedAxisIO, settings: CoordinatedAxisSettings):
        self.io = io
        self.settings = settings
        self._trigger_was_down = True
        self._stop_requested = False
        self._stop_reason = ""

    def run(self) -> int:
        """Repeat rounds until the trigger is pressed again or the task is disabled."""

        if not self._wait_for_initial_release():
            return 0
        rounds = 0
        self.io.log("安魂曲残虹合轴测试: 开始")
        try:
            if not self.io.send_key(self.settings.requiem_switch_key):
                return rounds
            if not self._wait(self.SWITCH_SETTLE_SECONDS):
                return rounds
            while self._should_continue():
                if not self.run_round():
                    break
                rounds += 1
        finally:
            self.io.attack_up()
            reason = self._stop_reason or "流程完成"
            self.io.log(f"安魂曲残虹合轴测试: 停止, 原因={reason}, 完成{rounds}轮")
        return rounds

    def _wait_for_initial_release(self) -> bool:
        """Avoid treating an unstable starter-key release as the stop edge."""

        released_at = None
        while self.io.enabled():
            if self.io.trigger_pressed(self.settings.trigger_key):
                released_at = None
            else:
                now = time.monotonic()
                if released_at is None:
                    released_at = now
                elif now - released_at >= self.RELEASE_STABLE_SECONDS:
                    self._trigger_was_down = False
                    return True
            time.sleep(self.POLL_INTERVAL)
        self._stop_reason = "任务已停用"
        return False

    def run_round(self) -> bool:
        """Run one Requiem attack window and one Zankou hold/tap window."""

        if not self._run_requiem_phase():
            return False
        if not self.io.send_key(self.settings.zankou_switch_key):
            return False
        if not self._wait(self.settings.zankou_switch_delay):
            return False

        self.io.attack_down()
        try:
            if not self._wait(self.settings.zankou_hold_duration):
                return False
        finally:
            self.io.attack_up()
        if not self._run_normal_attack_phase(self.settings.zankou_normal_attack_duration):
            return False
        if not self.io.send_key(self.settings.requiem_switch_key):
            return False
        return self._wait(self.SWITCH_SETTLE_SECONDS)

    def _run_requiem_phase(self) -> bool:
        return self._run_normal_attack_phase(self.settings.requiem_attack_duration)

    def _run_normal_attack_phase(self, duration: float) -> bool:
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            if not self._should_continue():
                return False
            attack_started = time.monotonic()
            self.io.tap_attack()
            remaining = deadline - time.monotonic()
            interval_left = COAXIS_NORMAL_ATTACK_INTERVAL - (
                time.monotonic() - attack_started
            )
            if remaining > 0 and interval_left > 0:
                if not self._wait(min(remaining, interval_left)):
                    return False
        return True

    def _wait(self, duration: float) -> bool:
        deadline = time.monotonic() + max(0.0, duration)
        while time.monotonic() < deadline:
            if not self._should_continue():
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(self.POLL_INTERVAL, remaining))
        return self._should_continue()

    def _should_continue(self) -> bool:
        if self._stop_requested:
            return False
        if not self.io.enabled():
            self._stop_reason = "任务已停用"
            return False
        trigger_down = self.io.trigger_pressed(self.settings.trigger_key)
        if trigger_down and not self._trigger_was_down:
            self._stop_requested = True
            self._stop_reason = "再次按下合轴触发键"
            return False
        self._trigger_was_down = trigger_down
        return True
