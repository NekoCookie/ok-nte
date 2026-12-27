
from src.char.BaseChar import BaseChar
from src.combat.planner import (
    ActionSlot,
    ActionTag,
    ExpectedEntry,
    FieldClaim,
    FieldPreference,
    RoleProfile,
)
from src.combat.planner import Role as PlannerRole
from src.lw.coaxis import coaxis_idle_allowed, sleep_to_beat
from src.lw.combat_test_policy import LWCombatTestPolicyMixin
from src.lw.field_claim_ext import lw_preemptive_field_claim
from src.lw.nitsa_main_dps import (
    nitsa_allows_switch_in,
    nitsa_skips_sakiri_skill,
    nitsa_wants_field,
    nitsa_wants_skill_first,
)
from src.lw.resource_support import ResourceSupportMixin
from src.utils import clock


class MainDps(LWCombatTestPolicyMixin, BaseChar):
    """Generic on-field damage dealer template."""

    IDLE_ATTACK_DURATION = 2.5
    IDLE_ATTACK_INTERVAL = 0.1

    def _is_support(self, char):
        return char is not None and char.describe_role().role != PlannerRole.MAIN_DPS

    def describe_role(self):
        # planner 定位: 主C(靠 field_time 站场输出)。
        return RoleProfile(
            role=PlannerRole.MAIN_DPS,
            field_preference=FieldPreference.MAIN_DPS,
            max_field_time=self.IDLE_ATTACK_DURATION,
        )

    def combat_plan(self):
        """大招/技能独立 action，idle 平A 作为一个 LEGACY_COMBO 动作。

        entry 编排放大招→技能→没招则 idle。让位辅助由 planner 切人评分负责，
        idle 执行体内部也保留让位检查兜底。
        """
        ultimate = self.click_ultimate_action(
            reason="main dps ultimate ready",
            can_execute=lambda _: not self.lw_skills_disabled_for_test(),
        )
        skill = self.click_skill_action(
            reason="main dps skill ready",
            can_execute=lambda _: not self.lw_skills_disabled_for_test(),
        )
        idle = self.planner_action(
            tags={ActionTag.LEGACY_COMBO, ActionTag.DAMAGE, ActionTag.FIELD_TIME},
            slot=ActionSlot.LEGACY_COMBO,
            execute=lambda _: self.idle_normal_attack(),
            name=f"{self}_idle_combo",
            reason="main dps idle field time",
            priority_ready=lambda _: False,  # idle 不主动抢切人, 靠 describe_role 的 field_time 站场
        )

        def entry():
            if self.lw_skills_disabled_for_test():
                yield idle
                return
            used_ultimate = bool((yield ultimate))
            used_skill = bool((yield skill))
            if not used_ultimate and not used_skill:
                yield idle

        return self.plan(ultimate, skill, idle, entry=entry)

    def _has_resource(self, char):
        if char is None:
            return False
        if hasattr(char, "has_confirmed_resource"):
            if char.has_confirmed_resource():
                return True
            # 技能就绪(可靠锚点)也算"有资源",让主C让位、就绪技能被及时服务。
            if hasattr(char, "has_skill_resource") and char.has_skill_resource():
                return True
            return False
        return char.skill_available() or char.ultimate_available()

    def _needs_probe(self, char):
        return (
            char is not None
            and hasattr(char, "needs_resource_probe")
            and char.needs_resource_probe()
        )

    def support_has_resource(self):
        return any(
            self._is_support(char) and self._has_resource(char)
            for char in self.task.chars
            if char != self
        )

    def support_needs_probe(self):
        return any(
            self._is_support(char) and self._needs_probe(char)
            for char in self.task.chars
            if char != self
        )

    def should_yield_to_support(self, include_probe=True):
        return self.support_has_resource() or (include_probe and self.support_needs_probe())

    def should_stay_on_field(self):
        return (
            self.is_current_char
            and coaxis_idle_allowed(self)
            and not self.should_force_off_field()
            and not self.is_cycle_full()
            and not self.should_yield_to_support()
            and not nitsa_wants_field(self)
        )

    def should_force_off_field(self):
        return False

    def idle_normal_attack(self, duration=None):
        start = clock.now()
        duration = self.IDLE_ATTACK_DURATION if duration is None else duration
        while clock.now() - start < duration:
            if self.should_yield_to_support():
                self.logger.info("support ready while main dps idle attacking")
                return
            tick = self.now()
            self.normal_attack()
            sleep_to_beat(self, tick, self.IDLE_ATTACK_INTERVAL)

    def switch_next_char(self, post_action=None, free_intro=False):
        if self.should_stay_on_field():
            self.logger.debug("main dps stays on field during team downtime")
            return
        super().switch_next_char(post_action=post_action, free_intro=free_intro)


