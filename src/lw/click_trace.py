"""[lw] 记下最近几次点击的现场, 按钮卡在按下状态(粉色)时附到日志里。

传送、运通派遣的按钮偶尔点下去后一直停在粉色(游戏以为鼠标还按着), 专门测复现不了
(12-22 测 20 次一次没卡)。平时跑任务时记下每次点击:
用不用挪光标(operate_click 挪, 普通 click 不挪)、点前光标在哪、游戏在不在前台、
点前点后物理鼠标键是否按着、用户多久前有过键鼠输入; 卡住时把卡之前几秒的点击写进日志。
"""

from __future__ import annotations

import ctypes
import time
from collections import deque

import win32api
import win32gui

RECENT_SECONDS = 6.0
_RECENT: deque[dict] = deque(maxlen=30)
_BUTTONS = ((0x01, "左"), (0x02, "右"), (0x04, "中"))


class _LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def _idle_ms() -> int | None:
    info = _LastInputInfo()
    info.cbSize = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return None
    return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF


def pressed_buttons() -> str:
    names = [name for vk, name in _BUTTONS if win32api.GetAsyncKeyState(vk) & 0x8000]
    return "".join(names) or "无"


def snapshot(game_hwnd: int | None) -> dict:
    """点击前的现场; 任何一项取不到都不能影响点击本身。"""
    shot = {"t": time.monotonic()}
    for key, read in (
        ("cursor", win32api.GetCursorPos),
        ("foreground", lambda: bool(game_hwnd) and win32gui.GetForegroundWindow() == game_hwnd),
        ("buttons", pressed_buttons),
        ("idle_ms", _idle_ms),
    ):
        try:
            shot[key] = read()
        except Exception:  # noqa: BLE001 - 诊断信息, 取不到就空着
            shot[key] = None
    return shot


def record(before: dict, *, name, x, y, move: bool, operating) -> None:
    try:
        after = pressed_buttons()
    except Exception:  # noqa: BLE001
        after = None
    _RECENT.append({**before, "name": name, "x": x, "y": y, "move": move,
                    "operating": operating, "buttons_after": after})


def recent(within: float = RECENT_SECONDS, now: float | None = None) -> list[dict]:
    now = time.monotonic() if now is None else now
    return [rec for rec in _RECENT if now - rec["t"] <= within]


def describe(rec: dict, now: float | None = None) -> str:
    now = time.monotonic() if now is None else now
    how = "挪光标" if rec["move"] else "不挪光标"
    if rec.get("operating"):
        how += "+屏蔽物理鼠标"
    return (
        f"{now - rec['t']:.1f}秒前 点{rec['name'] or ''}({rec['x']},{rec['y']}) {how} "
        f"点前光标{rec['cursor']} 游戏前台={rec['foreground']} "
        f"物理键 点前={rec['buttons']} 点后={rec['buttons_after']} 用户{rec['idle_ms']}ms前有输入"
    )


def describe_recent(within: float = RECENT_SECONDS) -> str:
    now = time.monotonic()
    lines = [describe(rec, now) for rec in recent(within, now)]
    return "; ".join(lines) if lines else f"{within:g}秒内没有点击"
