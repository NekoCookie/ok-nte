"""[lw] 运通全城插件(ok_import/city_delivery)的外部补丁, 不改插件文件, 插件自动更新后照样生效。

结算昨日派遣: 插件点「派遣管理」后只等「全部结算」, 没有可结算的单时这几个字不会出现,
只能等满 10 秒超时(12-17 00:19 实测这一步共 15 秒)。补丁在这一次等待里同时看画面:
点完后「今日派送」订单列表和「派遣管理」按钮还在(插件注释说派遣管理面板是全屏的, 打开就会盖住),
连续 3.5 秒, 就当面板没打开、没有可结算的单, 提前结束等待, 后续仍走插件原来的收尾。
两样都看不到(面板开了但没有「全部结算」)时照原样等满, 并存一张现场图, 以后据此再提速。

信息页: 保留特殊订单和需亲自派送的跳过原因, 后续派遣不会覆盖。

派遣重点: 12-22 01:11 点「派遣」后按钮停在按下的粉色, 20 秒没出现「派遣中」, 插件报错停下。
补丁每等 3 秒还没「派遣中」、「派遣」按钮还在, 就把光标移到按钮上重点, 最多 3 次。
第一次重点前把按钮底色(是不是粉色)和之前几秒的点击现场(src/lw/click_trace.py)写进日志。

进入重点: 12-22 20:49 点「同城派送」卡片没反应, 画面一直停在「都市闲趣」菜单, 插件只点一次,
等满 15 秒「今日派送」就报错。补丁每等 3 秒还没进去、且菜单还在, 就把光标移到卡片文字上重点, 最多 3 次。

派遣已满: 点「派遣」后游戏提示「同时派遣数量已达上限」, 插件不认识, 等满 20 秒报错。
补丁认到就正常结束, 不算失败(一单没派也算完成)。

加号重点: 12-22 22:11 和 22:14 点加号后没出现司机列表, 插件只点一次, 等满 10 秒报错, 原因未知。
补丁每等 3 秒还没出现、且还停在订单详情, 就重点加号, 最多 2 次, 并存一张重点后的现场图。

认订单: 插件只认「运送/服务/派送」结尾的订单名, 「农产品运输」「食品饮料快送」永远不派;
漏掉的行还让它把行距算成两倍, 12-22 22:11 把下一行的 4 星算给了 1 星的「自行车运送」。
补丁补上这两种结尾, 并在算出的行距明显不对时用插件自带的固定行距。

提速: 固定等待和退回列表见 src/lw/city_delivery_speed.py; 下面几个等待秒数已把省掉的固定等待算进去。

失败上报: 插件中途报错停下时返回"派出单数 > 0", 派出过 1 单就被日常记成成功、不提示。
补丁记下这一轮的失败, 有失败就返回 False, 日常显示失败和原因。

接线: src/patches/startup_patches.py 一行; 包住 ok TaskManager._prepare_import_entry,
插件首次加载和更新后重新加载都会经过它。
"""

from __future__ import annotations

import sys
from functools import wraps

import numpy as np
from ok import Logger

logger = Logger.get_logger(__name__)

PLUGIN_MIXIN_NAME = "CityDeliveryMixin"
# 点完「派遣管理」后, 订单列表连续这么久还在, 才认为面板没打开。
LIST_STABLE_SECONDS = 3.5
PROBE_INTERVAL = 0.2
_PATCH_MARK = "_lw_city_delivery_patch"
# 点完「派遣」后每等这么久还没「派遣中」, 且按钮还在, 就重点一次。
DISPATCH_RECLICK_AFTER = 3.0
DISPATCH_RECLICKS = 3
# 点完「同城派送」后每等这么久还没「今日派送」, 且还停在「都市闲趣」菜单, 就重点一次。
ENTER_RECLICK_AFTER = 3.0
# 第一次多等一会: 正常点完要 2.4~4.4 秒才进去。
ENTER_FIRST_WAIT = 5.0
ENTER_RECLICKS = 3
# 「都市闲趣」菜单标题在画面上方; 地图左下角的入口也有这几个字, 要排除。
MENU_TITLE_AREA = (0.10, 0.08, 0.40, 0.22)


# 点「派遣」或加号后, 画面中间提示条里的「同时派遣数量已达上限」。
TXT_FULL = "已达上限"
# 点加号后每等这么久还没出现司机列表就重点一次。
PLUS_RECLICK_AFTER = 3.0
PLUS_FIRST_WAIT = 4.5
PLUS_RECLICKS = 2


