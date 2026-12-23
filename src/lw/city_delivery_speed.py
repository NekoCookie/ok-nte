"""[lw] 运通全城提速: 看到下一个画面就继续, 看不到才按插件原来的秒数等满。

12-22 22:33 派满时一单没派也跑了 44 秒, 其中约 19 秒是点「全部结算」后「派遣管理」面板还开着,
插件却先等满 8 秒订单列表才去关面板; 21:35 遇到「需亲自派送」, 按 ESC 关不掉司机面板, 又从地图重进一遍(约 20 秒);
每派一单约 7.5 秒里有约 5 秒是点完后的固定等待。

- 固定等待: 接管插件的 operate_click / wait_click_ocr, 按点的是什么换成对应的画面判断。
- 退回列表: 认出还停在哪个面板, 直接进插件原来的关面板步骤, 不先等满。
- 司机面板: 先点「亲自派送」页签, 再点右上角关闭; 都不行才走插件的重进。哪个有效会写进日志。

由 src/lw/city_delivery_patch.py 接线。
"""

from __future__ import annotations

from contextlib import contextmanager
from functools import wraps

import numpy as np

POLL = 0.15
# 点完至少等这么久再看画面, 给游戏一点时间响应。
MIN_WAIT = 0.3
# 结算后面板可能自己关, 连续看到这么久才动手关; 司机面板不会自己关。
SETTLE_PANEL_HOLD = 2.0
DRIVER_PANEL_HOLD = 0.4
DRIVER_CLOSE_WAIT = 1.5
# 右上角关闭按钮中心 (2490, 73)/2560x1440, 12-22 用户截图。
DRIVER_CLOSE_POINT = (0.9727, 0.0507)
# 页签激活时是橙黄底(现场图占比 0.42), 未激活是灰底(0.00)。
TAB_ACTIVE_MIN = 0.2

FLOW_NAMES = (
    "TXT_PASTIME", "TXT_DELIVERY", "TXT_ORDER_TITLE", "TXT_MANAGE", "TXT_SETTLE_ALL", "TXT_ORDER_DONE",
    "TXT_TAB_DRIVER", "TXT_DRIVER_LIST", "TXT_ESTIMATE", "same_order", "POS",
)
MIXIN_NAMES = ("run_city_delivery", "_cd_select_row", "_cd_back_to_list", "read_detail_title")


@contextmanager
def shadow(task, **methods):
    """临时换掉实例上的方法, 结束后恢复成换之前的样子。"""
    missing = object()
    before = {name: task.__dict__.get(name, missing) for name in methods}
    task.__dict__.update(methods)
    try:
        yield
    finally:
        for name, value in before.items():
            if value is missing:
                task.__dict__.pop(name, None)
            else:
                task.__dict__[name] = value


def sleep_until(task, seconds, done) -> bool:
    """最多等 seconds 秒, done() 成立就提前结束。"""
    timer = task.clock.timer(timeout=seconds)
    task.sleep(min(MIN_WAIT, seconds))
    while not timer.expired():
        task.next_frame()
        if done():
            return True
        task.sleep(POLL)
    return False


def _find(boxes, *texts):
    return [box for text in texts for box in boxes if text in (box.name or "")]


def tab_active(frame, area) -> bool:
    if not isinstance(frame, np.ndarray):
        return False
    height, width = frame.shape[:2]
    left, top, right, bottom = area
    crop = frame[int(height * top):int(height * bottom), int(width * left):int(width * right)]
    if not crop.size:
        return False
    b, g, r = (crop[..., i] for i in range(3))
    return float(((r > 200) & (g > 130) & (b < 110)).mean()) >= TAB_ACTIVE_MIN


def wait_card_still(task, flow, time_out=4.0) -> None:
    """菜单打开有动画, 等「同城派送」卡片连续两次读在同一处再点。"""
    last = None

    def still():
        nonlocal last
        card = next(iter(_find(task.ocr() or [], flow.TXT_DELIVERY)), None)
        same = card is not None and last is not None and (
            abs(card.x - last.x) <= 2 and abs(card.y - last.y) <= 2
        )
        last = card
        return same

    sleep_until(task, time_out, still)


def detail_ready(task, flow, name):
    """标题换成这一单, 标题下的「货运订单 / 特殊订单」读得到, 且面板不再滑动。

    只看标题会抢在标签出来之前往下走, 漏认「特殊订单」(12-23 21:54, 12-24 05:28)。
    """
    last = None

    def ready():
        nonlocal last
        boxes = task.ocr() or []
        tab = next(iter(_find(boxes, flow.TXT_TAB_DRIVER)), None)
        still = tab is not None and last is not None and abs(tab.x - last) <= 2
        last = tab.x if tab is not None else None
        if not still or not flow.same_order(task.read_detail_title(), name):
            return False
        return bool(_find(task.ocr(box=task.box_of_screen(*flow.POS.detail_tag_area)) or [], "订单"))

    return ready


