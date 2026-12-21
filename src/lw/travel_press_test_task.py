"""[lw] 诊断任务: 原地反复传送, 统计"传送"按钮卡在按下状态(粉色)的次数。

用 ok 现成的 click_nearest_map_teleport(打开地图 -> 点离中心最近的传送点 -> 重叠时选列表 ->
点「传送」), 和异象巡礼等任务走同一套点击。每次点「传送」都记下光标位置、游戏是否在前台,
每次认出粉色按钮都存现场图到 logs/anomaly_hunter_diag/(文件名带 travel_test_pressed)。
站在传送点上运行, 每次都传回原地。
"""

from __future__ import annotations

import time

import win32api
import win32gui
from ok import TaskDisabledException

from src.combat.BaseCombatTask import BaseCombatTask
from src.Labels import Labels
from src.tasks.NTEOneTimeTask import NTEOneTimeTask

CONF_TIMES = "传送次数"
TRAVEL_BOX_NAMES = (Labels.teleport, "travel_button_pressed")
PRESSED_SHOTS_PER_ROUND = 3


class TravelPressTestTask(NTEOneTimeTask, BaseCombatTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "传送卡住测试"
        self.description = "站在传送点上运行: 原地反复传送, 统计传送按钮卡在粉色的次数"
        self.default_config.update({CONF_TIMES: 10})
        self._round = 0
        self._rounds: dict[int, dict] = {}

    def _stat(self) -> dict:
        return self._rounds.setdefault(self._round, {"clicks": 0, "pressed": 0, "ok": False})

    def operate_click(self, x=-1, y=-1, *args, **kwargs):
        if getattr(x, "name", None) in TRAVEL_BOX_NAMES:
            stat = self._stat()
            stat["clicks"] += 1
            hwnd = self.hwnd.hwnd if self.hwnd else 0
            self.log_info(
                f"[传送测试] 第 {self._round} 次 点{x.name} #{stat['clicks']} 坐标({x.x},{x.y}) "
                f"光标{win32api.GetCursorPos()} 游戏前台={win32gui.GetForegroundWindow() == hwnd}"
            )
        return super().operate_click(x, y, *args, **kwargs)

    def lw_find_pressed_travel_button(self, box):
        from src.lw.travel_button import find_pressed_travel_button

        btn = find_pressed_travel_button(self.frame, box)
        if btn is not None:
            stat = self._stat()
            stat["pressed"] += 1
            if stat["pressed"] <= PRESSED_SHOTS_PER_ROUND:
                from src.lw.hunter_treasure import save_diag_frame

                shot = save_diag_frame(self.frame, f"travel_test_pressed_r{self._round}")
                self.log_info(f"[传送测试] 第 {self._round} 次 认出粉色按钮, 现场图: {shot}")
        return btn

    def run(self):
        super().run()
        times = int(self.config.get(CONF_TIMES, 10))
        try:
            for self._round in range(1, times + 1):
                self.info_set("进度", f"第 {self._round}/{times} 次")
                stat = self._stat()
                started = time.monotonic()
                try:
                    self.wait_until(self.in_world, time_out=60, raise_if_not_found=True)
                    self.sleep(1)
                    self.click_nearest_map_teleport(zoom="mid")
                    stat["ok"] = bool(self.wait_until(self.in_world, time_out=60))
                except TaskDisabledException:
                    raise
                except Exception as e:
                    self.screenshot(f"travel_test_fail_r{self._round}")
                    self.log_info(f"[传送测试] 第 {self._round} 次 失败: {e}")
                    self.ensure_main()
                stat["seconds"] = round(time.monotonic() - started, 1)
                self.log_info(f"[传送测试] 第 {self._round} 次 结果: {stat}")
                self.info_set(f"第 {self._round} 次", str(stat))
        except TaskDisabledException:
            pass
        pressed = sum(1 for s in self._rounds.values() if s["pressed"])
        self.log_info(
            f"[传送测试] 结束: {len(self._rounds)} 次, 出现粉色 {pressed} 次, 明细 {self._rounds}"
        )
        self.info_set("出现粉色的次数", pressed)