# 插件漏掉的订单名结尾。
EXTRA_ORDER_SUFFIXES = ("运输", "快送", "采购")
ROW_PITCH_TOLERANCE = 0.1


class DispatchFull(Exception):
    """同时派遣数量已满, 这一轮不用再派。"""


def _flow_module(mixin):
    module = sys.modules.get(mixin.__module__)
    names = ("TXT_SETTLE_ALL", "TXT_ORDER_TITLE", "TXT_MANAGE", "POS")
    if module is None or not all(hasattr(module, name) for name in names):
        return None
    return module


def _in_area(task, box, area) -> bool:
    cx = (box.x + box.width / 2) / task.width
    cy = (box.y + box.height / 2) / task.height
    return area[0] <= cx <= area[2] and area[1] <= cy <= area[3]


def _has_text(boxes, text) -> list:
    return [box for box in boxes if text in (box.name or "")]


def wait_settle_all(task, flow, time_out):
    """等「全部结算」; 订单列表一直没被面板盖住时提前返回 None。"""
    timer = task.clock.timer(timeout=time_out)
    list_since = None
    while not timer.expired():
        task.next_frame()
        boxes = task.ocr() or []
        if found := _has_text(boxes, flow.TXT_SETTLE_ALL):
            return found
        on_list = _has_text(boxes, flow.TXT_ORDER_TITLE) and any(
            _in_area(task, box, flow.POS.manage_area) for box in _has_text(boxes, flow.TXT_MANAGE)
        )
        if not on_list:
            list_since = None
        elif list_since is None:
            list_since = task.clock.now()
        elif task.clock.now() - list_since >= LIST_STABLE_SECONDS:
            task.log_info("[lw] 点派遣管理后仍在订单列表, 没有可结算的单")
            return None
        task.sleep(PROBE_INTERVAL)
    from src.lw.hunter_treasure import save_diag_frame

    task.log_info(f"[lw] 派遣管理里没有「全部结算」, 现场图: {save_diag_frame(task.frame, 'cd_no_settle_all')}")
    return None


def wrap_settle_deliveries(original, flow):
    @wraps(original)
    def settle_deliveries(self, *args, **kwargs):
        plain_wait = self.wait_ocr

        def wait_ocr(*wait_args, **wait_kwargs):
            # 只接管插件那一次全屏等「全部结算」; 其余等待原样转发。
            if not wait_args and set(wait_kwargs) <= {"match", "time_out"} and wait_kwargs.get(
                "match"
            ) == flow.TXT_SETTLE_ALL:
                return wait_settle_all(self, flow, wait_kwargs.get("time_out", 10))
            return plain_wait(*wait_args, **wait_kwargs)

        self.wait_ocr = wait_ocr
        try:
            return original(self, *args, **kwargs)
        finally:
            self.__dict__.pop("wait_ocr", None)

    setattr(settle_deliveries, _PATCH_MARK, True)
    return settle_deliveries


def _delivery_card(task, flow):
    """还停在「都市闲趣」菜单时返回「同城派送」卡片文字, 否则返回 None。"""
    boxes = task.ocr() or []
    if not any(_in_area(task, box, MENU_TITLE_AREA) for box in _has_text(boxes, flow.TXT_PASTIME)):
        return None
    return next(iter(_has_text(boxes, flow.TXT_DELIVERY)), None)


def wait_order_list(task, flow, plain_wait, time_out):
    """等「今日派送」; 点卡片没反应、还停在菜单时重点卡片。"""
    remaining = time_out
    reclicks = 0
    while True:
        step = ENTER_RECLICK_AFTER if reclicks else ENTER_FIRST_WAIT
        step = min(step, remaining) if reclicks < ENTER_RECLICKS else remaining
        if found := plain_wait(match=flow.TXT_ORDER_TITLE, time_out=step):
            if reclicks:
                task.log_info(f"[lw] 重点「同城派送」{reclicks} 次后进入订单列表")
            return found
        remaining -= step
        if remaining <= 0:
            return None
        card = _delivery_card(task, flow)
        if card is None:  # 已离开菜单, 可能在加载, 接着等
            continue
        if reclicks == 0:
            from src.lw.click_trace import describe_recent

            task.log_info(
                f"[lw] 点「同城派送」后还停在都市闲趣菜单, "
                f"之前的点击: {describe_recent(ENTER_FIRST_WAIT + 3)}"
            )
        reclicks += 1
        task.log_info(f"[lw] 光标移到「同城派送」上重点 (第 {reclicks} 次)")
        task.operate_click(card, after_sleep=1)


