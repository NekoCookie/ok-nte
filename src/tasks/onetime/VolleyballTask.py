import re
import time
from enum import StrEnum

from ok import TaskDisabledException

from src.lw.volleyball_daily import VolleyballDailyMixin  # [lw]
from src.lw.volleyball_diagnostics import (  # [lw]
    VolleyballDiagnosticsMixin,
    record_volleyball_frame,
)
from src.lw.volleyball_ext import (  # [lw]
    VolleyballSpikeExtMixin,
    volleyball_hud_visible,
)
from src.lw.volleyball_exp import VolleyballExpMixin  # [lw]
from src.lw.volleyball_landing import (  # [lw]
    LANDING_CONFIG_DEFAULTS,
    LANDING_CONFIG_DESCRIPTIONS,
    lw_rally_keys_allowed,
    validate_landing_config,
)
from src.lw.volleyball_service import (  # [lw]
    lw_check_service_toss,
    lw_note_service_j,
    lw_service_k_elapsed,
    lw_service_k_ready,
    lw_service_restart_due,
)
from src.lw.volleyball_timing_test import (  # [lw]
    TIMING_TEST_CONFIG_TYPE,
    TIMING_TEST_DEFAULTS,
    TIMING_TEST_DESCRIPTIONS,
    lw_serve_k_sent,
    lw_watch_serve_result,
    validate_timing_test_config,
)
from src.lw.volleyball_weekly import (  # [lw]
    VolleyballWeeklyMixin,
    lw_skip_weekly_pause,
    volleyball_mode,
)
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.NTEOneTimeTask import NTEOneTimeTask
from src.tasks.trigger.SkipDialogTask import SkipDialogTask
from src.ui.icons import task_icon

INST = "进入比赛后开始任务"
EN_INST = "Start the mission after entering the game"


# [lw] The local volleyball HUD is the reliable source for match phase transitions.
class VolleyballMatchState(StrEnum):
    WAITING = "waiting"
    SERVICE = "service"
    RALLY = "rally"
    SPIKE_CANDIDATE = "spike_candidate"
    SPIKE_CUE = "spike_cue"
    SPIKE_RECOVERY = "spike_recovery"
    UNKNOWN = "unknown"