class BuffSupport(LWCombatTestPolicyMixin, ResourceSupportMixin, BaseChar):
    """增益辅助模板：确认有资源时先入场铺 buff，再把输出窗口交给主 C。"""

    def _support_setting_enabled(self, config_key):
        """读取角色自定义配置的辅助调度开关; 拿不到配置时用角色配置的代码默认值。"""
        from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask

        default = RequiemCombatConfigTask.DEFAULT_CONFIG[config_key]
        task = getattr(self, "task", None)
        get_task_by_class = getattr(task, "get_task_by_class", None)
        if not callable(get_task_by_class):
            return bool(default)
        config_task = get_task_by_class(RequiemCombatConfigTask)
        config = getattr(config_task, "config", None)
        if not hasattr(config, "get"):
            return bool(default)
        return bool(config.get(config_key, default))

    def should_switch_for_ready_skill(self):
        from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask

        return self._support_setting_enabled(
            RequiemCombatConfigTask.CONF_SUPPORT_SKILL_SWITCH
        )

    def lw_can_switch_in(self):
        return nitsa_allows_switch_in(self)

    def click_ultimate(self, *args, **kwargs):
        """[lw] Haniel in Nitsa's round: E first, and Q only once E is on cooldown.

        Her Q stops the clock of the speaker her E throws, so its attack buff (about +200 for
        the team) lasts about 22s (user 2026-12-27). Q 0.5s after the E key lost the
        speaker three times out of three: the key was dropped or the throw was cut off.
        """

        if nitsa_wants_skill_first(self) and self.skill_available():
            self._execute_support_skill()
        return super().click_ultimate(*args, **kwargs)

    def click_skill(self, down_time=0.05, post_sleep=0, send_click=True, time_out=0):
        """[lw] No normals between the E keys of Haniel in Nitsa's round.

        RU clicks a normal 0.01s before each key. In the reports of 2026-12-27 up to four of them
        came out before her E, which then hit 2.0s after the switch key instead of 1.0s.
        """

        return super().click_skill(
            down_time=down_time,
            post_sleep=post_sleep,
            send_click=send_click and not nitsa_wants_skill_first(self),
            time_out=time_out,
        )

    def describe_role(self):
        # [lw] A buff support with no available resource must yield the field to damage dealers.
        return RoleProfile(
            role=PlannerRole.SUPPORT,
            field_preference=FieldPreference.SUPPORT,
            max_field_time=0,
        )

    def ultimate_buff_pending(self):
        """大招就绪、待上场铺，用于发布环合前的 preemptive FieldClaim。"""
        if not self.team_has_main_dps() or self.recently_used_ultimate():
            return False
        return self.ultimate_ready_now()

    def combat_start_resource_observation(self):
        """仅用于开场稳定门控：技能/RU 真值优先，LW 几何识别保留三态 UI 观察。"""

        if self.recently_used_resource():
            return False
        if self.has_skill_resource() or self.ultimate_ready_now():
            return True
        if self.is_current_char:
            return False
        return self.task.off_field_ultimate_ready(self.index)

    def resource_field_claims(self, needs_probe):
        from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask

        if self.ultimate_buff_pending():
            if self._support_setting_enabled(
                RequiemCombatConfigTask.CONF_SUPPORT_ULTIMATE_PREEMPTION
            ):
                return [
                    lw_preemptive_field_claim(
                        source=self,
                        reason="support ultimate buff pending",
                        expected_entry=ExpectedEntry(slot=ActionSlot.ULTIMATE),
                    )
                ]
            return [FieldClaim.high(source=self, reason="support ultimate buff pending")]
        if self.has_skill_resource():
            if not self.should_switch_for_ready_skill():
                return []
            if self._support_setting_enabled(
                RequiemCombatConfigTask.CONF_SUPPORT_SKILL_PREEMPTION
            ):
                return [
                    lw_preemptive_field_claim(
                        source=self,
                        reason="support skill resource ready",
                        expected_entry=ExpectedEntry(slot=ActionSlot.SKILL),
                    )
                ]
            return [self.skill_resource_claim()]
        if needs_probe:
            return [FieldClaim.high(source=self, reason="support resource probe due")]
        return []

    def skill_resource_claim(self):
        """How hard a ready support E asks for the field (without the preemption setting)."""

        return FieldClaim.high(source=self, reason="support skill resource ready")


