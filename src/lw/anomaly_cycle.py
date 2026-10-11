"""[lw] Rotate custom anomaly targets after each single reward until stamina runs out."""

from itertools import count

CONF_CYCLE_PROGRESS = "_anomaly_single_cycle_progress"


def setup_single_custom_cycle(task_class, instance):
    instance.default_config[CONF_CYCLE_PROGRESS] = {"last": "", "next": ""}
    instance.config_type[CONF_CYCLE_PROGRESS] = {"hidden": True}
    mode = task_class.CYCLE_CUSTOM_ONCE
    mode_config = instance.config_type[task_class.CONF_CYCLEB_TASK_MODE]
    mode_config["options"].append(mode)
    for existing_mode in mode_config["options"]:
        if existing_mode != mode:
            keys = [task_class.CONF_STAMINA_TARGET, task_class.CONF_TASK_TYPE]
            if existing_mode == task_class.CYCLE_CUSTOM:
                keys.append(task_class.CONF_CUSTOM_CYCLE)
            mode_config["sub_configs"][existing_mode] = keys
    mode_config["sub_configs"][mode] = task_class.CONF_CUSTOM_CYCLE
    instance.config_description[task_class.CONF_CYCLEB_TASK_MODE] = (
        "自动循环和自定义循环在本次完成后切换下次目标; "
        "单次自定义循环每项领取一次单倍奖励后切换, 序列反复循环直到体力不足; "
        "自动保存进度, 下次从最后成功项目的下一项继续"
    )


def run_single_custom_cycle(task, run_target):
    original_config = task.config
    options = original_config.get(task.CONF_CUSTOM_CYCLE, [])
    if not options:
        task.log_warning("单次自定义循环序列为空, 请先设置循环序列")
        return False
    targets = []
    for option in options:
        target = task.CYCLE_OPTION_TO_TASK_ID.get(option)
        if target is None:
            task.log_warning("单次自定义循环包含无效项目, 请重新设置循环序列")
            return False
        targets.append(target)
    progress = original_config.get(CONF_CYCLE_PROGRESS, {})
    if not isinstance(progress, dict):
        progress = {}
    if progress.get("last") in options:
        start = (options.index(progress["last"]) + 1) % len(options)
    elif progress.get("next") in options:
        start = options.index(progress["next"])
    else:
        start = 0

    # A plain config copy keeps temporary targets out of the daily config store.
    task.config = dict(original_config)
    try:
        for index in count():
            position = (start + index) % len(targets)
            task_type, task_id = targets[position]
            task.set_task_type_and_id(task.config, task_type, task_id)
            task.info_set(
                "循环进度",
                f"第{index // len(targets) + 1}轮, {position + 1}/{len(targets)}",
            )
            task.log_info(f"单次自定义循环: {task_type} {task_id}, 领取单倍奖励")

            def save_progress():
                # Config and the daily config view persist this assignment immediately.
                original_config[CONF_CYCLE_PROGRESS] = {
                    "last": options[position],
                    "next": options[(position + 1) % len(options)],
                }

            result = run_target(single_reward=True, on_reward_claimed=save_progress)
            if result is None:
                return True
            if not result:
                return False
    finally:
        task.config = original_config
