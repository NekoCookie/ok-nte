# [lw] BaseCombatTask 的用户扩展: 技能CD锚定/OCR就绪判定、队伍变更检测、
# 队伍快照/弱识别重试等。
# 接线: class BaseCombatTask(CombatExtMixin, CombatCheck)。
import time
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from statistics import median
from typing import TYPE_CHECKING

import cv2
import numpy as np
from ok import Logger, TaskDisabledException, safe_get

from src import text_white_color
from src.char.BaseChar import BaseChar, Element
from src.char.custom.CustomCharManager import CustomCharManager
from src.lw import current_char_number, field_element
from src.lw.boss_break import BossBreakMixin
from src.lw.early_heavy import EarlyHeavyMixin
from src.lw.game_clock import GameClock
from src.lw.long_press_diag import LongPressDiagMixin
from src.lw.pre_combat_zankou import PreCombatZankouMixin
from src.lw.task_preempt import trigger_yield_reason
from src.lw.team_roster import (
    TeamIdentitySnapshot,
    TeamReloadRequested,
    TeamRosterChange,
    TeamRosterMonitor,
)
from src.sound_trigger.SoundCombatContext import SoundCombatContext
from src.utils import game_filters as gf
from src.utils import clock
from src.utils.current_char_detector import normalize_char_count

if TYPE_CHECKING:
    from src.combat.BaseCombatTask import BaseCombatTask

    _TaskProxy = BaseCombatTask
else:

    class _TaskProxy:
        pass


logger = Logger.get_logger(__name__)


def _portrait_unreliable(char) -> bool:
    """A character state that redraws the team portrait (e.g. Blackbird's Witch form)."""

    if getattr(char, "lw_portrait_seen_redrawn", False) is True:
        return True
    check = getattr(char, "lw_portrait_unreliable", None)
    return callable(check) and check() is True


def _blackbird_string_goes_on(switch_to) -> bool:
    """Blackbird, whose A4 is queued or whose A3 string still goes, or back from Nitsa's gap."""

    from src.lw import blackbird_coaxis

    return (
        blackbird_coaxis.a5_stint_pending(switch_to)
        or blackbird_coaxis.a3_continues(switch_to)
        or isinstance(getattr(switch_to, "gap_leaves_after", None), float)
    )


def _state_redraws_portrait(char) -> bool:
    """The character's current state (e.g. Blackbird's Witch form) redraws its portrait."""

    check = getattr(char, "lw_portrait_unreliable", None)
    return char is not None and callable(check) and check() is True


def _diag_switch_side(char) -> bool:
    """Switches the diagnostic shots cover: Blackbird's, also outside her Witch form (user
    2026-10-18: the stalls after her Q2 had no shots)."""

    from src.lw.blackbird_sub_dps import BlackbirdSubDps

    return _state_redraws_portrait(char) or isinstance(char, BlackbirdSubDps)


