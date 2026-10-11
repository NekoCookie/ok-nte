"""[lw] Rotate custom anomaly targets after each single reward until stamina runs out."""

from itertools import cycle


def setup_single_custom_cycle(task_class, instance):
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
        "单次自定义循环每项领取一次单倍奖励后切换, 序列反复循环直到体力不足"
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
    # A plain config copy keeps temporary targets out of the daily config store.
    task.config = dict(original_config)
    try:
        for index, (task_type, task_id) in enumerate(cycle(targets)):
            task.set_task_type_and_id(task.config, task_type, task_id)
            task.info_set(
                "循环进度",
                f"第{index // len(targets) + 1}轮, {index % len(targets) + 1}/{len(targets)}",
            )
            task.log_info(f"单次自定义循环: {task_type} {task_id}, 领取单倍奖励")
            result = run_target(single_reward=True)
            if result is None:
                return True
            if not result:
                return False
    finally:
        task.config = original_config
