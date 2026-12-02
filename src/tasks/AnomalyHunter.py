import cv2
import numpy as np
from ok import TaskDisabledException, WaitFailedException

from src.combat.BaseCombatTask import BaseCombatTask
from src.Labels import Labels
from src.lw.hunter_respawn import wait_hunter_respawn  # [lw]
from src.lw.hunter_treasure import find_treasure_marker as lw_find_treasure_marker  # [lw]
from src.lw.hunter_treasure import walk_to_boss_treasure as lw_walk_to_boss_treasure  # [lw]
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.NTEOneTimeTask import NTEOneTimeTask


class AnomalyHunter(NTEOneTimeTask, BaseCombatTask):
    # --- 配置项键名 ---
    CONF_HUNTER_TARGET = "追猎目标"
    CONF_STAMINA_TARGET = "目标消耗体力"

    # --- 追猎目标选项 ---
    TARGET_SOUND_KING = "音霸魔王"
    TARGET_HEADLESS_RIDER = "无首铁驭"
    TARGET_SERENITY = "塞润尼缇"
    TARGET_BLACK_BOOK = "黑之书"
    TARGET_SEA_PRISONER = "海囚"
    TARGET_NEST_BIRD = "围巢鸟"
    TARGET_SPOTTED_BUTTERFLY = "斑蝶"

    WALK_METHOD = {
        TARGET_HEADLESS_RIDER: [["w", 0.5], ["w", "d"]],
        TARGET_SPOTTED_BUTTERFLY: [["s"]],
    }

    HUNTER_TARGETS = [
        TARGET_SOUND_KING,
        TARGET_HEADLESS_RIDER,
        TARGET_SERENITY,
        TARGET_BLACK_BOOK,
        TARGET_SEA_PRISONER,
        TARGET_NEST_BIRD,
        TARGET_SPOTTED_BUTTERFLY,
    ]

    DEFAULT_TREASURE_FEATURES = [
        Labels.boss_treasure,
    ]
    BOSS_TREASURE_THRESHOLD = 0.65
    BOSS_TREASURE_ONCE_SEARCH_TIME = 2
    BOSS_TREASURE_WALK_TIMEOUT = 15

    TASK_COST = 60
    MAX_CONSECUTIVE_FAILURES = 3
    HUNTER_TAB_X = 0.912
    HUNTER_TAB_Y = 0.152
    HUNTER_TRAVEL_X = 0.867
    HUNTER_TRAVEL_Y_START = 0.262
    HUNTER_NEXT_PAGE_TRAVEL_Y_START = 0.468
    HUNTER_TRAVEL_Y_STEP = 0.148
    HUNTER_FIRST_PAGE_SIZE = 4

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "异象追猎"
        self.description = "自动进行异象追猎任务"
        self._outer_config = None
        self.setup_config(self)

    @classmethod
    def setup_config(cls, instance: "BaseNTETask", daily=False):
        """初始化异象追猎配置。"""
        if daily:
            instance.default_config.update(
                {
                    cls.CONF_STAMINA_TARGET: 180,
                }
            )
        instance.default_config.update(
            {
                cls.CONF_HUNTER_TARGET: cls.TARGET_SOUND_KING,
            }
        )

        instance.config_type.update(
            {
                cls.CONF_HUNTER_TARGET: {
                    "type": "drop_down",
                    "options": cls.HUNTER_TARGETS,
                }
            }
        )
        if not daily:
            instance.add_claim_reward_count_config()

    def run(self):
        super().run()
        try:
            self.do_run()
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_error("AnomalyHunter Error", e)

    def do_run(self) -> bool:
        config = self.config
        stamina_target = config.get(self.CONF_STAMINA_TARGET)
        target = self.normalize_target(config.get(self.CONF_HUNTER_TARGET, self.TARGET_SOUND_KING))
        target_idx = self.get_target_idx(target)
        self.info_set("追猎目标", target)
        self.log_info(f"开始异象追猎任务: {target}, 目标索引: {target_idx}")

        self.open_hunter_page()
        stamina = self.get_stamina()

        if stamina < self.TASK_COST:
            self.log_warning("体力不足，退出异象追猎任务", notify=True)
            return False

        stamina_units = stamina // self.TASK_COST
        if stamina_target is not None:
            target_units = (stamina_target + self.TASK_COST - 1) // self.TASK_COST
            stamina_units = min(stamina_units, target_units)
            self.info_set("体力消耗目标", stamina_target)
        reward_count = config.get(self.CONF_CLAIM_REWARD_COUNT, 0)
        if reward_count > 0:
            stamina_units = min(stamina_units, reward_count)

        if stamina_units <= 0:
            self.log_warning("没有可执行的异象追猎目标，退出任务", notify=True)
            return False

        self.info_set("计划次数", stamina_units)
        success_count = 0
        failed_count = 0
        consecutive_failures = 0
        attempt_count = 0
        respawned = False  # [lw] BOSS 已在原地刷新, 本轮不用重新传送
        while success_count < stamina_units:
            attempt_count += 1
            self.info_set("当前目标", target)
            self.info_set("当前次数", f"{success_count + 1} / {stamina_units}")
            self.info_set("尝试次数", attempt_count)
            self.log_info(f"准备挑战异象追猎目标: {target}")

            if not respawned:  # [lw]
                self.start_hunter_attempt(target, target_idx, reopen_page=attempt_count > 1)
                self.wait_in_team(settle_time=0.25)
            respawned = False  # [lw]

            if self.do_combat_and_claim():
                success_count += 1
                consecutive_failures = 0
                # [lw] 还要再打就先原地等 BOSS 刷新, 等不到才走下面的退出+重新传送
                respawned = success_count < stamina_units and wait_hunter_respawn(self)
                if respawned:
                    continue
            else:
                failed_count += 1
                consecutive_failures += 1
                self.log_warning(
                    f"异象追猎连续失败 {consecutive_failures}/{self.MAX_CONSECUTIVE_FAILURES}"
                )

            self.exit_anomaly()

            if consecutive_failures >= self.MAX_CONSECUTIVE_FAILURES:
                self.log_warning("连续失败已达上限，将传送最近的电话亭传送点", notify=True)
                break

        self.log_info("异象追猎任务完成，尝试传送到最近的电话亭")
        self.sleep(0.5)
        try:
            self.click_nearest_map_teleport()
        except WaitFailedException:
            # [lw] 挑战已打完、体力已花掉, 回电话亭失败不应把整个任务判失败
            self.log_warning("挑战已完成, 但没能传送回最近的电话亭, 留在原地")
        self.sleep(0.5)
        self.ensure_main()
        self.log_warning(
            f"异象追猎执行结果: 成功次数: {success_count},"
            f"失败次数: {failed_count}，共计消耗体力: {success_count * self.TASK_COST}"
        )
        # [lw] 连续失败提前收手(体力没刷完)要报失败, 日常才会记失败原因并重试这一项
        return success_count >= stamina_units

    def start_hunter_attempt(self, target: str, target_idx: int, reopen_page=False):
        if reopen_page:
            self.open_hunter_page()
        self.travel_to_hunter_target(target_idx)
        self.enter_hunter(target)

    def open_hunter_page(self):
        self.ensure_main()
        self.log_info("打开F1面板并切换至异象追猎页签")
        self.open_f1_domain_page()
        self.sleep(0.5)
        self.operate_click(self.HUNTER_TAB_X, self.HUNTER_TAB_Y)
        self.sleep(0.5)

    def normalize_target(self, target: str) -> str:
        if target not in self.HUNTER_TARGETS:
            self.log_warning(f"未知追猎目标: {target}，默认执行第一个目标")
            return self.TARGET_SOUND_KING
        return target

    def get_target_idx(self, target: str):
        target = self.normalize_target(target)
        return self.HUNTER_TARGETS.index(target)

    def travel_to_hunter_target(self, target_idx: int):
        # [lw] 写目标名字, 序号按游戏列表从1数, 失败详情里"当时在"引用这句
        self.log_info(
            f"正在前往异象追猎目标: {self.HUNTER_TARGETS[target_idx]} (列表第 {target_idx + 1} 个)"
        )
        page_idx = target_idx
        y_start = self.HUNTER_TRAVEL_Y_START
        if target_idx >= self.HUNTER_FIRST_PAGE_SIZE:
            self.turn_to_next_hunter_page()
            page_idx = target_idx - self.HUNTER_FIRST_PAGE_SIZE
            y_start = self.HUNTER_NEXT_PAGE_TRAVEL_Y_START

        y = y_start + page_idx * self.HUNTER_TRAVEL_Y_STEP
        self.lw_click_f1_travel(self.HUNTER_TRAVEL_X, y)  # [lw] 点"前往"没打开地图时重点
        self.wait_in_team(time_out=300)

    def turn_to_next_hunter_page(self):
        self.log_info("异象追猎目标位于下一页，执行翻页")
        self.operate(
            lambda: self.scroll_relative(0.5, 0.5, -40),
            block=True,
        )
        self.sleep(0.5)

    def enter_hunter(self, target: str):
        self.sleep(3)
        self.walk_until_interac_or_combat(script=self.WALK_METHOD.get(target, ["w"]))
        if self.is_in_team() and self.find_interac():
            self.wait_until(
                lambda: not self.is_in_team(),
                pre_action=lambda: self.send_interac(handle_claim=False),
                time_out=5,
                raise_if_not_found=False,
            )

    def walk_until_interac_or_combat(
        self, script=[["w"]], time_out=10, run=False, raise_if_not_found=False
    ):
        def cond():
            # [lw] 上次没领的宝箱标记在画面里就别再往前冲 10 秒, 会跑离宝箱
            return self.find_interac() or self.in_combat() or self.find_boss_treasure()

        if cond():
            return True
        direction = script[-1]
        ret = False
        try:
            self.middle_click(after_sleep=0.2)
            for step in script[:-1]:
                key = step[0]
                down_time = step[1]
                if isinstance(key, str) and isinstance(down_time, float):
                    self.send_key(key, down_time=down_time)
                    self.sleep(0.1)
            for key in direction:
                self.send_key_down(key)
            if run:
                self.sleep(0.1)
                self.send_key("lshift")
            ret = bool(
                self.wait_until(
                    cond,
                    time_out=time_out,
                    raise_if_not_found=raise_if_not_found,
                )
            )
        finally:
            for key in direction:
                self.send_key_up(key)
        return ret

    def find_boss_treasure(self):
        for feature_name in self.DEFAULT_TREASURE_FEATURES:
            mat = self.get_feature_by_name(feature_name).mat
            mat = cv2.cvtColor(mat, cv2.COLOR_BGR2GRAY)
            mat_h, mat_w = mat.shape[:2]
            start_scale = 1.0
            template = mat
            for scale in np.arange(start_scale, 0.8, -0.1):
                if scale < start_scale:
                    template = cv2.resize(
                        mat,
                        (int(mat_w * scale), int(mat_h * scale)),
                        interpolation=cv2.INTER_NEAREST,
                    )
                if result := self.find_one(
                    feature_name=feature_name,
                    template=template,
                    box=self.pos.screen.main_viewport.to_box(),
                    threshold=self.BOSS_TREASURE_THRESHOLD,
                    frame_processor=lambda frame: cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY),
                ):
                    return result

    def rotate_and_find_treasure(self):
        return self.rotate_and_find(self.find_boss_treasure, self.is_boss)

    def walk_to_boss_treasure(self):
        # [lw] 打完就站在宝箱旁时标记变成金圈认不到, F 提示已出现就直接去领(提示会闪, 多看几帧)
        if self.wait_until(self.find_interac, time_out=1, raise_if_not_found=False):
            self.log_info("打完已在宝箱旁(交互提示已出现), 直接领取")
            return True
        # [lw] 打完后宝箱可能离得远, 标记变小, 也用小一号模板找; 开打前的检查不用(BOSS头上是同款图标)
        if self.rotate_and_find(
            lambda: self.find_interac() or lw_find_treasure_marker(self), self.is_boss
        ):
            self.log_warning("前往BOSS宝箱中")
            # [lw] 宝箱在画面外时先按指路三角转身再走, 走的途中跑出画面就重新转向
            if lw_walk_to_boss_treasure(self, self.BOSS_TREASURE_WALK_TIMEOUT):
                return True
            self.log_warning("前往BOSS宝箱超时, 判定为失败")
            self.screenshot("anomaly_hunter_treasure_walk_timeout")  # [lw]
        else:  # [lw] 打完转一圈也没找到宝箱标记: 记原因并截图
            self.log_warning("转了一圈没找到BOSS宝箱标记")
            self.screenshot("anomaly_hunter_treasure_not_found")
        return False

    def is_claim_btn_ready(self):
        return self.find_confirm(
            box=self.pos.screen.main_viewport.to_box(),
            threshold=0.7,
        )

    def exit_reward_interaction(self):
        self.send_key("esc")
        self.sleep(1)
        self.operate_click(0.609, 0.659, after_sleep=2)

    def do_combat_and_claim(self):
        self.log_info("战斗前检查是否有上次未领取的BOSS宝箱")
        if self.rotate_and_find_treasure():
            self.log_info("发现BOSS宝箱, 跳过战斗")
        else:
            self.log_info("未发现BOSS宝箱, 调用战斗模块")
            if self.walk_until_combat(run=True, delay=1):
                self.combat_once(retarget_turn=False)
            else:
                self.log_warning("未能进入BOSS战斗")  # [lw] Reason for the daily failure details.
                return False

        self.log_info("调用领取BOSS宝箱模块")

        if not self.walk_to_boss_treasure():
            return

        self.log_info("正在领取交互中")

        if self.wait_until(
            self.is_claim_btn_ready,
            pre_action=lambda: self.send_interac(handle_claim=False),
            raise_if_not_found=False,
            time_out=5,
        ):
            self.log_info("发现奖励领取页面，领取奖励")
            if self.wait_until(
                self.is_in_team,
                pre_action=lambda: self.operate_click(0.609, 0.659, after_sleep=2),
            ):
                return True
            return  # [lw]
        self.log_warning("交互 5 秒没出现奖励领取页面")  # [lw] 写进日常失败原因
        self.screenshot("anomaly_hunter_claim_page_missing")  # [lw]
