import unittest
from types import SimpleNamespace
from unittest import mock

from src.lw import long_press_diag
from src.lw.long_press_diag import LongPressDiagMixin
from src.utils.current_char_detector import CurrentCharDetection


class _Base:
    def __init__(self):
        self.inputs = []

    def mouse_down(self, x=-1, y=-1, name=None, key="left"):
        self.inputs.append(("down", key))

    def mouse_up(self, name=None, key="left"):
        self.inputs.append(("up", key))


class _Task(LongPressDiagMixin, _Base):
    def __init__(self, marker_index=2, believed_index=3):
        super().__init__()
        self.chars = [SimpleNamespace(index=i, ufn_name=f"c{i}") for i in range(4)]
        self.team_size = 4
        self.executor = SimpleNamespace(nullable_frame=lambda: object())
        self._believed = self.chars[believed_index]
        self._detect_current_char_once = lambda frame=None, char_count=None: (
            CurrentCharDetection(
                index=marker_index, score=0.1, scores=[0.75] * 4, accepted=True,
                strong=True, reason="active_marker", active_scores=[0.0] * 4,
            )
        )

    def get_current_char(self, raise_exception=False):
        return self._believed


class TestLongPressDiag(unittest.TestCase):
    def _hold(self, task, seconds, key="left"):
        clock = [100.0]
        with mock.patch.object(long_press_diag.time, "time", lambda: clock[0]):
            task.mouse_down(key=key)
            clock[0] += seconds
            task.mouse_up(key=key)

    def test_inputs_pass_through_unchanged(self):
        task = _Task()
        self._hold(task, 0.85)
        self._hold(task, 0.85, key="right")
        self.assertEqual(
            task.inputs, [("down", "left"), ("up", "left"), ("down", "right"), ("up", "right")]
        )

    def test_long_hold_on_another_slot_is_flagged(self):
        task = _Task(marker_index=2, believed_index=3)
        with mock.patch.object(long_press_diag.logger, "warning") as warning:
            self._hold(task, 0.85)
        warning.assert_called_once()

    def test_short_tap_is_not_logged(self):
        task = _Task(marker_index=2, believed_index=3)
        with mock.patch.object(long_press_diag.logger, "warning") as warning, mock.patch.object(
            long_press_diag.logger, "info"
        ) as info:
            self._hold(task, 0.02)
        warning.assert_not_called()
        info.assert_not_called()

    def test_diagnostic_failure_does_not_block_input(self):
        task = _Task()

        def broken(frame=None, char_count=None):
            raise RuntimeError("marker")

        task._detect_current_char_once = broken
        with mock.patch.object(long_press_diag.logger, "error"):
            self._hold(task, 0.85)
        self.assertEqual(task.inputs, [("down", "left"), ("up", "left")])


if __name__ == "__main__":
    unittest.main()
