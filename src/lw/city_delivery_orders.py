"""[lw] 运通全城选单: 跳过的单认名字和星级, 不认行号; 露出来的没有 5 星时往下翻看完再选。

12-23 21:54 跳过的「救护车服务」在派出一单后换了行, 又被选中一次。
「特殊订单」也能派(用户确认, 12-24 05:29 的 4 星「救护车服务」派成功), 插件见到标签就跳过;
改成照样派, 游戏提示「需亲自派送」才换下一单。
12-24 05:29 刷新后先派了两单 3 星, 4 星和 5 星到第 3, 4 单才被选中: 列表只露出五行多, 插件不看下面的。

由 src/lw/city_delivery_patch.py 接线。
"""

from __future__ import annotations

from functools import wraps

BEST_STARS = 5
MAX_PAGES = 3
FLOW_NAMES = ("pick_row", "same_order")
MIXIN_NAMES = ("run_city_delivery", "read_orders", "_cd_pick", "scroll_to_top", "scroll_down")


def _reset(task):
    task._lw_cd_rows = []  # 上一次读到的行, 用来把行号换成名字
    task._lw_cd_skipped = []  # 跳过的 (名字, 星级)
    task._lw_cd_refresh_seen = 0
    _reset_view(task)


def _reset_view(task):
    task._lw_cd_page = 0
    task._lw_cd_lower_max = None  # 下面几页的最高星级, None 表示没看过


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
        rows = original(self)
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


def wrap_is_special(original):
    @wraps(original)
    def is_special_order(self):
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
    mixin.read_orders = wrap_read_orders(mixin.read_orders, flow)
    mixin.scroll_to_top = wrap_scroll_to_top(mixin.scroll_to_top)
    mixin._cd_pick = wrap_pick(mixin._cd_pick, flow)
    if callable(is_special := getattr(mixin, "_cd_is_special_order", None)):
        mixin._cd_is_special_order = wrap_is_special(is_special)
    mixin.run_city_delivery = wrap_run(mixin.run_city_delivery)
    return True
