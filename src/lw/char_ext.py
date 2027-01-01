# [lw] BaseChar 的用户扩展: 技能打断恢复、空闲平A填充、输入模式重试和大招演出保护等。
# 接线: class BaseChar(CharExtMixin), self 即角色实例。
from typing import TYPE_CHECKING
from src.lw.game_clock import STOP_SEEN_LATE, STOP_SHORTEST
from src.utils import clock

if TYPE_CHECKING:
    from src.char.BaseChar import BaseChar

    _CharProxy = BaseChar
else:

    class _CharProxy:
        pass


class CharExtMixin(_CharProxy):
    ULTIMATE_COMBAT_SETTLE_TIMEOUT = 2.5
    INTRO_ENTRY_ABILITY_DELAY = 1.0
    IDLE_FILL_ATTACK_INTERVAL = 0.1
    SKILL_INPUT_MODE_RETRY_DELAY = 0.12
    SKILL_SETTLE_MAX_DURATION = 0.5
    SKILL_SETTLE_INTERVAL = 0.1
    SKILL_SETTLE_MIN_ON_CD = 1.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lw_entry_started_at = -1.0

    TEAM_HUD_CONFIRM_CHECKS = 5
    TEAM_HUD_CONFIRM_INTERVAL = 0.02
    # Since the key: the false ends came by 1.3s, logged whole cutscenes take 1.9s or more.
    TEAM_HUD_CONFIRM_BEFORE = 1.6

    def lw_team_hud_back(self, animated: bool, start) -> bool:
        """Whether the team HUD shows; early in a cutscene it has to stay on for a while.

        A picture inside a cutscene can pass for the HUD for a moment. Live 2026-12-26
        00:22:49 (and 12-25 06:04:53) Sakiri's Q counted as over 1.2s early: her E went into
        the cutscene, every off-field ultimate read as not ready, and a ring reaction took
        the switch that was Blackbird's. Confirming every end cost about 0.25s per ultimate
        (battle reports 2026-12-26), so only one too early to be the end is confirmed.
        """

        if not self.task.is_in_team():
            return False
        early = not start or self.clock.now() - start < self.TEAM_HUD_CONFIRM_BEFORE
        if animated and early:
            for _ in range(self.TEAM_HUD_CONFIRM_CHECKS):
                self.sleep(self.TEAM_HUD_CONFIRM_INTERVAL, checks=self.SleepChecks.NONE)
                if not self.task.is_in_team():
                    self.logger.info("team hud flashed inside a cutscene; still waiting")
                    return False
        return True

    def lw_ultimate_held(self) -> bool:
        """Read as not ready: the Blackbird overlap test switch, or a Q kept for Nitsa's round."""

        from src.lw.blackbird_coaxis import team_ultimates_held
        from src.lw.nitsa_main_dps import nitsa_holds_ultimate

        return team_ultimates_held(self) or nitsa_holds_ultimate(self)

    def lw_ultimate_lit(self) -> bool:
        """The game's own Q icon after a cast, whatever the team rules hold back.

        ``available`` reads a held Q as not ready. Right after Sakiri's Q that ended the wait
        for the time stop after 0.1s instead of 1.2s, and the hold of her E fell into the stop
        and came out as the tap (33 of 44 casts, 2026-12-27; never in Zankou's team).
        """

        if self.lw_ultimate_held():
            return self.task.available("ultimate", check_cd=False)
        return self.available("ultimate", check_cd=False)

    def lw_switch_in_started(self):
        """The switch key went out: overlaps count from here, not from the confirmed switch."""

        self.switch_in_key_at = self.now()

    def lw_portrait_unreliable(self) -> bool:
        """True while a character state redraws the team portrait; team shrink is ignored."""

        return False

    LW_ULTIMATE_STOP: float | None = None  # how long her Q stops the fight, if it is known

    def lw_ultimate_stop(self, measured: float) -> float:
        known = self.LW_ULTIMATE_STOP
        return measured - STOP_SEEN_LATE if known is None else known

    def lw_note_ultimate_stop(self, start, measured) -> None:
        """Live 2027-01-02 03:48:33 Daffodill's Q counted as cast after 1.1s without a cutscene.

        The battle report has no stop there.
        """

        if measured >= STOP_SHORTEST:
            self.task.lw_game_clock().add_stop(start, self.lw_ultimate_stop(measured))

    def lw_skill_went_out(self) -> None:
        """Her E is out: its cooldown runs from here, whoever pressed it and by which way.

        The number shows up to 1s later. Who left before that kept the last reading, "ready",
        off field: Nitsa 110 times out of 159, Iroi 16 out of 71 (logs to 2027-01-02).
        """

        cooldown = self.lw_skill_cooldown_hint()
        if cooldown is not None:
            self.task.note_skill_on_cd(self.index, cd=cooldown)

    def _lw_skill_number_missing(self) -> bool:
        """Cast with a dark icon, and no number to go by yet."""

        return self.task.skill_ocr_raw(self.index) is None and not self.task.box_highlighted(
            "skill"
        )

    def lw_skill_cooldown_hint(self):
        """返回技能结算使用的标称 CD；未知角色交给 CombatExt 的保守占位。"""

        return getattr(self, "SKILL_COOLDOWN", None)

    def lw_click_skill_with_settlement(self, cooldown=None, max_duration=None, **kwargs):
        """Run the current RU skill action with an LW-only settlement override."""

        sentinel = object()
        previous = getattr(self, "_lw_skill_settle_options", sentinel)
        self._lw_skill_settle_options = (cooldown, max_duration)
        try:
            return self.click_skill(**kwargs)
        finally:
            if previous is sentinel:
                del self._lw_skill_settle_options
            else:
                self._lw_skill_settle_options = previous

    def lw_after_skill_action(self, result, clicked, animated, down_time):
        """Apply LW dodge-settlement only after a non-animated successful skill."""

        if clicked:
            # CD 对照诊断用: 切上场后自己放了技能, 在场读数就是新 CD, 不能拿来对照推算。
            self.lw_last_skill_press_at = result.action_time or self.clock.now()
            if self.lw_skill_cooldown_hint() is not None and self._lw_skill_number_missing():
                self.lw_skill_went_out()
        if not clicked or animated:
            return
        cooldown, max_duration = getattr(
            self,
            "_lw_skill_settle_options",
            (self.lw_skill_cooldown_hint(), None),
        )
        self.settle_skill_after_cast(
            result.action_time,
            cooldown,
            max_duration=max_duration,
            down_time=down_time,
        )

    def lw_strict_route_wait(self) -> bool:
        """Run this character's own wait while a strict route waits on her; False: RU's."""

        return False

    def lw_action_gives_up(self, action_type, result, now) -> bool:
        """Stop pressing an action that shows no effect although its icon stays ready."""

        return False

    def settle_skill_after_cast(
        self,
        cast_at,
        cooldown=None,
        max_duration=None,
        down_time=None,
    ):
        """技能发键后发生闪避时，确认是否进 CD；未放出则在短窗口内补发。

        这是所有角色都会遇到的输入恢复问题，由 BaseChar.click_skill 统一触发。
        ResourceSupportMixin 的资源缓存和 Requiem 的长短 CD/下场判断仍留在各自业务层。
        """
        if not self.is_current_char:
            return False

        # 放招瞬间触发的闪避可能还在队列中，先落地再判断，避免紧接切人时漏检。
        self.task.flush_pending_dodge()
        if not (cast_at > 0 and self.task.last_dodge_time() >= cast_at):
            return False

        down_time = 0.05 if down_time is None else down_time
        duration = self.SKILL_SETTLE_MAX_DURATION if max_duration is None else max_duration
        self.logger.info("放招后触发闪避, 留场结算技能(校准/补放)")
        deadline = clock.now() + duration
        while clock.now() < deadline:
            self.task.next_frame()
            # 只认本帧 OCR 原始 CD；推算 CD 会被刚写入的标称值污染。
            raw = self.task.skill_ocr_raw(self.index)
            if raw is not None and raw >= self.SKILL_SETTLE_MIN_ON_CD:
                self.logger.info(f"放招后结算: 技能已进CD, 校准为真实CD={raw:.1f}s")
                return True

            self.send_skill_key(down_time=down_time)
            self.task.note_skill_on_cd(self.index, cd=cooldown)
            self.normal_attack()
            self.sleep(self.SKILL_SETTLE_INTERVAL)

        self.task.note_skill_ready(self.index)
        self.logger.info("放招后结算: 超时仍就绪(没放出), 锚为就绪等下次")
        return False

    def fill_idle_attack(self, interval=None):
        current_char = self.task.get_current_char(raise_exception=False)
        if current_char is not self:
            return False
        if self.task.in_animation or not self.task.is_in_team():
            return False
        interval = self.IDLE_FILL_ATTACK_INTERVAL if interval is None else interval
        self.click(action_name=f"{self.name}_idle_fill_attack", interval=interval)
        return True

    def _click_during_ultimate_unfreeze(self):
        # 大招演出/时停解除前，队伍与目标 UI 会短暂消失。这里处在 skip_sleep_checks
        # 保护区内，只做填充点击；完整战斗检测交给大招动作返回后的外层战斗循环。
        self.click_with_interval()

    def _current_char_still_self(self):
        return self.task.get_current_char(raise_exception=False) is self

    def _skill_still_available_after_input_mode_delay(self):
        self.sleep(self.SKILL_INPUT_MODE_RETRY_DELAY, checks=self.SleepChecks.NONE)
        self.task.next_frame()
        # 带动画技能按键后可能先隐藏队伍/目标 UI, 再由 RU 动作循环确认 animation。
        # 只在仍处于队伍画面时做战斗检查, 避免把正常演出误判为脱战。
        if self.task.is_in_team():
            self.check_combat()
        return (
            self._current_char_still_self()
            and not self.task.in_animation
            and self.task.is_in_team()
            and self.skill_available()
        )

    def lw_skill_send_action(self, down_time):
        """click_skill 的发键动作: 首次按键后若技能仍就绪(输入模式没吃到键), 重试一次。"""
        state = {"retry_used": False}

        def send_skill_action():
            self.lw_last_skill_press_at = self.clock.now()
            sent = self.send_skill_key(
                down_time=down_time, action_name="skill_send", interval=0.25
            )
            if sent is False or state["retry_used"]:
                return sent
            if not self._skill_still_available_after_input_mode_delay():
                return sent

            state["retry_used"] = True
            self.logger.info("skill still available after first key press, retry input mode once")
            self._skill_available = False
            return self.send_skill_key(down_time=down_time)

        return send_skill_action
