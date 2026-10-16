"""[lw] Blackbird attack overlap inside her Witch form, without owning team rotation.

Q1 opens the Witch form, which pauses off field. With overlap on, the Witch form is
spent in short stints that each queue the next attacks and hand off to the planner,
instead of standing on field until the enhanced E. The first normal after Q1 is
already A3. The enhanced E only unlocks after A5 lands and its icon lights up then.
Before the E, normals are clicked every 0.1s while the icon is watched; once lit the E
is pressed and confirmed by the icon going out. The heavy only follows a cast enhanced
E, so stacked normals cannot disturb it, and a stint without the E ends at that step.
The plain-normal stints are timed for a string starting at A1; a string that went on
from the last stint (the heavy after the E skips A1-A2 like Q1 does, unless a teammate's
ultimate breaks it) lights the icon early, and then the E -> heavy follows right there
instead of leaving with the icon lit. Two schemes:

- Community: transcribed from the burst loop of the workshop "安残黑早合轴方案
  Type-C 1.0.0". Q1 stint: no input until a fixed time after Q1, then one queued
  normal; next stint: a123 (the script's label); every later stint:
  normals until the enhanced E -> heavy -> queued normal (the script's "a45 eza").
- Bilibili: Q1 stint attacks through A3 and queues A4; next stint normals (A5) until the
  enhanced E -> heavy; after that A1-A3 with A4 queued and that stint alternate.
  While A4 waits for the A5 stint, a planner reservation keeps the teammates' ultimates
  (a cutscene would restart the string at A1): the hand-off is a plain overlap, and the
  ultimates come after the E -> heavy.
"""

import math
import time