def wrap_enter_city_delivery(original, flow):
    @wraps(original)
    def enter_city_delivery(self, *args, **kwargs):
        plain_wait = self.wait_ocr

        def wait_ocr(*wait_args, **wait_kwargs):
            # 只接管插件那一次全屏等「今日派送」; 其余等待原样转发。
            if not wait_args and set(wait_kwargs) <= {"match", "time_out"} and wait_kwargs.get(
                "match"
            ) == flow.TXT_ORDER_TITLE:
                return wait_order_list(self, flow, plain_wait, wait_kwargs.get("time_out", 15))
            return plain_wait(*wait_args, **wait_kwargs)

        self.wait_ocr = wait_ocr
        try:
            return original(self, *args, **kwargs)
        finally:
            self.__dict__.pop("wait_ocr", None)

    return enter_city_delivery


def wrap_skip_row(original):
    @wraps(original)
    def skip_row(self, row, reason):
        reason = self.__dict__.pop("_lw_cd_skip_reason", None) or reason
        result = original(self, row, reason)
        self.info_set(f"跳过 {row.name} ({row.stars}星)", reason)
        return result

    return skip_row


def patch_order_rows(core) -> bool:
    """补订单名结尾, 并防止漏认的行把行距撑大; core 是插件的 city_delivery.core。"""
    names = ("ORDER_SUFFIXES", "ROW_PITCH", "row_pitch")
    if core is None or not all(hasattr(core, name) for name in names):
        return False
    core.ORDER_SUFFIXES = tuple(dict.fromkeys((*core.ORDER_SUFFIXES, *EXTRA_ORDER_SUFFIXES)))
    if getattr(core.row_pitch, _PATCH_MARK, False):
        return True
    original = core.row_pitch

    @wraps(original)
    def row_pitch(centers, frame_height):
        expected = core.ROW_PITCH * frame_height
        pitch = original(centers, frame_height)
        return pitch if abs(pitch - expected) <= expected * ROW_PITCH_TOLERANCE else expected

    setattr(row_pitch, _PATCH_MARK, True)
    core.row_pitch = row_pitch
    return True


def _raise_if_full(task, boxes, flow):
    if any(_in_area(task, box, flow.POS.special_toast_area) for box in _has_text(boxes, TXT_FULL)):
        raise DispatchFull


def wait_driver_list(task, flow, time_out):
    """等司机列表; 点加号没反应、还停在订单详情时重点加号。"""
    titles = (flow.TXT_DRIVER_LIST, flow.TXT_ESTIMATE)
    timer = task.clock.timer(timeout=time_out)
    next_click = task.clock.now() + PLUS_FIRST_WAIT
    reclicks = 0
    partial_since = None
    while not timer.expired():
        task.next_frame()
        boxes = task.ocr() or []
        if found := [box for title in titles for box in _has_text(boxes, title)]:
            # 司机列表和本单预估都出来, 说明默认司机已选好; 只认到一个就再等 1 秒。
            if partial_since is None:
                partial_since = task.clock.now()
            both = all(_has_text(boxes, title) for title in titles)
            if both or task.clock.now() - partial_since >= 1.0:
                if reclicks:
                    task.log_info(f"[lw] 重点加号 {reclicks} 次后出现司机列表")
                task.sleep(0.3)
                return found
            task.sleep(PROBE_INTERVAL)
            continue
        _raise_if_full(task, boxes, flow)
        on_detail = any(
            _in_area(task, box, flow.POS.tab_driver_area)
            for box in _has_text(boxes, flow.TXT_TAB_DRIVER)
        )
        if on_detail and reclicks < PLUS_RECLICKS and task.clock.now() >= next_click:
            reclicks += 1
            task.log_info(f"[lw] 点加号后没出现司机列表, 重点加号 (第 {reclicks} 次)")
            task.operate_click(*flow.POS.plus_slot, after_sleep=0.5)
            if reclicks == 1:
                from src.lw.hunter_treasure import save_diag_frame

                task.next_frame()
                task.log_info(f"[lw] 重点加号后的现场图: {save_diag_frame(task.frame, 'cd_plus_no_list')}")
            next_click = task.clock.now() + PLUS_RECLICK_AFTER
        task.sleep(PROBE_INTERVAL)
    return None


