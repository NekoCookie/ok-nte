import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

from src.combat.BaseCombatTask import BaseCombatTask, NotInCombatException
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask as Conf


def make_task(enabled=True, texts=()):
    task = BaseCombatTask.__new__(BaseCombatTask)
    task._in_combat = True
    task._last_restart_dialog_check = 0.0
    task._restart_dialog_checking = False
    config_task = SimpleNamespace(
        config={Conf.CONF_RESTART_DIALOG_ENDS_COMBAT: enabled},
        CONF_RESTART_DIALOG_ENDS_COMBAT=Conf.CONF_RESTART_DIALOG_ENDS_COMBAT,
    )
    task.get_task_by_class = lambda _cls: config_task
    task.ocr = mock.MagicMock(return_value=[SimpleNamespace(name=t) for t in texts])

    @contextmanager
    def skip_sleep_checks():
        yield SimpleNamespace(all=False)

    task.skip_sleep_checks = skip_sleep_checks
    task.log_info = mock.MagicMock()
    task.info_set = mock.MagicMock()
    return task


class TestRestartDialogEndsCombat(unittest.TestCase):
    def test_the_dialog_ends_the_combat(self):
        task = make_task(texts=("重新挑战", "退出挑战"))
        with mock.patch("src.lw.combat_ext.time.time", return_value=10.0):
            with self.assertRaises(NotInCombatException):
                task.lw_check_restart_dialog()

    def test_the_end_shows_in_the_window_log(self):
        task = make_task(texts=("重新挑战", "退出挑战"))
        with mock.patch("src.lw.combat_ext.time.time", return_value=10.0):
            with self.assertRaises(NotInCombatException):
                task.lw_check_restart_dialog()
        task.log_info.assert_called_once()
        self.assertEqual(task.info_set.call_args.args[0], "重新挑战弹窗")

    def test_the_end_of_combat_retarget_stops_at_the_dialog(self):
        # Live 2026-10-19: the dialog hides the team bar; the retarget ran out its 3s.
        task = make_task(texts=("重新挑战", "退出挑战"))
        with mock.patch("src.lw.combat_ext.time.time", return_value=10.0):
            self.assertTrue(task.lw_retarget_interrupt())
        self.assertFalse(make_task(texts=()).lw_retarget_interrupt())

    def test_an_overlap_stint_still_watches_for_the_dialog(self):
        task = make_task(texts=("重新挑战", "退出挑战"))
        task._lw_overlap_stint_depth = 1
        task.check_team_changed_during_combat = mock.MagicMock()
        with mock.patch("src.lw.combat_ext.time.time", return_value=10.0):
            with self.assertRaises(NotInCombatException):
                task.check_combat()
        task.check_team_changed_during_combat.assert_not_called()

    def test_one_button_alone_is_not_the_dialog(self):
        task = make_task(texts=("退出挑战",))
        with mock.patch("src.lw.combat_ext.time.time", return_value=10.0):
            task.lw_check_restart_dialog()

    def test_checks_at_most_every_half_second(self):
        task = make_task(texts=())
        with mock.patch("src.lw.combat_ext.time.time", side_effect=[10.0, 10.3, 10.5]):
            for _ in range(3):
                task.lw_check_restart_dialog()
        self.assertEqual(task.ocr.call_count, 2)

    def test_switch_off_or_out_of_combat_reads_nothing(self):
        for enabled, in_combat in ((False, True), (True, False)):
            with self.subTest(enabled=enabled, in_combat=in_combat):
                task = make_task(enabled=enabled, texts=("重新挑战", "退出挑战"))
                task._in_combat = in_combat
                with mock.patch("src.lw.combat_ext.time.time", return_value=10.0):
                    task.lw_check_restart_dialog()
                task.ocr.assert_not_called()


if __name__ == "__main__":
    unittest.main()
