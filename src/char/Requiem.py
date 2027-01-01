import ctypes
import time
from dataclasses import replace

import cv2
import numpy as np
import win32con
from ok import TaskDisabledException  # [lw]

from src.combat import requiem_combo
from src.combat.planner import ActionSlot, ActionTag, FollowupStep
from src.Labels import Labels
from src.lw import game_clock  # [lw]
from src.lw.blackbird_coaxis import a5_waits_for  # [lw]
from src.lw.blackbird_sub_dps import (
    setup_relay,
    opening_burst_held,
    requiem_ultimate_held,
    perform_setup_relay,
    setup_allows_switch_in,
)
from src.lw.coaxis import (
    ZANKOU_MAIN_DPS_IMPL_ID,
    clear_coaxis_handoff,
    coaxis_idle_allowed,
    coordinated_axis_partner,
    coordinated_axis_partners,
)
from src.lw.combat_templates import MainDps
from src.lw.nitsa_main_dps import (  # [lw]
    nitsa_allows_switch_in,
    nitsa_keeps_requiem_for_buff,
    requiem_overlap_claims,
)
from src.lw.nitsa_requiem_axis import (  # [lw]
    nitsa_fifth_waits,
    nitsa_overlap_partner,
    requiem_leaves_after_dodge,
    requiem_overlap_turn,
    requiem_quick_skill,
)
from src.lw.requiem_actions import RequiemActionsMixin
from src.lw.requiem_g_skill import trigger_ready_g  # [lw]
from src.lw.requiem_zankou_axis import (
    coordinated_axis_settings,
    perform_requiem_combat_axis,
    perform_requiem_double_4a_coaxis,
    perform_requiem_free_skill_followup,
)
from src.sound_trigger.SoundCombatContext import SoundCombatContext
from src.utils import clock


class _RequiemCombatIO:
    """实战里跑 4A跳A combo 的 io 适配器: 走框架后台 PostMessage(不动真实鼠键、游戏可不在前台)。
    should_continue 用廉价标志位判断"闪避待执行/已不是当前角色", 命中即中止本轮 combo, 把控制权
    交回战斗循环——待执行的闪避会在随后的 sleep_check 落地。intra-combo 用 raw sleep 保节奏。"""

    def __init__(self, char, dodge_react=False, watch_combat=False, task=None, round_seconds=0.0):
        self._char = char
        self.abort_reason = None  # should_continue 判 False 时记录原因, 供执行报告排查
        # dodge_react=True(闪避反击/双4a专用): 反击在处理"当前这次"闪避, combat_interrupt 仍为它
        # 而 set, 不能拿它判断; 只在"来了新的闪避在排队"(has_pending_action)时中止, 让位保命。
        self._dodge_react = dodge_react
        # watch_combat=True(仅主站场 combo): combo 中途每隔一段复查脱战, 目标死/打空立即收手,
        # 不再对着尸体空打完整轮。双4a 等精调时序段不开, 免插帧扰乱跳A时机。0=关(配置读不到默认)。
        # task: 本轮已抓好的"角色自定义配置"任务引用, 复查间隔/让路阈值都复用它, 不再各自 get_task_by_class。
        self._combat_check_interval = char._combo_combat_check_interval(task) if watch_combat else 0.0
        # combo 进度 < 此比例且技能/大招就绪就中断(让路去开)。0=关。round_seconds=这一轮预计总时长。
        self._break_for_skill_ratio = char._combo_break_for_skill_ratio(task) if watch_combat else 0.0
        self._round_seconds = round_seconds
        self._round_start = clock.now()
        self._last_combat_check = self._round_start
        self._itx = char.task.executor.interaction
        try:
            cx = round(self._itx.capture.width * 0.5)
            cy = round(self._itx.capture.height * 0.5)
        except Exception:
            # capture 短暂无效(LauncherTask 刚切换 capture)时退回 task 宽高, 千万别退到
            # update_mouse_pos(-1,-1): interaction 刚重建时 bg_mouse_pos 是 (0,0)=窗口左上角,
            # combo 的左键会全部打空(实测: 重建后第一把双4a不出)。
            cx = round(getattr(char.task, "width", 0) * 0.5)
            cy = round(getattr(char.task, "height", 0) * 0.5)
        if cx > 0 and cy > 0:
            self._pos = self._itx.update_mouse_pos(cx, cy)
        else:
            self._pos = self._itx.update_mouse_pos(-1, -1)

    def should_continue(self):
        if not self._char.is_current_char:
            self.abort_reason = "已不是当前角色"
            return False
        if self._dodge_react:
            if SoundCombatContext().has_pending_action():
                self.abort_reason = "新声音闪避排队"
                return False
            return True
        if SoundCombatContext.should_interrupt_combat():
            self.abort_reason = "声音打断信号"
            return False
        # 主站场 combo: 每隔 _combat_check_interval 复查一次脱战(刷新一帧 + 带去抖的 in_combat)。
        # 目标已死/打空则抛 NotInCombat 收手, 不再把这一整轮 raw-sleep combo 打完(对着尸体空打)。
        # should_continue 恒在"鼠标已抬起"时被调用, 此处抛异常不会留下按住的左键。
        if self._combat_check_interval > 0:
            now = clock.now()
            if now - self._last_combat_check >= self._combat_check_interval:
                self._last_combat_check = now
                self._char._check_combat_alive()
                # 为技能/大招让路: combo 进度还没过阈值(伤害大头在结尾, 过半就打完不打断),
                # 且此刻技能/大招已就绪 → 中断本轮, 交回下一次 plan entry 去开
                # 重新决策会 click_ultimate / cast skill)。恒在"鼠标已抬起"时判断, 中止安全。
                if self._break_for_skill_ratio > 0 and self._round_seconds > 0:
                    progress = (now - self._round_start) / self._round_seconds
                    if progress < self._break_for_skill_ratio and self._char._skill_or_ult_ready():
                        self._char.logger.info(
                            f"combo 进度 {progress:.0%}<{self._break_for_skill_ratio:.0%} 且技能/大招就绪, "
                            f"中断本轮 combo 去开")
                        self.abort_reason = "让位技能/大招"
                        return False
        return True

    def mouse_down(self):
        self._itx.post(win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, self._pos)

    def mouse_up(self):
        self._itx.post(win32con.WM_LBUTTONUP, 0, self._pos)

    def space_down(self):
        self._itx.send_key_down("space")

    def space_up(self):
        self._itx.send_key_up("space")

    def sleep_ms(self, ms):
        time.sleep(ms / 1000.0)


