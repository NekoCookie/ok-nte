"""[lw] Requiem G input with fresh-frame confirmation and bounded retries."""
from src.utils import clock


MAX_INPUTS = 3
CONFIRM_POLLS = 3
CONFIRM_INTERVAL = 0.1
MIN_INPUT_WAIT = 0.15
INPUT_DOWN_TIME = 0.05
PREPARE_MARGIN = 0.05
MAX_PREPARED_AGE = 0.25


def _wait_until(char, deadline):
    remaining = deadline - clock.now()
    if remaining > 0:
        char.sleep(remaining)


def trigger_ready_g(char, *, not_before: float | None = None) -> bool:
    """Return whether G was attempted; only a clear pan icon confirms consumption."""
    config_task = char._jump_task()
    enabled = config_task is not None and config_task.config.get(config_task.CONF_G_SKILL_ENABLE)
    if not enabled:
        if not_before is not None:
            with char.task.skip_sleep_checks() as skip:
                skip.check_combat = True
                _wait_until(char, not_before)
        return False

    def can_input():
        return (
            char.is_current_char
            and not getattr(char, "is_dead", False)
            and not char.task.in_animation
            and char.task.is_in_team()
        )

    def read_state():
        char.task.next_frame()
        confs = char._g_icon_confs()
        return (confs, None if confs is None else char._g_icon_ready(*confs))

    if not can_input():
        if not_before is not None:
            with char.task.skip_sleep_checks() as skip:
                skip.check_combat = True
                _wait_until(char, not_before)
        return False
    if not_before is None:
        confs, ready = read_state()
    else:
        # Entry was confirmed already. Keep stop/pause and sound checks active,
        # but avoid target scans consuming the short input preparation window.
        with char.task.skip_sleep_checks() as skip:
            skip.check_combat = True
            read_started = clock.now()
            confs, ready = read_state()
            observed_at = clock.now()
            if observed_at < not_before:
                read_duration = observed_at - read_started
                _wait_until(char, not_before - read_duration - PREPARE_MARGIN)
                if not can_input():
                    return False
                confs, ready = read_state()
                observed_at = clock.now()
                _wait_until(char, not_before)
            if not can_input():
                return False
            if clock.now() - observed_at > MAX_PREPARED_AGE:
                confs, ready = read_state()
    if char.G_SKILL_DEBUG_DUMP and confs is not None:
        char.logger.info(f"G技能检测: 平底锅={confs[0]:.2f} 番茄={confs[1]:.2f}, 就绪={ready}")
        char._dump_g_crop(*confs)
    if ready is not True:
        return False

    delay = char._read_jump_task_conf(config_task.CONF_G_SKILL_DELAY, task=config_task) / 1000
    for attempt in range(1, MAX_INPUTS + 1):
        if not can_input():
            return attempt > 1
        if not_before is not None and attempt == 1:
            char.logger.info(
                f"G input target reached, late={max(0, clock.now() - not_before):.3f}s"
            )
        char.logger.info(
            f"G技能: 图标就绪(番茄{confs[1]:.2f}>平底锅{confs[0]:.2f}), "
            f"尝试按G {attempt}/{MAX_INPUTS}, 等待图标确认"
        )
        sent = char.task.send_key(char.G_SKILL_KEY, down_time=INPUT_DOWN_TIME)
        char.sleep(max(delay, MIN_INPUT_WAIT))
        for poll in range(CONFIRM_POLLS):
            if not can_input():
                char.logger.warning("G技能: 角色或画面已变化, 停止补按, 尚未确认触发")
                return True
            confs, ready = read_state()
            if sent is not False and ready is False:
                char.logger.info("G技能: 图标已恢复未就绪, 确认触发")
                return True
            if ready is True:
                break
            if poll + 1 < CONFIRM_POLLS:
                char.sleep(CONFIRM_INTERVAL)
        if ready is not True:
            char.logger.warning("G技能: 图标不清晰, 尚未确认触发, 停止补按")
            return True
    char.logger.warning("G技能: 补按达到上限后图标仍就绪, 尚未确认触发")
    return True


def press_g_once(char) -> bool:
    """Press a ready G without waiting for its icon, which changes only 1.2s later."""

    config_task = char._jump_task()
    if config_task is None or not config_task.config.get(config_task.CONF_G_SKILL_ENABLE):
        return False
    char.task.next_frame()
    confs = char._g_icon_confs()
    if confs is None or char._g_icon_ready(*confs) is not True:
        return False
    char.logger.info(f"G技能: 按一次就走(番茄{confs[1]:.2f}>平底锅{confs[0]:.2f}), 下次上场再看图标")
    char.task.send_key(char.G_SKILL_KEY, down_time=INPUT_DOWN_TIME)
    return True
