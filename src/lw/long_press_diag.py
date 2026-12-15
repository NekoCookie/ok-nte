# [lw] Temporary diagnostic (user request 2026-10-30): find which hold lands on Requiem.
# Requiem's held left click copies a nearby monster's skill and replaces her real skill;
# her own inputs are all short taps, so a hold reaching her must come from another
# character's heavy (Zankou 0.85s, Blackbird 0.9s) sent while the game still shows her.
# Every left hold >= LONG_PRESS_SECONDS logs the believed char, the marker read on the
# frame at press time and the last switch's detection. Remove after the cause is found.

from ok import Logger
from src.utils import clock

logger = Logger.get_logger(__name__)

LONG_PRESS_SECONDS = 0.3
_PREFIX = "[长按诊断]"


def _char_name(char) -> str:
    if char is None:
        return "None"
    return getattr(char, "ufn_name", None) or type(char).__name__


def _is_requiem(char) -> bool:
    from src.char.Requiem import Requiem

    return isinstance(char, Requiem)


class LongPressDiagMixin:
    """Wraps the task's left-button down/up; logs only, never changes the input."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lw_lp_down = None
        self._lw_lp_last_switch = None

    # ---------- switch bookkeeping (called from the combat_ext switch hooks) ----------

    def lw_long_press_switch_begin(self, current_char, switch_to) -> None:
        self._lw_lp_last_switch = {
            "src": _char_name(current_char),
            "dst": _char_name(switch_to),
            "started": clock.now(),
            "reason": None,
            "detected": None,
        }

    def lw_long_press_switch_detected(self, reason) -> None:
        switch = getattr(self, "_lw_lp_last_switch", None)
        if switch is not None and switch["detected"] is None:
            switch["reason"] = reason
            switch["detected"] = clock.now()

    # ---------- left button ----------

    def mouse_down(self, x=-1, y=-1, name=None, key="left"):
        result = super().mouse_down(x, y, name=name, key=key)
        if key == "left":
            try:
                self._lw_long_press_on_down()
            except Exception as exc:
                logger.error(f"{_PREFIX} record mouse_down failed", exc)
        return result

    def mouse_up(self, name=None, key="left"):
        result = super().mouse_up(name=name, key=key)
        if key == "left":
            try:
                self._lw_long_press_on_up()
            except Exception as exc:
                logger.error(f"{_PREFIX} record mouse_up failed", exc)
        return result

    def _lw_long_press_on_down(self) -> None:
        now = clock.now()
        previous = getattr(self, "_lw_lp_down", None)
        if previous is not None:
            # The previous down never got a matching up: the button may have stayed held.
            logger.warning(
                f"{_PREFIX} 上一次左键按下 {now - previous['at']:.2f}s 未抬起就再次按下, "
                f"上次在场(程序认为)={previous['believed']}"
            )
        believed = self.get_current_char(raise_exception=False)
        last_switch = getattr(self, "_lw_lp_last_switch", None)
        self._lw_lp_down = {
            "at": now,
            "believed": _char_name(believed),
            "believed_index": getattr(believed, "index", -1),
            "frame": self._lw_long_press_frame(),
            "switch": dict(last_switch) if last_switch else None,
        }

    def _lw_long_press_on_up(self) -> None:
        down = getattr(self, "_lw_lp_down", None)
        self._lw_lp_down = None
        if down is None:
            return
        held = clock.now() - down["at"]
        if held < LONG_PRESS_SECONDS:
            return
        marker_index, marker_text = self._lw_long_press_marker(down["frame"])
        marker_char = self._lw_long_press_char_at(marker_index)
        warnings = []
        if marker_index >= 0 and marker_index != down["believed_index"]:
            warnings.append("在场角色与程序认为的不一致")
        if _is_requiem(marker_char) or _is_requiem(self._lw_long_press_char_at(
            down["believed_index"]
        )):
            warnings.append("长按落在安魂曲")
        level = logger.warning if warnings else logger.info
        believed = f"{down['believed']}(槽{down['believed_index'] + 1})"
        level(
            f"{_PREFIX} 左键按住 {held:.2f}s, 程序认为在场={believed}, "
            f"按下时头像标记={marker_text}({_char_name(marker_char)}), "
            f"{self._lw_long_press_switch_text(down['switch'], down['at'])}"
            f"{' | ' + ', '.join(warnings) if warnings else ''}"
        )

    def _lw_long_press_frame(self):
        """The latest captured frame (the one input decisions were made on), no new capture."""

        nullable_frame = getattr(getattr(self, "executor", None), "nullable_frame", None)
        return nullable_frame() if callable(nullable_frame) else None

    def _lw_long_press_marker(self, frame) -> tuple[int, str]:
        if frame is None:
            return -1, "无帧"
        detection = self._detect_current_char_once(frame=frame, char_count=self.team_size)
        scores = ",".join(f"{score:.2f}" for score in detection.active_scores)
        state = "确定" if detection.accepted else "不确定"
        text = f"槽{detection.index + 1} {state} {detection.reason} active=[{scores}]"
        return (detection.index if detection.accepted else -1), text

    def _lw_long_press_char_at(self, index):
        chars = getattr(self, "chars", None) or ()
        return chars[index] if 0 <= index < len(chars) else None

    @staticmethod
    def _lw_long_press_switch_text(switch, pressed_at) -> str:
        if switch is None:
            return "本场无切人记录"
        text = f"上次切人 {switch['src']} -> {switch['dst']}"
        if switch["detected"] is None:
            return f"{text} 未判定成功(开始于按下前 {pressed_at - switch['started']:.2f}s)"
        return (
            f"{text} 判定依据={switch['reason']}, "
            f"切人耗时 {switch['detected'] - switch['started']:.2f}s, "
            f"判定后 {pressed_at - switch['detected']:.2f}s 按下"
        )
