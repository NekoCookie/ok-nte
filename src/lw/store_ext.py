"""[lw] 商店购买: 纽扣不够买完时记下来, 日常最后去刷 999 再补买 (用户 2026-12-18)。

- 九百九十九夜商店"拉满"购买后, 商品还留在售卖区就是没买完 (纽扣不够); 售罄的商品会从
  售卖区消失 (RU 的 purchase 也按"找不到即售罄"处理)。
- 单独运行商店后或日常所有项目跑完后 (DailyRoutineExtMixin.lw_after_routine_items): 刷 999 若干轮,
  返回登录重新上线回到大世界 (999 里进不了商店), 再跑一次商店购买。
接线: StoreFlow.purchase 末尾一行钩子, StoreTask 加本 mixin。
"""

from __future__ import annotations

from src.lw.dsd_loot import add_loot_config

CONF_FARM_ROUNDS = "纽扣不够时刷999轮数"
DEFAULT_FARM_ROUNDS = 120  # 用户 2026-12-18


class StoreTaskExtMixin:
    lw_items_left: list[str] = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lw_items_left = []
        add_loot_config(self, store=True)
        self.default_config[CONF_FARM_ROUNDS] = DEFAULT_FARM_ROUNDS
        self.config_description[CONF_FARM_ROUNDS] = (
            "拉满购买后商品还没售罄(纽扣不够)时, 单独运行商店会立即刷九百九十九夜, 批量运行会等日常其余项目跑完再刷, "
            "再返回登录回到大世界补买。轮数为上限, 疑似刷满会提前补买。-1 不刷, 0 不限轮数, 手动停止不会补买"
        )

    def lw_note_items_left(self, box, result) -> list[str]:
        """After buying, the items still on sale were not bought out."""
        self.next_frame()
        tried = [*result.bought, *result.failed]
        self.lw_items_left = [label for label in tried if self.find_one(label, box=box)]
        names = lambda labels: "、".join(_item_name(label) for label in labels) or "无"  # noqa: E731
        self.info_set("已购买", names(result.bought))
        if result.sold_out:
            self.info_set("已售罄", names(result.sold_out))
        if result.failed:
            self.info_set("购买失败", names(result.failed))
        if self.lw_items_left:
            self.info_set("没买完(纽扣不够)", names(self.lw_items_left))
            self.log_info(f"拉满购买后商品还在售卖区, 纽扣不够买完: {self.lw_items_left}")
        return self.lw_items_left


_ITEM_NAMES = {"event_999nights_item_heterogeneous_unit": "异构单元"}


def _item_name(label) -> str:
    key = getattr(label, "value", label)
    return _ITEM_NAMES.get(key, str(key))
