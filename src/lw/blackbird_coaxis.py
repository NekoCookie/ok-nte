"""[lw] Blackbird attack overlap inside her Witch form, without owning team rotation.

Q1 opens the Witch form, which pauses off field. With overlap on, the Witch form is
spent in short stints that each queue the next attacks and hand off to the planner,
instead of standing on field until the enhanced E. The first normal after Q1 is
already A3. The enhanced E only unlocks after A5 lands and its icon lights up then.
Before the E, normals are clicked every 0.1s while the icon is watched; once lit the E
is pressed once. The heavy only follows a cast enhanced E, so stacked normals cannot
disturb it, and a stint without the E ends at that step.
The plain-normal stints are timed for a string starting at A1; a string that went on
from the last stint (the heavy after the E skips A1-A2 like Q1 does, unless a teammate's
ultimate breaks it) lights the icon early, and then the E -> heavy follows right there
instead of leaving with the icon lit.

The loop follows a Bilibili video: the Q1 stint attacks through A3 and queues A4; the
next stint clicks normals (A5) until the enhanced E -> heavy; after that A1-A3 with A4
queued and that stint alternate. While A4 waits for the A5 stint, a planner reservation
keeps the teammates' ultimates (a cutscene would restart the string at A1): the hand-off
is a plain overlap, and the ultimates come after the E -> heavy.

While A4 waits she also holds a strict field claim, so the switch decision right after
one partner's stint (about 1s) brings her back: with Requiem and Zankou both in, they
would otherwise hand off to each other and let the queued string lapse. The claim does
not lock the partner's own turn, unlike a route. After the E -> heavy nothing is
pending, so the planner orders the partners freely.

User 2026-10-18: a normal 0.1s after the heavy queues A3, which plays out off field. If
whoever stood in left no later than Zankou's configured overlap stint would (an overlap,
a support E), she goes on with A4 -> A5 -> enhanced E -> heavy; a longer stand-in
(ultimates, ring entries) restarts her string at A1. Who stands in does not matter, only
a ring entry or the time breaks it (user 2026-11-07). With nobody holding resources her
overlap scores just above a partner's plain overlap inside that window, so one stand-in
brings her back; resources (Dark Star, real skill, ultimates) still come first.
"""

import math

from src.combat.planner import ActionReservation, Planner
from src.lw.coaxis import (
    COAXIS_NORMAL_ATTACK_INTERVAL,
    combat_config_task,
    coordinated_axis_partners,
    finish_axis_turn,
    overlap_stint_scope,
    sleep_to_beat,
)
from src.lw.own_health import low_health
from src.lw.requiem_zankou_axis import (
    last_sound_dodge_outcome,
    last_sound_dodge_time,
    run_coaxis_heavy_until_sound_dodge,
)
from src.lw.sound_cues import (
    BLACKBIRD_A3,
    BLACKBIRD_A4,
    BLACKBIRD_HEAVY,
    BOSS_BREAK,
    PARRY,
    cue_heard_at,
    cues_work,
)
from src.utils import clock

ENABLE = "黑羽参与合轴"
INTRO_DURATION = "黑羽合轴入场静默等待(s)"
SKILL_UNLOCK_LIMIT = "黑羽回场连点等强化E最长(s)"
HOLD_TEAM_ULTIMATES = "黑羽测试:队友不放大招"
WITCH_Q2_LEAD = "黑羽魔女Q2提前量(s)"
WITCH_Q2_ROUNDS = "黑羽魔女打完几轮强化E重击放Q2"
Q1_A4 = "黑羽Q1到预输入A4(s)"
A1_A4 = "黑羽A1-A3并预输入A4时长(s)"
SKILL_HEAVY = "黑羽强化E到重击间隔(s)"
HEAVY = "黑羽重击长按(s)"
# Names before the community scheme was dropped, kept to carry saved values over.
RENAMED_KEYS = {
    "黑羽b站版Q1到预输入A4(s)": Q1_A4,
    "黑羽b站版A1-A3并预输入A4时长(s)": A1_A4,
    "黑羽b站版强化E到重击间隔(s)": SKILL_HEAVY,
    "黑羽b站版重击长按(s)": HEAVY,
}

