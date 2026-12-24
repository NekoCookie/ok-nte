"""[lw] 运通全城选单: 跳过的单认名字和星级, 不认行号; 露出来的没有 5 星时往下翻看完再选。

12-23 21:54 跳过的「救护车服务」在派出一单后换了行, 又被选中一次。
「特殊订单」也能派(用户确认, 12-24 05:29 的 4 星「救护车服务」派成功), 插件见到标签就跳过;
改成照样派, 游戏提示「需亲自派送」才换下一单。
12-24 05:29 刷新后先派了两单 3 星, 4 星和 5 星到第 3, 4 单才被选中: 列表只露出五行多, 插件不看下面的。

列表从上到下是: 可派的, 派遣中的(右下角倒计时), 已完成的(每周单和普通单各一种样子)。12-24 23:31 的教训:
- 「日用品采购」4 星不在插件认的结尾里, 整单看不见: 改成名字那一列的文字都算订单。
- 左边图标被认成「中」拼到名字前, 星带跟着左移, 金色箱子多算一颗星(3 星成 4 星): 名字左边界固定。
- 最下面一行被切掉半截, 「已完成」没露出来, 当成可派的点进去: 没露全的行不选。
- 见到第一个「已完成」, 它和下面的都不用看, 也不再往下翻(用户确认)。

由 src/lw/city_delivery_patch.py 接线。
"""

from __future__ import annotations

import re
import sys
from functools import wraps

TXT_DONE = "已完成"
STATUS = re.compile(r"已完成|派遣中|后刷新|\d+\s*(?:小时|时|分钟|分|天|秒)")
CJK = re.compile(r"[\u4e00-\u9fff]")
# 下面都是 2560x1440 上的像素, 按画面高度缩放。
NAME_X, NAME_X_TOLERANCE = 180, 15
NAME_CHAR = 41
ICON_RIGHT = 172  # 图标那一列的右边界
LIST_BOTTOM = 1066
STATUS_BOTTOM = 92  # 状态文字下沿在名字中心下面这么多
DONE_ABOVE = 110  # 「已完成」在本行名字下面约 79, 上一行名字在它上面约 234
BEST_STARS = 5
MAX_PAGES = 3
FLOW_NAMES = ("pick_row", "same_order", "read_rows", "rect_from_box", "merge_line_rects", "POS")
CORE_NAMES = (
    "NOT_ORDER", "AVATAR_MIN_SOLID", "Rect", "OrderRow", "is_order_name", "row_pitch",
    "count_stars", "solid_color_fraction", "_status_owner", "_stars_region", "_avatar_region",
)
MIXIN_NAMES = ("run_city_delivery", "read_orders", "_cd_pick", "scroll_to_top", "scroll_down")


def _reset(task):
    task._lw_cd_rows = []  # 上一次读到的行, 用来把行号换成名字
    task._lw_cd_skipped = []  # 跳过的 (名字, 星级)
    task._lw_cd_refresh_seen = 0
    task._lw_cd_done_seen = False
    _reset_view(task)


def _reset_view(task):
    task._lw_cd_page = 0
    task._lw_cd_lower_max = None  # 下面几页的最高星级, None 表示没看过


def order_name(core, rect, scale):
    """是订单名就返回左边界对齐后的框, 不是返回 None。"""
    name = rect.name.strip()
    if STATUS.search(name) or name in core.NOT_ORDER:
        return None
    left, right = rect.x / scale, (rect.x + rect.w) / scale
    in_column = abs(left - NAME_X) <= NAME_X_TOLERANCE and len(CJK.findall(name)) >= 3
    if not in_column and not core.is_order_name(name):
        return None
    if left < NAME_X - NAME_X_TOLERANCE:
        name = name[-max(3, round((right - NAME_X) / NAME_CHAR)):]
    x = round(NAME_X * scale)
    return core.Rect(name, x, rect.y, rect.x + rect.w - x, rect.h)


def make_read_rows(core):
    def read_rows(rects, frame):
        if frame is None:
            return []
        height = frame.shape[0]
        scale = height / 1440
        names = [n for r in rects if (n := order_name(core, r, scale)) is not None]
        names = sorted((n for n in names if n.cy < LIST_BOTTOM * scale), key=lambda n: n.cy)
        if not names:
            return []
        statuses = [r for r in rects if STATUS.search(r.name)]
        done = min((r.cy for r in statuses if TXT_DONE in r.name), default=float("inf"))
        pitch = core.row_pitch([n.cy for n in names], height)
        owners = core._status_owner(names, statuses, pitch)
        rows = []
        for index, name in enumerate(names):
            cut = name.cy + STATUS_BOTTOM * scale > LIST_BOTTOM * scale
            stars = 0 if cut else core.count_stars(core._stars_region(frame, name, pitch), height)
            avatar = core.solid_color_fraction(core._avatar_region(frame, name, pitch))
            taken = (
                index in owners
                or avatar >= core.AVATAR_MIN_SOLID
                or name.cy > done - DONE_ABOVE * scale
            )
            rows.append(core.OrderRow(index, name.name, name.cx, name.cy, stars, taken))
        return rows

    return read_rows


