# [lw] DSDFarmTask(九百九十九夜) 的用户扩展:
# - 目标篝火按地点固定区域和确定性规则识别, 不运行期生成或读取临时锚点
# - click_traval_button: 修正上游"传送按钮未消失仍返回成功"的假成功判定
# - lw_wait_interac: 传送后交互提示缺失时, 先回主界面等加载, 仍失败再传送一次
#   (接线: DSDFarmTask.ensure_teleport 有界重试 + do_run 两个一行钩子)
# - lw_run_round: 单轮异常(如怪追到篝火导致交互失败)先打完/回主界面/传送回篝火再进下一轮,
#   连续异常超限才停; 未进入战斗的轮次记为失败而不是成功, 避免空跑被当作正常
# - lw_decline_npc_dialog: 篝火旁路过的 NPC(如不丢绵)选项对话按 esc 关不掉,
#   OCR 到拒绝选项后点击 (接线: DSDFarmTask.is_main 与 run_round 按 F 之后)
# - lw_enter_dsd_from_world: 从大世界启动时自动进入 999 并回到配置篝火, 见 dsd_world_entry.py
#   (接线: DSDFarmTask.do_run 一行)
import re
import time
from typing import TYPE_CHECKING

from ok import Box, TaskDisabledException, WaitFailedException

from src.Labels import Labels
from src.lw.dsd_loot import CONF_DRY, CONF_TRACE, LootMonitor, add_loot_config
from src.lw.dsd_world_entry import DSDWorldEntryMixin

if TYPE_CHECKING:
    from src.tasks.onetime.DSDFarmTask import DSDFarmTask

    _TaskProxy = DSDFarmTask
else:

    class _TaskProxy:
        pass


class LwNpcDialogInterrupted(Exception):
    """按 F 交互到了路边 NPC 的选项对话, 篝火菜单没有打开。"""