GROUP_SETTINGS = "黑羽合轴设置"
GROUP_TIMING = "黑羽合轴时序"
SETTINGS_KEYS = [
    ENABLE, INTRO_DURATION, SKILL_UNLOCK_LIMIT, WITCH_Q2_LEAD, WITCH_Q2_ROUNDS,
    HOLD_TEAM_ULTIMATES,
]
TIMING_KEYS = [Q1_A4, A1_A4, SKILL_HEAVY, HEAVY]
GROUPS = {
    GROUP_SETTINGS: SETTINGS_KEYS,
    GROUP_TIMING: TIMING_KEYS,
}
DEFAULTS = {
    **{group: False for group in GROUPS},
    # Values below are the owner's in-game tuned settings (2026-10-19; Q1_A4, A1_A4,
    # SKILL_UNLOCK_LIMIT and WITCH_Q2_LEAD 2026-12-26, checked in live fights).
    ENABLE: True,
    INTRO_DURATION: 1.3,
    # A guard, not a game value: a broken string needs 3.5-3.9s from A1 to the lit E.
    SKILL_UNLOCK_LIMIT: 4.5,
    WITCH_Q2_LEAD: 3.0,
    # User choice: Q2 goes out once the third enhanced E -> heavy is done.
    WITCH_Q2_ROUNDS: 3,
    HOLD_TEAM_ULTIMATES: False,
    # Both leave as A3 lands: earlier the game does not take the queued A4.
    Q1_A4: 6.0,
    A1_A4: 1.6,
    SKILL_HEAVY: 0.3,
    HEAVY: 0.9,
}
DESCRIPTIONS = {
    GROUP_SETTINGS: (
        "黑羽参与合轴开关, 环合入场静默等待, 回场连点等强化E最长, "
        "魔女Q2提前量, 几轮强化E重击后放Q2, 队友不放大招测试开关"
    ),
    GROUP_TIMING: "黑羽开大后分段动作时序(按b站视频打法), 默认值为实机调好的设置",
    ENABLE: (
        "仅在黑羽魔女形态(开大后)里分段合轴, 每段排好后续攻击就交还调度: "
        "Q1后连点打出A3并预输入A4离场, 下次连点(A5)到强化E亮起->强化E->重击离场, "
        "之后A1-A3并预输入A4与A5->强化E->重击交替; "
        "带着预输入的A4离场后队友只合轴不放大招(planner动作保留), 打完强化E->重击后再放; "
        "连点普攻途中强化E提前亮了(段数接着上次)就当场强化E->重击; "
        "未开大时只按资源/环合出场; 关闭且另两人合轴时让出无资源站场"
    ),
    INTRO_DURATION: (
        "仅环合切入时静默等待, 默认1.3秒与残虹一致; 普通切人不等待"
    ),
    WITCH_Q2_LEAD: (
        "合轴时魔女形态按15秒站场计(沿用RU, 未实测), 黑羽累计站场到 15-该值 秒时放Q2收尾; "
        "调小=Q2更晚, 能多打一轮强化E, 太小可能魔女形态先结束放不出Q2; 默认3秒(RU为4秒); "
        "累计只算黑羽在场出手的时间, 不含Q1演出和段后切人耗时, "
        "但含Q1演出后RU记为时停的约2.6秒; 与下方轮数谁先到按谁"
    ),
    WITCH_Q2_ROUNDS: (
        "魔女形态里打完这么多轮强化E->重击后, 黑羽下次上场就放Q2收尾; 默认3=打完第三轮就放; "
        "与上方提前量谁先到按谁(提前量当保底, 防魔女形态先结束); 0=不按轮数, 只按提前量"
    ),
    HOLD_TEAM_ULTIMATES: (
        "测试用: 开=队里有黑羽副C时, 除黑羽外的角色都不放大招(视为大招未就绪), "
        "用来排查队友大招演出是否打断黑羽普攻段数; 黑羽自己的Q1/Q2不受影响; 测完记得关"
    ),
    SKILL_UNLOCK_LIMIT: (
        "强化E要打满A5才解锁, 重击只接在强化E之后; 回场按0.1秒连点普攻并盯强化E图标, "
        "亮了立即按; 连点这么久仍未亮则这段不放强化E也不接重击, 直接离场; "
        "默认4.5秒(连段断了从A1重打到强化E亮约3.5-3.9秒), 是程序保护上限, 不是游戏数值"
    ),
    Q1_A4: (
        "从按下Q1起连点普攻到这个时间离场: Q1跳过A1A2, 打出A3, 在A3打中时预输入A4; "
        "太短A4没输入上, 太长残虹切回来太晚接不上A5; Q1时停约5.7秒才结束, "
        "设得再短也至少点1下; 默认6秒为实机调好的值"
    ),
    A1_A4: (
        "重击之后的上场: 按从A1起连点打完A3并预输入A4的时长, 之后离场; "
        "段数接着上次时强化E会在这段里提前亮, 亮了就当场强化E->重击; "
        "离场要等A3打中, 太短A4没输入上; 默认1.6秒为实机调好的值"
    ),
    SKILL_HEAVY: "强化E到开始长按重击的间隔; 默认0.3秒为实机调好的值",
    HEAVY: "长按重击时长, 松开后离场, 0=跳过重击; 默认0.9秒为实机调好的值",
}

SKILL_POLL_INTERVAL = 0.05
# A normal this close to its 0.1s beat goes now rather than after one more icon read.
BEAT_TOLERANCE = 0.005
# White share of the skill box. Two in-game shots: locked 0%, lit 17.8%. RU's check counts
# any white pixel, which flickers on switch-in; this threshold is between the two shots,
# not a calibrated value.
SKILL_LIT_RATIO = 0.08
# Switching in flashes the icon lit although the E cannot be cast yet (seen in game).
# Logs 2026-10-17/18: 11 flashes started 0.09-0.21s after the switch was confirmed and were
# out by 0.36s; the earliest real unlock read was 0.64s. Reads inside this window are
# ignored and a later lit read counts at once (it used to need 0.3s of staying lit).
SWITCH_IN_FLASH_WINDOW = 0.5
# An enhanced E pressed 0.03-0.51s after a parry was lost in 9 of 38 (battle reports of
# 2026-12-26): the counter came out instead, no E and no heavy followed. Pressed later or before
# the parry it always went out. The parry is heard about 0.2s after it.
PARRY_HEARD_BEFORE_SKILL = 0.4
SKILL_CAST_DARK = 0.2  # a press dims the icon for a moment even when it does not cast
SKILL_RECAST_AFTER = 0.5  # a cast darkens the icon within 0.21-0.54s
SKILL_RECAST_INTERVAL = 0.25
SKILL_RECAST_LIMIT = 2.5  # from the first press; the counter hits about 1s after the parry
SKILL_CAST = "cast"
SKILL_MISSED = "missed"
SKILL_DODGED = "dodged"
SKILL_STRING_RESTARTED = "restarted"  # A5 broke; A1-A3 were played again and A4 is queued