class HealSupport(LWCombatTestPolicyMixin, ResourceSupportMixin, BaseChar):
    """治疗模板与增益辅助平级，共用资源检测和执行骨架，但保持最低切人优先级。

    只有当主C没爆发、且增益辅助也没资源时，治疗资源才参与 planner 评分。

    `_higher_priority_busy()` 是治疗自己的门控，不影响增益辅助的 claim 策略。
    """

    def describe_role(self):
        # planner 无 HEALER 定位。max_field_time=0 让治疗无资源时完全不参与普通驻场；
        # 有资源时靠低 claim 入场，SUPPORT 权重使其刚好压过主C空闲驻场、仍低于真实终结技。
        return RoleProfile(
            role=PlannerRole.SUPPORT,
            field_preference=FieldPreference.SUPPORT,
            max_field_time=0,
        )

    def _higher_priority_busy(self):
        """主C有爆发(技能/大招就绪),或别的非治疗辅助有资源/待探测 = 有更高优先级要上,治疗让位。"""
        for char in self.task.chars:
            if char is None or char is self:
                continue
            if char.describe_role().role == PlannerRole.MAIN_DPS:
                if char.skill_available() or char.ultimate_available():
                    return True
            elif isinstance(char, BuffSupport):
                if (
                    char.has_confirmed_resource()
                    or char.has_skill_resource()
                    or char.needs_resource_probe()
                ):
                    return True
        return False

    def has_confirmed_resource(self):
        if self._higher_priority_busy():
            return False
        return super().has_confirmed_resource()

    def has_skill_resource(self):
        if self._higher_priority_busy():
            return False
        return super().has_skill_resource()

    def needs_resource_probe(self):
        if self._higher_priority_busy():
            return False
        return super().needs_resource_probe()

    def resource_field_claims(self, needs_probe):
        if self.has_skill_resource():
            return [FieldClaim.low(source=self, reason="heal skill resource ready")]
        if needs_probe:
            return [FieldClaim.low(source=self, reason="heal resource probe due")]
        return []