class DSDFarmExtMixin(DSDWorldEntryMixin, _TaskProxy):
    def __init__(self, *args, **kwargs):
        self._lw_loot = None
        self._lw_sampling = False
        super().__init__(*args, **kwargs)

    def lw_add_loot_config(self):
        add_loot_config(self, store=False)

    def start_rounds(self):
        super().start_rounds()
        self._lw_loot = None
        try:
            limit = int(self.config.get(CONF_DRY, 0))
        except (ValueError, TypeError):
            limit = 0
        if limit > 0:
            self._lw_loot = LootMonitor(limit, self.config.get(CONF_TRACE, False))
            self.info_set("连续无纽扣", f"0/{limit}")

    @property
    def frame(self):
        return self.lw_sample_loot(super().frame)

    def lw_sample_loot(self, frame):
        if self._lw_sampling and self._in_combat:
            try:
                self._lw_loot.capture(frame)
            except TaskDisabledException:
                raise
            except Exception as error:
                self._lw_sampling = False
                self._lw_loot = None
                self.log_warning(f"掉落采样异常, 改按轮数运行: {type(error).__name__}")
        return frame

    # 长挂机时地图状态可能短暂异常: 所有等待/重试都有界, 不无限等待也不无限走位
    LW_MAX_TELEPORT_ATTEMPTS = 4
    LW_INTERAC_RECOVER_WAIT = 30
    LW_TRAVEL_BUTTON_STUCK_WAIT = 6
    LW_INPUT_PAUSE_POLL_INTERVAL = 0.05
    LW_MAX_CONSECUTIVE_ROUND_ERRORS = 3
    LW_ROUND_FAIL_NO_COMBAT = "未检测到战斗"
    # NPC 选项列在屏幕右侧中下方, 只认拒绝类选项, 避免误接 NPC 的事件
    LW_NPC_OPTION_ROI = (0.66, 0.50, 0.96, 0.82)
    LW_NPC_DECLINE_RE = re.compile(r"别的事|抱歉")

    def _lw_held_keys(self):
        keys = getattr(self, "_lw_held_key_set", None)
        if keys is None:
            keys = set()
            self._lw_held_key_set = keys
        return keys

    def lw_release_held_keys(self):
        """Release keys held by 999 before waiting in either pause layer."""
        keys = self._lw_held_keys()
        if not keys:
            return
        interaction = self.executor.interaction
        for key in tuple(keys):
            interaction.send_key_up(key)

    def lw_restore_held_keys(self):
        """Restore keys released temporarily while 999 was paused."""
        keys = self._lw_held_keys()
        if not keys:
            return
        interaction = self.executor.interaction
        for key in tuple(keys):
            interaction.send_key_down(key)
    def lw_max_teleport_attempts(self):
        """RU ensure_teleport 的有界重试上限。"""
        return self.LW_MAX_TELEPORT_ATTEMPTS

    def lw_ensure_teleport_or_stop(self, fun):
        """Stop the farming task when bounded teleport recovery is exhausted."""
        if self.ensure_teleport(fun):
            return True
        self.log_error("传送回目标篝火失败, 已停止九百九十九夜挂机")
        raise TaskDisabledException()

    def lw_ensure_teleport(self, fun):
        """Bound a failed teleport recovery without changing the public task method."""
        origin_fun = None
        if self.team_dead:
            origin_fun = fun
            fun = self.teleport_on_spot
        switch = False
        attempts = 0
        max_attempts = self.lw_max_teleport_attempts()
        while attempts < max_attempts:
            try:
                if fun():
                    return True
            except TaskDisabledException:
                raise
            except Exception as error:
                self.log_warning_gated(f"teleport attempt failed: {error}")
            try:
                self.ensure_main()
            except TaskDisabledException:
                raise
            except Exception as error:
                self.log_warning_gated(f"ensure main failed during teleport retry: {error}")
            self.sleep(0.5)
            self.lw_hold_key_cancellable("w" if switch else "s", duration=3)
            switch = not switch
            attempts += 1
            if origin_fun:
                fun = origin_fun
        self.log_warning_gated("传送失败超过上限, 交由下一轮恢复")
        return False

    def lw_input_paused(self):
        """Return whether either the current task or the global executor is paused."""
        return self.paused or self.executor.paused

    def lw_wait_until_input_allowed(self):
        """Wait for both pause layers to clear, or stop immediately when 999 is disabled."""
        paused = False
        while True:
            try:
                self.executor.check_enabled(check_pause=False)
            except TaskDisabledException:
                self.lw_release_held_keys()
                raise
            if not self.lw_input_paused():
                if paused:
                    self.lw_restore_held_keys()
                return
            if not paused:
                self.lw_release_held_keys()
                paused = True
            time.sleep(self.LW_INPUT_PAUSE_POLL_INTERVAL)

    def lw_perform_input(self, action, *args, **kwargs):
        """Run one input action only while 999 and the global executor are both active."""
        self.lw_wait_until_input_allowed()
        return action(*args, **kwargs)

    def lw_hold_key_cancellable(self, key, duration):
        """Hold a recovery key, releasing it whenever either pause layer is entered."""
        interaction = self.executor.interaction
        remaining = duration
        key_down = False
        try:
            while remaining > 0:
                self.executor.check_enabled(check_pause=False)
                if self.lw_input_paused():
                    if key_down:
                        interaction.send_key_up(key)
                        key_down = False
                    self.lw_wait_until_input_allowed()
                    continue
                if not key_down:
                    interaction.send_key_down(key)
                    key_down = True
                wait_time = min(remaining, self.LW_INPUT_PAUSE_POLL_INTERVAL)
                start = time.monotonic()
                time.sleep(wait_time)
                remaining -= time.monotonic() - start
        finally:
            if key_down:
                interaction.send_key_up(key)

    def click_traval_button(self, travel_btn=None, raise_if_not_found=True):
        """修正 RU 假成功, 并用更短的卡死等待快速失败, 交给有界重试重新开图。"""
        if not isinstance(travel_btn, Box):
            travel_btn = self.wait_until(
                self.find_traval_button,
                time_out=10,
                raise_if_not_found=raise_if_not_found,
            )
        if not travel_btn:
            return False
        self.sleep(0.1)
        result = self.wait_until(
            lambda: not self.find_traval_button(),
            pre_action=lambda: self.lw_perform_input(
                self.operate_click, travel_btn, interval=2
            ),
            time_out=self.LW_TRAVEL_BUTTON_STUCK_WAIT,
            settle_time=0.5,
            raise_if_not_found=False,
        )
        self.sleep(0.1)
        if not result:
            self.log_warning_gated("travel button still visible, teleport did not complete")
        return bool(result)

    def lw_teleport_to_nearest_bonfire(self, threshold=0.7, time_out=10, *, zoom=None):
        """Teleport to the configured volcano target using deterministic map selection."""
        self.ensure_main()
        self.open_map(zoom=zoom)

        def find_volcano_bonfire():
            teleports = self.find_feature(
                Labels.bonfire_teleport,
                box=self.pos.screen.main_viewport.to_box(),
                threshold=threshold,
            )
            return self._lw_select_volcano_bonfire(teleports) if teleports else None

        teleport = self.wait_until(
            find_volcano_bonfire,
            time_out=time_out,
            raise_if_not_found=True,
        )
        self.log_info(f"found volcano map teleport {teleport}")
        self.lw_perform_input(
            self.operate_click, teleport, action_name="click_nearest_map_teleport"
        )
        self.sleep(0.5)
        return self.click_traval_button(raise_if_not_found=False)

    def lw_teleport_to_top_bonfire(self, box, threshold=0.7, *, zoom=None):
        """Teleport to a top bonfire using the location-specific deterministic box."""
        self.ensure_main()
        self.open_map(zoom=zoom)
        teleports = self.find_feature(Labels.bonfire_teleport, box=box, threshold=threshold)
        if not teleports:
            return False
        self.log_info(f"found map teleports {teleports}")
        teleport = min(teleports, key=lambda candidate: candidate.y)
        self.lw_perform_input(self.operate_click, teleport, action_name="click_map_teleport")
        self.sleep(0.5)
        return self.click_traval_button(raise_if_not_found=False)

    @property
    def interac_box(self):
        # 999 的"稍作休息"图标偏右, 1440p 下右缘在 1630, 原框只到 1618。
        # 等提示和按 F 前复查都使用这个范围。
        box = super().interac_box
        return box.copy(width_offset=round(box.width * 0.25))

    def lw_wait_interac(self, time_out=10):
        """等待篝火交互提示; 缺失时先回主界面等加载, 仍失败则重新传送一次。"""
        if self.wait_until(self.find_interac, time_out=time_out, raise_if_not_found=False):
            return True
        self.ensure_main()
        if self.wait_until(
            self.find_interac, time_out=self.LW_INTERAC_RECOVER_WAIT, raise_if_not_found=False
        ):
            return True
        self.log_warning_gated("interact prompt missing after teleport, re-teleporting")
        self.lw_teleport_back_to_location()
        self.sleep(1)
        found = self.wait_until(
            self.find_interac, time_out=self.LW_INTERAC_RECOVER_WAIT, raise_if_not_found=False
        )
        if not found:
            self.screenshot("dsd_farm_interac_missing")
            raise WaitFailedException()
        return found

    def lw_decline_npc_dialog(self) -> bool:
        """识别到 NPC 选项对话时点击拒绝选项, 返回是否点击了。"""
        options = self.ocr(
            box=self.box_of_screen(*self.LW_NPC_OPTION_ROI), match=self.LW_NPC_DECLINE_RE
        )
        if not options:
            return False
        self.log_info(f"NPC 选项对话, 点击拒绝: {options[0].name}")
        self.lw_perform_input(self.operate_click, options[0], after_sleep=1)
        return True

    def lw_abort_round_on_npc_dialog(self):
        """按 F 后若进入 NPC 对话: 拒绝并结束本轮, 交给本轮异常恢复重新传送。"""
        if self.lw_decline_npc_dialog():
            raise LwNpcDialogInterrupted("按 F 进入了 NPC 对话, 已拒绝")

    def _lw_round_error_count(self) -> int:
        return getattr(self, "_lw_consecutive_round_errors", 0)

    def lw_check_buttons(self, *, initial=False):
        if not getattr(self, "_lw_sampling", False):
            return
        monitor = self._lw_loot
        if initial and monitor.baseline is not None:
            return
        self._lw_sampling = False
        monitor.check_balance(self, initial=initial)
        self._lw_sampling = initial

    def lw_run_round(self, body) -> bool:
        monitor = self._lw_loot
        if monitor is None:
            return self._lw_run_combat_round(body)
        self._lw_sampling = True
        try:
            fought = self._lw_run_combat_round(body)
            self._lw_sampling = False
            if fought and self._lw_loot is not None:
                try:
                    monitor.finish(self)
                except TaskDisabledException:
                    raise
                except Exception as error:
                    self._lw_loot = None
                    self.log_warning(f"掉落识别异常, 改按轮数运行: {type(error).__name__}")
            return fought
        finally:
            self._lw_sampling = False
            monitor.reset_round()

    def _lw_run_combat_round(self, body) -> bool:
        """执行一轮并记录结果: 进入战斗才计成功; 单轮异常先恢复再进下一轮, 连续异常超限才停。"""
        try:
            fought = bool(body())
        except TaskDisabledException:
            raise
        except Exception as error:
            errors = self._lw_round_error_count() + 1
            self._lw_consecutive_round_errors = errors
            self.log_error("DSDFarmTask round error", error)
            self.add_failed(f"本轮异常 {type(error).__name__}")
            self._lw_sampling = False
            if errors >= self.LW_MAX_CONSECUTIVE_ROUND_ERRORS:
                self.log_error(f"连续 {errors} 轮异常, 已停止九百九十九夜挂机")
                raise TaskDisabledException()
            self.lw_recover_round()
            return False
        self._lw_consecutive_round_errors = 0
        if fought:
            self.add_success()
        else:
            self.add_failed(self.LW_ROUND_FAIL_NO_COMBAT)
        return fought

    def lw_recover_round(self):
        """单轮异常后的恢复: 怪追到篝火时先打完, 再回主界面并传送回目标篝火。"""
        try:
            if self.in_combat():
                self.log_info("round recovery: in combat, fight before teleporting back")
                self.deside_combat_action()
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_warning_gated(f"round recovery combat failed: {error}")
        try:
            self.ensure_main()
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_warning_gated(f"round recovery ensure main failed: {error}")
        self.lw_teleport_back_to_location()

    def lw_teleport_back_to_location(self):
        """进图或异常恢复时在同一张地图设置缩放并选篝火, 正常刷怪回程沿用缩放。"""
        location = self.config.get(self.CONF_LOCATION, None)
        if location == self.locations[0]:
            return self.lw_ensure_teleport_or_stop(lambda: self.lw_teleport_to_nearest_bonfire(zoom="max"))
        if location == self.locations[1]:
            box = self.box_of_screen(0.498, 0.102, 0.931, 0.827)
        else:
            box = self.box_of_screen(0.410, 0.234, 0.560, 0.556)
        return self.lw_ensure_teleport_or_stop(lambda: self.lw_teleport_to_top_bonfire(box, zoom="mid"))

    @staticmethod
    def _lw_select_volcano_bonfire(icons):
        """The configured volcano target is the leftmost bonfire on the bottom layer."""
        return min(icons, key=lambda icon: (icon.x, -icon.y))
