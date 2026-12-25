import unittest
from types import SimpleNamespace
from unittest import mock

from src.lw import long_press_diag
from src.lw.long_press_diag import LongPressDiagMixin


class _Base:
    def __init__(self):
        self.inputs = []

    def mouse_down(self, x=-1, y=-1, name=None, key="left"):
        self.inputs.append(("down", key))

    def mouse_up(self, name=None, key="left"):
        self.inputs.append(("up", key))


class _Task(LongPressDiagMixin, _Base):
    def __init__(self, believed_index=3):
        super().__init__()
        self.chars = [SimpleNamespace(index=i, ufn_name=f"c{i}") for i in range(4)]
        self._believed = self.chars[believed_index]

    def get_current_char(self, raise_exception=False):
        return self._believed


class TestLongPressDiag(unittest.TestCase):
    def _hold(self, task, seconds, key="left"):
        clock = [100.0]
        with mock.patch("src.utils.clock.now", lambda: clock[0]):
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

    def test_a_hold_on_requiem_is_flagged_without_reading_the_screen(self):
        task = _Task()  # no frame and no portrait reader: a read would fail and log an error
        with mock.patch.object(long_press_diag, "_is_requiem", return_value=True), (
            mock.patch.object(long_press_diag.logger, "warning")
        ) as warning, mock.patch.object(long_press_diag.logger, "error") as error:
            self._hold(task, 0.85)
        warning.assert_called_once()
        error.assert_not_called()

    def test_short_tap_is_not_logged(self):
        task = _Task()
        with mock.patch.object(long_press_diag.logger, "warning") as warning, mock.patch.object(
            long_press_diag.logger, "info"
        ) as info:
            self._hold(task, 0.02)
        warning.assert_not_called()
        info.assert_not_called()

    def test_diagnostic_failure_does_not_block_input(self):
        task = _Task()

        def broken(raise_exception=False):
            raise RuntimeError("no current char")

        task.get_current_char = broken
        with mock.patch.object(long_press_diag.logger, "error"):
            self._hold(task, 0.85)
        self.assertEqual(task.inputs, [("down", "left"), ("up", "left")])


if __name__ == "__main__":
    unittest.main()
