import unittest
from unittest import mock

from ok import WaitFailedException

from src.lw.nte_task_ext import NTETaskExtMixin
from src.tasks.onetime.AnomalyHunter import AnomalyHunter
from src.tasks.BaseNTETask import BaseNTETask


class _F1Task(NTETaskExtMixin):
    """Plays back screens of ``(f1_page_shown, travel_button)``, one per wait step."""

    def __init__(self, screens):
        self.screens = list(screens)
        self.screen = (True, None)
        self.operate_click = mock.Mock()
        self.click_traval_button = mock.Mock(return_value=True)
        self.lw_reclick_travel_if_map_stays = mock.Mock(return_value=0)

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
        task.lw_reclick_travel_if_map_stays.assert_called_once_with()

    def test_raises_when_the_map_never_opens(self):
        task = _F1Task([(True, None)] * 3)

        with self.assertRaises(WaitFailedException):
            task.lw_click_f1_travel(0.867, 0.706)
        task.click_traval_button.assert_not_called()

    def test_returns_false_when_asked_not_to_raise(self):
        # The cinema date retries its own F1 entry when travel returns False.
        task = _F1Task([(True, None)] * 3)

        self.assertFalse(task.lw_click_f1_travel(0.867, 0.706, raise_if_not_found=False))
        task.click_traval_button.assert_not_called()


class _MapTask(NTETaskExtMixin):
    """After "传送" was clicked: one ``(in_team, travel_button)`` screen per frame, 1s apart."""

    def __init__(self, screens):
        self.clock = [1000.0]
        self.screens = list(screens)
        self.index = 0
        self.frame = None
        self.operate_click = mock.Mock()
        self.log_info = mock.Mock()

    def _screen(self):
        return self.screens[min(self.index, len(self.screens) - 1)]

    def is_in_team(self):
        return self._screen()[0]

    def find_traval_button(self):
        return self._screen()[1]

    def next_frame(self):
        self.index += 1
        self.clock[0] += 1.0


@mock.patch("src.lw.hunter_treasure.save_diag_frame", mock.Mock(return_value="x.png"))
class TestTravelReclick(unittest.TestCase):
    def _run(self, task, time_out=30):
        with mock.patch("src.utils.clock.now", lambda: task.clock[0]):
            return task.lw_reclick_travel_if_map_stays(time_out=time_out)

    def test_map_that_stays_open_is_clicked_again(self):
        # 2026-12-04 19:08: one click hid the button for a moment, then the map stayed 5 minutes.
        task = _MapTask([(False, "btn")] * 10 + [(True, None)])

        self.assertEqual(self._run(task), 2)
        task.operate_click.assert_called_with("btn")

    def test_gives_up_after_three_extra_clicks(self):
        task = _MapTask([(False, "btn")])

        self.assertEqual(self._run(task), 3)
        self.assertEqual(task.operate_click.call_count, 3)

    def test_loading_screen_is_never_clicked(self):
        task = _MapTask([(False, None)] * 20 + [(True, None)])

        self.assertEqual(self._run(task), 0)
        task.operate_click.assert_not_called()

    def test_button_seen_only_briefly_is_not_clicked(self):
        task = _MapTask([(False, "btn"), (False, None)] * 6 + [(True, None)])

        self.assertEqual(self._run(task), 0)
        task.operate_click.assert_not_called()


