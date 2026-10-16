"""[lw] Blackbird attack overlap inside her Witch form, without owning team rotation.

Q1 opens the Witch form, which pauses off field. With overlap on, the Witch form is
spent in short stints that each queue the next attacks and hand off to the planner,
instead of standing on field until the enhanced E. The first normal after Q1 is
already A3. Two selectable schemes:

- Community: transcribed from the burst loop of the workshop "安残黑早合轴方案
  Type-C 1.0.0". Q1 stint: no input until a fixed time after Q1, then one queued
  normal; next stint: a123 (the script's label); every later stint:
  A -> A -> enhanced E -> heavy -> queued normal.
- Bilibili: Q1 stint attacks through A3 and queues A4; next stint A5 -> enhanced E ->
  heavy; after that A1-A3 with A4 queued and A5 -> enhanced E -> heavy alternate.
"""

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
SCHEME = "黑羽合轴方案"
SCHEME_COMMUNITY = "社区版"
SCHEME_BILIBILI = "b站版"
SCHEMES = [SCHEME_COMMUNITY, SCHEME_BILIBILI]
INTRO_DURATION = "黑羽合轴入场静默等待(s)"
COMMUNITY_Q1_ATTACK = "黑羽社区版Q1到预输入普攻(s)"
COMMUNITY_A123 = "黑羽社区版A1-A3时长(s)"
COMMUNITY_A4_A5 = "黑羽社区版A4到A5间隔(s)"
COMMUNITY_A5_SKILL = "黑羽社区版A5到强化E间隔(s)"
COMMUNITY_SKILL_HEAVY = "黑羽社区版强化E到重击间隔(s)"
COMMUNITY_HEAVY = "黑羽社区版重击长按(s)"
COMMUNITY_HEAVY_ATTACK = "黑羽社区版重击后普攻等待(s)"
BILIBILI_Q1_A4 = "黑羽b站版Q1到预输入A4(s)"
BILIBILI_A1_A4 = "黑羽b站版A1-A3并预输入A4时长(s)"
BILIBILI_A5_SKILL = "黑羽b站版A5到强化E间隔(s)"
BILIBILI_SKILL_HEAVY = "黑羽b站版强化E到重击间隔(s)"
BILIBILI_HEAVY = "黑羽b站版重击长按(s)"