from src.combat.planner import ActionReservation, Planner
from src.lw.coaxis import (
    COAXIS_NORMAL_ATTACK_INTERVAL,
    combat_config_task,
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
SKILL_UNLOCK_LIMIT = "黑羽回场连点等强化E最长(s)"
HOLD_TEAM_ULTIMATES = "黑羽测试:队友不放大招"
WITCH_Q2_LEAD = "黑羽魔女Q2提前量(s)"
COMMUNITY_Q1_ATTACK = "黑羽社区版Q1到预输入普攻(s)"
COMMUNITY_A123 = "黑羽社区版A1-A3时长(s)"
COMMUNITY_SKILL_HEAVY = "黑羽社区版强化E到重击间隔(s)"
COMMUNITY_HEAVY = "黑羽社区版重击长按(s)"
COMMUNITY_HEAVY_ATTACK = "黑羽社区版重击后普攻等待(s)"
BILIBILI_Q1_A4 = "黑羽b站版Q1到预输入A4(s)"
BILIBILI_A1_A4 = "黑羽b站版A1-A3并预输入A4时长(s)"
BILIBILI_SKILL_HEAVY = "黑羽b站版强化E到重击间隔(s)"
BILIBILI_HEAVY = "黑羽b站版重击长按(s)"

GROUP_SETTINGS = "黑羽合轴设置"
GROUP_COMMUNITY = "黑羽社区版合轴时序"
GROUP_BILIBILI = "黑羽b站版合轴时序"
SETTINGS_KEYS = [
    ENABLE, SCHEME, INTRO_DURATION, SKILL_UNLOCK_LIMIT, WITCH_Q2_LEAD, HOLD_TEAM_ULTIMATES,
]
COMMUNITY_KEYS = [
    COMMUNITY_Q1_ATTACK, COMMUNITY_A123,
    COMMUNITY_SKILL_HEAVY, COMMUNITY_HEAVY, COMMUNITY_HEAVY_ATTACK,
]
BILIBILI_KEYS = [BILIBILI_Q1_A4, BILIBILI_A1_A4, BILIBILI_SKILL_HEAVY, BILIBILI_HEAVY]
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
    # Kept equal to the former 0.78s wait + 2.0s of normals; a guard, not a game value.
    SKILL_UNLOCK_LIMIT: 2.8,
    # RU Blackbird's ULT_RETURN_LEAD_TIME.
    WITCH_Q2_LEAD: 4.0,
    HOLD_TEAM_ULTIMATES: False,
    # Community values are the workshop script's own sleeps; Q1 counts its 0.3s key wait.
    COMMUNITY_Q1_ATTACK: 4.4,
    COMMUNITY_A123: 0.93,
    COMMUNITY_SKILL_HEAVY: 0.25,
    COMMUNITY_HEAVY: 0.8,
    COMMUNITY_HEAVY_ATTACK: 0.2,
    # Bilibili values are derived from the community ones, not measured in game.
    BILIBILI_Q1_A4: 4.65,
    BILIBILI_A1_A4: 1.18,
    BILIBILI_SKILL_HEAVY: 0.25,
    BILIBILI_HEAVY: 0.8,
}
_UNCALIBRATED = "未经实机标定"
DESCRIPTIONS = {
    GROUP_SETTINGS: (
        "黑羽参与合轴开关, 社区版/b站版方案选择, 环合入场静默等待, 回场连点等强化E最长, "
        "魔女Q2提前量, 队友不放大招测试开关"
    ),
    GROUP_COMMUNITY: "社区原稿的开大后分段动作时序, 默认值即原稿数值",
    GROUP_BILIBILI: "b站版开大后分段动作时序, 默认值由社区版数值推导, " + _UNCALIBRATED,
    ENABLE: (
        "仅在黑羽魔女形态(开大后)里分段合轴, 每段排好后续攻击就交还调度; "
        "未开大时只按资源/环合出场; 关闭且另两人合轴时让出无资源站场"
    ),
    SCHEME: (
        "Q1后第一下普攻即A3; 社区版=Q1后静等到时补1次普攻离场, 下次原稿a123, "
        "之后每次连点普攻到强化E亮起->强化E->重击->预输入普攻; "
        "b站版=Q1后连点打出A3并预输入A4离场, 下次连点(A5)到强化E亮起->强化E->重击离场, "
        "之后A1-A3并预输入A4与A5->强化E->重击交替; "
        "b站版带着预输入的A4离场后队友只合轴不放大招(planner动作保留), "
        "黑羽回来打完强化E->重击后队友再放大招; "
        "两版连点普攻途中强化E提前亮了(段数接着上次)就当场强化E->重击, 不带着亮的E离场; "
        "两版都只在魔女形态里生效, 黯星开轮时先Q2收尾"
    ),
    INTRO_DURATION: (
        "仅环合切入时静默等待, 默认1.3秒与残虹一致; 社区原稿为0.2秒; 普通切人不等待"
    ),
    WITCH_Q2_LEAD: (
        "合轴时魔女形态按15秒站场计(沿用RU, 未实测), 黑羽累计站场到 15-该值 秒时放Q2收尾; "
        "调小=Q2更晚, 能多打一轮强化E, 太小可能魔女形态先结束放不出Q2; 默认4秒沿用RU; "
        "累计只算黑羽在场时间, 不含Q1演出, 但含Q1演出后RU记为时停的约2.6秒"
    ),
    HOLD_TEAM_ULTIMATES: (
        "测试用: 开=队里有黑羽副C时, 除黑羽外的角色都不放大招(视为大招未就绪), "
        "用来排查队友大招演出是否打断黑羽普攻段数; 黑羽自己的Q1/Q2不受影响; 测完记得关"
    ),
    SKILL_UNLOCK_LIMIT: (
        "强化E要打满A5才解锁, 重击只接在强化E之后; 两版回场都按0.1秒连点普攻并盯强化E图标, "
        "亮了立即按; 连点这么久仍未亮则这段不放强化E也不接重击, 直接离场; "
        "2.8秒是程序保护上限(=原0.78秒等待+2秒补普攻), 不是游戏数值"
    ),
    COMMUNITY_Q1_ATTACK: (
        "从按下Q1起不输入, 到这个时间补1次普攻(即A3)后离场; "
        "原稿黯星轮Q1后0.3+4.1=4.4秒(开局那次0.3+4.19秒)"
    ),
    COMMUNITY_A123: "Q1后下一次上场的连点普攻时长(原稿注a123, a3预输入切); 原稿0.93秒",
    COMMUNITY_SKILL_HEAVY: "强化E到开始长按重击的间隔; 原稿0.25秒",
    COMMUNITY_HEAVY: "长按重击时长, 0=跳过重击; 原稿0.8秒",
    COMMUNITY_HEAVY_ATTACK: "松开重击到预输入一次普攻的间隔, 之后离场; 原稿0.2秒",
    BILIBILI_Q1_A4: (
        "从按下Q1起连点普攻到这个时间离场: Q1跳过A1A2, 打出A3并在A3将结束时预输入A4; "
        "太长会打出A4, 太短A4没输入上; "
        "默认=社区Q1到A3的4.4秒+A4间隔0.25秒, " + _UNCALIBRATED
    ),
    BILIBILI_A1_A4: (
        "重击之后的上场: 按从A1起连点打完A3并预输入A4的时长, 之后离场; "
        "段数接着上次时强化E会在这段里提前亮, 亮了就当场强化E->重击; "
        "默认=社区A1-A3的0.93秒+A4间隔0.25秒, " + _UNCALIBRATED
    ),
    BILIBILI_SKILL_HEAVY: "强化E到开始长按重击的间隔; 默认沿用社区0.25秒, " + _UNCALIBRATED,
    BILIBILI_HEAVY: "长按重击时长, 松开后离场, 0=跳过重击; 默认沿用社区0.8秒, " + _UNCALIBRATED,
}

