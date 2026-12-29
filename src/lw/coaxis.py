"""[lw] Independent attack-overlap participation and planner handoff policy."""

from __future__ import annotations

import functools
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.char.BaseChar import BaseChar
    from src.combat.planner import CombatContext

REQUIEM_IMPL_ID = "builtin:requiem"
ZANKOU_MAIN_DPS_IMPL_ID = "builtin:zankou_main_dps"
BLACKBIRD_SUB_DPS_IMPL_ID = "builtin:blackbird_sub_dps"
COAXIS_IMPL_IDS = frozenset({REQUIEM_IMPL_ID, ZANKOU_MAIN_DPS_IMPL_ID, BLACKBIRD_SUB_DPS_IMPL_ID})
COAXIS_NORMAL_ATTACK_INTERVAL = 0.1


@contextmanager
def overlap_stint(char: "BaseChar"):
    """One overlap stint plays out in full, without combat checks (sound dodges still
    act).

    User 2026-10-19: a stint broken by a check throws the whole rotation off, other actions
    can take it. Live 02:02 (boss alive): the team bar and the boss level went unrecognised
    for a moment and RU's boss rule retargeted at once, for 2.69s inside one of Blackbird's
    normals. A stint lasts a few seconds; the combat loop checks the fight right after."""

    task = getattr(char, "task", None)
    depth = getattr(task, "_lw_overlap_stint_depth", 0)
    depth = depth if isinstance(depth, int) else 0
    if task is not None:
        task._lw_overlap_stint_depth = depth + 1
    try:
        yield
    finally:
        if task is not None:
            task._lw_overlap_stint_depth = depth


def overlap_stint_scope(func):
    """Run ``func(char, ...)`` as one overlap stint (see ``overlap_stint``)."""

    @functools.wraps(func)
    def wrapper(char, *args, **kwargs):
        with overlap_stint(char):
            return func(char, *args, **kwargs)

    return wrapper


def overlap_stint_active(task) -> bool:
    depth = getattr(task, "_lw_overlap_stint_depth", 0)
    return isinstance(depth, int) and depth > 0


def sleep_to_beat(
    char: "BaseChar",
    tick: float,
    interval: float = COAXIS_NORMAL_ATTACK_INTERVAL,
    deadline: float | None = None,
) -> None:
    """User 2026-10-19: one normal every ``interval`` from the last one's start (``tick``,
    ``char.now()`` clock); the input and any reads fit inside it. Sleeping the interval after
    them made it 0.15-0.19s a normal (logs 2026-10-16/17)."""

    target = tick + interval
    if deadline is not None:
        target = min(target, deadline)
    wait = target - char.now()
    if wait > 0:
        char.sleep(wait)


def combat_config_task(char: "BaseChar"):
    task = getattr(char, "task", None)
    get_task_by_class = getattr(task, "get_task_by_class", None)
    if not callable(get_task_by_class):
        return None

    from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask

    try:
        return get_task_by_class(RequiemCombatConfigTask)
    except (LookupError, RuntimeError, TypeError):
        return None


def _team_chars(char: "BaseChar", context: "CombatContext | None") -> list["BaseChar"]:
    chars = getattr(context, "chars", None)
    if not isinstance(chars, (list, tuple)):
        chars = getattr(getattr(char, "task", None), "chars", None)
    if not isinstance(chars, (list, tuple)):
        return []
    return [teammate for teammate in chars if teammate is not None]


