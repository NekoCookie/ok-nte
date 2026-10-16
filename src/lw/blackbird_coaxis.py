"""[lw] Blackbird attack overlap, without owning reactions or team rotation."""

import math

from src.lw.coaxis import (
    COAXIS_NORMAL_ATTACK_INTERVAL,
    coordinated_axis_partners,
    finish_axis_turn,
)
from src.lw.requiem_zankou_axis import (
    last_sound_dodge_time,
    run_coaxis_heavy_until_sound_dodge,
)

ENABLE = "黑羽参与合轴"
NORMAL_DURATION = "黑羽合轴普攻时长(s)"
HEAVY_DURATION = "黑羽合轴长按时长(s)"
FOLLOWUP_DELAY = "黑羽重击后普攻等待(s)"
INTRO_DURATION = "黑羽合轴入场静默等待(s)"
KEYS = [ENABLE, NORMAL_DURATION, HEAVY_DURATION, FOLLOWUP_DELAY, INTRO_DURATION]
DEFAULTS = {
    ENABLE: False,
    NORMAL_DURATION: 0.93,
    HEAVY_DURATION: 0.8,
    FOLLOWUP_DELAY: 0.2,
    INTRO_DURATION: 1.3,
}
DESCRIPTIONS = {
    ENABLE: (
        "与已开启合轴的安魂曲/残虹接棒; 关闭且另两人合轴时让出无资源站场, 技能与环合仍正常出场"
    ),
    NORMAL_DURATION: (
        "连点普攻到可接重击的时间; 本项目接入社区方案时初始参考值0.93秒, 需按形态与实战校准"
    ),
    HEAVY_DURATION: (
        "普攻后长按攻击的时间; 本项目接入时初始参考值0.8秒; 松开后预输入普攻再交还调度, "
        "0=跳过重击"
    ),
    FOLLOWUP_DELAY: (
        "松开重击到预输入一次普攻的间隔; 本项目接入时初始参考值0.2秒; 这次普攻后立即交还调度"
    ),
    INTRO_DURATION: (
        "仅环合切入时静默等待, 默认1.3秒与残虹一致; 本项目新增参数, 旧默认0.2秒未经标定, "
        "非社区参考值; 普通切人不等待"
    ),
}


def seconds(char, key):
    config = char._lw_config()
    try:
        value = float(config.get(key, DEFAULTS[key]) if config is not None else DEFAULTS[key])
        return min(10.0, max(0.0, value)) if math.isfinite(value) else DEFAULTS[key]
    except (TypeError, ValueError):
        return DEFAULTS[key]


def perform_blackbird_axis(char, context):
    """Queue the attack tail then yield; a sound dodge aborts this attempt."""

    if not coordinated_axis_partners(char, context):
        return False
    dodge_at = last_sound_dodge_time(char)
    deadline = char.now() + seconds(char, NORMAL_DURATION)
    while char.now() < deadline:
        char.normal_attack()
        char.sleep(max(0.0, min(COAXIS_NORMAL_ATTACK_INTERVAL, deadline - char.now())))
        if last_sound_dodge_time(char) != dodge_at:
            return False
    duration = seconds(char, HEAVY_DURATION)
    if duration > 0:
        dodged, _, _ = run_coaxis_heavy_until_sound_dodge(char, duration, dodge_at)
        if dodged:
            return False
        char.sleep(seconds(char, FOLLOWUP_DELAY))
        if last_sound_dodge_time(char) != dodge_at:
            return False
    char.normal_attack()
    finish_axis_turn(char, reason="blackbird attack tail queued")
    return True