class VolleyballTask(
    VolleyballDiagnosticsMixin,
    VolleyballDailyMixin,
    VolleyballWeeklyMixin,
    VolleyballExpMixin,
    VolleyballSpikeExtMixin,
    NTEOneTimeTask,
    BaseNTETask,
):  # [lw]
    CONF_MODE = "模式"
    CONF_SERVE_DELAY = "发球等待时间"
    CONF_PLAY_INTERVAL = "普通回合按键间隔"
    CONF_RALLY_KEY_MODE = "接球按键"
    CONF_POSITION_ADJUST = "每4次按键调整位置"
    CONF_POSITION_ADJUST_INTERVAL = "位置调整按键间隔"
    CONF_LANDING_YIELD = "落点靠近队友时不接球"  # [lw]
    MODE_EXP = "刷经验"
    MODE_AUTO = "自动闯关"
    MODE_SUP = "辅助扣发球"
    MODES = [MODE_EXP, MODE_AUTO, VolleyballWeeklyMixin.MODE_WEEKLY]  # [lw]
    RALLY_KEY_MODE_ALTERNATE = "J/K交替"
    RALLY_KEY_MODE_J = "仅J"
    RALLY_KEY_MODE_K = "仅K"
    RALLY_KEY_MODES = [RALLY_KEY_MODE_ALTERNATE, RALLY_KEY_MODE_J, RALLY_KEY_MODE_K]
    INFO_MATCH_COUNT = "已打比赛"
    INFO_WIN_COUNT = "赢球次数"
    INFO_LOSS_COUNT = "输球次数"
    INFO_LEVEL_STATUS = "关卡状态"
    LOSE_TEXT_RE = re.compile(r"L[O0](?:[S5][E3]?)?", re.IGNORECASE)
    WIN_TEXT_RE = re.compile(r"W[I1L]N", re.IGNORECASE)
    NEXT_LEVEL_ACTION_RE = re.compile(r"下一关|NEXT(?:\s+LEVEL)?", re.IGNORECASE)
    RESTART_ACTION_RE = re.compile(r"重新开始|RESTART", re.IGNORECASE)
    RESULT_TEXT_ROI = (0.65, 0.07, 0.99, 0.27)
    RESULT_ACTIONS_ROI = (0.02, 0.70, 0.30, 0.98)
    STAR_ROIS = (
        (0.941, 0.521, 0.964, 0.563),
        (0.941, 0.575, 0.964, 0.617),
        (0.941, 0.629, 0.964, 0.671),
    )
    STAR_GOLD_COLOR = {
        "r": (230, 255),
        "g": (170, 255),
        "b": (0, 140),
    }
    STAR_GOLD_THRESHOLD = 0.15
    # [lw] Right-side key glyphs provide a fast state signal without OCR or model inference.
    SERVICE_ACTION_ROIS = (
        (0.978, 0.405, 0.986, 0.421),
        (0.978, 0.437, 0.986, 0.453),
    )
    RALLY_ACTION_ROIS = (
        (0.978, 0.518, 0.986, 0.534),
        (0.978, 0.550, 0.986, 0.566),
    )
    SERVICE_ACTION_WHITE_THRESHOLD = 0.04
    DEFAULT_SERVE_DELAY = 2.5
    MIN_SERVE_DELAY = 0.5
    MAX_SERVE_DELAY = 5.0
    SERVE_DELAY_RANGE_ERROR = "发球等待时间必须在0.5到5.0秒之间"
    DEFAULT_PLAY_INTERVAL = 0.25  # [lw]
    MIN_PLAY_INTERVAL = 0.1
    MAX_PLAY_INTERVAL = 2.0
    PLAY_INTERVAL_RANGE_ERROR = "普通回合按键间隔必须在0.1到2.0秒之间"
    DEFAULT_POSITION_ADJUST = True
    DEFAULT_POSITION_ADJUST_INTERVAL = 0.05  # [lw]
    MIN_POSITION_ADJUST_INTERVAL = 0.05
    MAX_POSITION_ADJUST_INTERVAL = 2.0
    POSITION_ADJUST_INTERVAL_RANGE_ERROR = "位置调整按键间隔必须在0.05到2.0秒之间"
    POSITION_ADJUST_DOWN_TIME = 0.02
    SERVICE_RALLY_CONFIRM_FRAMES = 2
    SERVICE_PHASE_WARNING_SECONDS = 10.0
    MATCH_RECOGNITION_INTERVAL = 0.02
    MATCH_END_CHECK_INTERVAL_SECONDS = 0.5
    UNKNOWN_STATE_WARNING_SECONDS = 10.0
    MATCH_STATE_LABELS = {
        VolleyballMatchState.WAITING: "等待比赛",
        VolleyballMatchState.SERVICE: "发球",
        VolleyballMatchState.RALLY: "接球/进攻",
        VolleyballMatchState.SPIKE_CANDIDATE: "扣球准备",
        VolleyballMatchState.SPIKE_CUE: "扣球",
        VolleyballMatchState.SPIKE_RECOVERY: "扣球恢复",
        VolleyballMatchState.UNKNOWN: "等待识别",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "排球之星"
        self.icon = task_icon("vball")
        self.group_name = "都市闲趣"
        self.group_icon = task_icon("city_fun")
        self.default_config.update(
            {
                self.CONF_MODE: self.MODE_EXP,
                self.CONF_SERVE_DELAY: self.DEFAULT_SERVE_DELAY,
                self.CONF_PLAY_INTERVAL: self.DEFAULT_PLAY_INTERVAL,
                self.CONF_RALLY_KEY_MODE: self.RALLY_KEY_MODE_J,  # [lw]
                self.CONF_POSITION_ADJUST: self.DEFAULT_POSITION_ADJUST,
                self.CONF_POSITION_ADJUST_INTERVAL: self.DEFAULT_POSITION_ADJUST_INTERVAL,
                self.CONF_DIAGNOSTICS: True,  # [lw] Bounded evidence for serve/spike failures.
                self.CONF_NR_LABEL: "关闭",  # [lw]
                self.CONF_WEEKLY_THEN_EXP: True,  # [lw]
                self.CONF_LANDING_YIELD: True,  # [lw]
                **LANDING_CONFIG_DEFAULTS,  # [lw]
                **TIMING_TEST_DEFAULTS,  # [lw]
            }
        )
        self.config_description.update(
            {
                # [lw] Weekly navigation starts at the supplied middle-of-event screens.
                self.CONF_MODE: "刷经验: 在大世界启动会传送到房屋, 再经地图前往星沉湾排球场, "
                "选择热身时间01, 残虹主控、薄荷队友后开始比赛, 结算后重新开始; "
                "自动周赛: 在大世界启动会经无首铁驭和地图自动前往理想馆排球场; "
                "也可从小组赛准备页、选人页或比赛中启动, "
                "先选残虹主控、再选薄荷队友, 结算后继续比赛; "
                "适配图示7人选人布局, 晋级提示自动关闭, 冠军或淘汰后点离开回到大世界",
                self.CONF_LANDING_YIELD: "接球阶段识别脚下绿环、蓝色落点和队友薄荷(青色头发+棕色鞋)的脚; "  # [lw]
                "落点在薄荷接球范围内且离她比离自己更近时暂停 J/K, 避免和队友抢球; "
                "离双方都远, 或看不到落点、找不到薄荷、两人贴在一起等无法判断时都由自己接; "
                "已让给薄荷的球被她挡住落点时最多继续让1秒, 落点出现在自己脚边则立即恢复. "
                "不影响发球、扣球和 A/S",
                **LANDING_CONFIG_DESCRIPTIONS,  # [lw]
                **TIMING_TEST_DESCRIPTIONS,  # [lw]
                self.CONF_WEEKLY_THEN_EXP: "自动周赛获得冠军或被淘汰、离开回到大世界后, "  # [lw]
                "自动转入刷经验并一直循环; 关闭则回到大世界后结束",
                self.CONF_DIAGNOSTICS: "保存发球和扣球前后截图及时间记录到logs/volleyball; "
                "每50毫秒最多采样一次, 每次运行最多3000组, 不保存底部UID区域; 排查后可关闭",
                self.CONF_NR_LABEL: "手动标注本次游戏NR设置, 不会自动检测或修改画质; "
                "分别开启和关闭NR各运行一场便于比较",
                self.CONF_SERVE_DELAY: "抛球后等待多久再按发球键, 可设置0.5到5.0秒, 默认2.5秒. 运行中修改会在下一次发球时生效",
                self.CONF_PLAY_INTERVAL: "普通回合 J/K 的最短按键间隔, 可设置0.1到2.0秒, 默认0.25秒. 运行中修改会在下一次按键时生效",  # [lw]
                self.CONF_RALLY_KEY_MODE: "普通接球/进攻阶段可选择 J/K 交替、全部使用 J 或全部使用 K. 单键模式保持原按键频率, 不影响发球和蓝色扣球",
                self.CONF_POSITION_ADJUST: "开启后在普通回合持续交替发送 A/S, 与 J/K 使用独立间隔, 不再暂停接球",
                self.CONF_POSITION_ADJUST_INTERVAL: "普通回合中相邻 A/S 的最短按键间隔, 可设置0.05到2.0秒, 默认0.05秒",  # [lw]
            }
        )
        self.config_type.update(
            {
                self.CONF_MODE: {
                    "type": "drop_down",
                    "options": self.MODES,
                },
                self.CONF_RALLY_KEY_MODE: {
                    "type": "drop_down",
                    "options": self.RALLY_KEY_MODES,
                },
                self.CONF_NR_LABEL: {  # [lw]
                    "type": "drop_down",
                    "options": ["未标注", "开启", "关闭"],
                },
                **TIMING_TEST_CONFIG_TYPE,  # [lw]
            }
        )
        self.instructions = (  # [lw]
            "刷经验和自动周赛可在大世界、选关或准备页、比赛中启动; 自动闯关需进入比赛后启动"
            if self.is_chinese()
            else "Exp and weekly modes start from the open world, the court menus or a match; auto mode starts in a match"
        )
        self.sleep_check_interval = 0.2
        self.match_count = 0
        self.win_count = 0
        self.loss_count = 0
        self._match_result_recorded = False
        self._position_adjust_key = "a"
        self.reset_match_state()

    def validate_config(self, key, value):
        if error := validate_landing_config(key, value):  # [lw]
            return error
        if error := validate_timing_test_config(key, value):  # [lw]
            return error
        if key == self.CONF_SERVE_DELAY:
            try:
                delay = float(value)
            except (TypeError, ValueError):
                return self.SERVE_DELAY_RANGE_ERROR
            if not self.MIN_SERVE_DELAY <= delay <= self.MAX_SERVE_DELAY:
                return self.SERVE_DELAY_RANGE_ERROR
        if key == self.CONF_PLAY_INTERVAL:
            try:
                interval = float(value)
            except (TypeError, ValueError):
                return self.PLAY_INTERVAL_RANGE_ERROR
            if not self.MIN_PLAY_INTERVAL <= interval <= self.MAX_PLAY_INTERVAL:
                return self.PLAY_INTERVAL_RANGE_ERROR
        if key == self.CONF_POSITION_ADJUST_INTERVAL:
            try:
                interval = float(value)
            except (TypeError, ValueError):
                return self.POSITION_ADJUST_INTERVAL_RANGE_ERROR
            if not (
                self.MIN_POSITION_ADJUST_INTERVAL
                <= interval
                <= self.MAX_POSITION_ADJUST_INTERVAL
            ):
                return self.POSITION_ADJUST_INTERVAL_RANGE_ERROR
        return super().validate_config(key, value)

    def run(self):
        super().run()
        try:
            self.lw_start_volleyball_diagnostics()  # [lw]
            self.do_run()
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_error("VolleyballTask error", e)
            raise
        finally:
            self.lw_stop_volleyball_diagnostics()  # [lw]

    def do_run(self):
        self.lw_reset_weekly_flow()  # [lw]
        self._lw_mode_override = None  # [lw] Set when weekly hands over to exp farming.
        self.match_count = 0
        self.win_count = 0
        self.loss_count = 0
        self._match_result_recorded = False
        self._position_adjust_key = "a"
        self.reset_match_state()
        self.info_set(self.INFO_MATCH_COUNT, self.match_count)
        self.info_set(self.INFO_WIN_COUNT, self.win_count)
        self.info_set(self.INFO_LOSS_COUNT, self.loss_count)
        self.info_set(self.INFO_LEVEL_STATUS, "进行中")
        if self.lw_is_daily_run():  # [lw] 日常: 刷完经验再打周赛
            return self.lw_run_daily_volleyball()  # [lw]
        match self.config.get(self.CONF_MODE):  # [lw] Open-world entries for the long-running modes.
            case VolleyballWeeklyMixin.MODE_WEEKLY:
                self.lw_enter_weekly()
            case self.MODE_EXP:
                self.lw_enter_exp()
        return self.auto_play()

    def sleep_check(self):
        super().sleep_check()
        if self.check_monthly_card():
            self.handle_monthly_card()

    def auto_play(self):
        # [lw] Keep recognizing the local volleyball HUD instead of stopping on one missed signal.
        skip_task = self.get_task_by_class(SkipDialogTask)
        switch_key = False
        key = "j"
        match_started = False
        self._lw_weekly_loop_at = None  # [lw] Pause gaps are measured within this loop only.
        while True:
            now = time.monotonic()
            lw_skip_weekly_pause(self, now)  # [lw] A pause must not count toward page timeouts.
            match_state = self.get_match_state()
            lw_watch_serve_result(self, time.monotonic())  # [lw] perfect-serve outline
            record_volleyball_frame(self)  # [lw]
            if match_state is None:
                if self.should_handle_match_end(now) and self.handle_match_end():
                    if (  # [lw] Weekly completion returns through the normal task lifecycle.
                        volleyball_mode(self) == VolleyballWeeklyMixin.MODE_WEEKLY
                        and self.lw_weekly_complete()
                        and not self.lw_weekly_continue_exp()
                    ):
                        return
                    if self.lw_daily_exp_finished():  # [lw] 日常的经验局打够了
                        return  # [lw]
                    match_started = False
                    self.reset_match_state()
                    # [lw] Resets must not remove the OCR interval while advancing weekly menus.
                    self._last_match_end_check_at = time.monotonic()
                    self.sleep(self.MATCH_RECOGNITION_INTERVAL)
                    continue

                # [lw] Weekly menus/loading must not consume generic skip or pending serve input.
                if (
                    volleyball_mode(self) == VolleyballWeeklyMixin.MODE_WEEKLY  # [lw]
                    and self.lw_weekly_menu_active()
                ):
                    self.sleep(self.MATCH_RECOGNITION_INTERVAL)
                    continue
                skip_task.check_skip()
                self.handle_service(is_service=False)
                self.mark_match_state_unknown(now)
                self.sleep(self.MATCH_RECOGNITION_INTERVAL)
                continue

            if not match_started:
                self.begin_match()
                match_started = True
            # [lw] A confirmed match HUD completes weekly start/loading and resets menu retries.
            if volleyball_mode(self) == VolleyballWeeklyMixin.MODE_WEEKLY:
                self.lw_weekly_match_running()
            self.mark_match_state(match_state)

            if match_state == VolleyballMatchState.SERVICE:
                self.handle_service(is_service=True)
            else:
                if self.handle_service_rally():
                    self.sleep(self.MATCH_RECOGNITION_INTERVAL)
                    continue
                if match_state == VolleyballMatchState.SPIKE_CUE:
                    self.handle_spike_cue()
                elif match_state in {
                    VolleyballMatchState.SPIKE_CANDIDATE,
                    VolleyballMatchState.SPIKE_RECOVERY,
                }:
                    pass
                else:
                    key, switch_key = self.play_once(key, switch_key)

            self.sleep(self.MATCH_RECOGNITION_INTERVAL)

    def begin_match(self):
        self._match_result_recorded = False
        self._position_adjust_key = "a"
        self.reset_service_phase()
        self.reset_spike_phase()
        self.log_info("game begin")
        return True

    def get_match_state(self):
        if self.is_service():
            self.reset_spike_phase()
            return VolleyballMatchState.SERVICE
        rally_active = self.is_rally()
        spike_phase = self.lw_observe_spike_phase(rally_active)
        if spike_phase == self.LW_SPIKE_CANDIDATE:
            return VolleyballMatchState.SPIKE_CANDIDATE
        if spike_phase == self.LW_SPIKE_CONFIRMED:
            return VolleyballMatchState.SPIKE_CUE
        if spike_phase == self.LW_SPIKE_RECOVERY:
            return VolleyballMatchState.SPIKE_RECOVERY
        if rally_active:
            return VolleyballMatchState.RALLY
        return None

    def mark_match_state(self, match_state):
        if self._match_state == match_state:
            return
        self._match_state = match_state
        self._unknown_state_started_at = None
        self.info_set(self.INFO_LEVEL_STATUS, self.MATCH_STATE_LABELS[match_state])
        self.log_info(f"volleyball state: {match_state.value}")

    def mark_match_state_unknown(self, now):
        if self._unknown_state_started_at is None:
            self._unknown_state_started_at = now
            self._match_state = VolleyballMatchState.UNKNOWN
            self.info_set(self.INFO_LEVEL_STATUS, self.MATCH_STATE_LABELS[self._match_state])
            self.log_info("volleyball state: unknown; continuing recognition")

        unknown_duration = now - self._unknown_state_started_at
        if unknown_duration >= self.UNKNOWN_STATE_WARNING_SECONDS and not self._unknown_state_warning_logged:
            self._unknown_state_warning_logged = True
            self.log_warning("volleyball UI is still unrecognized; continuing recognition without input")
        return unknown_duration

    def should_handle_match_end(self, now):
        if now - self._last_match_end_check_at < self.MATCH_END_CHECK_INTERVAL_SECONDS:
            return False
        self._last_match_end_check_at = now
        return True

    # [lw] Advance serve timing without blocking HUD recognition between J and K.
    def handle_service(self, is_service=None):
        now = time.monotonic()
        if is_service is None:
            is_service = self.is_service()
        if not is_service:
            return self.handle_service_unknown(now)

        self._service_rally_frame_count = 0
        if self._service_phase_active:
            self.check_service_phase_timeout(now)
            lw_check_service_toss(self, now)  # [lw] The game sometimes drops the first J.
            if not lw_service_restart_due(self, now):  # [lw] Every J dropped: serve again.
                return self.advance_service_phase(now)

        self._service_phase_active = True
        self._service_phase_started_at = now
        self._service_phase_warning_logged = False
        self.log_info("new service phase")
        serve_delay = self.get_serve_delay()
        sent = self.send_key("j")
        self._service_j_sent_at = time.monotonic()
        lw_note_service_j(self)  # [lw] K is timed on the perf counter.
        if sent:
            self._service_k_due_at = self._service_j_sent_at + serve_delay
            self.log_info(
                f"volleyball input: service J; service K scheduled in {serve_delay:.3f}s"
            )
        else:
            self._service_k_due_at = None
            self.log_warning("volleyball input rejected: service J; service K not scheduled")
        record_volleyball_frame(self, "service_j", sent=bool(sent), due=self._service_k_due_at)  # [lw]
        return True

    def handle_service_unknown(self, now):
        if not self._service_phase_active:
            return False
        if getattr(self, "_lw_match_hud_visible", None) is False:  # [lw]
            self.reset_service_phase()
            record_volleyball_frame(self, "service_cancel", reason="hud_missing")
            return False
        # [lw] An unrecognized frame is a HUD gap, not proof that the serve phase ended.
        self._service_rally_frame_count = 0
        return self.advance_service_phase(now)

    def handle_service_rally(self):
        if not self._service_phase_active:
            return False

        now = time.monotonic()
        self._service_rally_frame_count += 1
        if self._service_rally_frame_count < self.SERVICE_RALLY_CONFIRM_FRAMES:
            self.log_info(
                "service-to-rally transition pending; "
                f"{self._service_rally_frame_count}/{self.SERVICE_RALLY_CONFIRM_FRAMES} frames"
            )
            return self.advance_service_phase(now)

        self.log_info(
            "service-to-rally transition confirmed; "
            f"{self._service_rally_frame_count} consecutive frames"
        )
        return self.handle_service_release(now)

    def advance_service_phase(self, now):
        # [lw] Within one turn of the due time K sleeps the rest instead of landing a turn late.
        if self._service_k_due_at is not None and lw_service_k_ready(self, now):
            self._service_k_due_at = None
            sent = self.send_key("k")
            precise = lw_service_k_elapsed(self)  # [lw]
            elapsed = now - self._service_j_sent_at
            if sent:
                self.log_info(f"volleyball input: service K; {elapsed:.3f}s after service J")
                if precise is not None:  # [lw]
                    self.log_info(f"service K timing: {precise:.4f}s after J (perf counter)")
                lw_serve_k_sent(self, time.monotonic())  # [lw] judge our own serves
            else:
                self.log_warning("volleyball input rejected: service K")
            record_volleyball_frame(  # [lw]
                self, "service_k", sent=bool(sent), elapsed=elapsed, precise_elapsed=precise
            )
        return True

    def get_serve_delay(self):
        configured_delay = self.config.get(self.CONF_SERVE_DELAY, self.DEFAULT_SERVE_DELAY)
        try:
            delay = float(configured_delay)
        except (TypeError, ValueError):
            self.log_warning(
                f"invalid serve delay {configured_delay!r}; using {self.DEFAULT_SERVE_DELAY:.1f}s"
            )
            return self.DEFAULT_SERVE_DELAY
        return max(self.MIN_SERVE_DELAY, min(delay, self.MAX_SERVE_DELAY))

    def get_play_interval(self):
        configured_interval = self.config.get(self.CONF_PLAY_INTERVAL, self.DEFAULT_PLAY_INTERVAL)
        try:
            interval = float(configured_interval)
        except (TypeError, ValueError):
            self.log_warning(
                f"invalid play interval {configured_interval!r}; using {self.DEFAULT_PLAY_INTERVAL:.1f}s"
            )
            return self.DEFAULT_PLAY_INTERVAL
        return max(self.MIN_PLAY_INTERVAL, min(interval, self.MAX_PLAY_INTERVAL))

    def get_position_adjust_interval(self):
        configured_interval = self.config.get(
            self.CONF_POSITION_ADJUST_INTERVAL,
            self.DEFAULT_POSITION_ADJUST_INTERVAL,
        )
        try:
            interval = float(configured_interval)
        except (TypeError, ValueError):
            self.log_warning(
                "invalid position-adjust interval "
                f"{configured_interval!r}; using {self.DEFAULT_POSITION_ADJUST_INTERVAL:.1f}s"
            )
            return self.DEFAULT_POSITION_ADJUST_INTERVAL
        return max(
            self.MIN_POSITION_ADJUST_INTERVAL,
            min(interval, self.MAX_POSITION_ADJUST_INTERVAL),
        )

    def handle_service_release(self, now=None):
        if not self._service_phase_active:
            return False

        if self._service_k_due_at is not None:
            now = time.monotonic() if now is None else now
            elapsed = now - self._service_j_sent_at
            self.log_info(
                f"service phase cleared; pending service K cancelled after {elapsed:.3f}s"
            )
        else:
            self.log_info("service phase cleared")
        self.reset_service_phase()
        return False

    def check_service_phase_timeout(self, now):
        elapsed = now - self._service_phase_started_at
        if elapsed >= self.SERVICE_PHASE_WARNING_SECONDS and not self._service_phase_warning_logged:
            self._service_phase_warning_logged = True
            self.log_warning("serve UI has not cleared; continuing recognition without duplicate input")
            record_volleyball_frame(self, "service_stalled", elapsed=elapsed)  # [lw]

    def reset_service_phase(self):
        self._service_phase_active = False
        self._service_phase_started_at = 0.0
        self._service_phase_warning_logged = False
        self._service_j_sent_at = 0.0
        self._service_k_due_at = None
        self._service_rally_frame_count = 0
        self._lw_service_restarts = 0  # [lw]

    def handle_spike_cue(self):
        return self.lw_handle_spike_cue()

    def reset_spike_phase(self):
        self.lw_reset_spike_state()

    def reset_match_state(self):
        self.reset_service_phase()
        self.reset_spike_phase()
        self._match_state = VolleyballMatchState.WAITING
        self._unknown_state_started_at = None
        self._unknown_state_warning_logged = False
        self._last_match_end_check_at = 0.0

    def play_once(self, key, switch_key):
        match volleyball_mode(self):  # [lw]
            case self.MODE_EXP | self.MODE_AUTO | VolleyballWeeklyMixin.MODE_WEEKLY:  # [lw]
                position_adjust_enabled = self.config.get(
                    self.CONF_POSITION_ADJUST,
                    self.DEFAULT_POSITION_ADJUST,
                )
                rally_key = self.get_rally_key(key)
                if lw_rally_keys_allowed(self) and self.send_key(  # [lw] Yield far landings.
                    rally_key,
                    interval=self.get_play_interval(),
                    action_name="volleyball_rally",
                ):
                    # [lw] Identify ordinary rally inputs separately from spike inputs in logs.
                    self.log_info(f"volleyball input: rally {rally_key.upper()}")
                    record_volleyball_frame(self, "rally_key", key=rally_key)  # [lw]
                    key, switch_key = ("j" if switch_key else "k"), not switch_key
                if position_adjust_enabled:
                    position_key = self._position_adjust_key
                    if self.send_key(
                        position_key,
                        down_time=self.POSITION_ADJUST_DOWN_TIME,
                        interval=self.get_position_adjust_interval(),
                        action_name="volleyball_position_adjust",
                    ):
                        self.log_info(
                            f"volleyball input: position {position_key.upper()}"
                        )
                        self._position_adjust_key = "s" if position_key == "a" else "a"
                else:
                    self._position_adjust_key = "a"
            case self.MODE_SUP:
                pass
        return key, switch_key

    def get_rally_key(self, alternating_key):
        match self.config.get(self.CONF_RALLY_KEY_MODE, self.RALLY_KEY_MODE_ALTERNATE):
            case self.RALLY_KEY_MODE_J:
                return "j"
            case self.RALLY_KEY_MODE_K:
                return "k"
            case _:
                return alternating_key

    def handle_match_end(self):
        # [lw] Weekly pages share the existing throttled non-match recognition path.
        if volleyball_mode(self) == VolleyballWeeklyMixin.MODE_WEEKLY:
            return self.lw_handle_weekly_flow()
        match volleyball_mode(self):
            case self.MODE_EXP:
                if not (restart_box := self.get_match_end_button(next_level=False)):
                    self.lw_check_daily_exp_stall()  # [lw]
                    return False
                won = self.lw_read_match_outcome()  # [lw] 标题比按钮晚出来时多读几次
                if self.lw_daily_exp_result(won):  # [lw] 日常打够了就离开
                    return True  # [lw]
                self.handle_match_result(restart_box, won=won, next_level=False)
                return True
            case self.MODE_AUTO:
                if not (restart_box := self.get_match_end_button(next_level=False)):
                    return False
                won = self.lw_read_match_outcome()  # [lw] 标题比按钮晚出来时多读几次
                if won is not False:
                    self.sleep(1)
                    if self.has_three_stars():
                        if next_box := self.get_match_end_button(next_level=True):
                            self.handle_match_result(next_box, won=True, next_level=True)
                            return True
                        return False
                self.handle_match_result(restart_box, won=won, next_level=False)
                return True
            case self.MODE_SUP:
                pass
        return False

    def handle_match_result(self, box, won, next_level):
        self.reset_match_state()
        if next_level:
            status = "进入下一关"
        elif won is False:
            status = "本局失败"
        else:
            status = "重开当前关"
        self.info_set(self.INFO_LEVEL_STATUS, status)
        self.click_match_end_button(box, won)

    def click_match_end_button(self, box, won):
        self.operate_click(box, after_sleep=0.5)
        if self._match_result_recorded:
            return
        self._match_result_recorded = True
        self.match_count += 1
        self.info_set(self.INFO_MATCH_COUNT, self.match_count)
        if won is True:
            self.win_count += 1
            self.info_set(self.INFO_WIN_COUNT, self.win_count)
        elif won is False:
            self.loss_count += 1
            self.info_set(self.INFO_LOSS_COUNT, self.loss_count)

    def has_three_stars(self):
        return all(
            self.calculate_color_percentage(
                self.STAR_GOLD_COLOR,
                self.box_of_screen(*star_roi),
            )
            >= self.STAR_GOLD_THRESHOLD
            for star_roi in self.STAR_ROIS
        )

    def get_match_end_button(self, next_level):
        if next_level:
            action_re = self.NEXT_LEVEL_ACTION_RE
        else:
            action_re = self.RESTART_ACTION_RE
        box = self.box_of_screen(*self.RESULT_ACTIONS_ROI, name="volleyball_result_actions")
        return next(iter(self.ocr(box=box, match=action_re)), None)

    def is_match_lost(self):
        return self.has_match_result(self.LOSE_TEXT_RE)

    def is_match_won(self):
        return self.has_match_result(self.WIN_TEXT_RE)

    # [lw] Result actions advance the main flow; title OCR only classifies optional statistics.
    def get_match_outcome(self):
        if self.is_match_lost():
            return False
        if self.is_match_won():
            return True
        self.log_warning("volleyball result title was not recognized; continuing without win/loss stats")
        return None

    def has_match_result(self, result_text_re):
        box = self.box_of_screen(*self.RESULT_TEXT_ROI, name="volleyball_result_text")
        return bool(self.ocr(box=box, match=result_text_re))

    def is_service(self):
        self._lw_match_hud_visible = volleyball_hud_visible(self)  # [lw]
        return (  # [lw] Highlighted help alone does not prove control of the serve.
            self._lw_match_hud_visible
            and self.are_actions_highlighted(self.SERVICE_ACTION_ROIS)
            and not self.are_actions_highlighted(self.RALLY_ACTION_ROIS)
        )

    def is_rally(self):
        self._lw_match_hud_visible = volleyball_hud_visible(self)  # [lw]
        return self._lw_match_hud_visible and self.are_actions_highlighted(
            self.RALLY_ACTION_ROIS
        )

    def are_actions_highlighted(self, action_rois):
        from src import text_white_color

        return all(
            self.calculate_color_percentage(
                text_white_color,
                self.box_of_screen(*roi),
            )
            > self.SERVICE_ACTION_WHITE_THRESHOLD
            for roi in action_rois
        )

    def is_spike_cue(self):
        return self.lw_is_spike_cue()