# Witch-form stint stages. OPENED: the Q1 stint already sent its inputs during Q1's
# unfreeze wait (see q1_inputs) and only hands off. FIRST: A1-A3 with A4 queued.
# SECOND: normals (A5) until the enhanced E -> heavy. A3_QUEUED: the heavy was followed by
# a normal queueing A3; at her next stint it goes on as SECOND or restarts as FIRST.
STAGE_OPENED = -1
STAGE_FIRST = 0
STAGE_SECOND = 1
STAGE_A3_QUEUED = 2
# User 2026-10-19: two normals queue A3, right as the heavy is released and 0.1s later.
A3_TAP_INTERVAL = 0.1
# Battle reports 2026-12-26, 507 rounds: held down, the heavy comes by itself 0.35s after the
# enhanced E's last hit. A parry or a break freezes the E; with its last hit after the release
# there was no heavy in 19 of 20, the A3 normals became A1 and the string was lost. So the hold
# goes on until the heavy is heard, 0.3s after its hit; the game takes the A3 normal from 0.2s
# after the hit on (25 of 236 rounds lost A3 to normals that came sooner).
HEAVY_HEARD_LATER = 0.7  # after the set hold: the latest without a freeze was 0.41 + 0.3s
HEAVY_HEARD_LATER_FROZEN = 1.2  # the E's last hit came up to 0.5s after the set hold
FREEZE_HEARD_BEFORE = 0.6  # before the hold: from about the E's key on
# Battle reports 2026-12-26: she has to leave between about 0.1s and 0.25s after A3's first hit.
# Sooner, A4 is not queued (20 of 43 strings played it off field, 93 of 98 later ones did); later,
# Zankou's stint ends more than 0.3s after A4's hit and A5 breaks (83 of 116 went on, 128 of 132
# sooner ones). A3 lands 1.5-2.3s after her entry, so its sound tells when, not the set time.
A3_HEARD_EARLIER = 0.4  # before the set time: from here on an A3 heard is this string's
A3_HEARD_LATER = 0.7  # after it: missed, no endless wait
# With Nitsa in the gaps (logs 2026-12-31): 15 of 60 went unheard; leaving 0.7s late lost A5 in 6
# of 8 returns, 0.1s late in 1 of 6, and no A3 was heard later than that. With Zankou 27 of 139
# were heard later and most went on, so there the wait stays.
A3_HEARD_LATER_WITH_NITSA = 0.1
A4_OFF_FIELD_WITHIN = 3.0  # a stand-in stays 1-2s
A4_CUE_DELAY = 0.15  # heard this long after its first hit
A3_HEARD_POLL = 0.025  # the listener's own step
# Back for A5 the enhanced E lights within 1.2s in 493 of 593 returns; in the others the string
# had broken and went A1 -> A5 on field, lit after 3.2-3.5s (logs 2026-12-26/27). The A3 of such
# a string was heard 1.3-1.8s after her entry in all five with sound: she leaves on it as after
# any A1 start, and A4 plays off field. Without the sound she goes on until the E lights.
RESTARTED_A3_AFTER = 1.1
# Q2 comes due during that detour (live 2026-12-27 01:21:14 it cut A5 -> E -> heavy off): she
# still plays them first, about 1.9s, while the 15s Witch form lasts.
RESTARTED_FINISH_UNTIL = 13.1  # s of the form used on her return
# Logs 2026-10-17/18, 144 Zankou stints: median 1.24s, 95% within 1.39s. Her own string sets
# it, not how long he stays: he leaves sooner since 2027-01-01.
A3_RETURN_WINDOW = 1.35  # a stand-in on field no longer leaves her queued A3 string going
# While A5 waits, from the stand-in's switch key. What counts is the key back after A4's hit, which
# lands 1.05s after she left: up to 0.3s later A5 went on in 126 of 134 gaps, 0.3-0.4s in 18 of
# 23, 0.4s and more in 2 of 17 (183 gaps up to 2027-01-01). At 1.3s it was 46 of 55. Left late
# herself, her A4 lands sooner (0.84s, 21:24:16, A5 lost): its sound, 0.15s after the hit, ends the
# gap as well. Nitsa's queued third normal hardly came out at 1.3s either (5 of 48).
STAND_IN_LEAVES = 1.25
# The same after the heavy, in the team where Nitsa fills that gap: 3 of 3 went on (2027-01-02).
HEAVY_STAND_IN_LEAVES = 1.2
PLAIN_OVERLAP_NORMALS = 1.0
# Her Witch-form normals, enhanced E and heavy have super armor for their whole length (the
# game's HTSuperArmor montage notifies): 34 hits taken in 11 fights of 2026-12-31 broke none of
# them, a dodge does. They all cost health (enhanced E: 11 hits in 185 casts). User 2026-12-31
# and 2027-01-01: only A5 -> enhanced E is worth that, 57% of a string's damage in 1.6s. A1-A3 have
# just started, and the heavy deals 13% but took 49% of the health lost from A5 on (126 strings);
# on 2027-01-01 21:05:29 two hits in it cost 43% and she died 12s later.
# While the switch back to her is on its way a dodge makes it 0.85s instead of 0.37s (601
# switches) and A5 is lost.
SWITCH_BACK_WITHIN = 1.0  # s from the switch key
# With the key back later than this after she left, A5 never went on (17 gaps, 15 of them behind a
# ring entry of 2.3s): she starts over at A1 and dodges as usual there. Before, she took 4 hits
# for nothing, 22% of her health each time on 2027-01-01 at 21:24:42 and 22:02:21.
A5_BACK_WITHIN = 1.6
# From its key the last of the enhanced E's four hits lands after 0.92s (124 casts; 95% within
# 1.13s, so a dodge at 1.0s now and then costs that one). A hit comes 0.41s after its warning sound
# (0.30-0.51s, 48 of them), so one heard in the E's last 0.35s lands in the heavy: that dodge waits
# for the E to end. Dropped, such a warning cost 43% (live 2027-01-01 21:18:56).
ENHANCED_SKILL_HITS_FOR = 1.0
DODGE_WAITS_FOR_SKILL = 0.35
# User 2026-12-26: after a perfect dodge her second normal is A3 (counter -> A3), usually the
# third (A1 -> A2 -> A3). Battle reports 2026-12-26, 17 entries: A3 lands 1.47-1.73s after the
# dodge key in 13 of them, whenever the switch showed; she leaves once it has landed.
# Unheard, the stay runs 0.1s longer with Nitsa in the gaps. A3 landed 1.36-1.74s after the dodge
# key in 16 reports up to 2027-01-01; from 1.9s she left 0.5s after it and lost A5 (20:33:31).
EVADE_A3_QUEUED = 1.75
# Its sound came 1.51-1.90s after the dodge key (7 entries). Live 2027-01-01 20:20:38 it came 16ms
# before the usual time to listen from: "not heard", she left 0.5s late and lost A5.
EVADE_A3_HEARD_FROM = 1.2


