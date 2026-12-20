from ok import TaskDisabledException

from src.combat.BaseCombatTask import BaseCombatTask
from src.Labels import Labels
from src.lw.dsd_farm_ext import DSDFarmExtMixin  # [lw]
from src.tasks.BaseNTETask import Box
from src.tasks.NTEOneTimeTask import NTEOneTimeTask
from src.ui.icons import task_icon
from src.utils import html_format as html

INST = html.join(
    html.line(
        "手动传送到目标篝火后, "
        f"{html.inline('不要转动视角', '#FF5555', bold=True)}, 直接开始任务。",
    ),
    html.gap(),
    html.line("巧克力火山-底层最左边的篝火", bold=True),
    html.line("火山有两层, 请选择<b>底层</b>地图最左边的篝火。", indent=1),
    html.line("这个篝火只有二周目以后才能到达, 推荐在这里刷到 100 级。", indent=1),
    html.line('<a href="https://b23.tv/qsEVcDO">跟跑视频</a>', indent=1),
    html.gap(),
    html.line("赤龙古堡-龙之高塔室外篝火", bold=True),
    html.line("龙之高塔只有两个篝火, 目标是室外旁边有棵树的篝火。", indent=1),
    html.line("推荐三周目才来这里, 主要目的是刷纽扣。", indent=1),
    html.gap(),
    html.line("赤龙古堡-残丝长巷篝火", bold=True),
    html.line("残丝长巷附近只有三个篝火, 目标是唯一在室内的篝火。", indent=1),
    html.line("推荐三周目才来这里, 主要目的是刷纽扣。", indent=1),
)

EN_INST = html.join(
    html.line(
        "Manually teleport to the target checkpoint. "
        f"{html.inline('Do not rotate the camera', '#FF5555', bold=True)}. "
        "Start the task immediately.",
    ),
    html.gap(),
    html.line(
        "Chocolate Volcano — Leftmost checkpoint on the bottom layer",
        bold=True,
    ),
    html.line(
        "The volcano has two layers. Choose the leftmost checkpoint on the <b>bottom layer</b>.",
        indent=1,
    ),
    html.line(
        "This checkpoint is only accessible in New Game+ (NG+). "
        "Recommended for grinding to Lv.100.",
        indent=1,
    ),
    html.line('<a href="https://b23.tv/qsEVcDO">Video Guide</a>', indent=1),
    html.gap(),
    html.line("Red Dragon Castle — Dragon Tower outdoor checkpoint", bold=True),
    html.line(
        "There are only two checkpoints in the Dragon Tower. "
        "Choose the outdoor one next to a tree.",
        indent=1,
    ),
    html.line("Recommended for NG++ (3rd playthrough), mainly for farming Buttons.", indent=1),
    html.gap(),
    html.line("Red Dragon Castle — Silken Alley checkpoint", bold=True),
    html.line(
        "There are only three checkpoints near Silken Alley. Choose the only indoor one.",
        indent=1,
    ),
    html.line("Recommended for NG++ (3rd playthrough), mainly for farming Buttons.", indent=1),
)