GROUP_SETTINGS = "黑羽合轴设置"
GROUP_COMMUNITY = "黑羽社区版合轴时序"
GROUP_BILIBILI = "黑羽b站版合轴时序"
SETTINGS_KEYS = [ENABLE, SCHEME, INTRO_DURATION]
COMMUNITY_KEYS = [
    COMMUNITY_Q1_ATTACK, COMMUNITY_A123, COMMUNITY_A4_A5, COMMUNITY_A5_SKILL,
    COMMUNITY_SKILL_HEAVY, COMMUNITY_HEAVY, COMMUNITY_HEAVY_ATTACK,
]
BILIBILI_KEYS = [
    BILIBILI_Q1_A4, BILIBILI_A1_A4, BILIBILI_A5_SKILL, BILIBILI_SKILL_HEAVY, BILIBILI_HEAVY,
]
GROUPS = {
    GROUP_SETTINGS: SETTINGS_KEYS,
    GROUP_COMMUNITY: COMMUNITY_KEYS,
    GROUP_BILIBILI: BILIBILI_KEYS,
}
DEFAULTS = {
    **{group: False for group in GROUPS},
    ENABLE: False,
    SCHEME: SCHEME_COMMUNITY,
    INTRO_DURATION: 1.3,
    # Community values are the workshop script's own sleeps; Q1 counts its 0.3s key wait.
    COMMUNITY_Q1_ATTACK: 4.4,
    COMMUNITY_A123: 0.93,
    COMMUNITY_A4_A5: 0.25,
    COMMUNITY_A5_SKILL: 0.78,
    COMMUNITY_SKILL_HEAVY: 0.25,
    COMMUNITY_HEAVY: 0.8,
    COMMUNITY_HEAVY_ATTACK: 0.2,
    # Bilibili values are derived from the community ones, not measured in game.
    BILIBILI_Q1_A4: 4.65,
    BILIBILI_A1_A4: 1.18,
    BILIBILI_A5_SKILL: 0.78,
    BILIBILI_SKILL_HEAVY: 0.25,
    BILIBILI_HEAVY: 0.8,
}
_UNCALIBRATED = "未经实机标定"
DESCRIPTIONS = {
    GROUP_SETTINGS: "黑羽参与合轴开关, 社区版/b站版方案选择, 环合入场静默等待",
    GROUP_COMMUNITY: "社区原稿的开大后分段动作时序, 默认值即原稿数值",
    GROUP_BILIBILI: "b站版开大后分段动作时序, 默认值由社区版数值推导, " + _UNCALIBRATED,
    ENABLE: (
        "仅在黑羽魔女形态(开大后)里分段合轴, 每段排好后续攻击就交还调度; "
        "未开大时只按资源/环合出场; 关闭且另两人合轴时让出无资源站场"
    ),
    SCHEME: (
        "Q1后第一下普攻即A3; 社区版=Q1后静等到时补1次普攻离场, 下次原稿a123, "
        "之后每次A->A->强化E->重击->预输入普攻; "
        "b站版=Q1后连点打出A3并预输入A4离场, 下次A5->强化E->重击离场, "
        "之后A1-A3并预输入A4与A5->强化E->重击交替; "
        "两版都只在魔女形态里生效, 黯星开轮时先Q2收尾"
    ),
    INTRO_DURATION: (
        "仅环合切入时静默等待, 默认1.3秒与残虹一致; 社区原稿为0.2秒; 普通切人不等待"
    ),
    COMMUNITY_Q1_ATTACK: (
        "从按下Q1起不输入, 到这个时间补1次普攻(即A3)后离场; "
        "原稿黯星轮Q1后0.3+4.1=4.4秒(开局那次0.3+4.19秒)"
    ),
    COMMUNITY_A123: "Q1后下一次上场的连点普攻时长(原稿注a123, a3预输入切); 原稿0.93秒",
    COMMUNITY_A4_A5: "回场后第一下普攻到第二下普攻的间隔; 原稿0.25秒",
    COMMUNITY_A5_SKILL: "第二下普攻到强化E的间隔; 原稿0.78秒",
    COMMUNITY_SKILL_HEAVY: "强化E到开始长按重击的间隔; 原稿0.25秒",
    COMMUNITY_HEAVY: "长按重击时长, 0=跳过重击; 原稿0.8秒",
    COMMUNITY_HEAVY_ATTACK: "松开重击到预输入一次普攻的间隔, 之后离场; 原稿0.2秒",
    BILIBILI_Q1_A4: (
        "从按下Q1起连点普攻到这个时间离场: Q1跳过A1A2, 打出A3并在A3将结束时预输入A4; "
        "太长会打出A4, 太短A4没输入上; "
        "默认=社区Q1到A3的4.4秒+A4间隔0.25秒, " + _UNCALIBRATED
    ),
    BILIBILI_A1_A4: (
        "重击之后的上场: 从A1连点打完A3并预输入A4的时长, 之后离场; "
        "默认=社区A1-A3的0.93秒+A4间隔0.25秒, " + _UNCALIBRATED
    ),
    BILIBILI_A5_SKILL: "回场普攻A5到强化E的间隔; 默认沿用社区0.78秒, " + _UNCALIBRATED,
    BILIBILI_SKILL_HEAVY: "强化E到开始长按重击的间隔; 默认沿用社区0.25秒, " + _UNCALIBRATED,
    BILIBILI_HEAVY: "长按重击时长, 松开后离场, 0=跳过重击; 默认沿用社区0.8秒, " + _UNCALIBRATED,
}

# Witch-form stint stages. OPENED: the Q1 stint already sent its inputs during Q1's
# unfreeze wait (see q1_inputs) and only hands off.
STAGE_OPENED = -1
STAGE_FIRST = 0
STAGE_SECOND = 1


def seconds(char, key):
    config = char._lw_config()
    try:
        value = float(config.get(key, DEFAULTS[key]) if config is not None else DEFAULTS[key])
        return min(10.0, max(0.0, value)) if math.isfinite(value) else DEFAULTS[key]
    except (TypeError, ValueError):
        return DEFAULTS[key]