def renamed_values(saved) -> dict:
    """Values saved under the scheme-era names, keyed by the current names."""

    if not isinstance(saved, dict):
        return {}
    return {
        new: saved[old]
        for old, new in RENAMED_KEYS.items()
        if old in saved and new not in saved
    }


def a5_stint_pending(char) -> bool:
    """She left with A4 queued and comes back for A5 -> enhanced E -> heavy."""

    stage = getattr(char, "witch_axis_stage", None)
    if stage == STAGE_OPENED:
        # The Q1 stint already queued A4; the stage only moves on at her hand-off, and a
        # switch decided before it (live 10-19: Sakiri's ultimate claim) broke the string.
        return stage_after_q1(char) == STAGE_SECOND
    return stage == STAGE_SECOND


def a5_waits_for(char) -> bool:
    """A teammate's Blackbird has A4 queued and needs this character off the field for A5."""

    from src.lw.blackbird_sub_dps import team_blackbird

    blackbird = team_blackbird(char)
    return (
        blackbird is not None
        and blackbird is not char
        and not getattr(blackbird, "is_dead", False)
        and a5_stint_pending(blackbird)
    )


def _a5_is_lost(blackbird) -> bool:
    """She was called back too late for the queued A4 to go on."""

    left_at = getattr(blackbird, "witch_stint_end", -1.0)
    return left_at > 0 and getattr(blackbird, "switch_in_key_at", -1.0) - left_at > A5_BACK_WITHIN


def stand_in_until(char) -> float | None:
    """When whoever stands in for her presses the key back, so that A5 still goes on.

    None while nothing of hers waits. The time is hers and the same for everybody; what a stand-in
    does until then is his own. One that ends sooner (Nitsa's queued E) leaves sooner. It moves up
    to now once her A4 is heard, so it is asked for again while he attacks.
    """

    key_at = getattr(char, "switch_in_key_at", None)
    if not isinstance(key_at, float):
        return None
    if not a5_waits_for(char):
        leaves_after = _gap_leaves_after(char)
        return None if leaves_after is None else key_at + leaves_after
    until = key_at + STAND_IN_LEAVES
    a4_heard_at = cue_heard_at(getattr(char, "task", None), BLACKBIRD_A4)
    return min(until, a4_heard_at) if a4_heard_at > key_at else until


def _gap_leaves_after(char) -> float | None:
    from src.lw.blackbird_sub_dps import team_blackbird

    blackbird = team_blackbird(char)
    return None if blackbird is None or blackbird is char else blackbird.gap_leaves_after


def dodge_block_reason(char) -> str | None:
    """No automatic dodge from the queued A4 to the end of the enhanced E, unless health is low."""

    if getattr(char, "witch_axis_stage", None) is None:
        return None
    if not (a5_stint_pending(char) or getattr(char, "heavy_tail_running", False)):
        return None
    key_at = getattr(char, "enhanced_skill_key_at", None)
    if key_at is None and _a5_is_lost(char):
        return None
    if key_at is not None and char.now() - key_at >= ENHANCED_SKILL_HITS_FOR:
        return None
    if low_health(char.task.frame):
        return None
    return "blackbird A5 -> enhanced E in super armor"


def dodge_delay(char) -> float:
    """How long a dodge asked for now waits for the last hit of her enhanced E."""

    key_at = getattr(char, "enhanced_skill_key_at", None)
    if key_at is None or dodge_block_reason(char) is None:
        return 0.0
    left = key_at + ENHANCED_SKILL_HITS_FOR - char.now()
    return max(0.0, left) if left <= DODGE_WAITS_FOR_SKILL else 0.0


def switch_back_block_reason(char) -> str | None:
    """No automatic dodge of whoever is still on field once the key back for A5 went out."""

    from src.lw.blackbird_sub_dps import team_blackbird

    blackbird = team_blackbird(char)
    if blackbird is None or blackbird is char or not a5_stint_pending(blackbird):
        return None
    key_at = getattr(blackbird, "switch_in_key_at", -1.0)
    left_at = getattr(blackbird, "witch_stint_end", -1.0)
    if key_at <= left_at or blackbird.now() - key_at > SWITCH_BACK_WITHIN:
        return None
    if _a5_is_lost(blackbird):
        return None
    # The bar on screen is the stand-in's; hers was read as she left.
    if low_health(char.task.frame) or getattr(blackbird, "left_with_low_health", False):
        return None
    return "already switching back to blackbird for A5"


def a3_stand_in_time(char) -> float | None:
    """Field time of whoever stood in since she left with A3 queued, up to the switch back
    (or now, before it)."""

    left_at = getattr(char, "a3_left_at", -1.0)
    if getattr(char, "witch_axis_stage", None) != STAGE_A3_QUEUED or left_at < 0:
        return None
    back_at = getattr(char, "switch_in_requested_at", -1.0)
    if back_at < left_at:
        back_at = char._stamp()
    return back_at - left_at


def a3_continues(char) -> bool:
    """Her queued A3 string is still going on her return."""

    stand_in = a3_stand_in_time(char)
    return (
        stand_in is not None
        and stand_in <= A3_RETURN_WINDOW
        and not (getattr(char, "is_current_char", False) and getattr(char, "has_intro", False))
    )


def reserve_team_ultimates(char, context) -> None:
    """Keep the teammates' ultimates while A4 waits, released once she leaves that stage.

    Not Daffodill's: she only comes in then right before a break (user 2026-12-26)."""

    from src.lw.daffodill_sub_dps import DaffodillSubDps

    chars = getattr(getattr(char, "task", None), "chars", None) or ()
    mates = [
        mate
        for mate in chars
        if mate is not None and mate is not char and not isinstance(mate, DaffodillSubDps)
    ]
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