class DSDFarmTask(DSDFarmExtMixin, NTEOneTimeTask, BaseCombatTask):  # [lw] 插入用户扩展基类
    CONF_LOCATION = "位置"
    CONF_USE_ULT = "使用终结技"
    CONF_DONT_SWITCH = "战斗时不切人"
    CONF_MAX_COMBAT_TIME = "战斗时长上限"
    CONF_WAIT_FULL_DURATION = "战斗后等待至时长上限"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.group_name = "活动"
        self.group_icon = task_icon("activity")
        self.name = "九百九十九夜"
        self.icon = task_icon("999_night")
        self.description = "挂机刷经验"
        self.instructions = (INST, EN_INST)
        self.locations = [
            "巧克力火山-底层最左边的篝火",
            "赤龙古堡-龙之高塔室外篝火",
            "赤龙古堡-残丝长巷篝火",
        ]
        self.add_rounds_config()
        self.lw_add_loot_config()  # [lw] 单独运行默认只按轮数
        self.default_config.update(
            {
                self.CONF_LOCATION: self.locations[0],
                self.CONF_USE_ULT: True,
                self.CONF_DONT_SWITCH: False,
                self.CONF_MAX_COMBAT_TIME: 1200,
                self.CONF_WAIT_FULL_DURATION: False,
            }
        )

        self.config_type.update(
            {
                self.CONF_LOCATION: {
                    "type": "drop_down",
                    "options": self.locations,
                },
            }
        )
        self.combat_detect_policy.miss_required = 3
        self.combat_detect_policy.uncertain_seconds = 2
        self.do_teleport_on_spot = False
        self.team_dead = False

    def run(self):
        self.sleep_check_skip.all = True
        super().run()
        try:
            self.do_run()
        except TaskDisabledException:
            pass
        except Exception as e:
            self.log_error("DSDFarmTask Error", e)
        finally:
            self.sleep_check_skip.all = True

    def do_run(self):
        self.do_teleport_on_spot = False
        if not self.lw_enter_dsd_from_world():  # [lw] 从大世界进来时已在传送地图设置缩放
            self.deside_map_zoom()  # [lw]
        self.start_rounds()
        while self.begin_round():
            self.lw_run_round(self.run_round)  # [lw] 单轮异常先恢复再进下一轮; 未进战斗不计成功
        self.finish_rounds()

    def run_round(self) -> bool:
        """执行一轮: 交互篝火刷新怪物并跑图接战, 返回本轮是否进入了战斗。"""
        self.lw_wait_interac(time_out=10)  # [lw] 传送后等待交互提示, 缺失时自动恢复
        self.lw_check_buttons(initial=True)  # [lw] 首次刷新前记录余额
        self.wait_until(
            lambda: not self.is_in_team(),
            pre_action=lambda: self.lw_perform_input(  # [lw]
                self.send_interac, handle_claim=False
            ),
            time_out=10,
            raise_if_not_found=True,
        )
        self.sleep(2)
        self.lw_abort_round_on_npc_dialog()  # [lw] F 交互到篝火旁 NPC 时拒绝对话并结束本轮
        self.refresh_monster()
        self.ensure_main()
        if self.do_teleport_on_spot:
            self.sleep(0.5)
            self.teleport_on_spot()
            self.ensure_main()
        fought = self.deside_action()
        self.next_frame()
        return fought

    def sleep_check(self):
        if self.lw_input_paused():  # [lw] 任务或全局暂停时不执行任何恢复输入
            self.lw_release_held_keys()
            return
        super().sleep_check()
        if self.check_monthly_card():
            self.handle_monthly_card()

    def is_main(self, esc=True, in_world=True, check_exit=False):
        if result := super().is_main(esc=esc, in_world=in_world, check_exit=check_exit):
            return result
        self.lw_decline_npc_dialog()  # [lw] NPC 选项对话按 esc 关不掉, 点拒绝选项
        return result

    def next_frame(self):
        self.lw_wait_until_input_allowed()  # [lw] 999 局部暂停时不继续跑图取帧
        return self.lw_sample_loot(super().next_frame())  # [lw]

    def send_key_down(self, key, after_sleep=0):
        self.lw_wait_until_input_allowed()  # [lw]
        self._lw_held_keys().add(key)
        try:
            return super().send_key_down(key, after_sleep=after_sleep)
        except TaskDisabledException:  # [lw] 发送失败时确保不会遗留按住的键
            self.lw_release_held_keys()
            raise

    def send_key_up(self, key, after_sleep=0):
        self._lw_held_keys().discard(key)
        return super().send_key_up(key, after_sleep=after_sleep)

    def refresh_monster(self):
        box = self.box_of_screen(0.470, 0.869, 0.534, 0.928)
        if not self.run_and_check_changed(
            lambda: self.operate_click(0.057, 0.218),
            snap_box=box,
            check_box=box.scale(1.1, 1.1),
            after_sleep=0.5,
        ):
            return

        def click_no_remind():
            box = self.wait_until(
                lambda: self.find_one(Labels.no_remind_today, horizontal_variance=0.1), time_out=3
            )
            self.operate_click(box, after_sleep=0.5)

        self.wait_click_confirm(
            range=(0.650, 0.611, 0.707, 0.708),
            on_found=click_no_remind,
            time_out=3,
        )

    def deside_map_zoom(self):
        location = self.config.get(self.CONF_LOCATION, None)
        if location == self.locations[0]:
            self.map_zoom(zoom="max")
        elif location == self.locations[1]:
            self.map_zoom(zoom="mid")
        elif location == self.locations[2]:
            self.map_zoom(zoom="mid")

    def deside_action(self) -> bool:  # [lw] returns whether a fight happened
        self.do_teleport_on_spot = False
        location = self.config.get(self.CONF_LOCATION, None)

        if location == self.locations[0]:
            return self.location_0()
        elif location == self.locations[1]:
            return self.location_1()
        elif location == self.locations[2]:
            return self.location_2()
        return False

    def location_0(self) -> bool:  # [lw]
        fought = self.walk_until_combat(run=True, delay=1)
        if fought:
            self.deside_combat_action()
        self.sleep(0.5)
        self.lw_ensure_teleport_or_stop(  # [lw] 失败后停止, 不在错误位置继续跑图
            lambda: self.teleport_to_nearest_bonfire()
        )
        return fought

    def location_1(self) -> bool:  # [lw]
        self.send_key_down("w")
        self.sleep(0.37)
        self.send_key_down("lshift")
        self.sleep(0.12)
        self.send_key_up("lshift")
        self.sleep(4.11)
        self.send_key_up("w")
        self.sleep(0.51)
        self.send_key_down("s")
        self.sleep(0.40)
        self.send_key_up("s")
        self.sleep(0.18)
        self.send_key_down("d")
        self.sleep(0.36)
        self.send_key_down("w")
        self.sleep(0.5)
        for _ in range(5):
            self.send_key_down("d")
            self.sleep(0.5)
            self.send_key_up("d")
            self.sleep(0.8)
        self.sleep(2)
        self.send_key_up("w")
        fought = bool(self.wait_until(self.in_combat, time_out=10))  # [lw]
        if fought:
            self.deside_combat_action()
        self.sleep(0.5)
        box = self.box_of_screen(0.498, 0.102, 0.931, 0.827)
        self.lw_ensure_teleport_or_stop(  # [lw] 失败后停止, 不在错误位置继续跑图
            lambda: self.teleport_to_top_bonfire(box)
        )
        return fought

    def location_2(self) -> bool:  # [lw]
        self.send_key_down("w")
        self.sleep(0.20)
        self.send_key("lshift")
        self.sleep(2.80)
        self.send_key_down("a")
        self.sleep(0.10)
        self.send_key_up("w")
        self.sleep(2.10)
        self.send_key_up("a")
        fought = bool(self.wait_until(self.in_combat, time_out=10))  # [lw]
        if fought:
            self.deside_combat_action()
        self.sleep(0.5)
        box = self.box_of_screen(0.410, 0.234, 0.560, 0.556)
        self.do_teleport_on_spot = True
        self.lw_ensure_teleport_or_stop(  # [lw] 失败后停止, 不在错误位置继续跑图
            lambda: self.teleport_to_top_bonfire(box)
        )
        return fought

    def ensure_teleport(self, fun):
        return self.lw_ensure_teleport(fun)  # [lw]

    def deside_combat_action(self):
        max_combat_time = self.config.get(self.CONF_MAX_COMBAT_TIME, 1200)

        session = self.combat_session
        session.switch_enabled = not self.config.get(self.CONF_DONT_SWITCH, False)
        session.use_ultimate = self.config.get(self.CONF_USE_ULT, True)
        start_combat = self.clock.now()
        self.combat_once(max_combat_time=max_combat_time)
        self.team_dead = False
        while not self.is_in_team():
            self.team_dead = True
            self.operate_click(0.501, 0.777, after_sleep=0.5)
            self.send_key("esc", after_sleep=2)
            self.next_frame()
        if self.team_dead:
            return
        self.lw_check_buttons()  # [lw] 背包核对计入战后等待, 超时也先核对再传送
        if self.config.get(self.CONF_WAIT_FULL_DURATION):
            remaining_time = max_combat_time - (self.clock.now() - start_combat)
            if remaining_time > 0:
                self.log_info(f"战斗提前结束, 原地等待 {remaining_time:.1f} 秒以补齐时长上限。")
                self.sleep(remaining_time)

    def map_zoom(self, zoom="max"):
        self.ensure_main()
        self.open_map(zoom=None)
        if zoom == "max":
            self.operate_click(0.050, 0.378)
        elif zoom == "mid":
            self.operate_click(0.050, 0.527)
        self.sleep(1)
        self.ensure_main()

    def open_map(self, zoom=None):
        # [lw] 999 keeps the current map zoom; a zoom request uses the RU base behaviour.
        if zoom is not None:
            return super().open_map(zoom=zoom)
        self.wait_until(
            lambda: self.find_one(Labels.map_zoom_in),
            time_out=30,
            pre_action=lambda: self.lw_perform_input(self.send_key, "m", interval=2),  # [lw]
            raise_if_not_found=True,
        )
        self.sleep(1)

    def teleport_to_nearest_bonfire(self, threshold=0.7, time_out=10):
        return self.lw_teleport_to_nearest_bonfire(threshold=threshold, time_out=time_out)  # [lw]

    def teleport_to_bonfire(self, box: Box = None, threshold=0.7, order=1):
        self.ensure_main()
        self.open_map(zoom=None)
        if not box:
            box = self.pos.screen.main_viewport.to_box()

        teleports = self.find_feature(Labels.bonfire_teleport, box=box, threshold=threshold)
        if not teleports:
            return False

        self.log_info(f"found map teleports {teleports}")

        center_box = self.pos.screen.center.to_box()
        teleports.sort(key=lambda tp: tp.center_distance(center_box))

        if len(teleports) >= order:
            teleport = teleports[order - 1]
        else:
            teleport = teleports[-1]

        self.lw_perform_input(  # [lw]
            self.operate_click, teleport, action_name="click_map_teleport"
        )
        self.sleep(0.5)
        return self.click_traval_button(raise_if_not_found=False)

    def teleport_to_top_bonfire(self, box: Box, threshold=0.7):
        return self.lw_teleport_to_top_bonfire(box=box, threshold=threshold)  # [lw]

    def teleport_on_spot(self, zoom=None):
        self.ensure_main()
        self.open_map(zoom=zoom)
        self.lw_perform_input(  # [lw]
            self.operate_click, 0.5, 0.5, action_name="click_map_teleport"
        )
        self.sleep(0.5)
        return self.click_traval_button(raise_if_not_found=False)