def scheme(char) -> str:
    config = char._lw_config()
    value = config.get(SCHEME) if config is not None else None
    return value if value in SCHEMES else DEFAULTS[SCHEME]


def q1_inputs(char, since_q1: float) -> list[tuple[str, float]]:
    """Inputs of the Q1 stint after the cutscene, ``since_q1`` seconds after the Q1 press."""

    if scheme(char) == SCHEME_COMMUNITY:
        return [("wait", max(0.0, seconds(char, COMMUNITY_Q1_ATTACK) - since_q1)), ("tap", 0.0)]
    return [("attack", max(0.0, seconds(char, BILIBILI_Q1_A4) - since_q1))]


def run_q1_stint(char, since_q1: float) -> bool:
    return _run_inputs(char, q1_inputs(char, since_q1), last_sound_dodge_time(char))


def stage_after_q1(char) -> int:
    return STAGE_FIRST if scheme(char) == SCHEME_COMMUNITY else STAGE_SECOND


def stage_inputs(char, stage: int) -> tuple[list[tuple[str, float]], int]:
    """The inputs of one Witch-form stint and the stage of the next one."""

    if stage == STAGE_OPENED:
        return [], stage_after_q1(char)
    if scheme(char) == SCHEME_COMMUNITY:
        if stage == STAGE_FIRST:
            return [("attack", seconds(char, COMMUNITY_A123))], STAGE_SECOND
        return [
            ("tap", 0.0),
            ("wait", seconds(char, COMMUNITY_A4_A5)),
            ("tap", 0.0),
            ("wait", seconds(char, COMMUNITY_A5_SKILL)),
            ("skill", 0.0),
            ("wait", seconds(char, COMMUNITY_SKILL_HEAVY)),
            ("heavy", seconds(char, COMMUNITY_HEAVY)),
            ("wait", seconds(char, COMMUNITY_HEAVY_ATTACK)),
            ("tap", 0.0),
        ], STAGE_SECOND
    if stage == STAGE_FIRST:
        return [("attack", seconds(char, BILIBILI_A1_A4))], STAGE_SECOND
    return [
        ("tap", 0.0),
        ("wait", seconds(char, BILIBILI_A5_SKILL)),
        ("skill", 0.0),
        ("wait", seconds(char, BILIBILI_SKILL_HEAVY)),
        ("heavy", seconds(char, BILIBILI_HEAVY)),
    ], STAGE_FIRST


def _run_inputs(char, inputs, dodge_at) -> bool:
    """Send one stint; False as soon as a sound dodge breaks the attack string."""

    for kind, value in inputs:
        if kind == "attack":
            deadline = char.now() + value
            while char.now() < deadline:
                char.normal_attack()
                char.sleep(max(0.0, min(COAXIS_NORMAL_ATTACK_INTERVAL, deadline - char.now())))
                if last_sound_dodge_time(char) != dodge_at:
                    return False
        elif kind == "tap":
            char.normal_attack()
        elif kind == "skill":
            if not char.lw_skills_disabled_for_test():
                char.send_skill_key(down_time=0.05)
        elif kind == "heavy":
            if value > 0:
                dodged, _, _ = run_coaxis_heavy_until_sound_dodge(char, value, dodge_at)
                if dodged:
                    return False
        else:
            char.sleep(value)
            if last_sound_dodge_time(char) != dodge_at:
                return False
    return True


def perform_blackbird_axis(char, context):
    """Run the next Witch-form stint and yield; outside the Witch form just yield."""

    if not coordinated_axis_partners(char, context):
        return False
    stage = char.witch_axis_stage
    if stage is None:
        finish_axis_turn(char, reason="blackbird overlap waits for the witch form")
        return True
    inputs, next_stage = stage_inputs(char, stage)
    if not _run_inputs(char, inputs, last_sound_dodge_time(char)):
        # The dodge broke the attack string; the next stint starts it over.
        char.witch_axis_stage = STAGE_FIRST
        return False
    char.witch_axis_stage = next_stage
    finish_axis_turn(char, reason=f"blackbird {scheme(char)} witch stage {stage} queued")
    return True