SKILL_POLL_INTERVAL = 0.05
SKILL_CONFIRM_TIMEOUT = 0.35
# A cast puts the skill box on a cooldown (about 1s, seen in game), the confirmation used
# first. Without a cooldown read, the icon must stay dark this long after the press: the
# press feedback dims it for a frame without casting.
SKILL_CONFIRM_STABLE = 0.2
# White share of the skill box. Two in-game shots: locked 0%, lit 17.8%. RU's check counts
# any white pixel, which flickers on switch-in; this threshold is between the two shots,
# not a calibrated value.
SKILL_LIT_RATIO = 0.08
# Switching in from Zankou flashes the icon lit although the E cannot be cast yet (seen in
# game, length not measured); the icon only counts as lit after staying lit this long.
SKILL_LIT_STABLE = 0.3
SKILL_INPUT_ATTEMPTS = 3
SKILL_CAST = "cast"
SKILL_MISSED = "missed"
SKILL_DODGED = "dodged"

# Witch-form stint stages. OPENED: the Q1 stint already sent its inputs during Q1's
# unfreeze wait (see q1_inputs) and only hands off.
STAGE_OPENED = -1
STAGE_FIRST = 0
STAGE_SECOND = 1


def a5_stint_pending(char) -> bool:
    """Bilibili: she left with A4 queued and comes back for A5 -> enhanced E -> heavy."""

    return (
        getattr(char, "witch_axis_stage", None) == STAGE_SECOND
        and scheme(char) == SCHEME_BILIBILI
    )


def reserve_team_ultimates(char, context) -> None:
    """Keep the teammates' ultimates while A4 waits, released once she leaves that stage."""

    chars = getattr(getattr(char, "task", None), "chars", None) or ()
    mates = [mate for mate in chars if mate is not None and mate is not char]
    context.reserve_actions(
        [ActionReservation.for_action(mate, Planner.ActionSlot.ULTIMATE) for mate in mates],
        reason="blackbird A4 queued: teammates hold ultimates until her enhanced E and heavy",
        until=lambda: not a5_stint_pending(char),
    )


def team_ultimates_held(char) -> bool:
    """Test switch: every teammate of a Blackbird sub DPS keeps its ultimate."""

    from src.lw.blackbird_sub_dps import BlackbirdSubDps

    if isinstance(char, BlackbirdSubDps):
        return False
    config = getattr(combat_config_task(char), "config", None)
    if not hasattr(config, "get") or config.get(HOLD_TEAM_ULTIMATES, False) is not True:
        return False
    chars = getattr(getattr(char, "task", None), "chars", None) or ()
    return any(isinstance(mate, BlackbirdSubDps) for mate in chars)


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


def mark_stint_end(char) -> None:
    """The Witch form only runs while she acts; a slow hand-off after this is not hers."""

    stamp = getattr(char, "_stamp", None)
    char.witch_stint_end = stamp() if callable(stamp) else time.time()


def run_q1_stint(char, since_q1: float) -> bool:
    intact, tail_stage = _run_inputs(
        char, q1_inputs(char, since_q1), last_sound_dodge_time(char),
        label=f"{scheme(char)} q1 stint from {since_q1:.2f}s after Q1",
    )
    mark_stint_end(char)
    char.witch_q1_tail_stage = tail_stage
    return intact


def stage_after_q1(char) -> int:
    tail_stage = getattr(char, "witch_q1_tail_stage", None)
    if tail_stage is not None:
        return tail_stage  # the enhanced E lit during the Q1 stint and was cast there
    return STAGE_FIRST if scheme(char) == SCHEME_COMMUNITY else STAGE_SECOND


def stage_inputs(char, stage: int) -> tuple[list[tuple[str, float]], int]:
    """The inputs of one Witch-form stint and the stage of the next one."""

    if stage == STAGE_OPENED:
        return [], stage_after_q1(char)
    if scheme(char) == SCHEME_COMMUNITY:
        if stage == STAGE_FIRST:
            return [("attack", seconds(char, COMMUNITY_A123))], STAGE_SECOND
        return heavy_tail(char)
    if stage == STAGE_FIRST:
        return [("attack", seconds(char, BILIBILI_A1_A4))], STAGE_SECOND
    return heavy_tail(char)


