"""[lw] 轨外之境接入日常 (用户 2026-12-28)。

只看 F1 轨外之境页面的第二条线(限时刷新的那条): 印鉴满了(如 36/36)就是打过了, 当天跳过;
没满就用现有流程去打, 打完再回 F1 看一次, 满了才算成功。第一条线只有一次性奖励, 不管它。

设置沿用"轨外之境"自己的, 日常里不另设一份。中途失败时先退出关卡, 不影响后面的日常项。
"""

from __future__ import annotations

import re

from ok import TaskDisabledException

from src.lw.abyss_ext import AbyssAbort, AbyssRoute

QUIT_RE = re.compile(r"退出")
CONFIRM_RE = re.compile(r"^确认$")


def special_route(routes: list[AbyssRoute], unread_rows: int) -> AbyssRoute:
    """第二条线; 两条没读全时报错, 不能把第一条的满星当成打过了。"""
    if unread_rows or len(routes) < 2:
        raise AbyssAbort("F1 轨外之境的第二条线没读出来")
    return routes[1]


class AbyssDailyMixin:
    QUIT_CONFIRM_ROI = (0.29, 0.62, 0.71, 0.70)
    FAILURE_QUIT_ROI = (0.20, 0.68, 0.80, 0.82)
    QUIT_TIMEOUT = 60

    @classmethod
    def setup_config(cls, instance, daily=False):
        """日常里没有单独的设置项。"""

    def lw_daily_config(self, daily_config) -> dict:
        """调用时 self.config 还是任务自己的配置。"""
        return {**self.config, **daily_config}

    def do_run(self) -> bool | None:
        """日常入口; 单独运行走 run() -> abyss_run()。"""
        route = special_route(*self.abyss_open_route_list())
        if route.finished:
            self.lw_skip_today(f"印鉴 {route.seals}/{route.total}, 已打满")
            return None
        self.log_info(f"第二条线印鉴 {route.seals}/{route.total}, 开始挑战")
        self._abyss_special_route_only = True
        reason = None
        try:
            self.abyss_run()
        except TaskDisabledException:
            raise
        except AbyssAbort as error:
            reason = str(error)
            self._abyss_quit_after_failure()
        except Exception:
            self._abyss_quit_after_failure()
            raise
        finally:
            self._abyss_special_route_only = False
        if reason is None:
            route = special_route(*self.abyss_open_route_list())
            self.info_set("印鉴", f"{route.seals}/{route.total}")
            self.ensure_main()
            if route.finished:
                return True
            reason = f"打完后印鉴 {route.seals}/{route.total}, 没打满"
        self.info_set(self.INFO_DAILY_FAILURE_REASON, reason)
        self.log_warning(reason)
        return False

    def _abyss_quit_after_failure(self) -> None:
        """退到大世界; 退不出去只记日志, 原来的失败原因照样上报。"""
        try:
            self.screenshot("abyss_abort")
            if not self.wait_until(
                self._abyss_quit_step, time_out=self.QUIT_TIMEOUT, settle_time=1
            ):
                self.screenshot("abyss_quit_fail")
                self.log_warning("没能从轨外之境关卡里退出来")
            self.ensure_main()
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_error("退出轨外之境关卡失败", error)

    def _abyss_quit_step(self) -> bool:
        """看着画面走一步: ESC 菜单 -> 退出 -> 确认; 到了站点列表或大世界返回 True。"""
        if self.is_in_team():
            if self.abyss_read_hud() is None:
                return True
            self.send_key("esc", action_name="abyss_quit_esc", interval=2)
            return False
        if self.abyss_read_station_cards():
            return True
        if self.abyss_handle_record_prompt():
            return False
        if confirm := self._abyss_ocr(self.QUIT_CONFIRM_ROI, CONFIRM_RE):
            self.operate_click(confirm[0], action_name="abyss_quit_confirm", interval=2)
        elif caption := self._abyss_ocr(self.ESC_MENU_ROI, QUIT_RE):
            self.operate_click(
                *self._abyss_menu_icon_point(caption[0]),
                action_name="abyss_quit_icon",
                interval=2,
            )
        elif self.abyss_failure_visible():
            self._abyss_click_text(self.FAILURE_QUIT_ROI, QUIT_RE)
        return False