def wrap_dispatch_one(original, flow):
    @wraps(original)
    def dispatch_one(self, *args, **kwargs):
        plain_wait, plain_ocr = self.wait_ocr, self.ocr

        def wait_ocr(*wait_args, **wait_kwargs):
            # 只接管点加号后等司机列表那一次; 其余等待原样转发。
            if not wait_args and set(wait_kwargs) <= {"match", "time_out"} and wait_kwargs.get(
                "match"
            ) == [flow.TXT_DRIVER_LIST, flow.TXT_ESTIMATE]:
                return wait_driver_list(self, flow, wait_kwargs.get("time_out", 10))
            return plain_wait(*wait_args, **wait_kwargs)

        def ocr(*ocr_args, **ocr_kwargs):
            # 插件等派遣结果时反复读提示条找「需亲自派送」, 同一处顺便认「已达上限」。
            if not ocr_args and set(ocr_kwargs) == {"box", "match"} and (
                ocr_kwargs["match"] is flow.TXT_NEED_SELF
            ):
                boxes = plain_ocr(box=ocr_kwargs["box"]) or []
                _raise_if_full(self, boxes, flow)
                found = [box for box in boxes if flow.TXT_NEED_SELF.search(box.name or "")]
                if found:
                    from src.lw.hunter_treasure import save_diag_frame

                    shot = save_diag_frame(self.frame, "cd_need_self")
                    self.log_info(f"[lw] 游戏提示: {found[0].name}, 现场图: {shot}")
                return found
            return plain_ocr(*ocr_args, **ocr_kwargs)

        self.wait_ocr, self.ocr = wait_ocr, ocr
        try:
            return original(self, *args, **kwargs)
        except DispatchFull:
            self._lw_cd_full = True
            self.info_set("停止原因", "同时派遣数量已达上限")
            self.log_info("[lw] 同时派遣数量已达上限, 正常结束")
            return flow.DISPATCH_STOP
        finally:
            self.__dict__.pop("wait_ocr", None)
            self.__dict__.pop("ocr", None)

    return dispatch_one


def _dispatch_button(task, flow):
    box = task.box_of_screen(*flow.POS.main_button_area)
    return next(
        (b for b in (task.ocr(box=box) or []) if (b.name or "").strip() == flow.TXT_DISPATCH), None
    )


def button_color(frame, button) -> str:
    """文字上方到按钮边框之间那条底色的中位数(RGB), 以及像不像按下的粉色。"""
    try:
        top = max(0, int(button.y - button.height * 0.35))
        left, right = int(button.x), int(button.x + button.width)
        strip = frame[top : max(top + 1, int(button.y)), left:right]
        b, g, r = (int(v) for v in np.median(strip.reshape(-1, 3), axis=0))
    except Exception:  # noqa: BLE001 - 诊断信息
        return "未知"
    pink = r > 180 and g < 150 and b > 100 and r - g > 60
    return f"RGB({r},{g},{b}){' 粉色' if pink else ''}"


def wrap_wait_dispatch_result(original, flow):
    @wraps(original)
    def wait_dispatch_result(self, time_out: float = 20):
        remaining = time_out
        reclicks = 0
        for click in range(1, DISPATCH_RECLICKS + 1):
            outcome = original(self, time_out=min(DISPATCH_RECLICK_AFTER, remaining))
            remaining -= DISPATCH_RECLICK_AFTER
            if outcome != flow.DISPATCH_TIMEOUT or remaining <= 0:
                if reclicks and outcome == getattr(flow, "DISPATCH_OK", None):
                    self.log_info(f"[lw] 重点「派遣」{reclicks} 次后出现「派遣中」")
                return outcome
            button = _dispatch_button(self, flow)
            if button is None:
                break
            if click == 1:
                from src.lw.click_trace import describe_recent
                from src.lw.hunter_treasure import save_diag_frame

                shot = save_diag_frame(self.frame, "cd_dispatch_stuck")
                self.log_info(
                    f"[lw] 点「派遣」{DISPATCH_RECLICK_AFTER:g} 秒没出现「派遣中」, "
                    f"按钮底色 {button_color(self.frame, button)}, 现场图: {shot}; "
                    f"之前的点击: {describe_recent(DISPATCH_RECLICK_AFTER + 3)}"
                )
            self.log_info(f"[lw] 「派遣」按钮还在, 光标移到按钮上重点 (第 {click} 次)")
            self.operate_click(button, after_sleep=0.6)
            reclicks += 1
        return original(self, time_out=max(remaining, DISPATCH_RECLICK_AFTER))

    setattr(wait_dispatch_result, _PATCH_MARK, True)
    return wait_dispatch_result