class TestAnomalyHunterFinish(unittest.TestCase):
    def _hunter(self):
        hunter = object.__new__(AnomalyHunter)
        hunter.config = {
            AnomalyHunter.CONF_HUNTER_TARGET: AnomalyHunter.LEGACY_TARGET_MAP["黑之书"],
            AnomalyHunter.CONF_STAMINA_TARGET: 60,
        }
        hunter.normalize_target = lambda target: target
        # RU reads today's used stamina; these tests give the remaining target directly.
        hunter.resolve_stamina_target = lambda: hunter.config[AnomalyHunter.CONF_STAMINA_TARGET]
        hunter.world_angle = mock.Mock(return_value=None)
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

    def _three_runs(self, respawns):
        hunter = self._hunter()
        hunter.config[AnomalyHunter.CONF_STAMINA_TARGET] = 180
        hunter.get_stamina = mock.Mock(return_value=180)
        hunter.in_combat = mock.Mock()
        hunter.wait_until = mock.Mock(return_value=respawns)
        return hunter

    def test_boss_respawning_in_place_is_fought_without_travelling_again(self):
        # 2026-11-25: every round reopened F1 and teleported, ~28s between fights.
        hunter = self._three_runs(respawns=True)

        self.assertTrue(hunter.do_run())

        self.assertEqual(hunter.do_combat_and_claim.call_count, 3)
        hunter.start_hunter_attempt.assert_called_once()
        hunter.exit_anomaly.assert_called_once()  # only after the last fight
        # Waited after the first two fights only; the last one goes straight home.
        self.assertEqual(hunter.wait_until.call_count, 2)
        hunter.wait_until.assert_called_with(hunter.in_combat, time_out=10, raise_if_not_found=False)

    def test_boss_not_back_in_ten_seconds_falls_back_to_the_full_trip(self):
        hunter = self._three_runs(respawns=False)

        self.assertTrue(hunter.do_run())

        self.assertEqual(hunter.start_hunter_attempt.call_count, 3)
        self.assertEqual(hunter.exit_anomaly.call_count, 3)

    def test_giving_up_before_the_stamina_is_spent_reports_failure(self):
        # 2026-11-30: the chest was never claimed three times, 0 stamina spent, yet the
        # daily routine counted the item as done and never retried it.
        hunter = self._three_runs(respawns=False)
        hunter.do_combat_and_claim = mock.Mock(return_value=None)

        self.assertFalse(hunter.do_run())

        self.assertEqual(hunter.do_combat_and_claim.call_count, AnomalyHunter.MAX_CONSECUTIVE_FAILURES)
        hunter.ensure_main.assert_called()

    def test_claim_page_that_never_opens_is_logged_and_captured(self):
        hunter = self._hunter()
        hunter.rotate_and_find_treasure = mock.Mock(return_value=True)
        hunter.walk_to_boss_treasure = mock.Mock(return_value=True)
        hunter.wait_until = mock.Mock(return_value=None)
        hunter.find_interac = mock.Mock(return_value=None)

        with mock.patch.object(AnomalyHunter, "frame", new=None), mock.patch(
            "src.lw.hunter_treasure.save_diag_frame", return_value="x.png"
        ) as save:
            self.assertFalse(AnomalyHunter.do_combat_and_claim(hunter))

        hunter.log_warning.assert_called_with("交互 5 秒没出现奖励领取页面")
        save.assert_called_once_with(None, "claim_page_missing")


class TestMapTeleportClick(unittest.TestCase):
    def _task(self, travel_buttons):
        task = object.__new__(BaseNTETask)
        for name in ("ensure_main", "send_key", "operate_click", "sleep", "log_info"):
            setattr(task, name, mock.Mock())
        task.find_one = mock.Mock(return_value=True)
        task.wait_feature = mock.Mock(return_value=True)  # side panel's close button seen
        task.click_traval_button = mock.Mock(return_value=True)
        task.lw_reclick_travel_if_map_stays = mock.Mock(return_value=0)
        task.lw_save_map_travel_missing_frame = mock.Mock()
        buttons = list(travel_buttons)

        def wait_until(condition, time_out=0, pre_action=None, raise_if_not_found=False):
            if getattr(condition, "__name__", "") == "find_traval_button":
                button = buttons.pop(0)
                if button is None and raise_if_not_found:
                    raise WaitFailedException()
                return button
            return condition()

        task.wait_until = wait_until
        return task

    def test_teleport_icon_is_clicked_again_when_no_travel_button_shows(self):
        # 2026-11-22: clicked the nearest teleport, the side panel never opened.
        task = self._task([None, "btn"])

        task._execute_map_teleport(lambda: "teleport", zoom=None)

        teleport_clicks = [c for c in task.operate_click.call_args_list if c.args == ("teleport",)]
        self.assertEqual(len(teleport_clicks), 2)
        task.click_traval_button.assert_called_once_with("btn")

    def test_gives_up_after_three_clicks(self):
        task = self._task([None, None, None])

        with self.assertRaises(WaitFailedException):
            task._execute_map_teleport(lambda: "teleport", zoom=None)
        task.click_traval_button.assert_not_called()

    def test_each_retry_clicks_the_teleport_found_again(self):
        # 2026-12-21 19:48: three clicks on one stale position never showed the button.
        task = self._task([None, None, "btn"])
        found = iter(["first", "second", "third"])

        task._execute_map_teleport(lambda: next(found), zoom=None)

        clicked = [c.args[0] for c in task.operate_click.call_args_list if c.args]
        self.assertEqual(clicked, ["first", "second", "third"])

    def test_missing_travel_button_keeps_a_screen_and_travel_is_reclicked(self):
        task = self._task([None, "btn"])

        task._execute_map_teleport(lambda: "teleport", zoom=None)

        task.lw_save_map_travel_missing_frame.assert_called_once_with(1)
        task.click_traval_button.assert_called_once_with("btn")
        task.lw_reclick_travel_if_map_stays.assert_called_once_with()