def q2_rounds(char) -> int:
    """Enhanced E -> heavy rounds after which the Witch form closes with Q2 (0: off)."""

    config = char._lw_config()
    try:
        value = int(config.get(WITCH_Q2_ROUNDS, DEFAULTS[WITCH_Q2_ROUNDS]) if config is not None
                    else DEFAULTS[WITCH_Q2_ROUNDS])
    except (TypeError, ValueError):
        return DEFAULTS[WITCH_Q2_ROUNDS]
    return min(10, max(0, value))


def seconds(char, key):
    config = char._lw_config()
    try:
        value = float(config.get(key, DEFAULTS[key]) if config is not None else DEFAULTS[key])
        return min(10.0, max(0.0, value)) if math.isfinite(value) else DEFAULTS[key]
    except (TypeError, ValueError):
        return DEFAULTS[key]


def q1_inputs(char, since_q1: float) -> list[tuple[str, float]]:
    """Inputs of the Q1 stint after the cutscene, ``since_q1`` seconds after the Q1 press.

    User: the game refuses the switch until a normal triggers A3, so a Q1_A4 that ends
    within the cutscene still sends one normal (live 2026-10-18: 3.0s sent none).
    Like the string from A1 she leaves on the sound of A3: in 23 Q1s it came within 0.1s of the
    set time 22 times and once 0.46s after it, where leaving before it lost the queued A4
    (live 2026-12-26 21:04:24).
    """

    remaining = seconds(char, Q1_A4) - since_q1
    if remaining <= 0:
        return [("tap", 0.0)]
    return [("attack", max(0.0, remaining - A3_HEARD_EARLIER)), ("a3_heard", remaining)]


def mark_stint_end(char) -> None:
    """The Witch form only runs while she acts; a slow hand-off after this is not hers."""

    stamp = getattr(char, "_stamp", None)
    char.witch_stint_end = stamp() if callable(stamp) else clock.now()
    char.left_with_low_health = low_health(getattr(getattr(char, "task", None), "frame", None))


@overlap_stint_scope
def run_q1_stint(char, since_q1: float) -> bool:
    """Normals from the Q1 cutscene to A3 with A4 queued, then out to Zankou.

    The E icon is not read: Q1 goes on at A3 and the enhanced E needs A5, so a lit read here
    is wrong. Live 2026-12-26 01:02 and 03:00 it read lit within Q1's time stop; at 03:00 she
    stood 4s waiting for that E and the overlap, the E and the heavy were all lost.
    """

    intact, _ = _run_inputs(
        char, q1_inputs(char, since_q1), last_sound_dodge_time(char),
        label=f"q1 stint from {since_q1:.2f}s after Q1", cast_when_lit=False,
    )
    mark_stint_end(char)
    char.witch_q1_tail_stage = None
    char.q1_switch_out_pending = True  # the switch out still needs normals
    return intact


def stage_after_q1(char) -> int:
    tail_stage = getattr(char, "witch_q1_tail_stage", None)
    if tail_stage is not None:
        return tail_stage  # the opening Q1: Zankou's ultimate breaks the queued A4
    return STAGE_SECOND


def stage_inputs(char, stage: int) -> tuple[list[tuple[str, float]], int]:
    """The inputs of one Witch-form stint and the stage of the next one."""

    if stage == STAGE_OPENED:
        return [], stage_after_q1(char)
    if stage == STAGE_A3_QUEUED:
        stage = resolve_a3_queued(char)
    if stage == STAGE_FIRST:
        duration = first_string_seconds(char)
        earliest = max(0.0, duration - A3_HEARD_EARLIER)
        return [("attack", earliest), ("a3_heard", duration)], STAGE_SECOND
    return heavy_tail(char)


def entered_with_perfect_dodge(char) -> bool:
    """A sound dodge during the switch to her was a perfect one of hers."""

    requested_at = getattr(char, "switch_in_requested_at", -1.0)
    if requested_at < 0 or last_sound_dodge_time(char) <= requested_at:
        return False
    outcome = last_sound_dodge_outcome(char)
    return outcome is not None and outcome.perfect_dodge


def _dodge_key_time(char) -> float:
    getter = getattr(getattr(char, "task", None), "lw_last_dodge_key_time", None)
    return getter() if callable(getter) else last_sound_dodge_time(char)


def first_string_seconds(char) -> float:
    """Normals from A1 until A3 lands with A4 queued; shorter when a perfect dodge starts her
    string at A3, timed from the dodge key. Live 2026-12-26 07:57:43 the full time let A4
    start on field and A5 was lost; at 10:00:26 she left before A3 and A4 waited for her."""

    duration = seconds(char, A1_A4)
    if not entered_with_perfect_dodge(char):
        return duration
    left = _dodge_key_time(char) + EVADE_A3_QUEUED - char.now()
    shortened = min(duration, max(COAXIS_NORMAL_ATTACK_INTERVAL, left))
    char.logger.info(
        f"blackbird came in with a perfect dodge: counter -> A3, {shortened:.2f}s of normals "
        f"instead of {duration:.2f}s"
    )
    return shortened


def resolve_a3_queued(char) -> int:
    """Back after the heavy with A3 queued: A4 -> A5 go on, or the string starts at A1."""

    stand_in = a3_stand_in_time(char)
    goes_on = a3_continues(char)
    window = A3_RETURN_WINDOW
    stand_in_text = "unknown" if stand_in is None else f"{stand_in:.2f}s"
    char.logger.info(
        f"blackbird back after the heavy: stand-in {stand_in_text} "
        f"(window {window:.2f}s, ring entry {bool(getattr(char, 'has_intro', False))}); "
        + ("A3 string goes on to A4 -> A5" if goes_on else "string restarts at A1")
    )
    char.a3_left_at = -1.0
    return STAGE_SECOND if goes_on else STAGE_FIRST


