from ok import TaskDisabledException, og

from src.combat.BaseCombatTask import BaseCombatTask
from src.lw.cultivation_bag import BagReader, BagReadError
from src.lw.cultivation_plan import (
    KIND_ABILITY,
    KIND_ARC,
    KIND_BOSS,
    KIND_EXP,
    add_claim,
    gap_table,
    plan_batch,
)
from src.tasks.BaseNTETask import BaseNTETask
from src.tasks.BaseStaminaTask import BaseStaminaTask
from src.tasks.onetime.AnomalyHunter import AnomalyHunter
from src.tasks.onetime.AnomalyTask import AnomalyTask
from src.ui.icons import task_icon

ALL_READY = "养成材料已经齐全"
MIN_COST = 40

BOSS_TARGETS = {
    1: "Confessional Flower Seed",
    2: AnomalyHunter.TARGET_CHARGING_KNIGHT_SPARK_PLUG,
    3: "A Page from Delusion's Shore",
    4: "Water Moon Pick",
    5: "Nest Guard Fragment",
    6: AnomalyHunter.TARGET_COLORFUL_TICKET_STUB,
    7: "Tear of the Sea",
}
DOMAIN_TYPES = {
    KIND_EXP: AnomalyTask.TASK_EXP_COIN,
    KIND_ABILITY: AnomalyTask.TASK_ABILITY,
    KIND_ARC: AnomalyTask.TASK_ARC,
}


def start_bag_sync(*_args, **_kwargs):
    """"库存同步"按钮: 只读背包, 列出缺口, 不打副本。"""
    task = og.executor.get_task_by_class(CultivationTask)
    if task is None or task.enabled or task.running:
        return
    task.sync_only = True
    og.app.start_controller.start(task)


class CultivationTask(BaseStaminaTask, BaseCombatTask):
    """[lw] 养成: 读背包算缺口, 选最缺的材料刷到补齐再换下一个, 目标是新角色能立刻拉满。"""

    CONF_SYNC = "库存同步"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "养成"
        self.description = (
            "自动读背包, 选最缺的材料(按体力算)刷到补齐再换下一个, 备齐任意新角色加一把五星弧盘拉满的材料; "
            "不算周本, 怪物材料和自选箱"
        )
        self.icon = task_icon("anomaly")
        self.visible = False
        self.sync_only = False
        self.setup_config(self)

    @classmethod
    def setup_config(cls, instance: "BaseNTETask", daily=False):
        cls.setup_daily_stamina_config(instance, reward_cost=MIN_COST)
        instance.default_config[cls.CONF_SYNC] = cls.CONF_SYNC
        instance.config_type[cls.CONF_SYNC] = {
            "type": "button",
            "text": cls.CONF_SYNC,
            "callback": start_bag_sync,
        }
        instance.config_description[cls.CONF_SYNC] = (
            "现在读一次背包, 在「信息」里列出还缺什么, 不打副本; 要站在大世界。\n"
            "开刷时会自动读, 不用先点。"
        )

    def run(self):
        sync_only, self.sync_only = self.sync_only, False
        super().run()
        try:
            if sync_only:
                self.info_clear()
                self.show_gaps(BagReader(self).read())
            else:
                self.do_run()
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_error("CultivationTask error", error, notify=True)
            raise

    def show_gaps(self, owned) -> bool:
        """在信息页列出缺口; 全都够了弹提示并返回 False。"""
        for key in [key for key in self.info if str(key).startswith("还缺 ")]:
            self.info.pop(key)
        gaps = gap_table(owned)
        self.info_set("还缺体力合计", sum(gap for _, gap in gaps))
        for target, gap in gaps:
            self.info_set(f"还缺 {target.label}", f"{gap} 体力, {gap // target.cost} 份")
        text = ", ".join(f"{target.label} {gap}" for target, gap in gaps)
        if gaps:
            self.log_info(f"养成还缺(体力): {text}")
        else:
            self.log_info(ALL_READY, notify=True)
        return bool(gaps)

    def do_run(self) -> bool | None:
        budget = self.resolve_stamina_target()
        if budget == 0:
            return None
        owned = BagReader(self).read()
        stamina = None
        current = None
        while self.show_gaps(owned):
            if stamina is None:
                stamina = self.read_stamina()
                if stamina < MIN_COST:
                    self.lw_stamina_short(stamina, MIN_COST)
                    return False
            batch = plan_batch(owned, stamina, budget, current)
            if batch is None:
                self.log_info("体力用完或已到目标消耗, 养成结束")
                return True
            current, units = batch
            self.info_set("正在刷", f"{current.label} {units} 份")
            self.log_info(f"养成: 刷 {current.label} {units} 份, 现有体力 {stamina}")
            if not self.farm(current, units, stamina):
                self.log_warning(f"养成: 刷 {current.label} 没有完成")
                return False
            stamina -= units * current.cost
            self.info_set("当前体力", stamina)
            if budget is not None:
                budget -= units * current.cost
            owned = add_claim(owned, current, units)
            if plan_batch(owned, stamina, budget, current) is None and gap_table(owned):
                self.show_gaps(owned)
                self.log_info("体力用完或已到目标消耗, 养成结束")
                return True  # 没有下一批了, 不再花时间读背包
            owned = self.reread(owned)
        if current is None:
            self.lw_skip_today(ALL_READY)
            return False
        return True

    def read_stamina(self) -> int:
        self.open_f1_domain()
        self.sleep(0.5)
        return self.get_stamina()

    def reread(self, estimate):
        """刷完一批后重读背包; 奖励已经领到, 读不出来就先按掉落表估算接着刷。"""
        try:
            return BagReader(self).read()
        except BagReadError as error:
            self.log_warning(f"背包没读出来, 先按掉落表估算: {error}")
            return estimate

    def farm(self, target, units, stamina) -> bool:
        if target.kind == KIND_BOSS:
            return self._with_config(
                AnomalyHunter,
                {
                    AnomalyHunter.CONF_HUNTER_TARGET: BOSS_TARGETS[target.index],
                    self.CONF_CLAIM_REWARD_COUNT: units,
                },
                lambda task: task.do_run(),
            )
        task_type = DOMAIN_TYPES[target.kind]
        id_to_value = AnomalyTask.TASK_ID_TO_CONFIG_VALUE.get(task_type, {})
        config = {
            AnomalyTask.CONF_TASK_TYPE: task_type,
            AnomalyTask.TASK_SUB_CONFIGS[task_type]: id_to_value.get(target.index, target.index),
        }

        def run(task):
            # 份数已经按缺口算好, 先填好就不会再按体力重算
            task.info_set("当前体力", stamina)
            task.info_set("双倍次数", units // 2)
            task.info_set("单倍次数", units % 2)
            return task.run_selected_anomaly()

        return self._with_config(AnomalyTask, config, run)

    def _with_config(self, task_class, config, run) -> bool:
        """借用界域/追猎任务打一批, 只换这一次的目标, 不改它们自己保存的设置。"""
        task = self.get_task_by_class(task_class)
        original = task.config
        task.info_clear()
        task.config = config
        try:
            return run(task) is True
        finally:
            task.config = original
