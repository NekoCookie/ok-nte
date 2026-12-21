from ok import Logger, TriggerTask

from src.combat.BaseCombatTask import BaseCombatTask
from src.ui.icons import task_icon
from src.utils import html_format as html

logger = Logger.get_logger(__name__)

INST = html.join(
    html.line("可去 [角色中心] 配置独立出招表, 否则将使用全角色统一的默认出招表。"),
)

EN_INST = html.join(
    html.line(
        "You can configure an individual combo list in [Char Ctr]; "
        "otherwise, the unified default combo list will be used for all characters."
    ),
)


class AutoCombatTask(BaseCombatTask, TriggerTask):
    CONF_USE_ULT = "使用终结技"
    CONF_AUTO_TARGET = "自动目标"
    CONF_COMBAT_START_PRIORITY = "启用开战优先级"
    CONF_RETARGET_TURN = "脱战旋转索敌"
    CONF_INTRO_MOTION_DURATION = "通用环合普攻时长(s)"  # [lw]
    CONF_OFFSCREEN_TURN = "画面外有怪时转向"  # [lw]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.default_config = {"_enabled": True}
        self.trigger_interval = 0.1
        self.name = "自动战斗"
        self.description = "适用于大世界、轨外之境、999夜等各类场景与副本"
        self.instructions = (INST, EN_INST)
        self.icon = task_icon("fight")
        self.default_config.update(
            {
                self.CONF_AUTO_TARGET: True,
                self.CONF_USE_ULT: True,
                self.CONF_COMBAT_START_PRIORITY: True,
                self.CONF_RETARGET_TURN: False,
                self.CONF_INTRO_MOTION_DURATION: 1.3,  # [lw]
                self.CONF_OFFSCREEN_TURN: True,  # [lw]
            }
        )
        self.config_description = {
            self.CONF_AUTO_TARGET: "关闭时仅在中键选中敌人且画面识别到关键特征时开启战斗",
            self.CONF_COMBAT_START_PRIORITY: "关闭时不按角色执行开战首切",
            self.CONF_OFFSCREEN_TURN: (  # [lw]
                "打死面前的怪后丢了目标, 画面里有粉色骷髅(画面外还有怪)时, 按骷髅旁箭头转向找怪"
            ),
            self.CONF_INTRO_MOTION_DURATION: (  # [lw]
                "环合切人后的通用普攻时长, 默认1.3s且每0.1s普攻一次; "
                "开启实战合轴的残虹主C改用自身静默等待"
            ),
        }

    def switch_to_combat_start_char(self):
        if not self.config.get(self.CONF_COMBAT_START_PRIORITY, True):
            logger.info("combat start priority disabled by config")
            return
        super().switch_to_combat_start_char()

    def run(self):
        """运行合并了 RU 战斗行为与 LW 队伍热重载的唯一主循环。"""
        return self.lw_combat_run()  # [lw] 单一路径接入 src/lw/combat_ext.py
