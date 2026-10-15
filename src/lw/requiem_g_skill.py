"""[lw] Requiem G input with fresh-frame confirmation and bounded retries."""

MAX_INPUTS = 3
CONFIRM_POLLS = 3
CONFIRM_INTERVAL = 0.1
MIN_INPUT_WAIT = 0.15
INPUT_DOWN_TIME = 0.05


def trigger_ready_g(char) -> bool:
    """Return whether G was attempted; only a clear pan icon confirms consumption."""
    config_task = char._jump_task()
    if config_task is None or not config_task.config.get(config_task.CONF_G_SKILL_ENABLE):
        return False

    def can_input():
        return char.is_current_char and not char.task.in_animation and char.task.is_in_team()

    def read_state():
        char.task.next_frame()
        confs = char._g_icon_confs()
        return (confs, None if confs is None else char._g_icon_ready(*confs))

    if not can_input():
        return False
    confs, ready = read_state()
    if char.G_SKILL_DEBUG_DUMP and confs is not None:
        char.logger.info(f"G技能检测: 平底锅={confs[0]:.2f} 番茄={confs[1]:.2f}, 就绪={ready}")
        char._dump_g_crop(*confs)
    if ready is not True:
        return False

    delay = char._read_jump_task_conf(config_task.CONF_G_SKILL_DELAY, task=config_task) / 1000
    for attempt in range(1, MAX_INPUTS + 1):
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