def heavy_tail(char) -> tuple[list[tuple[str, float]], int]:
    """Enhanced E -> heavy -> the A3 normal, and the stage after it."""

    char.heavy_tail_running, char.enhanced_skill_key_at = True, None
    return [
        ("skill", 0.0),
        ("wait", seconds(char, SKILL_HEAVY)),
        ("heavy", seconds(char, HEAVY)),
        ("a3_tap", A3_TAP_INTERVAL),
    ], STAGE_A3_QUEUED


class _NormalLog:
    """Per-stint record of the normal inputs, so a stall between clicks shows in the log."""

    def __init__(self, char, label="stint"):
        self.char = char
        self.start = char.now()
        self.count = 0
        self.last = None
        self.max_gap = 0.0
        self.max_call = 0.0
        task = getattr(char, "task", None)
        diag_start = getattr(task, "lw_stint_diag_start", None)
        self.diag = diag_start(char, label) if callable(diag_start) else None

    def capture(self, tag):
        """A diagnostic frame of the stint (switch diag setting), every 0.1s at most."""

        if self.diag is not None:
            self.diag.capture(getattr(self.char.task, "frame", None), tag)

    def hit(self):
        before = self.char.now()
        if self.last is not None:
            self.max_gap = max(self.max_gap, before - self.last)
        self.capture(f"normal{self.count + 1}")
        self.char.normal_attack()
        self.last = self.char.now()
        self.max_call = max(self.max_call, self.last - before)
        self.count += 1

    def report(self, label):
        self.char.logger.info(
            f"blackbird {label}: {self.count} normals in {self.char.now() - self.start:.2f}s, "
            f"max gap {self.max_gap:.2f}s, slowest normal input {self.max_call:.2f}s"
        )


def _run_inputs(
    char, inputs, dodge_at, label="stint", cast_when_lit=True
) -> tuple[bool, int | None]:
    """Send one stint. Returns whether the attack string is intact (False as soon as a sound
    dodge breaks it) and, when the enhanced E lit during plain normals and the heavy tail
    replaced the rest of the stint, the stage after that tail. ``cast_when_lit`` False keeps
    the plain normals going whatever the icon shows.

    Without a cast enhanced E there is no heavy to follow, so the stint ends there.
    """

    normals = _NormalLog(char, label)
    icon = _IconWatch(char)
    tail_stage = None
    heavy_at = skill_at = char.now()
    pending = list(inputs)
    try:
        while pending:
            kind, value = pending.pop(0)
            if kind == "attack":
                deadline = char.now() + value
                while char.now() < deadline:
                    tick = char.now()  # the icon read (a fresh frame) counts in the beat
                    if cast_when_lit and tail_stage is None and _lit_during_normals(char, icon):
                        char.logger.info(
                            f"blackbird enhanced skill lit after {normals.count} normals; "
                            "casting it here"
                        )
                        pending, tail_stage = heavy_tail(char)
                        break
                    normals.hit()
                    sleep_to_beat(char, tick, deadline=deadline)
                    if last_sound_dodge_time(char) != dodge_at:
                        return False, tail_stage
            elif kind == "tap":
                normals.hit()
            elif kind == "a3_heard":
                if tail_stage is None and not _normals_until_a3_heard(
                    char, normals, value, dodge_at, icon if cast_when_lit else None
                ):
                    if last_sound_dodge_time(char) != dodge_at:
                        return False, tail_stage
                    pending, tail_stage = heavy_tail(char)
            elif kind == "a3_tap":
                # Also before a due Q2 (user: 0.1s more for the A3 damage).
                tick = char.now()
                normals.hit()
                sleep_to_beat(char, tick, value)
                if last_sound_dodge_time(char) != dodge_at:
                    return False, tail_stage
                normals.hit()
            elif kind == "skill":
                result = _cast_enhanced_skill(char, dodge_at, normals, icon)
                skill_at = char.now()
                if result == SKILL_DODGED:
                    return False, tail_stage
                if result == SKILL_MISSED:
                    # No E, so no heavy and no A3 normal: the string starts over at A1 (live
                    # 04:16: a missed E left A3_QUEUED and the next return waited 2s again).
                    return True, STAGE_FIRST
                if result == SKILL_STRING_RESTARTED:
                    char.a5_owed_before_q2 = True
                    return True, STAGE_SECOND
            elif kind == "heavy":
                result = _recast_skill_lost_to_parry(char, skill_at, dodge_at, icon)
                if result == SKILL_DODGED:
                    return False, tail_stage
                if result == SKILL_MISSED:
                    return True, STAGE_FIRST
                heavy_at = char.now()
                if value > 0:
                    waits = _heavy_awaited(char, heavy_at, heavy_at + value)
                    dodged, _, _ = run_coaxis_heavy_until_sound_dodge(
                        char, value, dodge_at, waits
                    )
                    if dodged:
                        return False, tail_stage
                # Only reached after a cast enhanced E: one enhanced E -> heavy round.
                char.witch_heavy_rounds = getattr(char, "witch_heavy_rounds", 0) + 1
                char.logger.info(
                    f"blackbird enhanced E -> heavy round {char.witch_heavy_rounds} "
                    f"in this Witch form ({_heavy_heard_text(char, heavy_at)})"
                )
            else:
                char.sleep(value)
                if last_sound_dodge_time(char) != dodge_at:
                    return False, tail_stage
        return True, tail_stage
    finally:
        char.heavy_tail_running, char.enhanced_skill_key_at = False, None
        normals.report(label)


def _a3_heard_later(char) -> float:
    from src.lw.nitsa_blackbird_axis import gap_nitsa

    return A3_HEARD_LATER if gap_nitsa(char) is None else A3_HEARD_LATER_WITH_NITSA