class Requiem(RequiemActionsMixin, MainDps):
    """Main DPS template with off-field skill overlap after skill cast."""

    cn_name = "安魂曲主C"

    # 主C站场输出改用一轮光速4a combo(时序见 requiem_combo)。planner 的站场上限沿用
    # 原方案一一整轮的时长(2.127s), 删方案一时保持不变, 避免改动切人节奏。
    IDLE_ATTACK_DURATION = 2.127
    # combo 伤害大头在结尾, 不打完丢很多伤害 → 只有技能"很快就绪"(剩余CD < 1s)才不开整轮、
    # 改成 0.1 间隔平A盯着就绪; >= 1s 一律走完整轮 combo(输出不亏)。
    IDLE_NEAR_SKILL_CD = 1.0
    IDLE_NEAR_SKILL_INTERVAL = 0.1
    DODGE_KEY = "lshift"  # 游戏闪避键
    # 双4a首段时长(ms): 完美闪避声音确认后先打前段平A的前这么久, 剩余部分交下一次
    # plan entry 无缝续打。首段结束后重新决策, 后续仍可被新的声音闪避打断。
    DODGE_WINDOW_FILL_MS = 1000

    SKILL_OFF_FIELD_DURATION = 3.0
    # [lw] The game refuses a switch back to her for a while after her real skill. Logs
    # 2026-10-16..18: 13 switches back within 2.3s took 0.3-3.3s and mostly landed 3.1-3.3s
    # after the skill; 13 from 3.9s on took 0.2-0.4s.
    REAL_SKILL_RETURN_LOCK = 3.2
    LW_ULTIMATE_STOP = game_clock.REQUIEM_STOP  # [lw]
    REAL_SKILL_CD = 16.0  # 真技能固定16s CD(从释放起算);免费技能不影响, 不锚。
    # 真技能(伤害大头)放招瞬间常被闪避打断、按键没进CD。被打断后继续平A(打出闪避反击)
    # 并反复重试放招的最长时间; 超时仍没放进就本轮放弃, 下轮再试。不死等。
    REAL_SKILL_RETRY_MAX_DURATION = 3.0
    # 区分"真放成功的长CD(16s)" vs "被闪避打断的假成功短CD(~3s)"的阈值。
    # 进CD但<此值 = 被打断、没真放成, 不该 overlap 下场。
    REAL_SKILL_LANDED_MIN_CD = 8.0
    # 真技能按键后, 技能图标上的 CD 数字有约 1s 滞后才从"就绪/0"刷到 16。若按键后瞬读
    # 一次就定生死, 数字没刷出来时会把"放成功"误当失败漏切(实测12次里漏切3次)。
    # 故按键后在此窗口内轮询确认: 一读到长CD 立即判成功提前结束, 不必等满。
    REAL_SKILL_LANDED_CONFIRM_WINDOW = 0.5
    REAL_SKILL_LANDED_POLL_INTERVAL = 0.1
    PRE_SKILL_ULTIMATE_WAIT = 0.3
    # 技能图标模板:真技能 / 免费技能图标长得不一样,直接用模板匹配区分。
    # 这是唯一判据(不再用时间锚点——时间猜在免费技能拖过16s时必然判反,
    # 反而是 bug 源头)。识别不到时按真技能处理(见 is_real_skill_now)。
    SKILL_REAL_TEMPLATE_PATH = "assets/images/requiem_skill_real.png"
    SKILL_FREE_TEMPLATE_PATH = "assets/images/requiem_skill_free.png"
    SKILL_VISUAL_MIN_CONF = 0.45   # 两个模板都低于此 → 没识别到
    SKILL_VISUAL_MARGIN = 0.06     # 两者差距小于此 → 分不清
    # G技能(屏幕右下"按G"的那个圆圈图标): 用"双模板对比"判就绪(和技能框 real/free 同法, 比单阈值稳)。
    #   未就绪=平底锅图标, 就绪=红番茄图标。裁同一个框分别和两模板匹配, 番茄明显更高=就绪→按G。
    #   图标半透明叠在战斗画面上, 整框灰度相关会被背景一起拉低; 但"番茄vs平底锅"的相对高低仍在,
    #   故取相对(谁高算谁)而非绝对阈值——单阈值时平底锅态在乱背景下也掉到0.4~0.5, 会误判成"变了"乱按。
    # 开关: RequiemCombatConfigTask.CONF_G_SKILL_ENABLE。判就绪就第一优先级按G, 再等可配的后摇延迟。
    G_SKILL_PAN_TEMPLATE_PATH = "assets/images/requiem_g_icon.png"          # 未就绪(平底锅)
    G_SKILL_READY_TEMPLATE_PATH = "assets/images/requiem_g_icon_ready.png"  # 就绪(红番茄)
    G_SKILL_BOX = (0.803, 0.892, 0.834, 0.948)  # G圆圈图标的相对屏幕坐标(x1,y1,x2,y2)
    G_SKILL_KEY = "g"              # 触发键(与游戏里那个图标绑的按键一致)
    G_SKILL_MIN_CONF = 0.35        # 两模板都低于此 = 没识别到(遮挡/切场/背景太乱), 不按
    G_SKILL_MARGIN = 0.08          # 番茄要比平底锅高出此值才算就绪, 否则分不清 → 不按(宁漏勿乱)
    G_SKILL_DEBUG_DUMP = False     # [诊断] 临时采图开关; 实战默认关闭, 避免同步写盘阻塞战斗
    FREE_SKILL_ATTACK_INTERVAL = 0.1

    _skill_real_template = None
    _skill_free_template = None
    _skill_templates_loaded = False
    _g_pan_template = None
    _g_ready_template = None
    _g_templates_loaded = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.skill_off_field_until = 0.0
        self._pending_double_4a = None   # 非None=双4a续段待执行(plan entry优先处理)
        self._d4_front_left_ms = 0.0     # 双4a首段平A打掉后剩余的时长(ms)
        self._d4_seam_t = 0.0            # 首段结束时刻(单调时钟), 供诊断续打接缝
        self._d4_last_end = 0.0           # 上轮双4a结束时刻(单调时钟), 供诊断 combo 交接
        # [lw] Bypass MainDps field-time hold for one axis handoff.
        self._coaxis_switch_pending = False
        self._coaxis_ordinary_dodge_restart_pending = False
        self._coaxis_real_skill_handoff_until = 0.0
        self._real_skill_sound_dodge_blocked = False  # [lw]
        self.real_skill_return_lock_until = 0.0  # [lw]

    def describe_role(self):
        profile = super().describe_role()
        if not coaxis_idle_allowed(self) or nitsa_overlap_partner(self) is not None:  # [lw]
            return replace(profile, max_field_time=0)
        return profile

    def combat_plan(self):
        # [lw] RU binds it for each planner cycle; None only in offline plan checks.
        context = self._combat_context
        # 安魂曲一律走 lw 双4a 的 planner 计划(含G检测), 不再降级到 RU 安魂曲(Lacrimosa)。
        return self._lw_combat_plan(context)

    def perform_intro(self):
        self._g_intro_perform = None
        if self.has_intro and setup_relay(self):
            self.lw_perform_relay_intro_g()
            return
        super().perform_intro()

    def _lw_combat_plan(self, context):
        """安魂曲双4a planner 计划: 大招/真技能/免费技/双4a combo/
        窗口外续打 各是独立声明动作, execute 复用现有方法(combo 时序、cast_real_skill、续打状态机
        一行不改), entry generator 编排分支顺序。双4a 是原子动作、整段包进一个
        LEGACY_COMBO action(planner 为 combo 迁移预留的槽), 不拆内部跳A时序。"""
        # [lw] Attack overlap with enabled teammates is implemented in src/lw.
        coaxis_partner = coordinated_axis_partner(
            self,
            context,
        )
        # [lw] The shared test switch suppresses only E/Q; G and a paired axis remain active.
        ultimate = self.planner_action(
            tags={ActionTag.ULTIMATE_ACTION},
            slot=ActionSlot.ULTIMATE,
            execute=lambda _: self.click_ultimate(wait_if_no_cd=self.PRE_SKILL_ULTIMATE_WAIT),
            name=f"{self}_ultimate",
            reason="requiem ultimate ready",
            can_execute=lambda _: (
                not self._skills_disabled_for_test() and self._burst_ultimate_ready()
            ),
            priority_ready=lambda _: (
                not self._skills_disabled_for_test() and self._burst_ultimate_ready()
            ),
        )
        real_skill = self.planner_action(
            tags={ActionTag.SKILL_ACTION, ActionTag.DAMAGE},
            slot=ActionSlot.SKILL,
            execute=lambda context: self.cast_real_skill(context),
            name=f"{self}_real_skill",
            reason="requiem real skill (damage)",
            can_execute=lambda _: (
                not self._skills_disabled_for_test()
                and self.skill_available()
                and self.is_real_skill_now()
                and not opening_burst_held(self)
            ),
            priority_ready=lambda _: (
                not self._skills_disabled_for_test()
                and self.skill_available()
                and not opening_burst_held(self)
            ),
        )
        free_skill = self.planner_action(
            tags={ActionTag.SKILL_ACTION},
            slot=ActionSlot.SKILL,
            execute=self._execute_free_skill,
            name=f"{self}_free_skill",
            reason="requiem free skill",
            can_execute=lambda _: (
                not self._skills_disabled_for_test()
                and self.skill_available()
                and not self.is_real_skill_now()
                and not opening_burst_held(self)  # [lw] 开场留到第一次黯星里
            ),
            priority_ready=lambda _: False,  # 免费技中途放, 不主动抢切人
        )
        double_4a = self.planner_action(
            tags={ActionTag.LEGACY_COMBO, ActionTag.DAMAGE, ActionTag.FIELD_TIME},
            slot=ActionSlot.LEGACY_COMBO,
            execute=lambda _: self.idle_normal_attack(),
            name=f"{self}_double_4a",
            reason="requiem double-4a combo",
            can_execute=lambda _: coaxis_idle_allowed(self),
            priority_ready=lambda _: False,  # combo 靠 field_time 站场, 不主动抢切人
        )
        # [lw] Blackbird team ultimate setup: Requiem only passes it on.
        relay = self.planner_action(
            tags={ActionTag.LEGACY_COMBO},
            slot=ActionSlot.LEGACY_COMBO,
            execute=self._execute_setup_relay,  # [lw] G remains available during setup.
            name=f"{self}_setup_relay",
            reason="requiem passes the ultimate setup on",
            priority_ready=lambda _: False,
        )
        field_action = double_4a
        if coaxis_partner is not None:
            field_action = self.planner_action(
                tags={ActionTag.LEGACY_COMBO, ActionTag.DAMAGE, ActionTag.FIELD_TIME},
                slot=ActionSlot.LEGACY_COMBO,
                execute=lambda axis_context: perform_requiem_combat_axis(
                    self,
                    axis_context,
                    coaxis_partner,
                ),
                name=f"{self}_coordinated_axis",
                reason="requiem no-resource coordinated axis",
                can_execute=lambda ctx: coordinated_axis_partner(self, ctx) is not None,
                priority_ready=lambda _: False,
            )
        combo_continue = self.planner_action(
            tags={ActionTag.LEGACY_COMBO},
            slot=ActionSlot.LEGACY_COMBO,
            execute=lambda continue_context: (
                perform_requiem_double_4a_coaxis(
                    self,
                    continue_context,
                    coaxis_partner,
                )
                if coaxis_partner is not None
                else self._run_double_4a_outside()
            ),
            name=f"{self}_double_4a_continue",
            reason="requiem double-4a outside-window continuation",
            can_execute=lambda _: self._pending_double_4a is not None,
            priority_ready=lambda _: False,
        )

        # [lw] Overlap with Nitsa: G or three normals; after her Q only G.
        overlap, after_ultimate = (
            self.planner_action(
                tags={ActionTag.LEGACY_COMBO, ActionTag.DAMAGE},
                slot=ActionSlot.LEGACY_COMBO,
                execute=lambda _, used=used: requiem_overlap_turn(self, used_ultimate=used),
                name=f"{self}_nitsa_overlap",
                reason="requiem overlaps with nitsa",
                priority_ready=lambda _: False,
            )
            for used in (False, True)
        )

        def entry():
            if setup_relay(self):  # [lw] 大招准备中, 不站场直接交给下一步
                yield relay
                return
            # [lw] An early-entry real skill may already have committed this character to leave.
            # Do not restart the ordinary entry flow with Q or coaxis before switch_next_char().
            if self.should_force_off_field():
                return
            # [lw] 和妮夏合轴: 真技能先放(5秒内换回来有免费环合), 再放大招, 切远程或打 3A 预 4 就走。
            # 妮夏攒满等爆发时不要免费环合, 大招先放: 真技能一放她就走, 大招会赶不上早雾的加攻。
            if (nitsa := nitsa_overlap_partner(self)) is not None:
                self._pending_double_4a = None
                self._check_combat_alive()
                used_ultimate = nitsa.charged and bool((yield ultimate))
                # 妮夏等着接 A5 的空档里只放能准时回来的: 免费技要跟 5 下普攻, 大招有动画, 都不放。
                in_gap = nitsa_fifth_waits(nitsa)
                if self.skill_available() and not nitsa_keeps_requiem_for_buff(self):
                    if self.is_real_skill_now():
                        if (yield real_skill):
                            return
                    elif not in_gap and (yield free_skill):
                        return
                if not in_gap:
                    used_ultimate = used_ultimate or bool((yield ultimate))
                yield after_ultimate if used_ultimate else overlap
                return
            # [lw] 真技能好了先放它: 没打完的双4a不续, G 留到下次上场(按 G 要等图标确认约1.2秒)。
            # 实战 2026-12-31: 大招后先按 G 再续双4a, 真技能晚了 11.5 秒才放。
            real_ready = (
                not self._skills_disabled_for_test()
                and self.skill_available()
                and self.is_real_skill_now()
                and not opening_burst_held(self)
            )
            if real_ready:  # [lw]
                self._pending_double_4a = None
            # 续打窗口外部分优先: 闪避那1秒窗口已在 execute_dodge 打了前段前半, 这里无缝接剩余,
            # 跳过技能OCR(免在双4a中间插延迟打乱节奏)。
            if self._pending_double_4a is not None:
                yield combo_continue
                return
            # G技能: 图标变了=就绪, 第一优先级按G(在大招/技能之前); 按了就结束本轮决策。
            # [lw] 黑羽排着 A4 等着接 A5 时不按 G: 等图标确认约 1.4 秒, 2 次都断了 A5 (2026-12-29, 01-01)。
            g_allowed = not real_ready and not a5_waits_for(self)
            if g_allowed and self._maybe_trigger_g_skill():  # [lw] g_allowed
                return
            # Test switch only disables E/Q. Keep G and an enabled coordinated axis intact
            # so the paired normal-attack timing can still be tested in actual combat.
            if self._skills_disabled_for_test():
                yield field_action
                return
            # 目标存活门: 别对尸体开大或放真技能(白扔长CD); 已脱战抛 NotInCombat 收手
            self._check_combat_alive()
            used_ultimate = bool((yield ultimate))
            if self.skill_available():
                if self.is_real_skill_now():
                    # 真技能是伤害大头: 放进CD才 overlap
                    if (yield real_skill) or not opening_burst_held(self):
                        return
                    # [lw] 开场真技能留给第一次黯星: 本轮只打合轴/双4a。
                elif bool((yield free_skill)):
                    return  # 免费技: 留场接平A
            if used_ultimate:
                return
            yield field_action  # 双4a, 或实战开关启用后的无资源合轴

        return self.plan(
            ultimate, real_skill, free_skill, field_action, combo_continue, entry=entry,
            claims=requiem_overlap_claims(self),  # [lw]
        )

    def _execute_setup_relay(self, context=None):
        """[lw] Trigger a ready G before handing the setup round to the next teammate."""
        self._maybe_trigger_g_skill()
        return perform_setup_relay(self)

    def _execute_free_skill(self, context=None):
        """Free skill: finish its normal attacks, then hand the field to the planner."""
        if self.click_skill(time_out=1.0):
            self.logger.info("requiem FREE skill cast, finishing attacks before handoff")
            return perform_requiem_free_skill_followup(
                self, context, coordinated_axis_partner(self, context)
            )
        return False

    def wait_intro(self, time_out=-1, click=True):  # [lw]
        """A relay entry keeps the ring reaction but skips the intro normal attacks."""

        if self.has_intro and setup_relay(self):
            duration = self.intro_motion_freeze_duration() if time_out < 0 else time_out
            self.logger.info(f"requiem relay waits intro {duration:.2f}s without attacks")
            self.sleep(duration)
            return
        super().wait_intro(time_out=time_out, click=click)

    def wait_switch_cd(self):  # [lw]
        """The game only blocks switching back to the char just left; a relay leaves now."""

        if (
            setup_relay(self)
            or getattr(self, "_coaxis_switch_pending", False)
            or getattr(self, "_free_skill_switch_pending", False)
            or nitsa_overlap_partner(self) is not None
        ):
            return
        super().wait_switch_cd()

    def should_force_off_field(self):
        return (
            clock.now() < getattr(self, "skill_off_field_until", 0.0)
            or getattr(self, "_free_skill_switch_pending", False)
            or (
                getattr(self, "_coaxis_switch_pending", False)
                and bool(coordinated_axis_partners(self))
            )
            or setup_relay(self)  # [lw]
        )

    def switch_next_char(self, post_action=None, free_intro=False):  # [lw]
        super().switch_next_char(post_action=post_action, free_intro=free_intro)
        if self.is_current_char:
            # Nobody could take the axis handoff; resume Requiem's own entry flow.
            clear_coaxis_handoff(self)
            self.lw_clear_resource_handoff()

    def lw_sound_dodge_block_reason(self):  # [lw]
        """Block automatic sound dodge while a real-skill departure is pending."""

        if getattr(self, "_real_skill_sound_dodge_blocked", False):
            return "requiem real skill waiting for off-field switch"
        return None

    def lw_can_switch_in(self):
        """Block a premature return during an enabled real-skill axis handoff, and while the
        game refuses the switch back after her real skill."""

        return (
            clock.now() >= getattr(self, "_coaxis_real_skill_handoff_until", 0.0)
            and not self.real_skill_return_locked()
            and setup_allows_switch_in(self)
            and nitsa_allows_switch_in(self)  # [lw]
        )

    def real_skill_cast_at(self) -> float:  # [lw]
        """When this combat's last real skill went on cooldown, or -1."""

        until = getattr(self, "real_skill_return_lock_until", 0.0)
        return until - self.REAL_SKILL_RETURN_LOCK if until > 0 else -1.0

    def lw_can_fill_gap(self) -> bool:  # [lw]
        return not self.real_skill_return_locked()

    def real_skill_return_locked(self) -> bool:
        return clock.now() < getattr(self, "real_skill_return_lock_until", 0.0)

    @classmethod
    def _load_skill_templates(cls):
        if not cls._skill_templates_loaded:
            cls._skill_templates_loaded = True
            cls._skill_real_template = cv2.imread(cls.SKILL_REAL_TEMPLATE_PATH)
            cls._skill_free_template = cv2.imread(cls.SKILL_FREE_TEMPLATE_PATH)
        return cls._skill_real_template, cls._skill_free_template

    @staticmethod
    def _template_conf(crop_bgr, template_bgr):
        """灰度归一化相关匹配,返回 [-1,1] 置信度。模板与裁剪同尺寸即逐像素相关。"""
        cg = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
        tg = cv2.cvtColor(template_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
        if tg.shape != cg.shape:
            tg = cv2.resize(tg, (cg.shape[1], cg.shape[0]))
        return float(cv2.matchTemplate(cg, tg, cv2.TM_CCOEFF_NORMED).max())

    def _decide_skill_kind(self, conf_real, conf_free):
        """根据两模板置信度判定:'real' / 'free' / None(不可靠,需回退时间)。"""
        if max(conf_real, conf_free) < self.SKILL_VISUAL_MIN_CONF:
            return None
        if abs(conf_real - conf_free) < self.SKILL_VISUAL_MARGIN:
            return None
        return "free" if conf_free > conf_real else "real"

    def classify_skill_visual(self):
        """用技能图标模板匹配判定当前是真技能还是免费技能。
        返回 'real' / 'free' / None(识别不可靠或出错,调用方回退到时间锚点)。"""
        try:
            real_tpl, free_tpl = self._load_skill_templates()
            if real_tpl is None or free_tpl is None:
                return None
            crop = self.task.get_box_by_name(Labels.box_skill).crop_frame(self.task.frame)
            if crop is None or crop.size == 0:
                return None
            conf_real = self._template_conf(crop, real_tpl)
            conf_free = self._template_conf(crop, free_tpl)
            kind = self._decide_skill_kind(conf_real, conf_free)
            self.logger.info(
                f"requiem skill icon match real={conf_real:.3f} free={conf_free:.3f} "
                f"-> {kind or 'unknown(treat as real)'}"
            )
            return kind
        except Exception as e:
            self.logger.info(f"requiem skill visual classify failed, treat as real: {e}")
            return None

    def is_real_skill_now(self):
        """这一发是不是真技能:只看技能图标。识别不到(None)就按真技能处理——
        宁可把免费误当真(只是少留一会场,代价小),也不能把真当免费漏切(那才是 bug)。"""
        return self.classify_skill_visual() != "free"

    @classmethod
    def _load_g_templates(cls):
        if not cls._g_templates_loaded:
            cls._g_templates_loaded = True
            cls._g_pan_template = cv2.imread(cls.G_SKILL_PAN_TEMPLATE_PATH)
            cls._g_ready_template = cv2.imread(cls.G_SKILL_READY_TEMPLATE_PATH)
        return cls._g_pan_template, cls._g_ready_template

    def _g_icon_confs(self):
        """当前 G 图标分别与"平底锅(未就绪)/番茄(就绪)"两模板的匹配, 返回 (conf_pan, conf_ready);
        拿不到帧/模板/裁剪失败返回 None。"""
        try:
            pan, ready = self._load_g_templates()
            if pan is None or ready is None:
                return None
            frame = self.task.frame
            if frame is None:
                return None
            crop = self.task.box_of_screen(*self.G_SKILL_BOX).crop_frame(frame)
            if crop is None or crop.size == 0:
                return None
            return self._template_conf(crop, pan), self._template_conf(crop, ready)
        except Exception as e:
            self.logger.debug(f"G icon match failed: {e}")
            return None

    def _g_icon_ready(self, conf_pan, conf_ready):
        """双模板判当前 G 是否"就绪(番茄)": True/False/None。
        两者都低于 MIN_CONF=没识别到(遮挡/切场); 差距小于 MARGIN=分不清 → 都返回 None(不按, 宁漏勿乱)。"""
        if max(conf_pan, conf_ready) < self.G_SKILL_MIN_CONF:
            return None
        if abs(conf_ready - conf_pan) < self.G_SKILL_MARGIN:
            return None
        return conf_ready > conf_pan

    def _dump_g_crop(self, conf_pan, conf_ready):
        """[诊断] 把当前 G 图标裁剪区域存到 logs/box_debug, 文件名带两模板匹配值, 便于肉眼核对。"""
        try:
            import os
            crop = self.task.box_of_screen(*self.G_SKILL_BOX).crop_frame(self.task.frame)
            if crop is None or crop.size == 0:
                return
            d = "logs/box_debug"
            os.makedirs(d, exist_ok=True)
            cv2.imwrite(
                f"{d}/g_icon_{time.strftime('%H-%M-%S')}_pan{conf_pan:.2f}_rdy{conf_ready:.2f}.png", crop)
        except Exception as e:
            self.logger.debug(f"dump g crop failed: {e}")

    def _maybe_trigger_g_skill(self):
        """[lw] Attempt a ready G and confirm its icon before leaving this entry."""
        if getattr(self, "_g_intro_perform", None) == getattr(self, "last_perform", -1):
            return self._g_intro_attempted
        return trigger_ready_g(self)

    def engage_attack_duration(self):
        """真技能前的起手平A时长, 读"角色自定义配置"任务(RequiemCombatConfigTask)的配置, 便于实时调。"""
        from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask
        return self._read_jump_task_conf(RequiemCombatConfigTask.CONF_ENGAGE_ATTACK)

    def engage_before_skill(self, duration):
        """真技能前的起手平A:用无守卫的 normal_attack 直接出手进入交战。

        不用 continues_normal_attack/fill_idle_attack —— 后者在开战瞬间会被
        in_animation / current_char 守卫挡掉,导致一次都不点(技能打空)。
        保证至少出手一次,并打印实际次数便于排查。
        """
        start = clock.now()
        n = 0
        while True:
            tick = clock.now()  # [lw] 0.1s beat from this normal's start
            self.normal_attack()
            n += 1
            if clock.now() - start >= duration:
                break
            self.sleep(max(0.0, self.FREE_SKILL_ATTACK_INTERVAL - (clock.now() - tick)))  # [lw]
        self.logger.info(f"requiem pre-skill engage: {n} normal attack(s) over {duration:.2f}s")

    def _jump_task(self):
        """取"角色自定义配置"任务(RequiemCombatConfigTask)实例, 拿不到返回 None。
        实战直接复用该任务的方案选择/参数构建方法, 保证与测试同一套逻辑同一份配置。"""
        try:
            from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask
            return self.task.get_task_by_class(RequiemCombatConfigTask)
        except Exception as e:
            self.logger.debug(f"get jump task failed: {e}")
            return None

    def _run_configured_combo(self, io, task=None):
        """按"角色自定义配置"跑一轮光速4a combo(复用配置任务的 run_combo_once, 时序/参数与测试一致)。
        拿不到配置时用 requiem_combo 的默认时序。should_continue 每下点击前查(≈40ms/次),
        执行仍由 combo_attack 尾部的 sleep_check 统一兜底。"""
        from src.combat.BaseCombatTask import NotInCombatException
        if task is None:
            task = self._jump_task()
        if task is not None:
            try:
                task.run_combo_once(io)
                return
            except TaskDisabledException:  # [lw] 点了停止, 别退回默认连招接着打
                raise  # [lw]
            except NotInCombatException:
                raise  # 脱战(combo中途打空/目标死)必须一路抛到战斗循环收手, 别被下面的兜底吞掉
            except Exception as e:
                self.logger.debug(f"configured combo failed, fallback default lightspeed: {e}")
        requiem_combo.run_scheme_lightspeed(io)

    def combo_attack(self):
        """主C的普通攻击 = 跑一轮光速4a combo(时序读"角色自定义配置")。
        走后台 PostMessage; 提 1ms 定时精度 + raw sleep 保节奏(self.sleep 会插帧截图, 打乱 combo);
        每一下之前查 should_continue, 闪避待执行/已切走即中止, 交回战斗循环让闪避随后落地。"""
        self.check_combat()  # 战斗已结束/切队则抛出, 不空打一轮
        # 诊断: 双4a刚结束就接站场combo时记录交接间隔(排查"双4a错位带歪后续连招"用)
        d4_last_end = getattr(self, "_d4_last_end", 0.0)
        if d4_last_end > 0:
            d4_gap = time.perf_counter() - d4_last_end
            if d4_gap < 3:
                self.logger.info(f"双4a结束后 {d4_gap:.2f}s 起手站场combo")
        # 本轮抓一次"角色自定义配置"任务引用: 脱战复查间隔 / 让路阈值 / 一轮预计时长都复用它,
        # 不再各自 get_task_by_class(线性扫任务表)。拿不到就用光速4a默认时长兜底。
        task = self._jump_task()
        round_seconds = (task.scheme_round_seconds() if task is not None
                         else requiem_combo.scheme_ls_round_seconds())
        io = _RequiemCombatIO(self, watch_combat=True, task=task, round_seconds=round_seconds)
        ctypes.windll.winmm.timeBeginPeriod(1)
        try:
            self._run_configured_combo(io, task)
        finally:
            ctypes.windll.winmm.timeEndPeriod(1)
        # combo 一轮内用 raw sleep(不插帧保节奏), 全程不走 sleep_check; 而排队的声音闪避只在
        # sleep_check 里落地。若不补这一下, 闪避被 should_continue 中止 combo 后, 主循环在
        # "读CD→combo(立即返回)"间空转、始终不执行那次闪避 → 排队1s超时被丢(实测爆发期不闪避)。
        # 故每轮结束(或被闪避中止返回)后补一次 sleep_check: 有待执行的救命闪避立即落地(与老版
        # 连点每0.1s一次sleep_check同效), 只加在轮与轮之间, 不打乱单轮 combo 节奏。
        self.task.sleep_check()

    def _read_jump_task_conf(self, key, task=None):
        """读角色自定义配置(RequiemCombatConfigTask)的某个数值配置(可实时调)。拿不到任务、缺项或
        不是数字时用 RequiemCombatConfigTask.DEFAULT_CONFIG 的默认值。
        传入 task 则复用它(本轮已抓好), 不再 get_task_by_class 重复扫任务表。"""
        from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask
        default = RequiemCombatConfigTask.DEFAULT_CONFIG[key]
        try:
            if task is None:
                task = self.task.get_task_by_class(RequiemCombatConfigTask)
            if task is not None:
                return max(0.0, float(task.config.get(key, default)))
        except Exception as e:
            self.logger.debug(f"read jump task config {key} failed: {e}")
        return float(default)

    def _combo_combat_check_interval(self, task=None):
        """combo 中途脱战复查间隔(秒), 从"角色自定义配置"读, 可实时调; 0=关。"""
        from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask
        return self._read_jump_task_conf(
            RequiemCombatConfigTask.CONF_COMBO_COMBAT_CHECK, task=task)

    def _combo_break_for_skill_ratio(self, task=None):
        """combo 为技能/大招让路的进度阈值(0~1): 进度<此值且技能/大招就绪就中断本轮 combo 去开。
        "禁用技能大招(测试)"开着时只站场, 直接返回 0 不让路。0=关(永不为技能中断)。"""
        if self._skills_disabled_for_test(task):
            return 0.0
        from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask
        return self._read_jump_task_conf(
            RequiemCombatConfigTask.CONF_COMBO_BREAK_FOR_SKILL, task=task)

    def _burst_ultimate_ready(self):
        """[lw] 大招就绪且不在等早雾 buff(安魂曲大招只等早雾, 不等蓄焰, 黯星随缘)。"""
        return self.ultimate_available() and not requiem_ultimate_held(self)

    def _skill_or_ult_ready(self):
        """combo 中途: 大招或技能是否已就绪(值得中断 combo 让路去开)。读缓存CD/就绪判定, 不贵。"""
        try:
            if self.ultimate_available() and not requiem_ultimate_held(self):
                return True
            return self.skill_available() and not opening_burst_held(self)
        except Exception:
            return False

    def _check_combat_alive(self):
        """刷新一帧并复查是否仍在战斗; 已脱战(打空/目标死)则抛 NotInCombatException 收手。
        复用框架带去抖(2帧miss+0.4s settle)的 in_combat 判定, 不会因血条/目标框闪一下误停。
        combo 中途(每约0.5s)与放技能/大招前各调一次, 免得对着尸体空打整轮或空放大招/技能。"""
        self.task.next_frame()
        self.task.check_combat()

    def _dodge_double_4a_inside(self, task):
        """完美闪避确认后的双4a首段: 先打前段平A的前 ~1 秒, 再挂起
        _pending_double_4a。剩余部分(前段剩余→跳A→后段→尾段闪避→补平A)交下一次
        plan entry 无缝续打; 首段和续段都允许新的声音闪避排队并中止当前输入。"""
        front_ms = task._conf_num(task.CONF_D4_FRONT)
        inside_ms = min(front_ms, self.DODGE_WINDOW_FILL_MS)
        io = _RequiemCombatIO(self, dodge_react=True)
        t0 = time.perf_counter()
        ctypes.windll.winmm.timeBeginPeriod(1)
        try:
            clicks, aborted = requiem_combo._fill_attacks(io, inside_ms,
                                        task._conf_num(task.CONF_D4_CLICK_HOLD),
                                        task._conf_num(task.CONF_D4_CLICK_GAP))
        finally:
            ctypes.windll.winmm.timeEndPeriod(1)
        self.logger.info(
            f"双4a首段报告: 标称{inside_ms:.0f}ms 实际{(time.perf_counter() - t0) * 1000:.0f}ms "
            f"{clicks}点"
            f"{f' 中止({io.abort_reason})' if aborted else ''}"
        )
        self._d4_front_left_ms = max(0.0, front_ms - inside_ms)
        self._d4_seam_t = time.perf_counter()  # 记首段结束时刻, 供续打测接缝延迟
        self._pending_double_4a = task     # 交给下一次 plan entry 续打

    def _run_double_4a_outside(self):
        """双4a 的"窗口外"部分(跑在下一次 plan entry, 像普通 combo 一样可被新声音打断):
        前段剩余 → 跳A(续段, 第二个4a) → 后段平A → 尾段跳A → 补平A。用普通 io: 新声音置 combat_interrupt
        即中止 → 交回主循环, sleep_check 执行那次新闪避(→ 它自己的新一轮双4a)。"""
        task = self._pending_double_4a
        self._pending_double_4a = None
        if task is None:
            return
        seam_ms = (time.perf_counter() - self._d4_seam_t) * 1000
        self.logger.info(f"安魂曲双4a: 首段→续打 接缝延迟 {seam_ms:.0f}ms")
        p = dict(task._scheme_d4_params())
        p["front_ms"] = getattr(self, "_d4_front_left_ms", 0.0)  # 前段只打首段剩余部分
        io = _RequiemCombatIO(self)  # 普通io: 新声音即中止(和 combo 一致)
        rep = None
        tail_dodge = tail_clicks = tail_aborted = None
        ctypes.windll.winmm.timeBeginPeriod(1)
        try:
            rep = requiem_combo.run_scheme_double_4a(io, **p)  # 前段剩余 → 跳A → 后段
            if io.should_continue():
                io.space_down()   # 尾段: 跳A(空格+左键同按)代替闪避
                io.mouse_down()
                io.sleep_ms(task._conf_num(task.CONF_LS_JUMP_HOLD))
                io.mouse_up()
                io.space_up()
                tail_dodge = "跳+左键"
                tail_clicks, tail_aborted = requiem_combo._fill_attacks(
                    io, task._conf_num(task.CONF_D4_TAIL_FILL),
                    task._conf_num(task.CONF_LS_CLICK_HOLD),
                    task._conf_num(task.CONF_LS_CLICK_GAP))
        finally:
            ctypes.windll.winmm.timeEndPeriod(1)
        self._log_d4_outside_report(rep, io, tail_dodge, tail_clicks, tail_aborted)
        self._d4_last_end = time.perf_counter()  # 供正常combo起手时记录交接间隔
        self.task.sleep_check()  # 被新声音打断时让排队的新闪避即时落地(和 combo_attack 同理)

    def _log_d4_outside_report(self, rep, io, tail_dodge, tail_clicks, tail_aborted):
        """续打执行报告: 各阶段标称/实际耗时/点击数/中止点。用于区分"程序没打完(有中止原因)"、
        "时序被拖长(实际耗时远超标称=系统调度/卡顿, 游戏内连段窗口错过)"、
        "程序完整但游戏没吃(报告全正常, 画面却没出第二个4a → 游戏侧丢输入/延迟)"。"""
        def seg(name, r):
            nominal, actual, clicks, aborted = r
            s = f"{name}{nominal:.0f}/{actual:.0f}ms {clicks}点"
            return s + ("(中止)" if aborted else "")

        def jump_seg(r):
            nominal, actual, executed = r
            return f"跳A{nominal:.0f}/{actual:.0f}ms" if executed else "跳A×"

        if rep is None:
            self.logger.info("双4a续打报告: 执行器未返回(异常提前退出)")
            return
        parts = [seg("前段", rep["front"]), jump_seg(rep["jump"]), seg("后段", rep["back"])]
        if tail_dodge is not None:
            parts.append(f"尾闪{tail_dodge}")
            parts.append(f"尾段{tail_clicks}点" + ("(中止)" if tail_aborted else ""))
        else:
            parts.append("尾闪×")
        reason = io.abort_reason or "无"
        self.logger.info(f"双4a续打报告: {' | '.join(parts)} | 中止原因={reason}")

    def on_dodge_counter(self):
        """完美闪避确认后走闪双4a: 立即打前段平A的前~1秒, 剩余交 plan entry 无缝续打
        (见 _dodge_double_4a_inside / _run_double_4a_outside, 后段像普通combo可被新声音打断)。
        由 task.after_sound_dodge_resolved 在完美闪避声音确认后同步调用。"""
        if requiem_leaves_after_dodge(self):  # [lw]
            return
        task = self._jump_task()
        if task is not None:
            self._dodge_double_4a_inside(task)

    def on_ordinary_dodge(self):  # [lw]
        """Resume plain axis normals, or use the configured combo outside the axis."""

        self._pending_double_4a = None
        self._d4_front_left_ms = 0.0
        if requiem_leaves_after_dodge(self):
            return
        coaxis_partner = coordinated_axis_partner(
            self,
            None,
        )
        if coaxis_partner is not None:
            self._coaxis_ordinary_dodge_restart_pending = True
            self.logger.info("安魂曲普通闪避: 专用等待结束, 请求重开完整无取消合轴普攻")
            return
        self.logger.info("安魂曲普通闪避: 等待结束, 直接接combo")
        self.combo_attack()

    def switch_out(self):  # [lw]
        """Discard an unfinished dodge string after leaving the field.

        Live 2027-01-01 20:20:42: the rest of a counter string went on 4.5s later, in the gap of
        Blackbird's A4.
        """

        self._pending_double_4a = None
        clear_coaxis_handoff(self)
        self.lw_clear_resource_handoff()
        self._coaxis_ordinary_dodge_restart_pending = False
        self._real_skill_sound_dodge_blocked = False  # [lw]
        super().switch_out()

    def idle_normal_attack(self, duration=None):
        """主C站场输出: 用一轮 4A跳A combo 替代原连点(原 2.5s)。放完一轮即返回、交战斗循环
        重新决策(下一圈再来一轮); 一轮内部可被闪避/切人打断。duration 参数忽略(一轮为准)。

        技能快就绪(剩余CD < 一轮combo时长)时不开整轮 combo: 一轮会把本次 entry 焊死 ~2.1s、
        期间技能就绪也不复检, 打完常和辅助资源撞一起→先切辅助把就绪技能晾着(浪费)。改用短平A
        填充让 planner 尽快复检、技能一好立刻放; 技能还远时才打完整 combo(输出不亏)。"""
        if self.should_yield_to_support():
            self.logger.info("support ready before requiem combo idle")
            return
        skill_cd = self.task.get_cd("skill", self.index)
        if 0 < skill_cd < self.IDLE_NEAR_SKILL_CD:
            self.logger.info(f"requiem skill 快就绪({skill_cd:.1f}s<1s), 0.1间隔平A盯就绪, 不开整轮combo")
            self.continues_normal_attack(skill_cd, interval=self.IDLE_NEAR_SKILL_INTERVAL)
            return
        self.combo_attack()

    def _mark_real_skill_overlap(self, reason):
        """真技能确认进CD后: 安排 overlap 下场 + 当场锚16s CD。
        不锚的话overlap切走后锚点停在放招前的"就绪", 切回来 cd-truth 误报"切早"(纯显示噪声)。"""
        self.skill_off_field_until = clock.now() + self.SKILL_OFF_FIELD_DURATION
        self.real_skill_return_lock_until = clock.now() + self.REAL_SKILL_RETURN_LOCK  # [lw]
        self.task.note_skill_on_cd(self.index, cd=self.REAL_SKILL_CD)
        self.logger.info(f"requiem REAL skill {reason}, off-field overlap switch")

    def _request_real_skill_configured_handoff(self, context):
        """Honor the configured strict handoff after a confirmed real skill."""

        if context is None:
            return
        partner = coordinated_axis_partner(
            self,
            context,
        )
        settings = coordinated_axis_settings(self)
        if partner is None or not settings.requiem_real_skill_switch_slot:
            return

        target_index = settings.requiem_real_skill_switch_slot - 1
        target = next(
            (
                char
                for char in context.chars
                if char is not None
                and char.index == target_index
                and not bool(getattr(char, "is_dead", False))
            ),
            None,
        )
        if target is None:
            self.logger.info(
                "requiem REAL skill fixed handoff skipped; "
                f"slot {settings.requiem_real_skill_switch_slot} is unavailable"
            )
            return
        if target is self:
            self.logger.info("requiem REAL skill fixed handoff skipped; target is current Requiem")
            return

        self._coaxis_real_skill_handoff_until = self.skill_off_field_until
        if getattr(target, "impl_id", "") == ZANKOU_MAIN_DPS_IMPL_ID:
            context.request_route(
                [
                    FollowupStep.for_action(
                        target,
                        ActionSlot.ULTIMATE,
                        reason="requiem real skill zankou ultimate",
                        optional=True,
                    ),
                    FollowupStep.for_action(
                        target,
                        ActionSlot.LEGACY_COMBO,
                        reason="requiem real skill zankou axis",
                    ),
                ],
                reason="requiem real skill handoff to zankou",
            )
            self.logger.info("requiem REAL skill fixed handoff to zankou")
            return

        context.request_route(
            [
                FollowupStep.for_switch(
                    target,
                    reason=f"requiem real skill fixed switch to slot {target.index + 1}",
                    wait_for_turn=False,
                )
            ],
            reason=f"requiem real skill handoff to slot {target.index + 1}",
        )
        self.logger.info(f"requiem REAL skill fixed handoff to slot {target.index + 1}")

    def _real_skill_in_long_cd(self):
        """真技能按键后是否真进了"长CD"(= 真放成功了)。**只信这帧 OCR 真读到的 CD 数字**
        (skill_ocr_raw), 不经锚点推算、不看就绪图标——和统一规则一致: 读到数字才是真进CD。
        CD 数字有约 1s 滞后, 故在 REAL_SKILL_LANDED_CONFIRM_WINDOW 内轮询(每帧刷新 + 平A):
        一读到 >=REAL_SKILL_LANDED_MIN_CD 立即 True; 窗口内只读到就绪(无数字)/短CD → False
        (没放成/被打断)。"""
        deadline = clock.now() + self.REAL_SKILL_LANDED_CONFIRM_WINDOW
        while True:
            raw = self.task.skill_ocr_raw(self.index)
            if raw is not None and raw >= self.REAL_SKILL_LANDED_MIN_CD:
                return True
            if clock.now() >= deadline:
                return False
            self.normal_attack()
            self.sleep(self.REAL_SKILL_LANDED_POLL_INTERVAL)
            self.task.next_frame()

    def _try_land_real_skill(self):
        """放一次真技能并确认是否真进了**长CD**(= 放成功)。是→安排 overlap, 返回 True。
        还就绪(没按出去)/进短CD(被闪避打断的假成功)→ 返回 False, 交给 settle 补放/校准。"""
        if nitsa_overlap_partner(self) is not None:  # [lw] 妮夏等着接 A5, 图标变暗就走
            if not requiem_quick_skill(self):
                return False
            self._mark_real_skill_overlap("cast, icon dark")
            return True
        if not self.lw_click_skill_with_settlement(  # [lw]
            cooldown=self.REAL_SKILL_CD,
            max_duration=self.REAL_SKILL_RETRY_MAX_DURATION,
        ):
            return False
        if self._skill_still_available_after_input_mode_delay():
            return False  # 还就绪 = 没按出去
        if not self._real_skill_in_long_cd():
            return False  # 进的是短CD = 被打断, 不算放成功
        self._mark_real_skill_overlap("cast")
        return True

    def cast_real_skill(self, context=None):
        """真技能分支(伤害大头): 先起手平A进交战再放真技能。

        BaseChar.click_skill 统一处理放招后闪避导致的补发；这里只判断最终是否进入长 CD，
        决定是否安排 overlap 下场。
        """
        # 先平A出手进入交战, 再放真技能, 否则开战瞬间直接放会打空(技能消失)。
        engage = self.engage_attack_duration()
        if engage > 0:
            self.engage_before_skill(engage)
        self._real_skill_sound_dodge_blocked = True  # [lw]
        landed = False
        try:
            if self._try_land_real_skill():
                landed = True
                self._request_real_skill_configured_handoff(context)
                return True  # 一次就放进长CD(常见路径)→ 已 overlap
            # 通用 click_skill 已完成必要的打断恢复；复查最终长短 CD 决定是否下场。
            if self._real_skill_in_long_cd():
                self._mark_real_skill_overlap("settled")
                landed = True
                self._request_real_skill_configured_handoff(context)
                return True
            self.logger.info("requiem REAL skill 未放进长CD(被打断/没放出), 不切, 下轮重试")
            return False
        finally:
            if not landed:
                self._real_skill_sound_dodge_blocked = False  # [lw]

    def _skills_disabled_for_test(self, task=None):
        """Read the shared LW template E/Q test switch."""

        return self.lw_skills_disabled_for_test(task)

    def reset_state(self):
        super().reset_state()
        self.lw_clear_resource_handoff()
        self.skill_off_field_until = 0.0
        self._pending_double_4a = None
        self._d4_front_left_ms = 0.0
        self._d4_seam_t = 0.0
        self._d4_last_end = 0.0
        self._coaxis_switch_pending = False
        self._coaxis_ordinary_dodge_restart_pending = False
        self._coaxis_real_skill_handoff_until = 0.0
        self._real_skill_sound_dodge_blocked = False  # [lw]
        self.real_skill_return_lock_until = 0.0  # [lw]