class CombatExtMixin(
    PreCombatZankouMixin, EarlyHeavyMixin, BossBreakMixin, LongPressDiagMixin, _TaskProxy
):
    # 999 的队员编号相对模板右移 21~33px (2560 宽), 不同场景不能共用固定偏移。
    LW_CHAR_TEXT_VARIANCE = 0.016

    # 锚定技能/大招 CD 时, 若 OCR 读不到数字且图标不亮(无旧锚点)的保守占位:
    # 当成仍在冷却, 宁可多冷却也不误判可用(避免空切)。
    UNKNOWN_CD_SECONDS = 20.0
    ULTIMATE_NUMBER_GONE = 0.6
    PORTRAIT_REMEMBERED = 1.5  # seen right before she came in
    PORTRAIT_EMPTY = 0.3
    SKILL_CAST_READY_GRACE = 2.0  # 放完技能后 N 秒内, "图标就绪"必为坏帧, 不许冲掉刚锚的CD(过渡态撑不到2s)
    # 技能"连续没数字才判就绪"的平时去抖窗。OCR 数字识别可靠: 在CD时几乎每帧都有数字, 只偶发漏帧;
    # 真就绪才会持续没数字。故没读到数字时, 连续没数字 < 此值当偶发坏帧(保留锚点倒数), >= 才判就绪。
    # 放招后那段(grace 内)数字滞后更久, 用 SKILL_CAST_READY_GRACE 这个更长的窗口顶, 防滞后被误判就绪→空切。
    READY_NO_NUMBER_DEBOUNCE = 0.5
    # 技能就绪模板匹配阈值: OCR 读不到数字时, 拿当前技能图标和该角色"就绪模板"带遮罩匹配,
    # 置信度 >= 此值判就绪(锚 0)。实测就绪 0.95~1.00 / CD 0.07~0.22, 0.7 两边大余量。
    SKILL_READY_TEMPLATE_THRESHOLD = 0.7
    # CD 诊断开关: 平时 False(不影响实战); 想观察"切早/切晚/空切"或采技能样本时翻成 True。
    # 开启后会打 cd-truth 切上场对照日志, 并把技能图标存到 logs/box_debug(含同步磁盘写)。
    SKILL_CD_DIAG = False
    # 纯文字诊断(无截图): 记录大招冻结扣除, 以及切上场时"下场推算 vs 在场实读"对照,
    # 用来测量冻结扣时偏差。测完关掉。
    SKILL_CD_TRUTH_DIAG = True

    LOAD_CHARS_WEAK_RETRY = 2
    LOAD_CHARS_WEAK_RETRY_INTERVAL = 0.25
    # 需覆盖开战入场动画(~1.5s), 期间队伍栏头像识别不全会得到无效快照
    LOAD_CHARS_SNAPSHOT_RETRY_WINDOW = 2.5
    # A lone unrecognized portrait may be a team bar still filling in, so look again
    # briefly; a real one-person team with no config waited the full 2.5s every fight.
    WEAK_SINGLE_RESNAP_WINDOW = 0.5
    LOAD_CHARS_SNAPSHOT_RETRY_INTERVAL = 0.08
    INITIAL_ROSTER_PORTRAIT_THRESHOLD = 0.8
    TEAM_SHRINK_RETAINED_SLOT_THRESHOLD = 0.7
    COMBAT_START_RESOURCE_SETTLE_TIMEOUT = 0.6
    COMBAT_START_RESOURCE_SETTLE_INTERVAL = 0.08
    COMBAT_START_RESOURCE_STABLE_FRAMES = 2
    TEAM_CHANGE_CHECK_INTERVAL = 0.3
    TEAM_CHANGE_CONFIRM_INTERVAL = 0.8
    TEAM_SIGNATURE_CHECK_INTERVAL = 1.0
    TEAM_SIGNATURE_CANDIDATE_CHECK_INTERVAL = 0.5
    TEAM_SIGNATURE_CONFIRM_INTERVAL = 0.5
    TEAM_SIGNATURE_MATCH_THRESHOLD = 0.6
    # 队伍变更检测 opt-in: TeamReloadRequested 只应发给能消费它的循环(lw_combat_run)。
    # combat_once 等脚本化副本战斗(AnomalyTask/DSDFarmTask)队伍不可能中途变更,
    # 检测在那里只会产生误报, 且信号无人接会炸穿任务链(2026-07-21 日常任务事故)。
    # 类级默认 False, 兼容免 __init__ 构造的测试实例。
    _team_reload_enabled = False

    def __init__(self, *args, **kwargs):
        self._lw_team_shift = 0
        super().__init__(*args, **kwargs)
        # 用户字段集中在这里初始化(MRO 上游类的 super().__init__ 会路过本方法),
        # 上游 __init__ 里不留任何用户行。
        self._last_team_change_check = 0.0
        self._last_team_signature_check = 0.0
        self._team_roster_monitor = TeamRosterMonitor()
        self._team_change_checking = False
        self._last_restart_dialog_check = 0.0
        self._restart_dialog_checking = False
        self._last_team_recheck = 0.0  # AutoCombatTask 的队伍重载节流
        self._team_reload_enabled = False
        self._lw_sound_dodge_status = "等待触发"

    def _update_char_ui_offset(self):
        slots = super()._update_char_ui_offset()
        offsets = [
            match.x - self._get_char_text_box(i).x
            for i, match in enumerate(slots)
            if match is not None
        ]
        self._lw_team_shift = 0
        if len(offsets) >= 2:
            dx = round(median(offsets))
            agreeing = sum(abs(value - dx) <= self.width * 0.002 for value in offsets)
            if dx > self.width * 0.005 and agreeing > len(offsets) / 2:
                # 抵消上游默认左移, 头像、元素、前台标记和大招图标一起移动。
                self._lw_team_shift = dx + round(9 * self.width / 2560)
                self._char_ui_offset = True
        return slots

    def _shift_char_ui_box(self, box, expend=False):
        shifted = super()._shift_char_ui_box(box, expend=expend)
        if self._lw_team_shift:
            return shifted.copy(x_offset=self._lw_team_shift)
        return shifted

    def _detect_current_char_once(self, frame=None, char_count=None):
        """Two slots with an on-field ring: the element icon by the level number decides, and
        the faded slot number in the whole team when that leaves more than one."""

        frame = self.frame if frame is None else frame
        detection = super()._detect_current_char_once(frame=frame, char_count=char_count)
        count = normalize_char_count(char_count)
        slots = current_char_number.rival_slots(detection.active_scores, count)
        if frame is None or len(slots) < 2:
            return detection
        chars = getattr(self, "chars", None) or ()
        same_element, element = self._lw_slots_of_field_element(frame, chars, slots)
        if len(same_element) == 1:
            index = same_element[0]
        else:
            index = current_char_number.faded_slot(
                range(count), lambda slot: self._lw_slot_number_contrast(frame, slot)
            )
        if index is None or (detection.accepted and index == detection.index):
            return detection
        self.run_with_interval(
            lambda: logger.info(
                f"on-field ring on slots {[slot + 1 for slot in slots]} "
                f"{[round(float(detection.active_scores[slot]), 3) for slot in slots]}; "
                f"slot {index + 1} is on field "
                f"({f'{element} icon' if len(same_element) == 1 else 'faded number'})"
            ),
            0.5,
            action_name="lw_current_char_second_ring",
        )
        score = max(0.0, self._CURRENT_CHAR.accept_score - detection.active_scores[index])
        return replace(
            detection,
            index=index,
            score=score,
            scores=self._build_current_char_scores(index, score, accepted=True),
            accepted=True,
            strong=True,
            reason="field_element" if len(same_element) == 1 else "faded_number",
        )

    def _lw_slots_of_field_element(self, frame, chars, slots):
        """``slots`` whose character has the element of the on-field icon, and that element."""

        elements = {char.index: char.element for char in chars if char is not None}
        if not all(elements.get(slot, Element.DEFAULT) is not Element.DEFAULT for slot in slots):
            return [], None
        x, y, width, height = field_element.ICON_AREA
        area = self.box_of_screen_scaled(
            2560, 1440, x, y, width_original=width, height_original=height
        ).crop_frame(frame)
        element = field_element.read_field_element(area, frame.shape[0])
        return [slot for slot in slots if elements[slot] == element], element

    def _lw_check_field_index(self, chars, index: int, frame=None) -> int:
        """``index`` unless the on-field icon shows another element than that character's."""

        try:
            return self._lw_field_index_by_icon(chars, index, frame)
        except TaskDisabledException:
            raise
        except Exception as error:  # a second look must not stop the team from loading
            logger.debug(f"on-field icon check failed: {error}")
            return index

    def _lw_field_index_by_icon(self, chars, index: int, frame=None) -> int:
        frame = self.frame if frame is None else frame
        if not isinstance(frame, np.ndarray) or not 0 <= index < len(chars):
            return index
        slots = [char.index for char in chars if char is not None]
        same_element, element = self._lw_slots_of_field_element(frame, chars, slots)
        if not same_element or index in same_element:
            return index
        scores = self._detect_current_char_once(frame=frame, char_count=len(chars)).active_scores
        found = max(same_element, key=lambda slot: scores[slot])
        self.log_info(
            f"slot {index + 1} read as on field, but the on-field icon is {element}: "
            f"slot {found + 1} is on field"
        )
        return found

    def lw_confirm_field_char(self, current_char):
        """Read again who is on field before the opening acts on it; returns that character."""

        try:
            self.next_frame()
            read = self.get_current_char_index(char_count=self.team_size)
            index = self._lw_check_field_index(
                self.chars, read if read >= 0 else current_char.index
            )
        except TaskDisabledException:
            raise
        except Exception as error:  # a second look must not stop the fight
            logger.info(f"opening field char check failed: {error}")
            return current_char
        found = safe_get(self.chars, index)
        if found is None or found is current_char:
            return current_char
        self.log_info(f"opening: {found} is on field, not {current_char}")
        self._lw_mark_current_char(found)
        return found

    def _lw_slot_number_contrast(self, frame, index):
        box = self._get_char_text_box(index)
        # The number moves sideways between scenes (999: 21-33px right on 2560).
        side = round(self.width * self.LW_CHAR_TEXT_VARIANCE)
        margin = round(self.height * 0.005)
        search = box.copy(
            x_offset=-side,
            y_offset=-margin,
            width_offset=2 * side,
            height_offset=2 * margin,
        ).crop_frame(frame)
        template = self.get_feature_by_name(f"char_{index + 1}_text").mat
        return current_char_number.number_contrast(search, template)

    def lw_add_freeze_duration(self, start, duration=-1.0, freeze_time=0.1, cause=""):
        """Record LW diagnostic context without changing the RU freeze tuple contract."""

        if duration < 0:
            duration = clock.now() - start
        self.add_freeze_duration(start, duration, freeze_time)
        if not (start > 0 and duration > freeze_time):
            return

        causes = getattr(self, "_lw_freeze_causes", None)
        if causes is None:
            causes = {}
            self._lw_freeze_causes = causes
        causes[start] = cause
        retention_start = clock.now() - self.FREEZE_DURATION_RETENTION_SECONDS
        for recorded_start in tuple(causes):
            if recorded_start <= retention_start:
                causes.pop(recorded_start, None)

        if self.SKILL_CD_DIAG or self.SKILL_CD_TRUTH_DIAG:
            deduct = 0 if freeze_time == -100 else duration
            self.log_info(
                f"freeze record: cause={cause or '?'} duration={duration:.2f}s "
                f"deduct={deduct:.2f}s{' (intro not deducted)' if freeze_time == -100 else ''}"
            )

    def lw_game_clock(self) -> GameClock:
        game_clock = self.__dict__.get("_lw_game_clock")
        if game_clock is None:
            game_clock = self._lw_game_clock = GameClock()
        return game_clock

    def lw_game_seconds_since(self, start) -> float:
        """For cooldowns and buffs; what paces input stays on RU's measured freezes."""

        return self.lw_game_clock().since(start)

    def lw_get_cd(self, box_name, char_index, cds):
        """Apply LW unknown-CD and diagnostic rules to the current RU CD snapshot."""

        if box_name not in cds:
            return self.UNKNOWN_CD_SECONDS
        anchor_time = cds.get(f"{box_name}_time", cds.get("time"))
        result = cds[box_name] - self.lw_game_seconds_since(anchor_time)
        if self.SKILL_CD_DIAG:
            self._log_cd_estimate(box_name, char_index, cds, result)
        return result

    @contextmanager
    def team_reload_watch(self):
        """在作用域内开启战斗中队伍变更检测(TeamReloadRequested 信号)。

        仅应由能捕获并处理该信号的战斗循环开启(目前只有 lw_combat_run)。
        进入时清掉上一场残留的候选观测, 退出时无论如何复位开关,
        避免泄漏到后续 combat_once 战斗。
        """
        self._roster_monitor().reset()
        self._team_reload_enabled = True
        try:
            yield
        finally:
            self._team_reload_enabled = False

    def _roster_monitor(self) -> TeamRosterMonitor:
        """兼容免 __init__ 构造的测试/旧任务实例，并集中持有队伍防抖状态。"""

        monitor = getattr(self, "_team_roster_monitor", None)
        if monitor is None:
            monitor = TeamRosterMonitor()
            self._team_roster_monitor = monitor
        return monitor

    def lw_wait_ultimate_combat_settle(self, char: "BaseChar") -> bool:
        """大招前等待 RU 战斗检测状态机稳定；超时策略留在 LW，但不重复重锁目标。"""

        if not self.combat_detect_uncertain or self.lw_overlap_stint_active():
            return True  # 合轴里的大招(黑羽 Q1)不等: 检测在这段里暂停, 状态不会推进

        timeout = char.ULTIMATE_COMBAT_SETTLE_TIMEOUT
        self.log_info("click_ultimate blocked by combat_detect_uncertain")
        start = clock.now()
        while self.combat_detect_uncertain:
            if clock.now() - start >= timeout:
                return self._lw_allow_ultimate_after_settle_timeout(char, timeout)

            self.next_frame()
            # 由 RU CombatCheck 推进 UNCERTAIN -> VERIFY_TARGET/恢复流程；LW 不再自行
            # combat_detect + 中键 + 清缓存，避免两套 retarget 状态互相覆盖。
            self.check_combat()
            char.fill_idle_attack()
            self.sleep(0.1)
        return True

    def _lw_allow_ultimate_after_settle_timeout(
        self,
        char: "BaseChar",
        timeout: float,
    ) -> bool:
        if self.get_current_char(raise_exception=False) is not char:
            self.log_info("click_ultimate skipped because current char changed during settle")
            return False
        if not self.is_in_team():
            return self.in_animation
        if not char.ultimate_available():
            self.log_info("click_ultimate skipped because ultimate is no longer available")
            return False

        self.log_info(f"click_ultimate forced after combat_detect_settle timeout {timeout}s")
        return True

    def lw_settle_combat_start_resources(self):
        """开场首动作前等待增益辅助头像资源状态稳定，不参与战斗中的普通调度。"""

        from src.lw.combat_templates import BuffSupport

        if any(
            char is not None
            and not getattr(char, "is_dead", False)
            and char.describe_role().combat_start_priority > 0
            for char in self.chars
        ):
            return
        supports = [
            char
            for char in self.chars
            if isinstance(char, BuffSupport) and not char.is_current_char
        ]
        if not supports:
            return

        deadline = clock.now() + self.COMBAT_START_RESOURCE_SETTLE_TIMEOUT
        previous = None
        stable_frames = 0
        while clock.now() < deadline:
            states = tuple(char.combat_start_resource_observation() for char in supports)
            if all(state is not None for state in states):
                stable_frames = stable_frames + 1 if states == previous else 1
                if stable_frames >= self.COMBAT_START_RESOURCE_STABLE_FRAMES:
                    self.log_info(f"combat start support resources settled: {states}")
                    return
            else:
                stable_frames = 0
            previous = states
            self.next_frame()
            self.sleep(self.COMBAT_START_RESOURCE_SETTLE_INTERVAL)

        self.log_info("combat start support resources settle timeout, keep conservative state")

    def lw_note_element_reaction(self, char_a, char_b):
        """Tell both characters of a recorded ring reaction who their partner was."""

        for char, other in ((char_a, char_b), (char_b, char_a)):
            hook = getattr(char, "lw_on_element_reaction", None)
            if callable(hook):
                hook(other)

    def lw_reaction_target_allowed(self, char) -> bool:
        """A teammate that refuses switch-in is never picked as the ring reaction target."""

        can_switch_in = getattr(char, "lw_can_switch_in", None)
        if not callable(can_switch_in):
            return True
        try:
            return bool(can_switch_in())
        except (AttributeError, RuntimeError, TypeError):
            return True

    def lw_prepare_combat_start(self):
        """Apply LW-only state cleanup and support observation before the RU first switch."""

        self.in_animation = False
        self._lw_sound_dodge_status = "等待触发"
        self.info_set("闪避情况", self._lw_sound_dodge_status)
        self.lw_settle_combat_start_resources()
        if not self.combat_session.switch_enabled:
            return False
        from src.lw.requiem_zankou_axis import run_zankou_opening_gold_skill

        return run_zankou_opening_gold_skill(self)

    def lw_combat_start_normal(self) -> None:
        """RU's first normal of a fight, left out when E or Q can go at once.

        Live 2027-01-01, Haniel first, 4 openings each: after that normal the first E press was
        lost 3 times out of 4, without it once; she left 0.5s earlier on average.
        """

        char = self.get_current_char(raise_exception=False)
        if char is not None and (char.skill_available() or char.ultimate_available()):
            return
        self.click(after_sleep=0.25)

    RESTART_DIALOG_CHECK_INTERVAL = 0.5
    # Buttons row of the "确认退出 / 是否退出异象空间?" dialog (2000x1125 shot: y 0.65).
    RESTART_DIALOG_BOX = (0.30, 0.60, 0.70, 0.70)
    RESTART_DIALOG_TEXTS = ("重新挑战", "退出挑战")
    # Banner shown when a dungeon fight is won; measured on 2560x1440 (2026-11 build).
    CHALLENGE_SUCCESS_BOX = (0.38, 0.17, 0.62, 0.28)
    CHALLENGE_SUCCESS_TEXT = "挑战成功"

    def _requiem_config_value(self, attr: str, default=None):
        get_task_by_class = getattr(self, "get_task_by_class", None)
        if not callable(get_task_by_class):
            return default

        from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask

        try:
            config_task = get_task_by_class(RequiemCombatConfigTask)
        except (LookupError, RuntimeError, TypeError):
            return default
        config = getattr(config_task, "config", None)
        key = getattr(config_task, attr, "")
        return config.get(key, default) if key and hasattr(config, "get") else default

    def lw_auto_combat_config(self, attr: str):
        """Auto Combat's config and the key of one of its settings, for the other fights."""

        from src.tasks.trigger.AutoCombatTask import AutoCombatTask

        task = self.get_task_by_class(AutoCombatTask)
        return getattr(task, "config", None), getattr(AutoCombatTask, attr, "")

    def lw_check_restart_dialog(self) -> None:
        """End the combat once the restart/quit dialog shows, every 0.5s when enabled.

        Also called where RU waits without a combat check (the switch loop off the team
        screen, the end-of-combat retarget): the dialog hides the team bar, so those were
        where it waited out their own 3-5s timeouts instead (live 2026-10-19). Every combat
        check passes here, so the boss' bars are followed on its frame too."""

        nullable_frame = getattr(getattr(self, "executor", None), "nullable_frame", None)
        if self._in_combat and callable(nullable_frame):
            self.lw_boss_break_tick(nullable_frame())
        if self.lw_restart_dialog_seen():
            self.raise_not_in_combat("restart dialog seen; this combat ends here")

    def lw_restart_dialog_seen(self) -> bool:
        if not self._in_combat or self._restart_dialog_checking:
            return False
        now = clock.now()
        if now - self._last_restart_dialog_check < self.RESTART_DIALOG_CHECK_INTERVAL:
            return False
        self._last_restart_dialog_check = now
        if self._requiem_config_value("CONF_RESTART_DIALOG_ENDS_COMBAT", False) is not True:
            return False
        self._restart_dialog_checking = True
        try:
            with self.skip_sleep_checks() as skip:
                skip.all = True
                texts = self.ocr(*self.RESTART_DIALOG_BOX) or []
        finally:
            self._restart_dialog_checking = False
        names = "".join(str(getattr(text, "name", "")) for text in texts)
        if not all(label in names for label in self.RESTART_DIALOG_TEXTS):
            return False
        # The window shows a task's info only while it runs, and the next combat's logs
        # replace the "Log" line before it shows again: keep the end in its own line.
        self.log_info("检测到重新挑战弹窗, 结束本场战斗")
        self.info_set("重新挑战弹窗", f"{time.strftime('%H:%M:%S')} 结束了上一场战斗")
        return True

    # ---------- 切人确认 ----------

    def lw_switch_begin(self, current_char, switch_to):
        """Per-switch state: ring state for the early marker read, and the diagnostics."""

        # A full ring lights the ring target's portrait in the marker's colours (RU waits
        # 0.45s before reading the marker, likely for this); without it the marker is read
        # every frame from the key on.
        self._lw_switch_ring_full = bool(self.is_cycle_full())
        self._lw_switch_source = current_char
        self._lw_switch_in_progress = False
        switch_in_started = getattr(switch_to, "lw_switch_in_started", None)
        if callable(switch_in_started):
            switch_in_started()
        self.lw_long_press_switch_begin(current_char, switch_to)
        self.lw_early_heavy_arm(current_char, switch_to)
        return self.lw_switch_diag_start(current_char, switch_to)

    # Diagnostic logs 2026-10-17/18: a frame whose health bar changed one frame before the
    # marker moved had the target slot score up (>= 0.06) or the source slot down (< 0.2);
    # the 4 bars that changed 0.7-1.75s before the switch kept them at 0.002 and 0.24-0.29.
    SWITCH_MOVING_TARGET_SCORE = 0.06
    SWITCH_MOVING_SOURCE_SCORE = 0.2

    def _switch_marker_moving(self, detection, switch_to) -> bool:
        scores = detection.active_scores
        target = scores[switch_to.index] if 0 <= switch_to.index < len(scores) else 0.0
        source = scores[detection.index] if 0 <= detection.index < len(scores) else 1.0
        return (
            target >= self.SWITCH_MOVING_TARGET_SCORE
            or source < self.SWITCH_MOVING_SOURCE_SCORE
        )

    def lw_switch_marker_early(self, key_sent_at, now) -> bool:
        return (
            key_sent_at > 0
            and now - key_sent_at >= 0.04
            and getattr(self, "_lw_switch_ring_full", True) is False
        )

    # A full ring lights a teammate's portrait but does not put out the marker of the character
    # on field. Diagnostic logs 2026-12-26 (two-character team, ring always full): with the
    # target slot up and the source slot dark the switch had landed in all 114 switches, a
    # median 0.15s before RU's delayed read.
    SWITCH_LANDED_TARGET_SCORE = 0.1
    SWITCH_LANDED_SOURCE_SCORE = 0.05

    def lw_switch_marker_moved(self, switch_to, frame, key_sent_at, now) -> bool:
        """With a full ring: the switch shows on the target portrait, on the source portrait and
        on the element icon by the level number, so RU's marker delay is not needed."""

        source = getattr(self, "_lw_switch_source", None)
        if source is None or frame is None or key_sent_at <= 0 or now - key_sent_at < 0.04:
            return False
        if source.element == switch_to.element:
            return False  # the icon cannot tell them apart
        detection = self._detect_current_char_once(frame=frame, char_count=self.team_size)
        scores = detection.active_scores
        if not (detection.accepted and detection.index == switch_to.index):
            return False
        if not (0 <= source.index < len(scores) and switch_to.index < len(scores)):
            return False
        if (
            scores[switch_to.index] < self.SWITCH_LANDED_TARGET_SCORE
            or scores[source.index] >= self.SWITCH_LANDED_SOURCE_SCORE
        ):
            return False
        matching, _element = self._lw_slots_of_field_element(
            frame, self.chars, [source.index, switch_to.index]
        )
        return matching == [switch_to.index]

    def lw_switch_health_change_contradicted(self, switch_to, frame) -> bool:
        """The marker still firmly on another slot: the health bar change is not the switch.

        Live diagnostic shots (03:24): after Blackbird's Q1 the game had not taken the switch
        to Zankou (her slot kept the marker, 0.25 against 0.002), but a white model behind
        the full health bar changed the bar match; the program believed the switch, stopped
        pressing the key and sent Zankou's inputs to her.
        """

        detection = self._detect_current_char_once(frame=frame, char_count=self.team_size)
        if not detection.accepted or detection.index == switch_to.index:
            return False
        if self._switch_marker_moving(detection, switch_to):
            self._lw_switch_in_progress = True  # the switch shows ahead of the marker
        self.run_with_interval(
            lambda: logger.info(
                f"switch health change ignored: marker still on slot {detection.index + 1}, "
                f"target slot {switch_to.index + 1}"
            ),
            0.5,
            action_name="lw_switch_health_change_contradicted",
        )
        return True

    # ---------- 切人诊断截图 ----------

    def lw_switch_diag_start(self, current_char, switch_to):
        """A diagnostic recorder for a switch out of or into Blackbird's Witch form."""

        self._lw_switch_diag_tail_owner = None
        if self._requiem_config_value("CONF_SWITCH_DIAG", False) is not True:
            return None
        if not any(_diag_switch_side(char) for char in (current_char, switch_to)):
            return None
        from src.lw import blackbird_coaxis
        from src.lw.switch_diag import A3_TAIL_SECONDS, TAIL_SECONDS, SwitchDiag

        slots = ", ".join(
            f"{index + 1}={type(char).__name__}" for index, char in enumerate(self.chars or ())
        )
        logger.info(f"switch diag start, slots: {slots}")
        # Leaving with the heavy's A3 queued: a longer tail shows it play out off field.
        stage = getattr(current_char, "witch_axis_stage", None)
        a3_left = stage == blackbird_coaxis.STAGE_A3_QUEUED
        return SwitchDiag(
            current_char,
            switch_to,
            tail_seconds=A3_TAIL_SECONDS if a3_left else TAIL_SECONDS,
        )

    @staticmethod
    def lw_switch_diag_wait(diag, frame) -> None:
        if diag is not None:
            diag.waiting(frame)

    def lw_switch_diag_detected(self, diag, frame, reason) -> None:
        self.lw_long_press_switch_detected(reason)
        if diag is not None:
            diag.detected(frame, reason)
            self._lw_switch_diag_tail_owner = diag

    def lw_switch_diag_tail(self) -> None:
        diag = getattr(self, "_lw_switch_diag_tail_owner", None)
        if diag is not None and not diag.tail(self.frame):
            self._lw_switch_diag_tail_owner = None

    def lw_stint_diag_start(self, char, label):
        """A diagnostic recorder for one on-field stint of Blackbird's Witch form."""

        if self._requiem_config_value("CONF_SWITCH_DIAG", False) is not True:
            return None
        from src.lw.switch_diag import StintDiag

        return StintDiag(char, label)

    def lw_early_entry_ability_input_enabled(self) -> bool:
        """Return whether the Requiem coaxis entry Q/E path is explicitly enabled."""

        get_task_by_class = getattr(self, "get_task_by_class", None)
        if not callable(get_task_by_class):
            return False

        from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask

        try:
            config_task = get_task_by_class(RequiemCombatConfigTask)
        except (LookupError, RuntimeError, TypeError):
            return False
        config = getattr(config_task, "config", None)
        key = getattr(config_task, "CONF_COAXIS_EARLY_ENTRY_ABILITY_INPUT", "")
        return bool(key and hasattr(config, "get") and config.get(key, False))

    def lw_switch_target_entered_during_revive_prompt(self, current_char, switch_to, frame) -> bool:
        """Confirm the target entered before attributing a revive prompt to it."""

        if current_char is None or switch_to is None or current_char is switch_to:
            return False
        try:
            revive_visible = self.find_confirm(
                self.box_of_screen(0.655, 0.694, 0.709, 0.787, hcenter=True)
            )
            target_is_active = self.is_char_at_index(
                switch_to.index,
                frame=frame,
                char_count=self.team_size,
            )
        except (AttributeError, RuntimeError, TypeError):
            return False
        if not revive_visible or not target_is_active:
            return False

        current_char.mark_dead("revive prompt after switch target became active")
        self.ensure_main(in_world=False)
        return True

    # ---------- 闪避/放招诊断 ----------

    def last_dodge_time(self):
        """最近一次闪避(我方主动触发)的时刻; 没有则 0。供战斗循环判断"刚是否闪避了"。"""
        return SoundCombatContext().last_dodge_time()

    def lw_last_dodge_key_time(self) -> float:
        return SoundCombatContext().lw_last_dodge_key_time()

    def last_sound_dodge_outcome(self):
        """Return the latest resolved sound-dodge type and its timing anchor."""

        return SoundCombatContext().last_dodge_outcome()

    def lw_sound_cue_heard_at(self, name: str) -> float:
        return SoundCombatContext().lw_sound_cue_heard_at(name)

    def diag_cast(self, char_index, cast_at, tag):
        """放招诊断(临时, 验证完删): 专门盯三条未实战验证的路径——真技能被闪避打断→重试、
        放招后留场读CD、辅助技能差就绪等待。打印: 角色、走了哪条分支(tag)、当前技能图标
        CD读数、最近闪避相对本次放招(cast_at)的时刻(标出是否邻近)。前缀 [放招诊断] 便于 grep。"""
        if not self.SKILL_CD_DIAG:
            return
        dodge_at = self.last_dodge_time()
        rel = dodge_at - cast_at if cast_at else None
        if rel is not None and -0.5 <= rel < 2.5:
            near = f"闪避@放招后{rel:+.2f}s"
        else:
            near = "无邻近闪避"
        cd = self.get_cd("skill", char_index)
        self.log_info(f"[放招诊断] char{char_index + 1} {tag} | 图标CD={cd:.1f}s | {near}")

    def flush_pending_dodge(self):
        """把声音线程已触发、但还排在队列里没执行的闪避立即落地, 使 last_dodge_time 更新。
        供 settle 在判"放招后是否闪避"前调用: 否则"放招→闪避(还pending)→切人"贴太紧时,
        闪避执行被排在判定之后, last_dodge_time 尚未更新 → settle 漏看这次闪避(哈尼娅实测)。
        手动完美闪避的声音动作不补输入, 但会更新时间并派发角色后续。"""
        if SoundCombatContext.should_interrupt_combat():
            SoundCombatContext().execute_pending_action()

    def prepare_current_char_for_sound_dodge(self):
        """Let the current character release an input before an accepted sound dodge."""

        self.lw_release_early_heavy("sound dodge")
        char = self.get_current_char(raise_exception=False)
        prepare = getattr(char, "prepare_for_sound_dodge", None)
        if not callable(prepare):
            return
        try:
            prepare()
        except Exception as exc:
            self.log_error(f"prepare_for_sound_dodge failed: {exc}")

    def after_sound_dodge_resolved(self, perfect_dodge: bool, dodge_result: str):
        """声音闪避结果钩子: 仅在完美闪避声音确认后启动角色的闪避反击逻辑。

        普通闪避在公共确认窗口结束后直接恢复原战斗流程; 依赖 last_dodge_time 的角色逻辑
        (如残虹合轴恢复)会在恢复后照常看到本次闪避。"""
        self._lw_sound_dodge_status = dodge_result
        self.info_set("闪避情况", dodge_result)
        char = self.get_current_char(raise_exception=False)
        hook_name = "on_dodge_counter" if perfect_dodge else "on_ordinary_dodge"
        hook = getattr(char, hook_name, None)
        if hook is not None:
            try:
                hook()
            except Exception as e:
                self.log_error(f"{hook_name} failed: {e}")

    # ---------- 技能CD锚定 / OCR就绪判定 ----------

    def lw_refresh_cd(self):
        """refresh_cd 的唯一实现：OCR 主判据 + 图标兜底 + 去抖/grace 独立锚定。"""
        from src.combat.BaseCombatTask import cd_regex, convert_cd

        if self.scene.cd_refreshed:
            return
        # 上游get_current_char默认语义反转(旧: 默认raise; 新: 默认返回None), 显式raise保持旧行为,
        # 否则识别丢当前角色的瞬间这里会变成未捕获的NoneType.index而非可被战斗循环接住的NotInCombat
        index = self.get_current_char(raise_exception=True).index
        cds = self.cds.get(index)
        if cds is None:
            cds = {}
            self.cds[index] = cds
        # 诊断(SKILL_CD_DIAG):切上场瞬间(覆盖锚点前)记下"下场最后推算",待在场首次读到真实CD对照。
        cd_truth_diag = self.SKILL_CD_DIAG or self.SKILL_CD_TRUTH_DIAG
        if cd_truth_diag and getattr(self, "_last_refresh_index", None) != index:
            self._capture_switch_in_estimate(index, cds)
        now = clock.now()
        cds["time"] = now  # 兼容旧字段; 实际推算用每个 box 独立的 <box>_time
        texts = self.ocr(
            0.8594, 0.8847, 0.9578, 0.9139, frame_processor=gf.isolate_text_to_black, match=cd_regex
        )
        ocr_cds = {"skill": None, "ultimate": None}
        for text in texts:
            cd = convert_cd(text)
            if text.x < self.width_of_screen(0.89):
                ocr_cds["skill"] = cd
            elif text.x > self.width_of_screen(0.925):
                ocr_cds["ultimate"] = cd
        # 关键: 不要把"OCR 没读到数字"当成 CD=0。读不到时用图标高亮区分:
        #   图标亮 = 已就绪 -> 锚 0; 图标暗 = 仍在冷却但数字没识别(坏帧) -> 保留上次可信锚点。
        for box, ocr_cd in ocr_cds.items():
            # 只截技能图标做诊断；后台大招走 RU ult_ready 模板，不靠这套 CD OCR。
            if self.SKILL_CD_DIAG and box == "skill":
                self._dump_box_debug(box, ocr_cd)
            # 记下这一帧 OCR 的原始读数(None=没读到数字), 供 settle / 真技能判定不受 note 标称CD 污染地判进CD/就绪。
            cds[box + "_ocr_raw"] = ocr_cd
            if ocr_cd is not None:
                # 读到数字 = 在CD, 数字即剩余CD(OCR 数字识别可靠, 作主判据)。
                # 闪避打断检测: 放招刚锚了标称大CD, 但图标紧接着读到明显更短的CD = 技能被打断、
                # 没真放(进短CD ~3s)。闪避是我方主动触发(记了时刻), 所以用"放招后是否真闪避了"
                # 确定性确认, 图标短CD作实证, 不靠动画/猜测。
                noted = cds.get(box)
                cast_at = cds.get("skill_cast_at", 0)
                if (
                    box == "skill"
                    and 0 < now - cast_at < 2.5
                    and isinstance(noted, (int, float))
                    and ocr_cd < noted - 5
                ):
                    dodge_at = SoundCombatContext().last_dodge_time()
                    dodged = cast_at < dodge_at <= now
                    extra = f"(闪避@放招后{dodge_at - cast_at:.2f}s)" if dodged else ""
                    self.log_info(
                        f"技能被打断: char{index + 1} 放招锚{noted:.0f}s 图标实读{ocr_cd:.1f}s "
                        f"(没真放, 约{ocr_cd:.0f}s后可重放) | 闪避确认={dodged}{extra}"
                    )
                cds[box] = ocr_cd
                cds[box + "_time"] = now
                cds[box + "_reads"] = (*cds.get(box + "_reads", ())[-3:], (ocr_cd, now))
                cds.pop(box + "_no_number_since", None)  # 读到数字 → 清空"连续没数字"计时
            elif box == "skill":
                # 技能没读到数字: 不再靠每角色就绪模板/图标高亮(高亮按"有白色像素"判, 会被CD白字骗→
                # 安魂曲进CD也误判就绪)。改成"连续没数字够久才算就绪": 数字识别可靠→在CD几乎每帧有数字、
                # 只偶发漏帧, 真就绪才持续没数字。去抖窗放招后(grace内)取更长的 grace(挡放招后数字滞后,
                # 别把刚放出的技能误判就绪→空切), 平时取短的 READY_NO_NUMBER_DEBOUNCE。
                since = cds.get("skill_no_number_since")
                if since is None:
                    since = now
                    cds["skill_no_number_since"] = now
                if "skill" not in cds:
                    # 首次见该角色且没数字: 没历史可做"连续没数字"去抖, 用图标兜一帧定调
                    # (就绪→锚0; 否则占位冷却, 下一帧读到数字再校准)。仅这一帧用图标, 之后走去抖。
                    cds["skill"] = 0 if self._box_ready_no_number("skill") else self.UNKNOWN_CD_SECONDS
                    cds["skill_time"] = now
                else:
                    in_post_cast = 0 < now - cds.get("skill_cast_at", 0) < self.SKILL_CAST_READY_GRACE
                    debounce = self.SKILL_CAST_READY_GRACE if in_post_cast else self.READY_NO_NUMBER_DEBOUNCE
                    if now - since >= debounce:
                        cds["skill"] = 0
                        cds["skill_time"] = now
                    # else: 没数字但没到去抖窗 → 保留上次锚点继续倒数(偶发坏帧, 不动)
            elif self._box_ready_no_number(box):
                # 大招(ultimate): 在场 CD 锚点仍维持原"图标就绪→锚0"判定。
                cds[box] = 0
                cds[box + "_time"] = now
            elif box not in cds:
                # 从未成功锚定过 + 此刻坏帧: 保守占位为冷却中, 等下一帧重锚。
                cds[box] = self.UNKNOWN_CD_SECONDS
                cds[box + "_time"] = now
            # else: 保留 cds[box] / cds[box+"_time"] 不变, 继续按上次锚点倒计时
        if cd_truth_diag:
            self._report_switch_in_cd_truth(index, cds, now)
            self._last_refresh_index = index
        self.scene.cd_refreshed = True

    def lw_skill_cd_from_number(self, char_index, longest) -> float | None:
        """Seconds left by the last skill number read on field, None without one. Unlike
        get_cd it never takes an icon without a number for ready. A number above ``longest``
        is a misread (an icon drawn over it hides the point) and is skipped."""

        for number, read_at in reversed(self.cds.get(char_index, {}).get("skill_reads", ())):
            if number <= longest:
                return number - self.lw_game_seconds_since(read_at)
        return None

    def _box_ready_no_number(self, box):
        """OCR 读不到 CD 数字时判该格是否就绪。
        技能: 该角色有就绪模板 → 带遮罩模板匹配(只比白图标、忽略透明区透出的场景, 准且场景鲁棒);
              无模板的角色 → 退回原 box_highlighted。
        大招: 在场 CD 锚点仍用 box_highlighted；后台角色由 RU ult_ready 模板判断。"""
        if box == "skill":
            ready = self._skill_ready_by_template()
            if ready is not None:
                return ready
        return bool(self.box_highlighted(box))

    def _skill_ready_by_template(self):
        """当前在场角色的技能图标(扩到整圆)与其就绪模板带遮罩匹配, 返回 True/False;
        无模板或异常返回 None(调用方退回 box_highlighted)。
        匹配原生裁块(不缩放裁块, 否则 1px 缩放就会把分数打废); 小模板在大裁块上滑动,
        只有当前分辨率比模板还低、模板放不下时才把模板缩小。"""
        try:
            char = self.get_current_char()
            if char is None:
                return None
            entry = self._load_skill_ready_template(getattr(char, "char_name", ""))
            if entry is None:
                return None
            inner, mask = entry
            frame = self.frame
            if frame is None:
                return None
            box_obj = self.get_box_by_name("box_skill")
            fh, fw = frame.shape[:2]
            cx = box_obj.x + box_obj.width / 2.0
            cy = box_obj.y + box_obj.height / 2.0
            half = box_obj.width * 1.1
            x1, x2 = max(0, int(cx - half)), min(fw, int(cx + half))
            y1, y2 = max(0, int(cy - half)), min(fh, int(cy + half))
            crop = frame[y1:y2, x1:x2]
            if crop is None or crop.size == 0:
                return None
            ch, cw = crop.shape[:2]
            ih, iw = inner.shape[:2]
            if ih >= ch or iw >= cw:  # 分辨率比模板低, 模板放不下 → 把模板缩到能滑动
                s = min((ch - 4) / ih, (cw - 4) / iw)
                if s <= 0:
                    return None
                inner = cv2.resize(inner, (max(8, int(iw * s)), max(8, int(ih * s))))
                mask = cv2.resize(mask, (inner.shape[1], inner.shape[0]))
            r = cv2.matchTemplate(crop, inner, cv2.TM_CCOEFF_NORMED, mask=mask)
            r[~np.isfinite(r)] = 0
            return float(r.max()) >= self.SKILL_READY_TEMPLATE_THRESHOLD
        except Exception as e:
            self.log_debug(f"skill ready template match failed: {e}")
            return None

    def _load_skill_ready_template(self, char_name):
        """加载并缓存角色技能就绪模板: 返回 (内裁模板, 白图标遮罩) 或 None。
        遮罩 = 模板里的白色图标像素(亮度阈值), 匹配时只比图标、不比透明区(场景)。"""
        cache = getattr(self, "_skill_ready_tmpl_cache", None)
        if cache is None:
            cache = {}
            self._skill_ready_tmpl_cache = cache
        if char_name in cache:
            return cache[char_name]
        entry = None
        try:
            import os

            if char_name:
                path = os.path.join("assets", "skill_ready", f"{char_name}.png")
                if os.path.exists(path):
                    # 中文路径 cv2.imread 读不了(Windows), 用 np.fromfile + imdecode。
                    full = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if full is not None and full.size > 0:
                        th, tw = full.shape[:2]
                        m = max(6, int(min(tw, th) * 0.08))
                        inner = full[m:th - m, m:tw - m]
                        g = cv2.cvtColor(inner, cv2.COLOR_BGR2GRAY)
                        _, mk = cv2.threshold(g, 170, 255, cv2.THRESH_BINARY)
                        mk3 = cv2.cvtColor(mk, cv2.COLOR_GRAY2BGR)
                        entry = (inner, mk3)
                        logger.info(f"loaded skill ready template for {char_name}")
        except Exception as e:
            self.log_debug(f"load skill ready template {char_name} failed: {e}")
        cache[char_name] = entry
        return entry

    def note_skill_on_cd(self, char_index, cd=None):
        """角色主动放出技能后, 当场把技能锚点设成"在冷却"并开始倒计时(保守占位 UNKNOWN_CD_SECONDS,
        或传入已知CD)。修复"放完技能不算CD、等后续OCR才倒计时"的不合理:放完即走、OCR没读到
        新CD时, 锚点不再残留"就绪"撒谎。下次该角色在场时 OCR 会读到真实CD重锚、修正这个占位。"""
        cds = self.cds.get(char_index)
        if cds is None:
            cds = {}
            self.cds[char_index] = cds
        cds["skill"] = cd if cd is not None else self.UNKNOWN_CD_SECONDS
        cds["skill_time"] = clock.now()
        cds["skill_cast_at"] = cds["skill_time"]  # grace 标记: 刚放完, refresh 不许把它冲成就绪
        # 重置"连续没数字"去抖计时: 放招前技能就绪时 since 已累计了几秒且只在读到数字时才清,
        # 若不清, 放招后第一帧没数字(OCR约1s滞后)就会 now-since>>grace 立刻触发 → 把刚锚的CD
        # 冲回就绪(0) → 下场推算恒可用 → 空切。清掉后去抖从放招后重新起算, grace 才真正生效。
        cds.pop("skill_no_number_since", None)

    def lw_note_portrait_ultimate(self, char_index, confidence):
        self.cds.setdefault(char_index, {})["portrait_ultimate"] = (confidence, clock.now())

    def lw_cooled_without_energy(self, char_index) -> bool:
        """The Q number is only just gone and her portrait showed an empty diamond before.

        What is left of the number passes for a lit icon. Daffodill pressed Q for nothing 3 times
        out of 112 that way and stood 1.1s (live 2027-01-02 03:48:33): the diamond matched 0.0.
        Her 23 casts right after coming in had 0.42 and more, also with the cooldown running.
        """

        cds = self.cds.get(char_index) or {}
        reads, now = cds.get("ultimate_reads"), clock.now()
        confidence, seen_at = cds.get("portrait_ultimate", (1.0, 0.0))
        return (
            bool(reads)
            and now - reads[-1][1] < self.ULTIMATE_NUMBER_GONE
            and now - seen_at < self.PORTRAIT_REMEMBERED
            and 0 <= confidence < self.PORTRAIT_EMPTY
        )

    def note_skill_ready(self, char_index):
        """把技能锚点设成"就绪/可用"(CD=0)。用于放招后被闪避打断、补放仍没放出去时——
        别留标称CD(20s)撒谎, 锚成就绪让下场判它可用、下次再上来放。清掉 skill_cast_at,
        否则 grace 会把这个本就该就绪的锚点又保护成"刚放完不许就绪"。"""
        cds = self.cds.get(char_index)
        if cds is None:
            cds = {}
            self.cds[char_index] = cds
        cds["skill"] = 0
        cds["skill_time"] = clock.now()
        cds.pop("skill_cast_at", None)

    def skill_ocr_raw(self, char_index=None):
        """当前帧 OCR 对技能格读到的原始 CD 数字(None=没读到数字=就绪/坏帧)。
        不经锚点推算、不受 note_skill_on_cd 刚锚的标称CD 污染——专供 settle / 真技能判定
        确定"这一下到底进没进CD": 读到有意义数字才是真进了CD, 没数字就是没放成/还就绪。"""
        self.refresh_cd()
        if char_index is None:
            char_index = self.get_current_char(raise_exception=True).index  # 同lw_refresh_cd: 保持旧版raise语义
        return self.cds.get(char_index, {}).get("skill_ocr_raw")

    # ---------- CD 诊断(SKILL_CD_DIAG) ----------

    def lw_note_ultimate_phase(self, char, phase, start):
        """CD 对照诊断: 记录一次大招的各阶段时刻, 时停结束时打印分段耗时与实际扣除。

        阶段: 按Q(start) -> cutscene(检测到离开队伍界面) -> team_back(回到队伍界面)
        -> unfrozen(大招 CD 数字开始走, 即记录时停的终点)。用来定位时停多扣在哪一段。
        """

        if not (self.SKILL_CD_DIAG or self.SKILL_CD_TRUTH_DIAG):
            return
        timing = getattr(self, "_lw_ult_timing", None)
        if timing is None or timing.get("press") != start:
            timing = {"press": start}
            self._lw_ult_timing = timing
        timing.setdefault(phase, clock.now())
        if phase != "unfrozen":
            return
        self._lw_ult_timing = None

        def span(begin, end):
            if begin not in timing or end not in timing:
                return "?"
            return f"{timing[end] - timing[begin]:.2f}s"

        deduct = next(
            (duration for freeze_start, duration, _ in reversed(self.freeze_durations)
             if freeze_start == start),
            None,
        )
        deduct_text = "未记录" if deduct is None else f"{deduct:.2f}s"
        self.log_info(
            f"ult-timing {char}: 按Q->演出开始 {span('press', 'cutscene')} | "
            f"演出 {span('cutscene', 'team_back')} | "
            f"回队伍->CD恢复 {span('team_back', 'unfrozen')} | "
            f"总计 {span('press', 'unfrozen')} | 扣除时停 {deduct_text}"
        )

    def _lw_skill_press_at(self, index):
        char = next(
            (c for c in (self.chars or ()) if c is not None and c.index == index),
            None,
        )
        return getattr(char, "lw_last_skill_press_at", 0.0)

    def _capture_switch_in_estimate(self, index, cds):
        """临时诊断:切上场瞬间,用覆盖前的下场锚点算出"下场最后推算 CD",挂起待对照。验证完即删。"""
        try:
            est = {}
            for box in ("skill", "ultimate"):
                if box in cds and (box + "_time") in cds:
                    elapsed = self.lw_game_seconds_since(cds[box + "_time"])
                    est[box] = cds[box] - elapsed
            self._switch_in_pending = {"index": index, "est": est, "at": clock.now()} if est else None
        except Exception as e:
            self.log_debug(f"capture switch-in est failed: {e}")
            self._switch_in_pending = None

    def _report_switch_in_cd_truth(self, index, cds, now):
        """临时诊断:角色切上场后,在场首次读到真实 CD 的那一刻,把"下场最后推算"与"在场真实"
        并排打出,直接暴露切早(推算可用·实际仍冷却=空切)/切晚(推算冷却·实际已就绪=浪费)。
        每个 box 只在确实重锚到在场真实读数(本帧 _time==now)时对照一次。验证完即删。"""
        pending = getattr(self, "_switch_in_pending", None)
        if not pending or pending.get("index") != index:
            return
        try:
            est = pending["est"]
            for box in list(est.keys()):
                if cds.get(box + "_time") != now:
                    continue  # 本帧没读到在场真实(坏帧),留到下一帧再对照
                e = est[box]
                real = cds.get(box, 0)
                e_rdy, r_rdy = e <= 0, real <= 0
                error = f"{max(0.0, e) - real:+.1f}s"  # ready is ready, however long
                flag = "准"
                if e_rdy and not r_rdy:
                    # 切入后该角色自己把技能放出去了(skill_cast_at 晚于切入时刻)→ 推算"可用"其实是对的,
                    # "在场真实"读到的是它自己放招后的CD, 不是切入前就存在的CD → 不是空切(诊断读基线读晚了)。
                    cast_at = max(cds.get(box + "_cast_at", 0), self._lw_skill_press_at(index))
                    cast_after_switch_in = box == "skill" and cast_at >= pending.get("at", 0)
                    # 主C overlap 强制切人拉上来的(非因资源)→ 不算CD误报, 单独标注。
                    if box == "skill" and self.main_dps_overlapping():
                        flag = "overlap切人(主C真技能强制切, 非CD误)"
                    elif cast_after_switch_in:
                        flag, error = "切入即放招: 画面是这次放完的新冷却, 不比", "-"
                    else:
                        flag = "切早(推算可用·实际冷却=空切)"
                elif not e_rdy and r_rdy:
                    flag = "切晚(推算冷却·实际就绪=浪费)"
                self.log_info(
                    f"cd-truth char{index + 1} {box} 切上场对照: "
                    f"下场推算={e:.1f}({'可用' if e_rdy else '冷却'}) vs "
                    f"在场真实={real:.1f}({'就绪' if r_rdy else '冷却'}) "
                    f"误差={error} [{flag}]"
                )
                del est[box]
            if not est:
                self._switch_in_pending = None
        except Exception as ex:
            self.log_debug(f"switch-in cd truth log failed: {ex}")
            self._switch_in_pending = None

    def _dump_box_debug(self, box, ocr_cd):
        """诊断(SKILL_CD_DIAG 开关下才调用):把当前在场角色的技能/大招图标(扩到整个圆形)截图存盘,
        文件名带角色名/OCR结果/白占比, 用来采就绪模板或研究就绪/CD区分。节流每角色每 box 1.5s、
        总数封顶。含同步磁盘写, 所以只在开关开启时跑。"""
        try:
            import os

            n = getattr(self, "_box_dbg_n", 0)
            if n >= 300:
                return
            cur = self.get_current_char()
            idx = cur.index
            now = clock.now()
            times = getattr(self, "_box_dbg_times", None)
            if times is None:
                times = {}
                self._box_dbg_times = times
            key = (idx, box)
            if now - times.get(key, 0) < 1.5:
                return
            times[key] = now
            box_obj = self.get_box_by_name("box_" + box)
            pct = self.calculate_color_percentage(text_white_color, box_obj)
            frame = self.frame
            if frame is None:
                return
            fh, fw = frame.shape[:2]
            cx = box_obj.x + box_obj.width / 2.0
            cy = box_obj.y + box_obj.height / 2.0
            half = box_obj.width * 1.1
            x1, x2 = max(0, int(cx - half)), min(fw, int(cx + half))
            y1, y2 = max(0, int(cy - half)), min(fh, int(cy + half))
            crop = frame[y1:y2, x1:x2]
            if crop is None or crop.size == 0:
                return
            self._box_dbg_n = n + 1
            ocr_tag = f"cd{ocr_cd}" if ocr_cd is not None else "cdNONE"
            # 时间戳(对得上日志的 cd-truth/freeze 记录) + 切上场前的缓存锚CD(一眼看 OCR vs 锚点)。
            wall = time.time()  # wall clock: file name timestamp
            ts = time.strftime("%H-%M-%S", time.localtime(wall)) + f"-{int((wall % 1) * 1000):03d}"
            prev = self.cds.get(idx, {}).get(box)
            anchor_tag = f"a{prev:.1f}" if isinstance(prev, (int, float)) else "aNA"
            d = os.path.join("logs", "box_debug")
            os.makedirs(d, exist_ok=True)
            # 去掉角色中文名(cv2 写非ASCII路径会乱码), 角色用 charN 标识即可。
            path = os.path.join(
                d,
                f"{self._box_dbg_n:04d}_{ts}_char{idx + 1}_{box}_{ocr_tag}_{anchor_tag}_w{pct:.3f}.png",
            )
            ok, buf = cv2.imencode(".png", crop)
            if ok:
                buf.tofile(path)
        except Exception as e:
            self.log_debug(f"box debug dump failed: {e}")

    def _log_cd_estimate(self, box_name, char_index, cds, result):
        """临时诊断:打印技能/大招 CD 时间推算的每个环节,定位推算误差来源。
        节流(每角色每 box 2s 一条)。验证完即删。
        口径与 time_elapsed_accounting_for_freeze 完全一致:
          剩余CD = 锚点CD - (墙钟流逝 - 冻结扣除)
        """
        try:
            now = clock.now()
            log_times = getattr(self, "_cd_estimate_log_times", None)
            if log_times is None:
                log_times = {}
                self._cd_estimate_log_times = log_times
            key = (char_index, box_name)
            if now - log_times.get(key, 0) < 2.0:
                return
            log_times[key] = now
            anchor = cds.get(box_name + "_time", cds.get("time", 0))
            raw_elapsed = now - anchor
            anchor_cd = cds.get(box_name, 0)
            parts = []
            to_minus = 0.0
            causes = getattr(self, "_lw_freeze_causes", {})
            for fs, dur, ft in self.freeze_durations:
                cause = causes.get(fs, "")
                if anchor < fs:
                    if ft == -100:
                        parts.append(f"入场/环合@{now - fs:.1f}s前(dur{dur:.2f},跳过不扣)[{cause}]")
                        continue
                    deduct = dur - ft
                    to_minus += deduct
                    parts.append(f"@{now - fs:.1f}s前 dur{dur:.2f} 扣{deduct:.2f}[{cause}]")
            detail = "; ".join(parts) if parts else "无"
            on_field = "在场OCR" if raw_elapsed < 1.0 else "下场推算"
            self.log_info(
                f"cd-est char{char_index + 1} {box_name}({on_field}): "
                f"锚CD={anchor_cd:.1f} 锚于{raw_elapsed:.1f}s前 "
                f"墙钟流逝={raw_elapsed:.1f} 冻结扣={to_minus:.2f} "
                f"有效流逝={raw_elapsed - to_minus:.1f} => 剩余CD={result:.1f} "
                f"{'可用' if result <= 0 else '冷却'} | 冻结明细[{detail}]"
            )
        except Exception as e:
            self.log_debug(f"cd estimate log failed: {e}")

    def main_dps_overlapping(self):
        """是否有主C正处于"真技能 off-field overlap"强制下场窗口(刚放完真技能、被强制让场)。
        这期间主C必须切给别人, 切上来的支援是来接 overlap 平A的(平A本身有输出), 不该被算成
        "空切/切早"。用于诊断排除这种误报。"""
        from src.lw.combat_templates import MainDps

        for char in self.chars:
            if isinstance(char, MainDps) and char.should_force_off_field():
                return True
        return False

    def lw_is_committing_to_ready_support(self, switch_to):
        """正在切向的目标若是支援(辅助/治疗),就不让环合在它落地前把它改道走——它既然赢了
        决策被选中切过去,就让它落地放完大招/技能再被抢,避免落地前被薅走形成空切。环合反应
        留到下一次切人再走。决策层优先级不受影响(治疗仍最低,不会越级抢初次决策)。

        注意:不能用 has_confirmed_resource() 判——治疗的资源判定会随别的辅助资源实时翻转,
        切到一半就翻成 False、守卫失效,正是之前没修好的原因。"""
        from src.lw.resource_support import ResourceSupportMixin

        return isinstance(switch_to, ResourceSupportMixin)

    def lw_switch_attack_allowed(self, switch_to) -> bool:
        """Keep an overlap participant's entry free of incidental attack inputs."""

        from src.lw.coaxis import coordinated_axis_partners
        from src.lw.zankou_iroi_team import iroi_team

        if coordinated_axis_partners(switch_to):
            return False
        team = iroi_team(switch_to)
        return team is None or switch_to is not team.zankou

    # RU's switch attack interval; 0.1s matches the overlap normal attack rhythm.
    SWITCH_ATTACK_INTERVAL = 0.3
    A5_RETURN_ATTACK_INTERVAL = 0.1

    # RU repeats the switch key every 0.15s.
    SWITCH_KEY_INTERVAL = 0.15
    WITCH_SWITCH_KEY_INTERVAL = 0.1

    def lw_switch_key_interval(self, current_char, switch_to) -> float:
        """User: out of or into the Witch form the game often refuses the first switch keys
        (after the Q1 stint until her A3 ends); repeat it every 0.1s to catch the window."""

        if _state_redraws_portrait(current_char) or _state_redraws_portrait(switch_to):
            return self.WITCH_SWITCH_KEY_INTERVAL
        return self.SWITCH_KEY_INTERVAL

    def lw_switch_attack_interval(self, current_char, switch_to) -> float | None:
        """Attack interval while the switch key repeats, or None for no attack.

        User rule: back to a Blackbird whose A4 is queued, whoever stood in, normals go on
        every 0.1s through the switch; a pause there breaks her attack string.

        They also queue the stand-in's own last normal: Nitsa's third counts from 0.08s after
        her second hit, about when she leaves. Without them it landed in 3 of 76 gaps.

        User rule: out of Blackbird's Q1 stint the game takes the switch only after a normal
        triggered A3, so normals go on every 0.1s with the switch key until the switch shows
        (the health bar changed); later normals would land on the incoming partner.
        """

        if self.lw_early_heavy_held():
            return None  # a click would end Zankou's hold
        attack_at = getattr(self, "_lw_opening_switch_attack_at", None)
        if isinstance(attack_at, (int, float)):
            # The opening's switch to Zankou: attacks only while it is slow to show.
            if getattr(self, "_lw_switch_in_progress", False) or clock.now() < attack_at:
                return None
            return self.SWITCH_ATTACK_INTERVAL
        if getattr(current_char, "q1_switch_out_pending", False) is True:
            if getattr(self, "_lw_switch_in_progress", False):
                return None
            return self.A5_RETURN_ATTACK_INTERVAL
        if _blackbird_string_goes_on(switch_to):
            return self.A5_RETURN_ATTACK_INTERVAL
        if not self.lw_switch_attack_allowed(switch_to):
            return None
        return self.SWITCH_ATTACK_INTERVAL

    def lw_record_opening_field_char(self, current_char) -> None:
        """Evidence for an opening that did not read Zankou on field: the four marker scores
        and a screenshot (2026-12-26: read as slot 3 while the user saw Zankou)."""

        try:
            detection = self._detect_current_char_once(char_count=self.team_size)
            scores = [round(float(score), 3) for score in detection.active_scores]
            self.log_info(
                f"opening read {current_char} (slot {current_char.index + 1}) on field, "
                f"not zankou; marker scores {scores}"
            )
            self.screenshot("opening_not_zankou")
        except Exception as error:  # evidence only, the fight goes on
            logger.info(f"opening field char record failed: {error}")

    def lw_overlap_stint_active(self) -> bool:
        """An overlap stint is playing out: combat checks wait until it is done."""

        from src.lw.coaxis import overlap_stint_active

        return overlap_stint_active(self)

    def lw_switch_landed(self, current_char, switch_to, send_switch_attack=True) -> None:
        """Logs 2026-10-18 (91 returns): she stood on field 0.23-0.41s without a normal
        between the detected switch and her stint's first one (the combat loop refreshes the
        frame and the chars first); two normals go in at once instead, 0.1s apart (user
        2026-10-19).

        Whoever she comes back from: up to 0.65s after A4's hit her first normal still gave A5
        (44 of 46 returns, 2027-01-01/02). After Requiem it came at 0.66s and later, and 14 of 15
        strings broke."""

        if send_switch_attack and _blackbird_string_goes_on(switch_to):
            tick = clock.now()
            self.click(action_name="switch_landed_click")
            self.sleep(max(0.0, self.A5_RETURN_ATTACK_INTERVAL - (clock.now() - tick)))
            self.click(action_name="switch_landed_click")

    OWED_DODGE_WITHIN = 0.45  # s from the cue; its hit lands 0.41-0.83s after it

    def lw_pay_owed_dodge(self, char) -> None:
        """A dodge cue refused for who was leaving is for whoever has come in.

        Blackbird does not dodge while A5 waits. A cue during her switch out was dropped with
        that, and the stand-in took the hit right after coming in: 8 of 8 (2026-12-31 to
        2027-01-02). Whoever came in may refuse it again by their own rules.
        """

        owed_at = getattr(self, "_lw_owed_dodge_at", None)
        self._lw_owed_dodge_at = None
        if char.has_intro or owed_at is None or clock.now() - owed_at > self.OWED_DODGE_WITHIN:
            return
        logger.info(f"{char} dodges for the cue during the switch")
        SoundCombatContext().lw_dodge_again()
        char.sleep(0.01)  # sound actions run inside a sleep

    def lw_refresh_dead_from_portraits(self) -> None:
        """Mark teammates whose portrait shows them dead; unmark them once it shows them alive.

        A change needs ``CONFIRM_FRAMES`` frames in a row. Only a dead look seen on the
        portrait is undone this way: a switch-timeout mark the portrait never confirmed
        stays, so a missed reading cannot bring back the 10s switch attempts.
        """
        from src.lw import dead_portrait

        chars = [
            char for char in getattr(self, "chars", None) or ()
            if char is not None
            and not getattr(char, "is_current_char", False)
            and not _state_redraws_portrait(char)
        ]
        if not chars or not self.is_in_team():
            return
        changed = self._lw_dead_portrait_changes(chars)
        for _ in range(dead_portrait.CONFIRM_FRAMES - 1):
            if not changed:
                return
            self.next_frame()
            if not self.is_in_team():
                return
            changed = self._lw_dead_portrait_changes(changed)
        self._lw_dead_portrait_diag(changed)
        for char in changed:
            if char.is_dead:
                char.clear_dead()
                char.lw_dead_portrait_seen = None
                self.log_info(f"{char.char_name} 头像恢复正常, 解除战死标记")
            else:
                char.mark_dead("portrait shows dead (grey or lamb)")
                char.lw_dead_portrait_seen = self.combat_session
                self.log_info(f"{char.char_name} 头像变灰或变小羊, 标记战死")

    def _lw_dead_portrait_diag(self, changed) -> None:
        """Temporary diagnostic: the confirming frame and every slot's portrait reading."""
        from src.lw import dead_portrait

        if not changed:
            return
        label = "_".join(
            f"slot{char.index + 1}{'alive' if char.is_dead else 'dead'}" for char in changed
        )
        boxes = [
            (char.index + 1, self.get_char_box(char.index))
            for char in self.chars or ()
            if char is not None
        ]
        readings = dead_portrait.describe_slots(self.frame, boxes)
        saved = dead_portrait.save_diag_frame(self.frame, label)
        self.log_info(
            f"dead portrait diag {label}: colourful/dark/lamb {readings}"
            f" (grey: colourful < {dead_portrait.GREY_MAX_COLOURFUL}"
            f" and dark >= {dead_portrait.GREY_MIN_DARK}; lamb >= {dead_portrait.LAMB_MIN_MATCH})"
            f", frame {saved or 'not saved'}"
        )

    def _lw_dead_portrait_changes(self, chars) -> list:
        from src.lw import dead_portrait

        frame = self.frame
        session = self.combat_session
        changed = []
        for char in chars:
            looks_dead = dead_portrait.portrait_dead(frame, self.get_char_box(char.index))
            # The dead look counts for this combat only: marks are cleared between combats.
            seen = session is not None and getattr(char, "lw_dead_portrait_seen", None) is session
            if looks_dead and char.is_dead:
                char.lw_dead_portrait_seen = session  # a timeout mark the portrait now confirms
            elif looks_dead or (
                char.is_dead
                and seen
                and dead_portrait.portrait_alive(frame, self.get_char_box(char.index))
            ):
                changed.append(char)
        return changed

    def lw_enemy_in_sight(self) -> bool:
        """The combat signals entering combat looks for first: a boss, a Lv or a health bar.

        Walk loops release the forward key on these: ``in_combat()`` then locks on (up to 3s)
        and reads the team before it returns, and a held W sprinted into the pack meanwhile.
        """
        return bool(self.is_boss() or self.find_lv() or self.has_health_bar())

    OFFSCREEN_TURN_LIMIT = 4

    def lw_face_offscreen_enemy(self) -> bool:
        """Target lost while skull markers show enemies out of view: turn toward them.

        The front enemies died and the rest stand behind; middle click alone cannot lock
        on to them. An end banner always wins: no turning once the fight is shown as over.
        """
        from src.lw.hunter_treasure import turn_key
        from src.lw.offscreen_enemy import find_offscreen_markers, nearest_direction

        conf = getattr(self, "CONF_OFFSCREEN_TURN", None)
        if conf and not self.config.get(conf, True):
            return False
        turned = False
        for _ in range(self.OFFSCREEN_TURN_LIMIT):
            markers = find_offscreen_markers(self.frame)
            if not markers or self.lw_enemy_in_sight():
                return turned
            if self.lw_retarget_interrupt():
                return False
            direction = nearest_direction(markers)
            key = turn_key(direction) if direction is not None else "s"
            arrow = "无箭头" if direction is None else f"箭头 {direction:.0f}°"
            self.log_info(f"目标丢失, 画面外还有 {len(markers)} 个敌人({arrow}), 按 {key} 转向")
            if key != "w":
                self.send_key(key, down_time=0.1)
                self.sleep(0.3)
            self.middle_click()
            self.sleep(0.3)
            self.next_frame()
            turned = True
        return turned

    def lw_retarget_interrupt(self) -> bool:
        """Stop the end-of-combat retarget early when a task can prove the fight is over."""
        return self.lw_restart_dialog_seen() or self.lw_challenge_success_seen()

    def lw_challenge_success_seen(self) -> bool:
        """The won-fight banner is up: no enemy is left to turn around for."""
        with self.skip_sleep_checks() as skip:
            skip.all = True
            texts = self.ocr(*self.CHALLENGE_SUCCESS_BOX) or []
        names = "".join(str(getattr(text, "name", "")) for text in texts)
        if self.CHALLENGE_SUCCESS_TEXT not in names:
            return False
        self.log_info("检测到挑战成功, 结束本场战斗")
        return True

    # ---------- 队伍快照 / 队伍变更检测 ----------

    def _normalize_team_snapshot(self, in_team, current_index, count, source="team"):
        if not in_team or current_index == -1 or count <= 0:
            return None

        if count > 4:
            logger.warning(f"{source} char count {count} larger than 4, set to 4")
            count = 4

        if current_index >= count:
            self.log_info(
                f"{source} invalid team snapshot ignored: "
                f"count {count} current_index {current_index}"
            )
            return None

        return current_index, count

    def _get_valid_team_snapshot(
        self, source="team", retry=False, reject_snapshot=None, window=None
    ):
        if window is None:
            window = self.LOAD_CHARS_SNAPSHOT_RETRY_WINDOW
        end_time = time.perf_counter() + window
        attempt = 0
        while True:
            in_team, current_index, count = self.in_team()
            snapshot = self._normalize_team_snapshot(in_team, current_index, count, source=source)
            if snapshot is not None and not (reject_snapshot and reject_snapshot(snapshot)):
                if attempt:
                    self.log_info(f"{source} valid snapshot recovered after {attempt} retries")
                return snapshot

            if not retry or time.perf_counter() >= end_time:
                return None

            attempt += 1
            self.click(action_name="load_chars_fill_attack", interval=0.2)
            time.sleep(self.LOAD_CHARS_SNAPSHOT_RETRY_INTERVAL)

    def check_team_changed_during_combat(self, force=False):
        if (
            not self._team_reload_enabled  # 无消费者不发信号(见 team_reload_watch)
            or not self._in_combat
            or self.team_size <= 0
            or self._team_change_checking
            or self.in_sleep_check
        ):
            return False

        now = clock.now()
        if not force and now - self._last_team_change_check < self.TEAM_CHANGE_CHECK_INTERVAL:
            return False
        self._last_team_change_check = now

        self._team_change_checking = True
        try:
            # 上游72ab817把skip_sleep_check布尔重构为SleepCheckSkip+contextmanager, 等价改写
            with self.skip_sleep_checks() as skip:
                skip.all = True
                in_team, current_index, count = self.in_team()
        finally:
            self._team_change_checking = False

        snapshot = self._normalize_team_snapshot(
            in_team, current_index, count, source="team change check"
        )
        if snapshot is None:
            self._roster_monitor().clear_size()
            return False

        current_index, count = snapshot
        if count == self.team_size:
            self._roster_monitor().clear_size()
            # Same-size identity scans run between perform() calls in the consuming
            # loop. Avoid inserting a full-database scan into an active combo/Q poll.
            return False

        reliable_expansion = count <= self.team_size or self.is_reliable_team_expansion(count)
        status, change = self._roster_monitor().observe_size(
            expected_count=self.team_size,
            observed_count=count,
            now=now,
            confirm_interval=self.TEAM_CHANGE_CONFIRM_INTERVAL,
            reliable_expansion=reliable_expansion,
        )
        if count < self.team_size and self._reject_shrink_with_visible_removed_slot(
            count,
            log_candidate=status == "candidate",
        ):
            return False
        if status == "candidate":
            self.log_info(f"team size change candidate during action {self.team_size} -> {count}")
            return False

        if status == "ignored_expansion":
            self.log_info(
                f"team size expansion ignored because added slots are unknown "
                f"{self.team_size} -> {count}"
            )
            return False

        if change is not None:
            self.log_info(f"team size changed during action {self.team_size} -> {count}")
            raise TeamReloadRequested(change)
        return False

    def check_team_signature_changed_during_combat(self, now=None):
        now = now or clock.now()
        monitor = self._roster_monitor()
        check_interval = (
            self.TEAM_SIGNATURE_CANDIDATE_CHECK_INTERVAL
            if monitor.has_signature_candidate
            else self.TEAM_SIGNATURE_CHECK_INTERVAL
        )
        if now - self._last_team_signature_check < check_interval:
            return False
        self._last_team_signature_check = now

        manager = CustomCharManager()
        fixed_slots = self._get_fixed_slots()
        observed_ids = []
        confidences = []
        frame = self.frame

        for index in range(self.team_size):
            fixed_slot = safe_get(fixed_slots, index)
            fixed_char_id = (
                str(fixed_slot.get("char_id", "") or "").strip()
                if isinstance(fixed_slot, dict)
                else ""
            )
            if fixed_char_id:
                observed_ids.append(fixed_char_id)
                confidences.append(1.0)
                continue

            mat = self.get_char_box(index).scale(1.1, 1.1).crop_frame(frame)
            if mat is None or mat.size == 0:
                monitor.observe_signature(
                    signature=None,
                    expected_count=self.team_size,
                    now=now,
                    confirm_interval=self.TEAM_SIGNATURE_CONFIRM_INTERVAL,
                )
                return False

            # [lw] Compare every saved portrait instead of asking whether the old
            # slot can match itself. Same-size Abyss halves otherwise remain invisible.
            is_match, match_id, confidence = manager.match_feature(
                self,
                mat,
                threshold=self.TEAM_SIGNATURE_MATCH_THRESHOLD,
            )
            observed_ids.append(match_id if is_match and match_id else "unknown")
            confidences.append(confidence)

        observed_ids = tuple(observed_ids)
        current_ids = tuple(char.char_id for char in self.chars)
        if observed_ids == current_ids:
            monitor.observe_signature(
                signature=None,
                expected_count=self.team_size,
                now=now,
                confirm_interval=self.TEAM_SIGNATURE_CONFIRM_INTERVAL,
            )
            return False

        # A long ultimate can hide every portrait for longer than the debounce
        # window. Require at least one positively identified new character before
        # treating unknown slots as part of a replacement roster.
        if not any(
            observed_id != "unknown" and observed_id != current_id
            for observed_id, current_id in zip(observed_ids, current_ids)
        ):
            monitor.observe_signature(
                signature=None,
                expected_count=self.team_size,
                now=now,
                confirm_interval=self.TEAM_SIGNATURE_CONFIRM_INTERVAL,
            )
            return False

        current_index = self.get_current_char_index(char_count=self.team_size)
        if current_index < 0:
            monitor.observe_signature(
                signature=None,
                expected_count=self.team_size,
                now=now,
                confirm_interval=self.TEAM_SIGNATURE_CONFIRM_INTERVAL,
            )
            return False
        snapshot = TeamIdentitySnapshot(
            current_index=current_index,
            char_ids=observed_ids,
            confidences=tuple(confidences),
        )
        status, change = monitor.observe_signature(
            signature=observed_ids,
            expected_count=self.team_size,
            now=now,
            confirm_interval=self.TEAM_SIGNATURE_CONFIRM_INTERVAL,
            detail=snapshot,
        )
        if status == "candidate":
            observed_text = ", ".join(
                f"{index + 1}:{char_id}({confidences[index]:.2f})"
                for index, char_id in enumerate(observed_ids)
            )
            self.log_info(f"team signature change candidate during action {observed_text}")
            return False

        if change is not None:
            observed_chars = tuple(
                self._do_load_char(
                    index,
                    fixed_slots,
                    allow_old_char_fast_path=False,
                )
                if self._fixed_slot_has_char(fixed_slots, index)
                else self._build_observed_char(index, char_id, confidences[index])
                for index, char_id in enumerate(observed_ids)
            )
            change = TeamRosterChange(
                kind=change.kind,
                expected_count=change.expected_count,
                observed_count=change.observed_count,
                detail=(snapshot, observed_chars),
            )
            self.log_info(f"team signature changed during action {observed_ids}")
            raise TeamReloadRequested(change)
        return False

    def _build_observed_char(self, index: int, char_id: str, confidence: float) -> "BaseChar":
        """Build one full-scan observation without consulting the previous roster."""

        from src.char.core.CharFactory import get_char_by_id

        return get_char_by_id(self, index, char_id, confidence=confidence)

    # ---------- trigger 战斗循环的队伍重载(AutoCombatTask.run 使用) ----------

    TEAM_RECHECK_INTERVAL = 1.0
    # The mid-combat team change watch (abyss halves swap the team without leaving combat)
    # only runs in the abyss task (user 2026-10-19): elsewhere it read the team bar every
    # 0.3s on top of the combat check and once took an ultimate's glow for a new team.
    LW_TEAM_RELOAD_DURING_COMBAT = False
    TEAM_RELOAD_WAIT_INTERVAL = 0.2
    # Longest wait for a new team to be confirmed before acting on the known one again.
    TEAM_SIGNATURE_HOLD_TIMEOUT = 2.0

    def _lw_hold_for_new_team(self) -> bool:
        """Only attack while a new team awaits confirmation: a character's perform() can last
        8s and would press the old team's skills on the new one (abyss, 2026-12-25)."""
        if not self._roster_monitor().has_signature_candidate:
            self._team_signature_hold_since = None
            return False
        now = clock.now()
        if self._team_signature_hold_since is None:
            self._team_signature_hold_since = now
        if now - self._team_signature_hold_since >= self.TEAM_SIGNATURE_HOLD_TIMEOUT:
            return False
        self.click(action_name="team_confirm_attack", interval=0.2)
        time.sleep(0.05)
        return True

    def lw_combat_run(self):
        """Run the upstream combat session with LW team-reload recovery."""
        from src.combat.BaseCombatTask import NotInCombatException

        ret = False
        if not self.scene.is_in_team(self.is_in_team):
            return
        if not self.in_combat():
            return

        self._last_team_recheck = 0.0
        self._team_signature_hold_since = None
        try:
            self.combat_session.use_ultimate = self.config.get(self.CONF_USE_ULT, True)
            # Opening actions can lose combat too; their session must be cleaned up.
            ret = True
            retarget_turn = self.config.get(getattr(self, "CONF_RETARGET_TURN", ""), False)
            # RU 脱战旋转索敌包住整场; 开局动作仍在队伍热重载监视之外执行.
            with self.retarget_turn_policy(enable=retarget_turn):
                self.begin_combat_session()
                watch = self.LW_TEAM_RELOAD_DURING_COMBAT
                with self.team_reload_watch() if watch else nullcontext():
                    while self.in_combat():
                        try:
                            if watch and not self._reload_if_team_size_changed():
                                time.sleep(self.TEAM_RELOAD_WAIT_INTERVAL)
                                continue
                            if abort_reason := self.lw_combat_abort_reason():
                                self.log_info(f"战斗中止: {abort_reason}")
                                break
                            if watch and self._lw_hold_for_new_team():
                                continue
                            current_char = self.get_current_char()
                            if current_char is None:
                                self.log_info("current char missing during combat, reload chars")
                                if not self._reload_combat_team():
                                    time.sleep(self.TEAM_RELOAD_WAIT_INTERVAL)
                                continue
                            self.lw_early_heavy_settle(current_char)
                            current_char.perform()
                        except TeamReloadRequested as e:
                            self.lw_release_early_heavy("team reload")
                            logger.info(
                                "auto_combat_task_team_changed "
                                f"{int(clock.now() - self.combat_session.combat_start)} {e}"
                            )
                            if not self._reload_combat_team(e.change):
                                time.sleep(self.TEAM_RELOAD_WAIT_INTERVAL)
                            continue
        except NotInCombatException as e:
            logger.info(
                "auto_combat_task_out_of_combat "
                f"{int(clock.now() - self.combat_session.combat_start)} {e}"
            )
        finally:
            self.lw_release_early_heavy("combat loop ended")
            if ret:
                self.combat_end()

    def lw_combat_abort_reason(self) -> str | None:
        """A task's reason to leave the combat loop before the fight ends; None goes on."""
        return trigger_yield_reason(self)

    def _reload_combat_team(self, change: TeamRosterChange | None = None) -> bool:
        if change is not None and self._commit_signature_roster_change(change):
            self._in_combat = True
            self.switch_to_combat_start_char()
            return True

        if self.lw_reload_chars_full_scan():
            self._in_combat = True
            # [lw] Team reload resumes the existing combat session. One-shot opening
            # actions, such as Zankou yellow E, must not run a second time.
            self.switch_to_combat_start_char()
            return True

        if self.chars and self.get_current_char() is not None:
            self.log_info("team reload failed, keep previous valid team")
            return True

        self.log_info("team reload pending, skip combat action this tick")
        return False

    def _commit_signature_roster_change(self, change: TeamRosterChange) -> bool:
        if change.kind != "signature" or not isinstance(change.detail, tuple):
            return False
        if len(change.detail) != 2:
            return False

        snapshot, observed_chars = change.detail
        if not isinstance(snapshot, TeamIdentitySnapshot) or not isinstance(
            observed_chars, tuple
        ):
            return False
        if not observed_chars or len(observed_chars) != len(snapshot.char_ids):
            return False
        if tuple(char.char_id for char in observed_chars) != snapshot.char_ids:
            return False

        indices_to_detect = [
            char.index for char in observed_chars if char.element is Element.DEFAULT
        ]
        if indices_to_detect:
            detected_elements = self.load_chars_element(indices_to_detect)
            for index in indices_to_detect:
                observed_chars[index].element = detected_elements.get(index, Element.DEFAULT)

        self.log_info("commit confirmed team signature without another recognition pass")
        return self._commit_loaded_chars(list(observed_chars), snapshot.current_index)

    def _reload_if_team_size_changed(self) -> bool:
        now = clock.now()
        recheck_interval = (
            self.TEAM_SIGNATURE_CANDIDATE_CHECK_INTERVAL
            if self._roster_monitor().has_signature_candidate
            else self.TEAM_RECHECK_INTERVAL
        )
        if now - self._last_team_recheck < recheck_interval:
            return True
        self._last_team_recheck = now

        in_team, current_index, count = self.in_team()
        snapshot = self._normalize_team_snapshot(
            in_team, current_index, count, source="team size check"
        )
        if snapshot is None:
            self._roster_monitor().clear_size()
            return True
        current_index, count = snapshot
        if count == self.team_size:
            self._roster_monitor().clear_size()
            self.check_team_signature_changed_during_combat(now)
            return True

        reliable_expansion = count <= self.team_size or self.is_reliable_team_expansion(count)
        status, change = self._roster_monitor().observe_size(
            expected_count=self.team_size,
            observed_count=count,
            now=now,
            confirm_interval=self.TEAM_CHANGE_CONFIRM_INTERVAL,
            reliable_expansion=reliable_expansion,
        )
        if count < self.team_size and self._reject_shrink_with_visible_removed_slot(
            count,
            log_candidate=status == "candidate",
        ):
            return True
        if status == "ignored_expansion":
            self.log_info(
                f"team size expansion ignored during combat {self.team_size} -> {count}"
            )
            return True

        if change is not None:
            self.log_info(f"team size changed during combat {self.team_size} -> {count}")
            raise TeamReloadRequested(change)
        return True

    def _reject_shrink_with_visible_removed_slot(
        self,
        observed_count: int,
        *,
        log_candidate: bool = False,
    ) -> bool:
        """Keep the roster when an allegedly removed portrait is still visible."""

        removed = [
            (index, safe_get(self.chars, index)) for index in range(observed_count, self.team_size)
        ]
        on_field = [
            index for index, char in removed if getattr(char, "is_current_char", False) is True
        ]
        if on_field:
            # The character acting on field has not left the team (live: Requiem on field
            # scored 0.31-0.34, cause unknown; her G does not change the portrait). Whatever
            # redrew it may outlast the stint, so it stays untrusted for this roster.
            for index in on_field:
                setattr(self.chars[index], "lw_portrait_seen_redrawn", True)
            self._roster_monitor().clear_size()
            self.log_info(
                f"team shrink ignored {self.team_size} -> {observed_count}; "
                f"slot {on_field[0] + 1} is the character on field"
            )
            return True
        changed = [index for index, char in removed if _portrait_unreliable(char)]
        if changed:
            self._roster_monitor().clear_size()
            slot_text = ", ".join(str(index + 1) for index in changed)
            self.log_info(
                f"team shrink ignored {self.team_size} -> {observed_count}; "
                f"slot {slot_text} portrait changed by its character state"
            )
            return True

        try:
            scores = self.lw_dump_char_slot_scores()
        except Exception as error:
            self.log_info(f"team shrink portrait verification failed: {error}")
            return False

        retained_slots = [
            index
            for index in range(observed_count, self.team_size)
            if safe_get(scores, index, 0.0) >= self.TEAM_SHRINK_RETAINED_SLOT_THRESHOLD
        ]
        if not retained_slots:
            if log_candidate:
                score_text = ", ".join(f"slot{i + 1}={score:.2f}" for i, score in enumerate(scores))
                self.log_info(
                    f"team shrink candidate {self.team_size} -> {observed_count}; "
                    f"portrait scores [{score_text}]"
                )
            return False

        self._roster_monitor().clear_size()
        slot_text = ", ".join(str(index + 1) for index in retained_slots)
        self.log_info(
            f"team shrink ignored {self.team_size} -> {observed_count}; "
            f"removed slot portrait still visible: {slot_text}"
        )
        return True

    # ---------- 队伍加载(弱识别防抖) ----------

    def _fixed_slot_has_char(self, fixed_slots, index: int) -> bool:
        fixed_slot = safe_get(fixed_slots, index)
        if not isinstance(fixed_slot, dict):
            return False
        # 上游schema v5后固定槽字段为char_id(原char_name), 读旧键恒False→固定槽被当未知槽
        return bool(str(fixed_slot.get("char_id", "") or "").strip())

    def _is_unknown_char(self, char: "BaseChar") -> bool:
        if type(char) is not BaseChar:
            return False
        char_id = str(getattr(char, "char_id", "") or "").strip()
        char_name = str(getattr(char, "char_name", "") or "").strip()
        return char_id in {"", "unknown"} and char_name in {"", "default", "unknown"}

    def _warm_up_background_mouse(self):
        """开战(换队加载成功)时预热后台鼠标状态。LauncherTask 每次"Switching capture to game
        window"都会重建 interaction, bg_mouse_pos 归零成 (0,0)/目标 hwnd 丢失——重建后的第一场
        战斗里 combo 的 PostMessage 左键会打到窗口左上角, 游戏不响应(实测: 程序启动/暂停重启后
        第一把双4a只出闪避那一下)。此刻 load_chars 刚截图成功, width/height 必然有效, 用画面
        中心坐标把 bg_mouse_pos/_dynamic_target_hwnd/激活状态热身一次。"""
        try:
            itx = self.executor.interaction
            itx.update_mouse_pos(round(self.width * 0.5), round(self.height * 0.5))
        except Exception as e:
            self.log_debug(f"warm_up_background_mouse failed: {e}")

    def _get_fixed_slots(self):
        fixed_team = CustomCharManager().get_fixed_team()
        return fixed_team.get("slots", []) if fixed_team.get("enabled", False) else []

    def _is_weak_single_unknown_team(self, chars: list["BaseChar"], fixed_slots) -> bool:
        if len(chars) != 1 or self._fixed_slot_has_char(fixed_slots, 0):
            return False
        char = chars[0]
        return self._is_unknown_char(char)

    def _is_weak_unknown_expansion(
        self,
        chars: list["BaseChar"],
        fixed_slots,
        previous_count: int,
    ) -> bool:
        if previous_count <= 0 or len(chars) <= previous_count:
            return False
        for index in range(previous_count, len(chars)):
            if not self._fixed_slot_has_char(fixed_slots, index) and self._is_unknown_char(
                chars[index]
            ):
                return True
        return False

    def is_reliable_team_expansion(self, count: int) -> bool:
        fixed_slots = self._get_fixed_slots()
        for index in range(self.team_size, count):
            if self._fixed_slot_has_char(fixed_slots, index):
                continue
            char = self._do_load_char(index, fixed_slots)
            if self._is_unknown_char(char):
                return False
        return True

    def _expand_initial_snapshot_from_portraits(self, count: int, fixed_slots) -> int:
        """Cross-check a first roster snapshot against custom portrait recognition."""

        if self.team_size or fixed_slots:
            return count

        expanded_count = count
        for index in range(count, 4):
            char = self._do_load_char(index, fixed_slots)
            if (
                self._is_unknown_char(char)
                or char.confidence < self.INITIAL_ROSTER_PORTRAIT_THRESHOLD
            ):
                break
            expanded_count = index + 1

        if expanded_count != count:
            self.log_info(
                f"load_chars initial snapshot expanded by portrait recognition "
                f"{count} -> {expanded_count}"
            )
        return expanded_count

    def lw_reload_chars_full_scan(self) -> bool:
        """RU ``load_chars`` (with its external-error reporting) forced to a full scan."""
        self._lw_force_full_scan = True
        try:
            return self.load_chars()
        finally:
            self._lw_force_full_scan = False

    def lw_load_chars(self, preserve_on_weak=True, force_full_scan=False) -> bool:
        """load_chars 的唯一实现：快照重试 + unknown 防抖重试/保留旧队伍。"""
        ret = False
        now = time.perf_counter()
        self.load_hotkey()
        snapshot = self._get_valid_team_snapshot(source="load_chars", retry=True)
        if snapshot is None:
            return ret

        current_index, count = snapshot
        fixed_slots = self._get_fixed_slots()
        count = self._expand_initial_snapshot_from_portraits(count, fixed_slots)
        self.log_info(f"load_chars count {count} current_index {current_index}")
        self.info_set("闪避情况", self._lw_sound_dodge_status)
        resnap_weak_single_unknown = True
        while True:
            restart_with_new_snapshot = False
            for attempt in range(self.LOAD_CHARS_WEAK_RETRY + 1):
                new_chars = []
                indices_to_detect = []
                for i in range(count):
                    char = self._do_load_char(
                        i,
                        fixed_slots,
                        allow_old_char_fast_path=not force_full_scan,
                    )
                    new_chars.append(char)
                    if char.element is Element.DEFAULT:
                        indices_to_detect.append(i)

                if indices_to_detect:
                    detected_elements = self.load_chars_element(indices_to_detect)
                    for i in indices_to_detect:
                        new_chars[i].element = detected_elements.get(i, Element.DEFAULT)

                weak_single_unknown = self._is_weak_single_unknown_team(new_chars, fixed_slots)
                if weak_single_unknown and resnap_weak_single_unknown:
                    resnap_weak_single_unknown = False
                    recovered_snapshot = self._get_valid_team_snapshot(
                        source="load_chars weak single unknown",
                        retry=True,
                        reject_snapshot=lambda team_snapshot: team_snapshot[1] == 1,
                        window=self.WEAK_SINGLE_RESNAP_WINDOW,
                    )
                    if recovered_snapshot is not None:
                        current_index, count = recovered_snapshot
                        self.log_info(
                            f"load_chars weak single unknown recovered team snapshot "
                            f"count {count} current_index {current_index}"
                        )
                        restart_with_new_snapshot = True
                        break

                weak_unknown_expansion = self._is_weak_unknown_expansion(
                    new_chars,
                    fixed_slots,
                    previous_count=self.team_size,
                )
                if (weak_single_unknown or weak_unknown_expansion) and attempt < self.LOAD_CHARS_WEAK_RETRY:
                    self.log_info(
                        f"load_chars weak unknown retry {attempt + 1}/{self.LOAD_CHARS_WEAK_RETRY}"
                    )
                    time.sleep(self.LOAD_CHARS_WEAK_RETRY_INTERVAL)
                    continue

                weak = weak_single_unknown or weak_unknown_expansion
                if weak and preserve_on_weak and self.chars:
                    kind = "single unknown" if weak_single_unknown else "unknown expansion"
                    if getattr(self, "_in_combat", False):
                        self.log_info(f"load_chars weak {kind} ignored, keep previous team")
                        ret = False
                        break
                    # A fresh combat start must never refuse to fight: returning False here
                    # retried forever (2026-12-17). An unrecognized portrait at a combat start
                    # is usually a character with no config, which plays as the default char;
                    # self.chars belongs to an earlier fight and may be someone else.
                    self.log_info(f"load_chars weak {kind} at combat start, use new team")

                ret = self._commit_loaded_chars(new_chars, current_index)
                break

            if restart_with_new_snapshot:
                continue
            break

        logger.debug(f"load_chars cost {time.perf_counter() - now:.3f}s")
        return ret

    def _commit_loaded_chars(self, chars: list["BaseChar"], current_index: int):
        current_index = self._lw_check_field_index(chars, current_index)
        self._roster_monitor().reset()
        self._last_team_change_check = 0.0
        self._last_team_signature_check = 0.0
        self.clear_element_reactions()  # 上游改名(原clear_element_ring_reactions)
        elements = [char.element for char in chars]
        carried_state = self._lw_export_combat_state(getattr(self, "chars", None))
        self.chars = chars
        self.combat_planner.reset(self.chars)  # 上游planner架构要求换队后重置(record_switch等仍走planner)
        self.info_set("char elements", elements)

        self.info_set("chars", [])
        for char in self.chars:
            if char is not None:
                char.reset_state()
                self._lw_import_combat_state(char, carried_state)
                char.is_current_char = char.index == current_index
                name = char.char_name
                conf = char.confidence
                elem = char.element
                self.log_info(f"load char success {char} {name} {conf:.2f} {elem}")
                template_name = self.lw_char_implementation_name(char)
                self.info_add_to_list("chars", f"{char.char_name}: {template_name}")

        if self.team_size > 0:
            self._apply_sound_config()
            self._warm_up_background_mouse()
            return True
        return False

    def _lw_export_combat_state(self, chars) -> dict:
        """Keep per-character combat records across a mid-combat roster reload.

        A misread portrait can drop and re-add a teammate during a fight; the reload
        rebuilds or resets characters, which must not forget records such as Zankou's
        stored flame. Records of characters missing from one reload stay in the pool so
        they come back with the teammate; a new combat starts from an empty pool.
        """

        if not getattr(self, "_in_combat", False):
            # A new combat: the retained roster belongs to the previous fight.
            self._lw_combat_state_pool = {}
            return self._lw_combat_state_pool
        pool = getattr(self, "_lw_combat_state_pool", None) or {}
        for char in chars or ():
            if char is None:
                continue
            state = {"last_ultimate_time": getattr(char, "last_ultimate_time", -1)}
            export = getattr(char, "lw_export_combat_state", None)
            if callable(export):
                state.update(export())
            pool[type(char)] = state
        self._lw_combat_state_pool = pool
        return pool

    @staticmethod
    def _lw_import_combat_state(char, pool) -> None:
        state = pool.get(type(char))
        if not state:
            return
        char.last_ultimate_time = max(
            getattr(char, "last_ultimate_time", -1), state.get("last_ultimate_time", -1)
        )
        restore = getattr(char, "lw_import_combat_state", None)
        if callable(restore):
            restore(state)

    def lw_preferred_reaction_target(self, source_char):
        """Character-team preference for the ring reaction target, or None for RU's pick."""

        from src.lw.blackbird_sub_dps import preferred_reaction_target

        target = preferred_reaction_target(source_char)
        if target is None or getattr(target, "is_dead", False):
            return None
        return target if self.lw_reaction_target_allowed(target) else None

    def lw_char_implementation_name(self, char: "BaseChar") -> str:
        """Return a localized display name for a loaded character implementation."""

        impl_id = str(getattr(char, "impl_id", "") or "").strip()
        if not impl_id:
            return "BaseChar"

        from src.char.core.CharRegistry import char_registry

        entry = char_registry.get(impl_id)
        if entry is not None:
            return entry.cn_name if self.is_chinese() else entry.en_name

        return CustomCharManager().get_impl_name(impl_id) or impl_id