class SakiriBuffSupport(BuffSupport):
    """早雾辅助:**有主C时**与辅助模板完全一致,仅技能改为长按(SKILL_DOWN_TIME);
    **无主C时**回退到 RU 的早雾(`Sakiri`)逻辑,而不是辅助那套资源/补大招。"""

    SKILL_DOWN_TIME = 0.25
    SKILL_COOLDOWN = 16.0  # 早雾技能CD 16s
    ULTIMATE_STOP_TAIL = 1.15  # her Q cooldown starts to count 1.05s after the Q is seen over

    def _click_during_ultimate_unfreeze(self):
        """[lw] No normals at the end of her Q: E would land inside one, see click_skill."""

    def click_skill(self, down_time=0.25, post_sleep=0, send_click=True, time_out=0):
        """[lw] Her E is the held one (user 2026-12-27), also right after her Q.

        The time stop of her Q goes on for a second after it looks over, and a hold seems to
        count no time in it: 0.25s at 0.1, 0.6 and 0.7s and even 1s from 0.1s came out as the
        tap (33 of 38 casts in the battle reports), without a Q before it 0.25s came out held
        10 of 10 times. The boss and the buffs stand still as well, so waiting is free.
        """

        since = self.now() - getattr(self, "_ultimate_done_at", float("-inf"))
        if since < self.ULTIMATE_STOP_TAIL:
            send_click = False
            self.sleep(self.ULTIMATE_STOP_TAIL - since)
        return super().click_skill(
            down_time=max(down_time, self.SKILL_DOWN_TIME),
            post_sleep=post_sleep,
            send_click=send_click,
            time_out=time_out,
        )

    def skill_available(self, *args, **kwargs):
        return not nitsa_skips_sakiri_skill(self) and super().skill_available(*args, **kwargs)

    def lw_gap_skill(self, until):
        """[lw] Her E in a mate's gap: it hits 1.0s after the switch key, the rest off field.

        One press only. Repeating a lost one kept her on field for 1.8s and cost Nitsa's fifth
        normal (live 2026-12-27 18:52:47); a lost E is still ready for the next gap.
        """

        self.send_skill_key(down_time=self.SKILL_DOWN_TIME)
        cast = False
        while self.now() < until:
            self.sleep(0.03)
            self.task.next_frame()
            cast = cast or not self.skill_available()
        if cast:
            self.last_skill_time = self.now()
            self.task.note_skill_on_cd(self.index, cd=self.SKILL_COOLDOWN)
            self.update_resource_after_perform(False, True)
        return cast

    def skill_resource_claim(self):
        """[lw] Sakiri's E only pulls enemies, no buff (user 2026-11-07): a low claim (200)
        beats plain overlap field time (195) but nothing holding a resource, such as
        Zankou's ultimate (320)."""

        return FieldClaim.low(source=self, reason="sakiri skill resource ready")

    def click_ultimate(self, *args, **kwargs):
        clicked = super().click_ultimate(*args, **kwargs)
        if clicked:
            times = self.lw_ultimate_times()
            times.append(self.last_ultimate_time)
            self._ultimate_done_at = self.now()
            self.logger.info(f"sakiri ultimate {len(times)} of this combat")
        return clicked

    def lw_ultimate_times(self) -> list[float]:
        """[lw] This combat's ultimate cast times; a new combat starts an empty list."""

        session = getattr(getattr(self, "task", None), "combat_session", None)
        record = getattr(self, "_lw_ultimate_record", None)
        if record is None or record[0] is not session:
            record = (session, [])
            self._lw_ultimate_record = record
        return record[1]

    def lw_export_combat_state(self) -> dict:
        return {"lw_ultimate_times": list(self.lw_ultimate_times())}

    def lw_import_combat_state(self, state: dict) -> None:
        times = self.lw_ultimate_times()
        if not times:
            times.extend(state.get("lw_ultimate_times", ()))

    def combat_plan(self):
        if self.lw_skills_disabled_for_test():
            return self.plan()
        if not self.team_has_main_dps():
            # 无主C体系时使用 RU 早雾(Sakiri)的出招计划，而不是 BaseChar 通用版。
            from src.char.Sakiri import Sakiri

            return Sakiri.combat_plan(self)
        # 有主C体系: 走 super()=BuffSupport 的 combat_plan(大招/技能独立动作+entry编排)。
        # 长按由 SKILL_DOWN_TIME=0.25 在 skill 的 execute(_execute_support_skill)自动生效, 无需重写。
        return super().combat_plan()

    # [lw] 黑羽副C队: 主C大招就绪而早雾buff已过时, 早雾上场放Q, Q没好就留场平A+E攒。
    CHARGE_ATTACK_DURATION = 1.0

    def lw_can_switch_in(self):
        from src.lw.blackbird_sub_dps import setup_allows_switch_in

        return setup_allows_switch_in(self) and super().lw_can_switch_in()

    def _dark_star_round_waits_on_sakiri(self):
        from src.lw.blackbird_sub_dps import SetupStep, team_setup_step

        return team_setup_step(self) is SetupStep.SAKIRI

    def resource_field_claims(self, needs_probe):
        on_field = getattr(self, "is_current_char", False)
        if not on_field and self._dark_star_round_waits_on_sakiri():
            return [
                lw_preemptive_field_claim(
                    source=self,
                    reason="ultimate setup sakiri ultimate",
                    expected_entry=ExpectedEntry(slot=ActionSlot.ULTIMATE),
                )
            ]
        return super().resource_field_claims(needs_probe)

    def resource_charge_action(self):
        on_field = getattr(self, "is_current_char", False)
        if not on_field or not self._dark_star_round_waits_on_sakiri():
            return None
        return self.planner_action(
            tags={ActionTag.LEGACY_COMBO, ActionTag.FIELD_TIME},
            slot=ActionSlot.LEGACY_COMBO,
            execute=lambda _: self._charge_ultimate(),
            name=f"{self}_charge_ultimate",
            reason="sakiri charges ultimate for the main dps ultimates",
            priority_ready=lambda _: False,
        )

    def _charge_ultimate(self):
        self.logger.info("sakiri stays on field to charge ultimate for the main dps ultimates")
        self.continues_normal_attack(self.CHARGE_ATTACK_DURATION)
        return True