class TestAnomalyHunterChestAfterFight(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(AnomalyHunter, "frame", new=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _hunter(self, interac, boss=False):
        hunter = object.__new__(AnomalyHunter)
        for name in ("log_info", "log_warning"):
            setattr(hunter, name, mock.Mock())
        hunter.find_interac = mock.Mock(return_value=interac)
        hunter.wait_until = mock.Mock(side_effect=lambda cond, **_kw: cond())
        hunter.is_boss = mock.Mock(return_value=boss)

        def rotate_and_find(find, interrupt):
            if result := find():
                return result
            if interrupt():
                return None
            return find()

        hunter.rotate_and_find = mock.Mock(side_effect=rotate_and_find)
        return hunter

    def _logged(self, hunter):
        return [str(c.args[0]) for c in hunter.log_warning.call_args_list + hunter.log_info.call_args_list]

    def test_standing_at_the_chest_after_the_fight_claims_it_without_searching(self):
        # 2026-12-02 17:40: the fight ended right beside the chest with "F" showing; the
        # marker had turned into the gold ring, four turns found no marker, run failed.
        hunter = self._hunter(interac="F")

        with mock.patch("src.lw.hunter_treasure.prompt_active", return_value=True):
            self.assertTrue(hunter.walk_to_boss_treasure())

        hunter.rotate_and_find.assert_not_called()

    def _grey_prompt_hunter(self):
        hunter = self._hunter(interac="F")
        hunter.send_key = mock.Mock()
        hunter.next_frame = mock.Mock()
        return hunter

    @mock.patch("src.lw.hunter_treasure.save_diag_frame", return_value=None)
    @mock.patch("src.lw.hunter_treasure.prompt_pink_ratio", return_value=0.0)
    @mock.patch("src.lw.hunter_treasure.walk_to_boss_treasure", return_value=True)
    def test_grey_prompt_turns_pink_after_a_side_step_and_is_claimed(self, walk, _ratio, _save):
        # 2026-12-02 17:52 / 17:57: grey "F" (Blackbird in Witch form); pressing F did
        # nothing. The user: moving around the chest a little turns it pink.
        hunter = self._grey_prompt_hunter()
        colours = iter([False, False, True])

        with mock.patch(
            "src.lw.hunter_treasure.prompt_active", side_effect=lambda *_: next(colours, True)
        ):
            self.assertTrue(hunter.walk_to_boss_treasure())

        self.assertEqual([c.args[0] for c in hunter.send_key.call_args_list], ["a", "d"])
        hunter.rotate_and_find.assert_not_called()
        walk.assert_not_called()

    @mock.patch("src.lw.hunter_treasure.save_diag_frame", return_value=None)
    @mock.patch("src.lw.hunter_treasure.prompt_pink_ratio", return_value=0.0)
    @mock.patch("src.lw.hunter_treasure.prompt_active", return_value=False)
    @mock.patch("src.lw.hunter_treasure.walk_to_boss_treasure", return_value=True)
    def test_prompt_still_grey_after_side_steps_walks_to_the_chest(self, walk, *_):
        hunter = self._grey_prompt_hunter()

        self.assertTrue(hunter.walk_to_boss_treasure())

        self.assertEqual(hunter.send_key.call_count, 4)
        hunter.rotate_and_find.assert_called_once()
        walk.assert_called_once()

    @mock.patch("src.lw.hunter_treasure.find_treasure_marker", return_value=None)
    @mock.patch("src.lw.hunter_treasure.save_diag_frame", return_value="x.png")
    def test_no_prompt_and_no_marker_logs_every_look_and_keeps_the_frames(self, save, _find):
        hunter = self._hunter(interac=None)

        self.assertFalse(hunter.walk_to_boss_treasure())

        logged = self._logged(hunter)
        self.assertIn("转了一圈没找到BOSS宝箱标记", logged)
        self.assertTrue(any("每次看到: 无 | 无" in line for line in logged))
        labels = [c.args[1] for c in save.call_args_list]
        self.assertEqual(labels, ["treasure_not_found_after_fight", "treasure_not_found_at_failure"])

    @mock.patch("src.lw.hunter_treasure.find_treasure_marker", return_value=None)
    @mock.patch("src.lw.hunter_treasure.save_diag_frame", return_value=None)
    def test_search_cut_short_by_a_living_boss_says_so(self, _save, _find):
        hunter = self._hunter(interac=None, boss=True)

        self.assertFalse(hunter.walk_to_boss_treasure())

        self.assertTrue(any("BOSS 等级字还在" in line for line in self._logged(hunter)))


if __name__ == "__main__":
    unittest.main()