def heavy_tail(char) -> tuple[list[tuple[str, float]], int]:
    """Enhanced E -> heavy (community: then a queued normal) and the stage after it."""

    if scheme(char) == SCHEME_COMMUNITY:
        # The script's A -> 0.25s -> A -> 0.78s -> E, clicked through instead of idling.
        return [
            ("skill", 0.0),
            ("wait", seconds(char, COMMUNITY_SKILL_HEAVY)),
            ("heavy", seconds(char, COMMUNITY_HEAVY)),
            ("wait", seconds(char, COMMUNITY_HEAVY_ATTACK)),
            ("tap", 0.0),
        ], STAGE_SECOND
    return [
        ("skill", 0.0),
        ("wait", seconds(char, BILIBILI_SKILL_HEAVY)),
        ("heavy", seconds(char, BILIBILI_HEAVY)),
    ], STAGE_FIRST


class _NormalLog:
    """Per-stint record of the normal inputs, so a stall between clicks shows in the log."""

    def __init__(self, char):
        self.char = char
        self.start = char.now()
        self.count = 0
        self.last = None
        self.max_gap = 0.0
        self.max_call = 0.0

    def hit(self):
        before = self.char.now()
        if self.last is not None:
            self.max_gap = max(self.max_gap, before - self.last)
        self.char.normal_attack()
        self.last = self.char.now()
        self.max_call = max(self.max_call, self.last - before)
        self.count += 1

    def report(self, label):
        self.char.logger.info(
            f"blackbird {label}: {self.count} normals in {self.char.now() - self.start:.2f}s, "
            f"max gap {self.max_gap:.2f}s, slowest normal input {self.max_call:.2f}s"
        )


def _run_inputs(char, inputs, dodge_at, label="stint") -> tuple[bool, int | None]:
    """Send one stint. Returns whether the attack string is intact (False as soon as a sound
    dodge breaks it) and, when the enhanced E lit during plain normals and the heavy tail
    replaced the rest of the stint, the stage after that tail.

    Without a cast enhanced E there is no heavy to follow, so the stint ends there.
    """

    normals = _NormalLog(char)
    icon = _IconWatch(char)
    tail_stage = None
    pending = list(inputs)
    try:
        while pending:
            kind, value = pending.pop(0)
            if kind == "attack":
                deadline = char.now() + value
                while char.now() < deadline:
                    if tail_stage is None and _lit_during_normals(char, icon):
                        char.logger.info(
                            f"blackbird enhanced skill lit after {normals.count} normals; "
                            "casting it here"
                        )
                        pending, tail_stage = heavy_tail(char)
                        break
                    normals.hit()
                    char.sleep(
                        max(0.0, min(COAXIS_NORMAL_ATTACK_INTERVAL, deadline - char.now()))
                    )
                    if last_sound_dodge_time(char) != dodge_at:
                        return False, tail_stage
            elif kind == "tap":
                normals.hit()
            elif kind == "skill":
                result = _cast_enhanced_skill(char, dodge_at, normals, icon)
                if result == SKILL_DODGED:
                    return False, tail_stage
                if result == SKILL_MISSED:
                    return True, tail_stage
            elif kind == "heavy":
                if value > 0:
                    dodged, _, _ = run_coaxis_heavy_until_sound_dodge(char, value, dodge_at)
                    if dodged:
                        return False, tail_stage
            else:
                char.sleep(value)
                if last_sound_dodge_time(char) != dodge_at:
                    return False, tail_stage
        return True, tail_stage
    finally:
        normals.report(label)


def _lit_during_normals(char, icon: "_IconWatch") -> bool:
    return not char.lw_skills_disabled_for_test() and icon.lit()


def _skill_icon_ratio(char) -> float:
    next_frame = getattr(getattr(char, "task", None), "next_frame", None)
    if callable(next_frame):
        next_frame()
    return float(char.lw_skill_icon_ratio())