def wrap_run(original, flow):
    @wraps(original)
    def run_city_delivery(self, *args, **kwargs):
        plain_click, plain_wait_click = self.operate_click, self.wait_click_ocr

        def operate_click(*target, **click):
            delay = click.get("after_sleep", 0)
            row = getattr(self, "_lw_cd_row", None)
            if target == tuple(flow.POS.plus_slot) and delay > MIN_WAIT:
                click["after_sleep"] = MIN_WAIT  # 后面本来就在等司机列表
            elif len(target) == 1 and delay == 1.8:
                click["after_sleep"] = MIN_WAIT  # 地图上的「都市闲趣」图标, 后面在等卡片
            elif (
                row is not None
                and target == (row.cx, row.cy)
                # 列表里会有同名订单, 点之前详情就是这个名字时分不出换没换, 照原样等满
                and not flow.same_order(self.read_detail_title(), row.name)
            ):
                click["after_sleep"] = 0
                result = plain_click(*target, **click)
                sleep_until(self, delay, detail_ready(self, flow, row.name))
                return result
            return plain_click(*target, **click)

        def wait_click_ocr(*args, **click):
            match, delay = click.get("match"), click.get("after_sleep", 0)
            if match == flow.TXT_DELIVERY:
                wait_card_still(self, flow)
                click["after_sleep"] = MIN_WAIT
            elif match == flow.TXT_MANAGE:
                click["after_sleep"] = MIN_WAIT
            elif match in (flow.TXT_SETTLE_ALL, flow.TXT_TAB_DRIVER):
                click["after_sleep"] = 0
                result = plain_wait_click(*args, **click)
                if result and match == flow.TXT_SETTLE_ALL:
                    sleep_until(self, delay, lambda: _find(self.ocr() or [], flow.TXT_ORDER_DONE))
                elif result:
                    sleep_until(self, delay, lambda: tab_active(self.frame, flow.POS.tab_driver_area))
                return result
            return plain_wait_click(*args, **click)

        with shadow(self, operate_click=operate_click, wait_click_ocr=wait_click_ocr):
            return original(self, *args, **kwargs)

    return run_city_delivery


def wrap_select_row(original):
    @wraps(original)
    def select_row(self, row, *args, **kwargs):
        self._lw_cd_row = row
        try:
            return original(self, row, *args, **kwargs)
        finally:
            self._lw_cd_row = None

    return select_row


def close_driver_panel(task, flow) -> bool:
    from src.lw.hunter_treasure import save_diag_frame

    x1, y1, x2, y2 = flow.POS.tab_self_area
    for name, point in (
        ("「亲自派送」页签", ((x1 + x2) / 2, (y1 + y2) / 2)),
        ("右上角关闭", DRIVER_CLOSE_POINT),
    ):
        task.operate_click(*point)
        if sleep_until(task, DRIVER_CLOSE_WAIT, lambda: _find(task.ocr() or [], flow.TXT_ORDER_TITLE)):
            task.log_info(f"[lw] 点{name}退回了订单列表")
            return True
        shot = save_diag_frame(task.frame, "cd_driver_panel_stuck")
        task.log_info(f"[lw] 点{name}没退回订单列表, 现场图: {shot}")
    return False


def on_map(task, flow) -> bool:
    """地图左下角有「都市闲趣」入口。"""
    area = task.box_of_screen(*flow.POS.map_pastime_area)
    return bool(_find(task.ocr(box=area) or [], flow.TXT_PASTIME))


def _skip(*_args, **_kwargs):
    return True


def wrap_back_to_list(original, flow):
    @wraps(original)
    def back_to_list(self, wait: float = 8):
        timer = self.clock.timer(timeout=wait)
        kind = since = None
        while not timer.expired():
            self.next_frame()
            boxes = self.ocr() or []
            if found := _find(boxes, flow.TXT_ORDER_TITLE):
                return found
            if _find(boxes, flow.TXT_ORDER_DONE):
                break
            now_kind = (
                "settle" if _find(boxes, flow.TXT_SETTLE_ALL)
                else "driver" if _find(boxes, flow.TXT_DRIVER_LIST, flow.TXT_ESTIMATE)
                else None
            )
            if now_kind != kind:
                kind, since = now_kind, self.clock.now()
            hold = {"settle": SETTLE_PANEL_HOLD, "driver": DRIVER_PANEL_HOLD}.get(kind)
            if hold is not None and self.clock.now() - since >= hold:
                break
            self.sleep(POLL)
        if kind == "driver":
            if close_driver_panel(self, flow):
                return True
            # 12-23 和 12-24 两次点右上角都直接退到了地图, 不用回主界面再开一次地图。
            if on_map(self, flow):
                self.log_info("[lw] 已退到地图, 直接重进同城派送")
                with shadow(self, ensure_main=_skip, open_map=_skip):
                    return self.enter_city_delivery()

        plain_wait, waited = self.wait_ocr, False

        def wait_ocr(*args, **kwargs):
            # 插件一上来先等满一次订单列表, 上面已经等过了。
            nonlocal waited
            if not waited and kwargs.get("match") == flow.TXT_ORDER_TITLE:
                waited = True
                return None
            return plain_wait(*args, **kwargs)

        with shadow(self, wait_ocr=wait_ocr):
            return original(self, wait=max(wait, 3))

    return back_to_list


def install(mixin, flow) -> bool:
    if not all(hasattr(flow, name) for name in FLOW_NAMES) or not all(
        callable(getattr(mixin, name, None)) for name in MIXIN_NAMES
    ):
        return False
    mixin._cd_select_row = wrap_select_row(mixin._cd_select_row)
    mixin._cd_back_to_list = wrap_back_to_list(mixin._cd_back_to_list, flow)
    mixin.run_city_delivery = wrap_run(mixin.run_city_delivery, flow)
    return True
