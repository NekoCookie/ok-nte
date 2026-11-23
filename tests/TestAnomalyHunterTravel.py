import unittest
from unittest import mock

from ok import WaitFailedException

from src.lw.nte_task_ext import NTETaskExtMixin
from src.tasks.AnomalyHunter import AnomalyHunter


class _F1Task(NTETaskExtMixin):
    """Plays back screens of ``(f1_page_shown, travel_button)``, one per wait step."""

    def __init__(self, screens):
        self.screens = list(screens)
        self.screen = (True, None)
        self.operate_click = mock.Mock()
        self.click_traval_button = mock.Mock(return_value=True)

    def find_traval_button(self):
        return self.screen[1]

    def wait_until(self, condition, time_out=0, pre_action=None, raise_if_not_found=False):
        for screen in self.screens:
            pre_action()
            self.screen = screen
            if result := condition():
                return result
        if raise_if_not_found:
            raise WaitFailedException()
        return None


def _page_shown(task, _page):
    return task.screen[0]


@mock.patch("src.lw.nte_task_ext.page_shown", _page_shown)
class TestF1Travel(unittest.TestCase):
    def test_lost_click_is_repeated_while_the_f1_page_stays(self):
        # 2026-11-24: "前往" lit up but the map never opened.
        task = _F1Task([(True, None), (True, None), (False, None), (False, "btn")])

        self.assertTrue(task.lw_click_f1_travel(0.867, 0.706))

        # Clicked on the starting F1 screen and the two after it; never into the opening map.
        self.assertEqual(task.operate_click.call_count, 3)
        task.click_traval_button.assert_called_once_with("btn")

    def test_raises_when_the_map_never_opens(self):
        task = _F1Task([(True, None)] * 3)

        with self.assertRaises(WaitFailedException):
            task.lw_click_f1_travel(0.867, 0.706)
        task.click_traval_button.assert_not_called()


class TestAnomalyHunterFinish(unittest.TestCase):
    def _hunter(self):
        hunter = object.__new__(AnomalyHunter)
        hunter.config = {
            AnomalyHunter.CONF_HUNTER_TARGET: AnomalyHunter.TARGET_BLACK_BOOK,
            AnomalyHunter.CONF_STAMINA_TARGET: 60,
        }
        for name in (
            "info_set", "log_info", "log_warning", "open_hunter_page", "start_hunter_attempt",
            "wait_in_team", "exit_anomaly", "sleep", "ensure_main",
        ):
            setattr(hunter, name, mock.Mock())
        hunter.get_stamina = mock.Mock(return_value=60)
        hunter.do_combat_and_claim = mock.Mock(return_value=True)
        hunter.click_nearest_map_teleport = mock.Mock(side_effect=WaitFailedException())
        return hunter

    def test_failed_trip_back_to_a_phone_booth_keeps_the_run_successful(self):
        # 2026-11-22: all five fights done, then the closing teleport failed the whole task.
        hunter = self._hunter()

        self.assertTrue(hunter.do_run())

        hunter.ensure_main.assert_called()

    def test_travel_log_names_the_target_counting_from_one(self):
        hunter = self._hunter()
        hunter.lw_click_f1_travel = mock.Mock()

        AnomalyHunter.travel_to_hunter_target(hunter, 3)

        hunter.log_info.assert_called_once_with("正在前往异象追猎目标: 黑之书 (列表第 4 个)")


if __name__ == "__main__":
    unittest.main()