def coordinated_axis_team(
    char: "BaseChar", context: "CombatContext | None" = None
) -> tuple["BaseChar", ...]:
    """Living enabled participants, independent of the caller's own switch."""
    session = getattr(getattr(char, "task", None), "_combat_session", None)
    if session is not None and not session.switch_enabled:
        return ()
    config_task = combat_config_task(char)
    config = getattr(config_task, "config", None)
    if not hasattr(config, "get"):
        return ()
    from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask as Conf

    keys = {
        REQUIEM_IMPL_ID: Conf.CONF_COAXIS_REQUIEM_ENABLE,
        ZANKOU_MAIN_DPS_IMPL_ID: Conf.CONF_COAXIS_ZANKOU_ENABLE,
        BLACKBIRD_SUB_DPS_IMPL_ID: Conf.CONF_COAXIS_BLACKBIRD_ENABLE,
    }

    def switched_on(member):
        key = keys.get(str(getattr(member, "impl_id", "")))
        return key is not None and config.get(key, Conf.DEFAULT_CONFIG[key]) is True

    living = [mate for mate in _team_chars(char, context) if not getattr(mate, "is_dead", False)]

    def impl(member):
        return str(getattr(member, "impl_id", ""))

    if impl(char) == ZANKOU_MAIN_DPS_IMPL_ID and switched_on(char):
        from src.lw.zankou_iroi_team import iroi_team

        if iroi_team(char) is not None:
            return tuple(living)  # he overlaps with everyone there

    # Blackbird out of her Witch form (no ultimate to overlap with) or not in the team at all:
    # Zankou falls back to overlapping with Requiem, whatever Requiem's own switch says (user
    # rule). A Blackbird in the team with her own switch off keeps the switches as they are.
    blackbirds = [mate for mate in living if impl(mate) == BLACKBIRD_SUB_DPS_IMPL_ID]
    requiem_fills_in = any(
        impl(mate) == ZANKOU_MAIN_DPS_IMPL_ID and switched_on(mate) for mate in living
    ) and (
        not blackbirds
        or any(
            switched_on(mate)
            and getattr(mate, "witch_axis_stage", None) is None
            and not getattr(mate, "in_ult", False)
            for mate in blackbirds
        )
    )

    def enabled(member):
        if switched_on(member):
            return True
        return requiem_fills_in and impl(member) == REQUIEM_IMPL_ID

    return tuple(mate for mate in living if enabled(mate))


def coordinated_axis_partners(
    char: "BaseChar", context: "CombatContext | None" = None
) -> tuple["BaseChar", ...]:
    """Enabled living teammates, independent of reaction and resource routing."""
    participants = coordinated_axis_team(char, context)
    if not any(mate is char for mate in participants):
        return ()
    return tuple(mate for mate in participants if mate is not char)


def coaxis_idle_allowed(char: "BaseChar") -> bool:
    """An opted-out role leaves resource-free field time to an active overlap pair."""
    if getattr(char, "impl_id", "") not in COAXIS_IMPL_IDS:
        return True
    participants = coordinated_axis_team(char)
    return len(participants) < 2 or any(mate is char for mate in participants)


def coordinated_axis_partner(
    char: "BaseChar", context: "CombatContext | None" = None
) -> "BaseChar | None":
    """Choose an available handoff hint; the planner still owns the actual switch."""

    partners = coordinated_axis_partners(char, context)
    return min(
        partners,
        key=lambda mate: (not partner_switch_in_ready(mate), getattr(mate, "last_perform", 0)),
        default=None,
    )


def migrate_axis_config(values: dict) -> dict:
    """Migrate the retired pair switch once, including saved/imported presets."""

    from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask as Conf

    migrated = dict(values)
    if "实战启用合轴" in migrated:
        enabled = migrated.pop("实战启用合轴") is True
        migrated.setdefault(Conf.CONF_COAXIS_REQUIEM_ENABLE, enabled)
        migrated.setdefault(Conf.CONF_COAXIS_ZANKOU_ENABLE, enabled)
    return migrated


def partner_switch_in_ready(partner: "BaseChar") -> bool:
    can_switch_in = getattr(partner, "lw_can_switch_in", None)
    if not callable(can_switch_in):
        return True
    try:
        return bool(can_switch_in())
    except (AttributeError, RuntimeError, TypeError):
        return True


def finish_axis_turn(char: "BaseChar", *, reason: str) -> None:
    """Release the current character's field hold; publish no route or switch request."""

    char._coaxis_switch_pending = True
    log_info = getattr(getattr(char, "logger", None), "info", None)
    if callable(log_info):
        log_info(f"{reason}; handing off to planner")


def coaxis_handoff_pending(char: "BaseChar | None") -> bool:
    return char is not None and bool(getattr(char, "_coaxis_switch_pending", False))


def clear_coaxis_handoff(char: "BaseChar") -> None:
    char._coaxis_switch_pending = False