def _normals_until_a3_heard(char, normals, duration, dodge_at, icon) -> bool:
    """Normals from A1 go on until A3 is heard; for ``duration`` when the sound is off.

    False when a sound dodge came or the enhanced E lit (a string that had gone on)."""

    task = getattr(char, "task", None)
    since = normals.start + duration - A3_HEARD_EARLIER
    if entered_with_perfect_dodge(char):
        since = min(since, _dodge_key_time(char) + EVADE_A3_HEARD_FROM)
    heard_at = cue_heard_at(task, BLACKBIRD_A3)
    sound_on = cues_work(task, char.now())
    limit = normals.start + duration + (_a3_heard_later(char) if sound_on else 0.0)
    # At least one normal: without it A4 is not queued when A3 was heard before she could act.
    while (
        not sound_on or heard_at < since or not normals.count
    ) and char.now() < limit - BEAT_TOLERANCE:
        beat = min(limit, char.now() + COAXIS_NORMAL_ATTACK_INTERVAL)
        if icon is not None and _lit_during_normals(char, icon):
            char.logger.info(
                f"blackbird enhanced skill lit after {normals.count} normals; casting it here"
            )
            return False
        normals.hit()
        while (not sound_on or heard_at < since) and char.now() < beat - BEAT_TOLERANCE:
            char.sleep(min(A3_HEARD_POLL, beat - char.now()))
            heard_at = cue_heard_at(task, BLACKBIRD_A3)
        if last_sound_dodge_time(char) != dodge_at:
            return False
    if sound_on:
        heard = f"heard {heard_at - normals.start:.2f}s in" if heard_at >= since else "not heard"
        char.logger.info(f"blackbird A3 {heard}; out at {char.now() - normals.start:.2f}s")
    return True


def _heavy_awaited(char, heavy_at, set_end):
    """Whether the hold has to go on past its set end: the heavy was not heard yet."""

    task = getattr(char, "task", None)

    def waiting() -> bool:
        now = char.now()
        if cue_heard_at(task, BLACKBIRD_HEAVY) >= heavy_at or not cues_work(task, now):
            return False
        frozen_at = max(cue_heard_at(task, PARRY), cue_heard_at(task, BOSS_BREAK))
        if frozen_at >= heavy_at - FREEZE_HEARD_BEFORE:
            return now < set_end + HEAVY_HEARD_LATER_FROZEN
        # Q2 on the spot plays A3 out before it, so an ordinary heavy is not waited for.
        q2_next = getattr(char, "witch_q2_goes_next", None)
        if callable(q2_next) and q2_next():
            return False
        return now < set_end + HEAVY_HEARD_LATER

    return waiting


def _heavy_heard_text(char, heavy_at) -> str:
    held = f"held {char.now() - heavy_at:.2f}s"
    heard_at = cue_heard_at(getattr(char, "task", None), BLACKBIRD_HEAVY)
    if heard_at < heavy_at:
        return f"{held}, heavy not heard"
    return f"{held}, heavy heard {heard_at - heavy_at:.2f}s in"


def _lit_during_normals(char, icon: "_IconWatch") -> bool:
    return not char.lw_skills_disabled_for_test() and icon.lit()


def _skill_icon_ratio(char) -> float:
    next_frame = getattr(getattr(char, "task", None), "next_frame", None)
    if callable(next_frame):
        frame = next_frame()
        watch_boss = getattr(char.task, "lw_boss_break_tick", None)
        if callable(watch_boss):
            watch_boss(frame)
    return float(char.lw_skill_icon_ratio())


def _in_switch_in_flash(char) -> bool:
    entered = getattr(char, "lw_entry_started_at", -1.0)
    return entered > 0 and clock.now() - entered < SWITCH_IN_FLASH_WINDOW


class _IconWatch:
    """The enhanced E icon counts as lit on the first lit read outside the switch-in flash
    window."""

    def __init__(self, char):
        self.char = char
        self.flash_logged = False

    def lit(self) -> bool:
        ratio = _skill_icon_ratio(self.char)
        if ratio < SKILL_LIT_RATIO:
            return False
        if _in_switch_in_flash(self.char):
            if not self.flash_logged:
                self.flash_logged = True
                self.char.logger.info(
                    f"blackbird enhanced skill icon lit {ratio:.3f} in the switch-in flash "
                    "window; ignored"
                )
            return False
        return True


def _cast_enhanced_skill(char, dodge_at, normals: _NormalLog, icon: _IconWatch) -> str:
    """Click normals every 0.1s until A5 lights the enhanced E, then press it once; a still
    dark icon after SKILL_UNLOCK_LIMIT skips the E.

    The heavy follows the press without waiting for a cast confirmation: logs 2026-10-17/18
    had all 81 enhanced E casts confirmed on the first press, and the confirmation took
    0.21-0.54s (mean 0.35s) on top of the E -> heavy gap.

    The skill test mode keeps the normals for the same time without the E.

    An A3 heard while the icon stays dark: the string broke and started over, so she leaves
    with A4 queued instead of playing it to the end on field.
    """

    def outcome(result):
        return result if last_sound_dodge_time(char) == dodge_at else SKILL_DODGED

    skills_disabled = char.lw_skills_disabled_for_test()
    start = char.now()
    attack_after = start
    give_up_at = start + seconds(char, SKILL_UNLOCK_LIMIT)
    ran_out = getattr(char, "witch_form_ran_out", None)
    while skills_disabled or not icon.lit():
        if char.now() >= give_up_at:
            if skills_disabled:
                return SKILL_MISSED
            char.logger.info(
                f"blackbird enhanced skill still locked after {char.now() - start:.2f}s; "
                "skipping it and the heavy"
            )
            return SKILL_MISSED
        if not skills_disabled and callable(ran_out) and ran_out():
            char.logger.info("blackbird witch form ran out; the enhanced skill is gone")
            return SKILL_MISSED
        a3_heard_at = cue_heard_at(getattr(char, "task", None), BLACKBIRD_A3)
        if not skills_disabled and a3_heard_at >= start + RESTARTED_A3_AFTER:
            char.logger.info(
                f"blackbird string had broken: A3 heard {a3_heard_at - start:.2f}s in with the "
                "enhanced skill dark; leaving with A4 queued"
            )
            return outcome(SKILL_STRING_RESTARTED)
        if char.now() >= attack_after - BEAT_TOLERANCE:
            attack_after = char.now() + COAXIS_NORMAL_ATTACK_INTERVAL  # from this one's start
            normals.hit()
        # Poll the icon in between without pushing the next normal past its beat.
        char.sleep(max(0.0, min(SKILL_POLL_INTERVAL, attack_after - char.now())))
        if last_sound_dodge_time(char) != dodge_at:
            return SKILL_DODGED
    char.logger.info(
        f"blackbird enhanced skill lit after {char.now() - start:.2f}s "
        f"(icon {_skill_icon_ratio(char):.3f}); casting"
    )
    normals.capture("enhanced_e")
    char.enhanced_skill_key_at = char.now()
    char.send_skill_key(down_time=0.05, action_name="blackbird_enhanced_skill")
    return outcome(SKILL_CAST)