def wrap_fail(original):
    @wraps(original)
    def fail(self, tag, message):
        self._lw_cd_failure = message
        return original(self, tag, message)

    return fail


def wrap_run(original):
    @wraps(original)
    def run_city_delivery(self, *args, **kwargs):
        self._lw_cd_failure = None
        self._lw_cd_full = False
        result = original(self, *args, **kwargs)
        if result and self._lw_cd_failure:
            self.log_info(f"[lw] 派出 {self._cd_delivered} 单后中途失败, 记为失败: {self._lw_cd_failure}")
            return False
        return result or (self._lw_cd_full and not self._lw_cd_failure)

    return run_city_delivery


def patch_plugin_task(task) -> bool:
    """给运通全城任务所在的插件类打补丁; 不是这个插件或已打过返回 False。"""
    mixin = next((cls for cls in type(task).__mro__ if cls.__name__ == PLUGIN_MIXIN_NAME), None)
    original = getattr(mixin, "settle_deliveries", None) if mixin is not None else None
    if original is None or getattr(original, _PATCH_MARK, False):
        return False
    flow = _flow_module(mixin)
    if flow is None:
        logger.warning("[lw] 运通全城插件结构已变, 跳过结算提速补丁")
        return False
    mixin.settle_deliveries = wrap_settle_deliveries(original, flow)
    if callable(enter := getattr(mixin, "enter_city_delivery", None)) and all(
        hasattr(flow, name) for name in ("TXT_PASTIME", "TXT_DELIVERY")
    ):
        mixin.enter_city_delivery = wrap_enter_city_delivery(enter, flow)
    if callable(skip_row := getattr(mixin, "_cd_skip_row", None)):
        mixin._cd_skip_row = wrap_skip_row(skip_row)
    if callable(wait := getattr(mixin, "_cd_wait_dispatch_result", None)) and all(
        hasattr(flow, name) for name in ("TXT_DISPATCH", "DISPATCH_TIMEOUT")
    ):
        mixin._cd_wait_dispatch_result = wrap_wait_dispatch_result(wait, flow)
    if callable(dispatch := getattr(mixin, "dispatch_one", None)) and all(
        hasattr(flow, name)
        for name in ("TXT_NEED_SELF", "TXT_DRIVER_LIST", "TXT_ESTIMATE", "TXT_TAB_DRIVER", "DISPATCH_STOP")
    ):
        mixin.dispatch_one = wrap_dispatch_one(dispatch, flow)
    if not patch_order_rows(sys.modules.get(getattr(getattr(flow, "read_rows", None), "__module__", ""))):
        logger.info("[lw] 运通全城插件结构不符, 跳过订单名和星级补丁")
    from src.lw import city_delivery_orders, city_delivery_speed

    if not city_delivery_orders.install(mixin, flow):
        logger.info("[lw] 运通全城插件结构不符, 跳过选单补丁")
    if not city_delivery_speed.install(mixin, flow):
        logger.info("[lw] 运通全城插件结构不符, 跳过固定等待提速")
    if callable(fail := getattr(mixin, "_cd_fail", None)) and callable(
        run := getattr(mixin, "run_city_delivery", None)
    ):
        mixin._cd_fail = wrap_fail(fail)
        mixin.run_city_delivery = wrap_run(run)
    logger.info("[lw] 已给运通全城插件打结算提速补丁")
    return True


def wrap_prepare_import_entry(original):
    @wraps(original)
    def prepare_import_entry(self, imp, *args, **kwargs):
        entry = original(self, imp, *args, **kwargs)
        for task in (entry or {}).get("tasks", ()):
            try:
                patch_plugin_task(task)
            except Exception as error:  # 补丁失败不能连累插件加载
                logger.warning(f"[lw] 插件补丁失败: {error}")
        return entry

    setattr(prepare_import_entry, _PATCH_MARK, True)
    return prepare_import_entry


def install_city_delivery_patch():
    from ok.core.task_manager import TaskManager

    if getattr(TaskManager._prepare_import_entry, _PATCH_MARK, False):
        return
    TaskManager._prepare_import_entry = wrap_prepare_import_entry(TaskManager._prepare_import_entry)