class _IconWatch:
    """Counts the enhanced E icon as lit once it stayed lit SKILL_LIT_STABLE; a shorter
    flash (the switch-in one) is logged and ignored."""

    def __init__(self, char):
        self.char = char
        self.lit_since = None
        self.peak = 0.0

    def lit(self) -> bool:
        ratio = _skill_icon_ratio(self.char)
        now = self.char.now()
        if ratio < SKILL_LIT_RATIO:
            if self.lit_since is not None:
                self.char.logger.info(
                    f"blackbird enhanced skill icon flashed lit for {now - self.lit_since:.2f}s "
                    f"(peak {self.peak:.3f}); ignored"
                )
            self.lit_since = None
            return False
        if self.lit_since is None:
            self.lit_since = now
            self.peak = 0.0
        self.peak = max(self.peak, ratio)
        return now - self.lit_since >= SKILL_LIT_STABLE - 1e-9


def _confirm_cast(char) -> str | None:
    """After an E input: "cooldown" once the skill box shows its cooldown, "dark" once the
    icon stayed dark SKILL_CONFIRM_STABLE without one, else None (still or again lit)."""

    deadline = char.now() + SKILL_CONFIRM_TIMEOUT + SKILL_CONFIRM_STABLE
    dark_since = None
    while char.now() < deadline:
        char.sleep(SKILL_POLL_INTERVAL)
        next_frame = getattr(getattr(char, "task", None), "next_frame", None)
        if callable(next_frame):
            next_frame()
        if char.lw_skill_on_cd():
            return "cooldown"
        if char.lw_skill_icon_ratio() >= SKILL_LIT_RATIO:
            dark_since = None
            continue
        if dark_since is None:
            dark_since = char.now()
        if char.now() - dark_since >= SKILL_CONFIRM_STABLE - 1e-9:
            return "dark"
    return None


def _cast_enhanced_skill(char, dodge_at, normals: _NormalLog, icon: _IconWatch) -> str:
    """Click normals every 0.1s until A5 lights the enhanced E, then press it until the
    icon goes out; a still dark icon after SKILL_UNLOCK_LIMIT skips the E.

    The skill test mode keeps the normals for the same time without the E.
    """

    def outcome(result):
        return result if last_sound_dodge_time(char) == dodge_at else SKILL_DODGED

    skills_disabled = char.lw_skills_disabled_for_test()
    start = char.now()
    attack_after = start
    give_up_at = start + seconds(char, SKILL_UNLOCK_LIMIT)
    while skills_disabled or not icon.lit():
        if char.now() >= give_up_at:
            if skills_disabled:
                return SKILL_MISSED
            char.logger.info(
                f"blackbird enhanced skill still locked after {char.now() - start:.2f}s; "
                "skipping it and the heavy"
            )
            return SKILL_MISSED
        if char.now() >= attack_after:
            normals.hit()
            attack_after = char.now() + COAXIS_NORMAL_ATTACK_INTERVAL
        char.sleep(SKILL_POLL_INTERVAL)
        if last_sound_dodge_time(char) != dodge_at:
            return SKILL_DODGED
    char.logger.info(
        f"blackbird enhanced skill lit after {char.now() - start:.2f}s "
        f"(icon {_skill_icon_ratio(char):.3f}); casting"
    )
    for attempt in range(1, SKILL_INPUT_ATTEMPTS + 1):
        char.send_skill_key(down_time=0.05, action_name=f"blackbird_enhanced_skill_{attempt}")
        by = _confirm_cast(char)
        if by is not None:
            char.logger.info(f"blackbird enhanced skill confirmed by {by}, input {attempt}")
            return outcome(SKILL_CAST)
        char.logger.info(f"blackbird enhanced skill icon still lit after input {attempt}")
    char.logger.info("blackbird enhanced skill icon stayed lit; skipping the heavy")
    return outcome(SKILL_MISSED)


def perform_blackbird_axis(char, context):
    """Run the next Witch-form stint and yield; outside the Witch form just yield."""

    if not coordinated_axis_partners(char, context):
        return False
    stage = char.witch_axis_stage
    if stage is None:
        finish_axis_turn(char, reason="blackbird overlap waits for the witch form")
        return True
    inputs, next_stage = stage_inputs(char, stage)
    label = f"{scheme(char)} witch stage {stage}"
    if inputs:
        label = f"{label}, enhanced skill icon {_skill_icon_ratio(char):.3f} at entry"
    intact, tail_stage = _run_inputs(char, inputs, last_sound_dodge_time(char), label=label)
    mark_stint_end(char)
    if not intact:
        # The dodge broke the attack string; the next stint starts it over.
        char.witch_axis_stage = STAGE_FIRST
        return False
    char.witch_axis_stage = next_stage if tail_stage is None else tail_stage
    if context is not None and a5_stint_pending(char):
        reserve_team_ultimates(char, context)
    finish_axis_turn(char, reason=f"blackbird {scheme(char)} witch stage {stage} queued")
    return True