def read_list(task, flow):
    """读露出来的订单, 并记下有没有看到「已完成」。"""
    frame = task.frame
    if frame is None:
        return []
    scale = frame.shape[0] / 1440
    boxes = task.ocr(box=task.box_of_screen(*flow.POS.order_list_area)) or []
    rects = [flow.rect_from_box(box) for box in boxes]
    rects = [r for r in rects if r.x + r.w > ICON_RIGHT * scale]
    rects = flow.merge_line_rects(rects)
    task._lw_cd_done_seen = any(TXT_DONE in r.name for r in rects)
    rows = flow.read_rows(rects, frame)
    brief = ", ".join(
        f"{r.name}{'占用' if r.taken else f'{r.stars}星' if r.stars else '没露全'}" for r in rows
    )
    task.log_info(f"[lw] 列表第 {task._lw_cd_page + 1} 页: {brief or '没读到订单'}")
    return rows


def wrap_read_orders(original, flow):
    @wraps(original)
    def read_orders(self):
        if self._cd_refresh_used != self._lw_cd_refresh_seen:
            self._lw_cd_refresh_seen = self._cd_refresh_used
            self._lw_cd_skipped, self._lw_cd_rows = [], []
            self._lw_cd_lower_max = None

        def skipped(row):
            return any(
                stars == row.stars and flow.same_order(name, row.name)
                for name, stars in self._lw_cd_skipped
            )

        for row in self._lw_cd_rows:
            if row.index in self._cd_skip and not skipped(row):
                self._lw_cd_skipped.append((row.name, row.stars))
        rows = read_list(self, flow)
        self._lw_cd_rows = rows
        self._cd_skip.clear()
        self._cd_skip.update(row.index for row in rows if skipped(row))
        return rows

    return read_orders


def wrap_scroll_to_top(original):
    @wraps(original)
    def scroll_to_top(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        _reset_view(self)
        return result

    return scroll_to_top


def _back_to_top(task):
    lower_max = task._lw_cd_lower_max
    for _ in range(task._lw_cd_page):
        task.scroll_to_top()
    task._lw_cd_lower_max = lower_max


def wrap_pick(original, flow):
    def best_here(self):
        return flow.pick_row(self.read_orders(), self._cd_skip)

    def next_page(self):
        self.scroll_down()
        self._lw_cd_page += 1

    @wraps(original)
    def pick(self):
        _back_to_top(self)
        best = best_here(self)
        stars = best.stars if best else 0
        if stars >= BEST_STARS or (
            self._lw_cd_lower_max is not None and stars >= max(1, self._lw_cd_lower_max)
        ):
            return best

        best_page, lower_max = 0, 0
        seen = [(row.name, row.stars) for row in self._lw_cd_rows]
        for _ in range(MAX_PAGES):
            if self._lw_cd_done_seen:
                break  # 「已完成」下面都是已完成, 不用再翻
            next_page(self)
            row = best_here(self)
            now = [(r.name, r.stars) for r in self._lw_cd_rows]
            if now == seen:
                break  # 到底了, 或者没滚动
            seen = now
            if row is None:
                continue
            lower_max = max(lower_max, row.stars)
            if row.stars > stars:
                best, stars, best_page = row, row.stars, self._lw_cd_page
                if stars >= BEST_STARS:
                    break
        if best_page:
            self.log_info(f"[lw] 往下翻到更高星的单: {best.name} {best.stars}星")
        if best is None or best_page == self._lw_cd_page:
            self._lw_cd_lower_max = None
            return best
        # 最好的那单不在当前这一页, 翻回去重读, 坐标才对。
        _back_to_top(self)
        for _ in range(best_page):
            next_page(self)
        self._lw_cd_lower_max = None if best_page else lower_max
        return best_here(self)

    return pick


def wrap_is_special(original, flow):
    @wraps(original)
    def is_special_order(self):
        # 列表上没认出来时的兜底: 按钮是「已完成」或「派遣中」就换下一单, 不去点加号。
        box = self.box_of_screen(*flow.POS.main_button_area)
        state = next((t for b in self.ocr(box=box) or [] for t in (TXT_DONE, "派遣中")
                      if t in (b.name or "")), None)
        if state:
            self._lw_cd_skip_reason = state
            return True
        if original(self):
            self.log_info("[lw] 这单是「特殊订单」, 照样派, 游戏不让派再跳过")
        return False

    return is_special_order


def wrap_run(original):
    @wraps(original)
    def run_city_delivery(self, *args, **kwargs):
        _reset(self)
        return original(self, *args, **kwargs)

    return run_city_delivery


def install(mixin, flow) -> bool:
    if not all(hasattr(flow, name) for name in FLOW_NAMES) or not all(
        callable(getattr(mixin, name, None)) for name in MIXIN_NAMES
    ):
        return False
    core = sys.modules.get(getattr(flow.read_rows, "__module__", ""))
    if not all(hasattr(core, name) for name in CORE_NAMES):
        return False
    flow.read_rows = make_read_rows(core)
    mixin.read_orders = wrap_read_orders(mixin.read_orders, flow)
    mixin.scroll_to_top = wrap_scroll_to_top(mixin.scroll_to_top)
    mixin._cd_pick = wrap_pick(mixin._cd_pick, flow)
    if callable(is_special := getattr(mixin, "_cd_is_special_order", None)):
        mixin._cd_is_special_order = wrap_is_special(is_special, flow)
    mixin.run_city_delivery = wrap_run(mixin.run_city_delivery)
    return True