def _recast_skill_lost_to_parry(char, pressed_at, dodge_at, icon: _IconWatch) -> str:
    """After a parry around the press: press the enhanced E again while its icon stays lit."""

    task = getattr(char, "task", None)
    parried_at = cue_heard_at(task, PARRY)
    if parried_at <= 0 or parried_at < pressed_at - PARRY_HEARD_BEFORE_SKILL:
        return SKILL_CAST
    presses = 1
    last_press = pressed_at
    dark_since = None
    while char.now() - pressed_at < SKILL_RECAST_LIMIT:
        now = char.now()
        if not icon.lit():
            dark_since = now if dark_since is None else dark_since
            if now - dark_since >= SKILL_CAST_DARK - BEAT_TOLERANCE:
                if presses > 1:
                    char.logger.info(
                        f"blackbird enhanced E was lost to a parry; out "
                        f"{last_press - pressed_at:.2f}s later on press {presses}"
                    )
                char.sleep(max(0.0, last_press + seconds(char, SKILL_HEAVY) - char.now()))
                return SKILL_CAST if last_sound_dodge_time(char) == dodge_at else SKILL_DODGED
        else:
            dark_since = None
            wait = SKILL_RECAST_AFTER if presses == 1 else SKILL_RECAST_INTERVAL
            if now - last_press >= wait - BEAT_TOLERANCE:
                char.send_skill_key(down_time=0.05, action_name="blackbird_enhanced_skill")
                last_press = char.enhanced_skill_key_at = char.now()
                presses += 1
        char.sleep(SKILL_POLL_INTERVAL)
        if last_sound_dodge_time(char) != dodge_at:
            return SKILL_DODGED
    char.logger.info(f"blackbird enhanced E lost to a parry; still lit after {presses} presses")
    return SKILL_MISSED


@overlap_stint_scope
def plain_overlap_stint(char) -> None:
    """User 2026-10-18: while the game refuses Requiem after her real skill and nobody has
    resources, Zankou leads the overlap; outside the Witch form Blackbird stands in with
    normals, then hands back."""

    inputs = [("attack", PLAIN_OVERLAP_NORMALS)]
    _run_inputs(char, inputs, last_sound_dodge_time(char), label="plain overlap stint")
    finish_axis_turn(char, reason="blackbird plain overlap while Requiem is refused")


def _log_queued_a4(char, entered_at: float) -> None:
    """Whether the queued A4 played out off field (the overlap) or waited for her return."""

    heard_at = cue_heard_at(getattr(char, "task", None), BLACKBIRD_A4)
    since_entry = heard_at - entered_at
    if since_entry < -A4_OFF_FIELD_WITHIN:
        text = "not heard"
    elif since_entry <= A4_CUE_DELAY:
        text = f"played off field ({since_entry:+.2f}s from her return)"
    else:
        text = f"only came on her return ({since_entry:+.2f}s)"
    char.logger.info(f"blackbird queued A4 {text}")


@overlap_stint_scope
def perform_blackbird_axis(char, context):
    """Run the next Witch-form stint and yield; outside the Witch form just yield."""

    if not coordinated_axis_partners(char, context):
        return False
    stage = char.witch_axis_stage
    if stage is None:
        locked = getattr(char, "requiem_return_locked", None)
        if callable(locked) and locked():
            plain_overlap_stint(char)
            return True
        finish_axis_turn(char, reason="blackbird overlap waits for the witch form")
        return True
    char.a5_owed_before_q2 = False
    inputs, next_stage = stage_inputs(char, stage)
    label = f"witch stage {stage}"
    if inputs:
        label = f"{label}, enhanced skill icon {_skill_icon_ratio(char):.3f} at entry"
    entered_at, a4_was_queued = clock.now(), stage == STAGE_SECOND
    intact, tail_stage = _run_inputs(char, inputs, last_sound_dodge_time(char), label=label)
    mark_stint_end(char)
    if a4_was_queued:
        _log_queued_a4(char, entered_at)
    if not intact:
        # The dodge broke the attack string; the next stint starts it over.
        char.witch_axis_stage = STAGE_FIRST
        return False
    char.witch_axis_stage = next_stage if tail_stage is None else tail_stage
    if context is not None and a5_stint_pending(char):
        reserve_team_ultimates(char, context)
    elif context is not None and getattr(char, "dark_star_after_heavy", False):
        # The Q1 that opened the round left A4 queued; Dark Star waited for this heavy.
        open_dark_star = getattr(char, "open_dark_star_with_requiem", None)
        if not char.is_cycle_full():
            # User 2026-11-17: a ring not full plays on. The Dark Star route holds her for its
            # 3s, a wait meant for the ring an E fills: after the heavy it stood her on field
            # 3s for nothing (live 11-13 23:43, 11-17 01:32). Dropped as the expired route
            # dropped it; kept, OPEN_WAIT would hold the ultimates up to the Dark Star wait cap.
            # A full ring on field later still opens Dark Star (SetupStep.OPEN).
            char.logger.info("dark star after the heavy dropped: her ring is not full")
            char.dark_star_after_heavy = False
        elif callable(open_dark_star) and open_dark_star(context):
            char.dark_star_after_heavy = False  # kept while Requiem is still refused
    finish_axis_turn(char, reason=f"blackbird witch stage {stage} queued")
    return True
