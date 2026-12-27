import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from ok import Box

from src.lw.volleyball_daily import VolleyballDailyMixin
from src.lw.volleyball_weekly import (
    VolleyballWeeklyMixin,
    WeeklyPage,
    WeeklyScreen,
    lw_skip_weekly_pause,
    volleyball_mode,
    weekly_slot,
)
from src.tasks.onetime.VolleyballTask import VolleyballTask


class WeeklyHarness(VolleyballDailyMixin, VolleyballWeeklyMixin):
    CONF_MODE = VolleyballTask.CONF_MODE
    INFO_LEVEL_STATUS = VolleyballTask.INFO_LEVEL_STATUS
    INFO_MATCH_COUNT = VolleyballTask.INFO_MATCH_COUNT
    INFO_WIN_COUNT = VolleyballTask.INFO_WIN_COUNT
    INFO_LOSS_COUNT = VolleyballTask.INFO_LOSS_COUNT
    MODE_EXP = VolleyballTask.MODE_EXP
    click_match_end_button = VolleyballTask.click_match_end_button

    def __init__(self):
        super().__init__()
        self.config = {self.CONF_MODE: self.MODE_WEEKLY}
        self.match_count = self.win_count = self.loss_count = 0
        self._match_result_recorded = False
        self.operate_click = Mock(return_value=True)
        self.find_one = Mock(return_value=None)
        self.info_set = Mock()
        self.reset_match_state = Mock()
        self.get_match_outcome = Mock(return_value=True)
        self.lw_read_match_outcome = self.get_match_outcome
        self.log_info = Mock()
        self.screenshot = Mock()
        self.screen = WeeklyScreen(WeeklyPage.UNKNOWN)
        self.texts = {}
        self.ocr = Mock(side_effect=lambda box, **kwargs: self.texts.get(box.name, []))

    def box_of_screen(self, *roi):
        x, y, x2, y2 = roi
        return Box(x * 1920, y * 1080, to_x=x2 * 1920, to_y=y2 * 1080, name=roi)

    def lw_read_weekly_screen(self):
        return self.screen


class TestVolleyballWeekly(unittest.TestCase):
    def setUp(self):
        self.clock = patch("src.lw.volleyball_weekly.time.monotonic", return_value=0)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.task = WeeklyHarness()
        self.button = Box(870, 950, 160, 30, name="开始比赛")

    def tick(self, screen, now):
        self.task.screen = screen
        self.now.return_value = now
        return VolleyballTask.handle_match_end(self.task)

    def picker(self, slots=("", ""), **kwargs):
        return WeeklyScreen(WeeklyPage.PICKER, slots=slots, grid_valid=True, **kwargs)

    def preparation(self, slots=("", "")):
        return WeeklyScreen(WeeklyPage.PREPARATION, slots=slots, button=self.button)

    def test_a_pause_does_not_count_toward_the_page_timeout(self):
        # Live 2026-11-09 22:22-22:28: the last match frame, a 6 minute pause, then the first
        # turn after resuming raised the 45s page timeout.
        self.task.log_info = Mock()
        self.task.lw_weekly_match_running()  # progress timer at 0
        for now in (0.05, 0.1, 0.15):
            lw_skip_weekly_pause(self.task, now)
        lw_skip_weekly_pause(self.task, 380.15)  # resumed
        self.assertFalse(self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 380.2))
        self.task.log_info.assert_called_once()

        # Without a pause the timeout still stops the task.
        for now in range(381, 430):
            lw_skip_weekly_pause(self.task, float(now))
        with self.assertRaises(RuntimeError):
            self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 430.0)

    def test_selects_main_then_teammate_and_only_starts_after_role_verification(self):
        self.tick(self.preparation(), 0)
        self.tick(self.picker(), 1)
        self.tick(self.picker(("残虹", ""), main_role="主控"), 2)
        # UI slot order differs from selection order; role labels decide the identity.
        self.tick(self.picker(("薄荷", "残虹"), main_role="主控", teammate_role="队友"), 3)
        self.tick(self.preparation(("薄荷", "残虹")), 4)
        boxes = [call.args[0] for call in self.task.operate_click.call_args_list]
        self.assertEqual(boxes, [
            self.task.box_of_screen(*self.task.WEEKLY_SLOT_CLICK_ROIS[0]),
            self.task.box_of_screen(*self.task.WEEKLY_MAIN_ROI),
            self.task.box_of_screen(*self.task.WEEKLY_TEAMMATE_ROI),
            self.task.box_of_screen(*self.task.WEEKLY_DISMISS_ROI),
            self.button,
        ])
        self.assertEqual(self.task.match_count, 0)

    def test_prefilled_lineup_starts_without_opening_the_picker(self):
        # User 2026-11-09: the picker opened on a kept lineup shows no 主控/队友 tags, and the
        # role check stalled there; a kept 薄荷 + 残虹 lineup starts as it is.
        for slots in (("薄荷", "残虹"), ("残虹", "薄荷")):
            with self.subTest(slots=slots):
                self.task.operate_click.reset_mock()
                self.task.lw_reset_weekly_flow()
                self.tick(self.preparation(slots), 0)
                boxes = [call.args[0] for call in self.task.operate_click.call_args_list]
                self.assertEqual(boxes, [self.button])

    def test_result_retries_count_once_and_new_match_can_count_again(self):
        result = WeeklyScreen(WeeklyPage.RESULT, button=Box(100, 890, 180, 40))
        self.tick(result, 0)
        self.tick(result, 0.5)
        self.tick(result, 2)
        self.assertEqual(self.task.match_count, 1)
        self.assertEqual(self.task.win_count, 1)
        self.assertEqual(self.task.operate_click.call_count, 2)
        self.task.lw_weekly_match_running()
        self.task._match_result_recorded = False  # Existing begin_match contract.
        self.task.get_match_outcome.return_value = False
        self.tick(result, 3)
        self.assertEqual(
            (self.task.match_count, self.task.win_count, self.task.loss_count), (2, 1, 1)
        )

    def test_unreadable_result_title_does_not_block_continue_or_guess_outcome(self):
        self.task.get_match_outcome.return_value = None
        self.tick(WeeklyScreen(WeeklyPage.RESULT, button=self.button), 0)
        self.assertEqual(
            (self.task.match_count, self.task.win_count, self.task.loss_count), (1, 0, 0)
        )
        self.task.operate_click.assert_called_once()

    def test_ranking_continue_advances_without_selecting_players_or_counting_a_match(self):
        button = Box(870, 950, 160, 30, name="继续比赛")
        self.tick(WeeklyScreen(WeeklyPage.PROGRESSION, button=button), 0)
        self.tick(WeeklyScreen(WeeklyPage.PROGRESSION, button=button), 0.5)
        self.tick(WeeklyScreen(WeeklyPage.PROGRESSION, button=button), 2)
        self.assertEqual(self.task.operate_click.call_count, 2)
        for call in self.task.operate_click.call_args_list:
            self.assertEqual(call.args[0], button)
        self.task.get_match_outcome.assert_not_called()
        self.assertEqual(
            (self.task.match_count, self.task.win_count, self.task.loss_count), (0, 0, 0)
        )

    def test_result_to_ranking_progression_does_not_count_the_same_match_again(self):
        self.tick(WeeklyScreen(WeeklyPage.RESULT, button=Box(100, 890, 180, 40)), 0)
        self.tick(WeeklyScreen(WeeklyPage.PROGRESSION, button=self.button), 1)
        self.assertEqual((self.task.match_count, self.task.win_count), (1, 1))
        self.assertEqual(self.task.operate_click.call_count, 2)
        self.task.get_match_outcome.assert_called_once()

    def test_ocr_promotion_banner_targets_top_right_close_button(self):
        self.task.texts[self.task.WEEKLY_PROMOTION_ROI] = [
            Box(700, 355, 390, 90, name="晋级冠军赛")
        ]
        screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
        self.assertEqual(screen.page, WeeklyPage.PROMOTION)
        self.assertEqual(screen.button, self.task.box_of_screen(*self.task.WEEKLY_CLOSE_ROI))
        self.assertEqual(screen.slots, (None, None))

    def test_promotion_close_has_bounded_retries_and_no_match_side_effects(self):
        screen = WeeklyScreen(
            WeeklyPage.PROMOTION,
            button=self.task.box_of_screen(*self.task.WEEKLY_CLOSE_ROI),
        )
        self.task._lw_weekly_roles_verified = True
        for now in (0, 0.5, 2, 4):
            self.tick(screen, now)
        self.assertEqual(self.task.operate_click.call_count, 3)
        for call in self.task.operate_click.call_args_list:
            self.assertEqual(call.args[0], screen.button)
        self.task.get_match_outcome.assert_not_called()
        self.assertEqual(
            (self.task.match_count, self.task.win_count, self.task.loss_count), (0, 0, 0)
        )
        self.assertFalse(self.task._lw_weekly_roles_verified)
        with self.assertRaises(RuntimeError):
            self.tick(screen, 6)

    def test_promotion_close_is_not_used_on_unknown_or_ranking_pages(self):
        self.task.texts[self.task.WEEKLY_PROMOTION_ROI] = [
            Box(700, 355, 390, 90, name="冠军赛")
        ]
        self.assertEqual(
            VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.UNKNOWN
        )
        self.prepare_ocr()
        self.assertEqual(
            VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.PREPARATION
        )

    def test_ranking_promotion_and_loading_do_not_double_count_or_repeat_close(self):
        self.tick(WeeklyScreen(WeeklyPage.RESULT, button=self.button), 0)
        self.tick(WeeklyScreen(WeeklyPage.PROGRESSION, button=self.button), 1)
        self.tick(WeeklyScreen(
            WeeklyPage.PROMOTION,
            button=self.task.box_of_screen(*self.task.WEEKLY_CLOSE_ROI),
        ), 2)
        self.assertTrue(self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 3))
        self.assertEqual(self.task.operate_click.call_count, 3)
        self.assertEqual((self.task.match_count, self.task.win_count), (1, 1))
        self.task.get_match_outcome.assert_called_once()

    def test_missing_identity_or_unreadable_slot_never_selects_or_starts(self):
        screens = [
            self.picker(("残虹", "")),
            self.picker(("薄荷", "残虹"), main_role="主控"),
            self.preparation((None, "残虹")),
            WeeklyScreen(WeeklyPage.PICKER, slots=("", ""), grid_valid=False),
        ]
        for index, screen in enumerate(screens):
            with self.subTest(screen=screen):
                self.tick(screen, index)
                self.task.operate_click.assert_not_called()

    def test_wrong_players_or_roles_stop_before_any_input(self):
        screens = [
            self.preparation(("薄荷", "")),
            self.preparation(("残虹", "残虹")),
            self.preparation(("残虹", "其他球员")),
            self.picker(("残虹", "薄荷"), main_role="队友", teammate_role="主控"),
            self.picker(("", ""), unexpected_role=True),
        ]
        for screen in screens:
            with self.subTest(screen=screen), self.assertRaises(RuntimeError):
                self.tick(screen, 0)
            self.task.operate_click.assert_not_called()

    def test_rejected_selection_does_not_advance_to_teammate(self):
        self.task.operate_click.return_value = False
        self.tick(self.picker(), 0)
        self.tick(self.picker(), 0.5)
        self.tick(self.picker(), 2)
        self.assertEqual(self.task.operate_click.call_count, 2)
        for call in self.task.operate_click.call_args_list:
            self.assertEqual(call.args[0], self.task.box_of_screen(*self.task.WEEKLY_MAIN_ROI))
        self.assertFalse(self.task._lw_weekly_roles_verified)

    def test_stuck_continue_selection_and_start_have_bounded_retries(self):
        for screen in (
            WeeklyScreen(WeeklyPage.RESULT, button=self.button),
            WeeklyScreen(WeeklyPage.PROGRESSION, button=self.button),
            self.picker(),
            self.preparation(("薄荷", "残虹")),
        ):
            with self.subTest(page=screen.page):
                self.now.return_value = 0
                self.task.lw_reset_weekly_flow()
                self.task._lw_weekly_roles_verified = True
                self.task.operate_click.reset_mock()
                for now in (0, 2, 4):
                    self.tick(screen, now)
                with self.assertRaises(RuntimeError):
                    self.tick(screen, 6)
                self.assertEqual(self.task.operate_click.call_count, 3)

    def test_loading_is_consumed_without_input_and_unsupported_page_times_out(self):
        self.tick(self.preparation(), 0)
        self.task.operate_click.reset_mock()
        self.assertTrue(self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 2))
        self.task.operate_click.assert_not_called()
        with self.assertRaises(RuntimeError):
            self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 45)

    def test_match_hud_resets_loading_timeout_and_unknown_frame_preserves_match_controller(self):
        self.tick(self.preparation(), 0)
        self.now.return_value = 40
        self.task.lw_weekly_match_running()
        self.assertFalse(self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 60))
        self.assertIsNone(self.task._lw_weekly_action)
        self.assertFalse(self.task._lw_weekly_roles_verified)

    def test_menu_polling_keeps_ocr_throttled_and_cancels_other_input(self):
        class StopLoop(Exception):
            pass

        task = self.task
        task.MATCH_RECOGNITION_INTERVAL = VolleyballTask.MATCH_RECOGNITION_INTERVAL
        task.MATCH_END_CHECK_INTERVAL_SECONDS = VolleyballTask.MATCH_END_CHECK_INTERVAL_SECONDS
        task.should_handle_match_end = VolleyballTask.should_handle_match_end.__get__(task)
        task.handle_match_end = VolleyballTask.handle_match_end.__get__(task)
        task.get_match_state = Mock(return_value=None)
        skip = Mock()
        task.get_task_by_class = Mock(return_value=skip)
        task.handle_service = Mock()
        task.mark_match_state_unknown = Mock()
        task._last_match_end_check_at = -1
        task.reset_match_state.side_effect = lambda: setattr(task, "_last_match_end_check_at", 0)
        task.lw_read_weekly_screen = Mock(return_value=self.preparation())

        def sleep(_):
            self.now.return_value += 0.02
            if self.now.return_value > 0.55:
                raise StopLoop()

        task.sleep = Mock(side_effect=sleep)
        with self.assertRaises(StopLoop):
            VolleyballTask.auto_play(task)
        self.assertEqual(task.lw_read_weekly_screen.call_count, 2)
        task.operate_click.assert_called_once()
        task.handle_service.assert_not_called()
        skip.check_skip.assert_not_called()

    def test_weekly_mode_uses_existing_rally_keys_and_intervals(self):
        task = object.__new__(VolleyballTask)
        task.config = {task.CONF_MODE: task.MODE_WEEKLY, task.CONF_POSITION_ADJUST: False}
        task.get_play_interval = Mock(return_value=0.3)
        task.get_rally_key = Mock(return_value="j")
        task.send_key = Mock(return_value=True)
        task.log_info = Mock()
        self.assertEqual(task.play_once("j", False), ("k", True))
        task.send_key.assert_called_once_with("j", interval=0.3, action_name="volleyball_rally")

    def test_slot_parser_distinguishes_empty_unknown_and_traditional_names(self):
        def text(name):
            return Box(0, 0, 30, 20, name=name)

        self.assertEqual(weekly_slot([text("選擇球員")]), "")
        self.assertEqual(weekly_slot([text("殘 虹")]), "残虹")
        self.assertIsNone(weekly_slot([]))
        self.assertIsNone(weekly_slot([text("残虹"), text("薄荷")]))

    def prepare_ocr(self):
        self.task.texts[self.task.WEEKLY_TITLE_ROI] = [Box(0, 0, 50, 20, name="小组赛排名")]
        self.task.texts[self.task.WEEKLY_START_ROI] = [self.button]
        for roi in self.task.WEEKLY_SLOT_ROIS:
            self.task.texts[roi] = [Box(0, 0, 60, 20, name="选择球员")]

    def test_ocr_requires_preparation_title_and_start_button_before_opening_slots(self):
        self.prepare_ocr()
        self.assertEqual(VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).slots, ("", ""))
        for roi in (self.task.WEEKLY_TITLE_ROI, self.task.WEEKLY_START_ROI):
            removed = self.task.texts.pop(roi)
            self.assertEqual(
                VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.UNKNOWN
            )
            self.task.texts[roi] = removed

    def test_ocr_result_requires_continue_action_and_not_win_title(self):
        self.task.texts[self.task.WEEKLY_ACTIONS_ROI] = [Box(0, 0, 50, 20, name="WIN")]
        self.assertEqual(
            VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.UNKNOWN
        )
        self.task.texts[self.task.WEEKLY_ACTIONS_ROI] = [Box(0, 0, 50, 20, name="繼續比賽")]
        # Traditional result text is handled along with the supplied simplified UI.
        self.assertEqual(
            VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.RESULT
        )

    def test_ocr_central_continue_requires_ranking_title_and_clear_picker(self):
        self.prepare_ocr()
        button = Box(870, 950, 160, 30, name="继续比赛")
        self.task.texts[self.task.WEEKLY_START_ROI] = [button]
        screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
        self.assertEqual(screen.page, WeeklyPage.PROGRESSION)
        self.assertEqual(screen.button, button)
        self.task.texts.pop(self.task.WEEKLY_TITLE_ROI)
        self.assertEqual(
            VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.UNKNOWN
        )
        self.prepare_ocr()
        self.task.texts[self.task.WEEKLY_START_ROI] = [button]
        for name in ("选择参赛球员", "主控", "Lv.20"):
            with self.subTest(overlay=name):
                self.task.texts[self.task.WEEKLY_PICKER_ROI] = [Box(1300, 200, 40, 20, name=name)]
                self.assertEqual(
                    VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.UNKNOWN
                )

    def test_unreadable_picker_header_cannot_expose_start_behind_panel(self):
        self.prepare_ocr()
        self.task.texts[self.task.WEEKLY_PICKER_ROI] = [Box(1300, 350, 40, 20, name="主控")]
        self.assertEqual(
            VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.UNKNOWN
        )

    def test_ocr_checks_role_positions_and_target_level_anchors(self):
        self.prepare_ocr()

        def at(name, x, y):
            return Box(x * 1920, y * 1080, 35, 15, name=name)

        picker = [at("选择参赛球员", 0.565, 0.105)]
        for y in (0.28, 0.435):
            for x in (0.59, 0.68, 0.77):
                picker.append(at("Lv.20", x, y))
        picker.append(at("Lv.19", 0.59, 0.586))
        picker.extend([at("主控", 0.745, 0.326), at("队友", 0.658, 0.18)])
        self.task.texts[self.task.WEEKLY_PICKER_ROI] = picker
        screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
        self.assertEqual((screen.page, screen.main_role, screen.teammate_role), (
            WeeklyPage.PICKER, "主控", "队友"
        ))
        self.assertTrue(screen.grid_valid)
        self.assertFalse(screen.unexpected_role)
        picker.append(at("主控", 0.58, 0.326))
        self.assertTrue(VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).unexpected_role)
        picker.pop(1)  # An unrecognized/missing player layout cannot use coordinate selection.
        self.assertFalse(VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).grid_valid)


    def test_championship_actions_require_header_and_button(self):
        header = self.task.WEEKLY_CHAMPIONSHIP_ROI
        actions = self.task.WEEKLY_CHAMPIONSHIP_ACTION_ROI
        for name in ("开始比赛", "继续比赛"):
            with self.subTest(action=name):
                self.task.texts[header] = [Box(120, 80, 160, 40, name="冠军赛1/3")]
                button = Box(870, 985, 160, 30, name=name)
                self.task.texts[actions] = [button]
                screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
                self.assertEqual(screen.page, WeeklyPage.CHAMPIONSHIP)
                self.assertEqual(screen.button, button)
                self.task.texts.pop(header)
                self.assertEqual(
                    VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.UNKNOWN
                )
        self.task.texts[header] = [Box(120, 80, 160, 40, name="冠军赛")]
        self.task.texts.pop(actions)
        self.assertEqual(
            VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.UNKNOWN
        )

    def test_championship_bracket_opens_round_without_counting_a_match(self):
        for name in ("开始比赛", "继续比赛"):
            with self.subTest(action=name):
                self.now.return_value = 0
                self.task.lw_reset_weekly_flow()
                self.task.operate_click.reset_mock()
                button = Box(870, 985, 160, 30, name=name)
                screen = WeeklyScreen(WeeklyPage.CHAMPIONSHIP, button=button)
                for now in (0, 0.5, 2, 4):
                    self.tick(screen, now)
                self.assertEqual(self.task.operate_click.call_count, 3)
                for call in self.task.operate_click.call_args_list:
                    self.assertEqual(call.args[0], button)
                self.task.get_match_outcome.assert_not_called()
                self.assertEqual(self.task.match_count, 0)
                with self.assertRaises(RuntimeError):
                    self.tick(screen, 6)


    def test_knockout_rounds_use_player_selection_before_starting(self):
        for title in ("四分之一决赛", "半决赛", "决赛", "总决赛", "四分之一決賽", "總決賽"):
            with self.subTest(round=title):
                self.now.return_value = 0
                self.task.lw_reset_weekly_flow()
                self.task.operate_click.reset_mock()
                self.prepare_ocr()
                self.task.texts[self.task.WEEKLY_TITLE_ROI] = [
                    Box(840, 135, 230, 35, name=title)
                ]
                self.task.texts[self.task.WEEKLY_CHAMPIONSHIP_ROI] = [
                    Box(120, 80, 160, 40, name="冠军赛1/3")
                ]
                screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
                self.assertEqual((screen.page, screen.slots), (WeeklyPage.PREPARATION, ("", "")))
                self.tick(screen, 0)
                self.assertEqual(
                    self.task.operate_click.call_args.args[0],
                    self.task.box_of_screen(*self.task.WEEKLY_SLOT_CLICK_ROIS[0]),
                )
                self.tick(self.picker(), 1)
                self.tick(self.picker(("残虹", ""), main_role="主控"), 2)
                self.tick(self.picker(
                    ("薄荷", "残虹"), main_role="主控", teammate_role="队友"
                ), 3)
                self.tick(self.preparation(("薄荷", "残虹")), 4)
                clicks = [call.args[0] for call in self.task.operate_click.call_args_list]
                self.assertEqual(clicks[1:3], [
                    self.task.box_of_screen(*self.task.WEEKLY_MAIN_ROI),
                    self.task.box_of_screen(*self.task.WEEKLY_TEAMMATE_ROI),
                ])
                self.assertEqual(clicks[-1], self.button)
                self.assertEqual(self.task.match_count, 0)

    def test_grand_final_starts_a_prefilled_lineup_directly(self):
        self.prepare_ocr()
        self.task.texts[self.task.WEEKLY_TITLE_ROI] = [
            Box(900, 135, 120, 35, name="总决赛")
        ]
        self.task.texts[self.task.WEEKLY_CHAMPIONSHIP_ROI] = [
            Box(120, 80, 160, 40, name="冠军赛3/3")
        ]
        for roi, name in zip(self.task.WEEKLY_SLOT_ROIS, ("薄荷", "残虹")):
            self.task.texts[roi] = [Box(0, 0, 60, 20, name=name)]

        screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
        self.assertEqual((screen.page, screen.slots), (
            WeeklyPage.PREPARATION, ("薄荷", "残虹")
        ))
        self.tick(screen, 0)
        self.assertEqual(
            [call.args[0] for call in self.task.operate_click.call_args_list], [self.button]
        )
        self.task.get_match_outcome.assert_not_called()
        self.assertEqual(self.task.match_count, 0)

    def test_unreadable_round_title_cannot_bypass_empty_slots_to_start(self):
        self.prepare_ocr()
        self.task.texts.pop(self.task.WEEKLY_TITLE_ROI)
        self.task.texts[self.task.WEEKLY_CHAMPIONSHIP_ROI] = [
            Box(120, 80, 160, 40, name="冠军赛1/3")
        ]
        self.task.texts[self.task.WEEKLY_CHAMPIONSHIP_ACTION_ROI] = [self.button]
        screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
        self.assertEqual(screen.page, WeeklyPage.UNKNOWN)
        self.tick(screen, 0)
        self.task.operate_click.assert_not_called()

    def test_intro_uses_real_skip_icon_and_does_not_count_or_select_players(self):
        skip = Box(2454, 71, 42, 28)
        self.task.find_one.return_value = skip
        screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
        self.assertEqual((screen.page, screen.button), (WeeklyPage.INTRO, skip))
        self.task.ocr.assert_not_called()
        self.tick(screen, 0)
        self.task.operate_click.assert_called_once_with(skip, after_sleep=0.2)
        self.task.get_match_outcome.assert_not_called()
        self.assertEqual(self.task.match_count, 0)

    def test_champion_badge_alone_is_not_final_completion(self):
        self.task.texts[self.task.WEEKLY_REWARD_ROI] = [
            Box(700, 500, 160, 30, name="获得冠军")
        ]
        self.assertEqual(
            VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.UNKNOWN
        )

    def test_final_reward_page_is_tapped_without_counting_or_finishing(self):
        for title in ("获得冠军", "獲得冠軍"):
            with self.subTest(title=title):
                self.task.lw_reset_weekly_flow()
                self.task.operate_click.reset_mock()
                self.task.texts[self.task.WEEKLY_REWARD_ROI] = [
                    Box(700, 500, 160, 30, name=title),
                    Box(700, 700, 200, 30, name="世界積分: +120 周賽獎勵"),
                ]
                screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
                self.assertEqual(screen.page, WeeklyPage.COMPLETE)
                self.task.match_count = 9
                self.assertTrue(self.tick(screen, 0))
                self.task.operate_click.assert_called_once_with(
                    self.task.box_of_screen(*self.task.WEEKLY_TAP_ROI), after_sleep=0.2
                )
                self.assertFalse(self.task.lw_weekly_complete())
                self.assertEqual(self.task.match_count, 9)

    def test_elimination_reward_page_is_final_but_not_champion(self):
        # User 2026-11-10: entering the court after a lost semifinal shows this page.
        for title in ("止步四强", "止步八强", "亚军"):
            with self.subTest(title=title):
                self.task.texts[self.task.WEEKLY_REWARD_ROI] = [
                    Box(970, 460, 430, 130, name=title),
                    Box(640, 690, 200, 50, name="方斯奖励:"),
                    Box(640, 840, 200, 50, name="世界积分:"),
                    Box(1060, 800, 200, 60, name="周赛奖励:"),
                ]
                screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
                self.assertEqual(screen.page, WeeklyPage.COMPLETE)
                self.assertFalse(screen.champion)
                self.assertEqual(
                    screen.button, self.task.box_of_screen(*self.task.WEEKLY_CLOSE_ROI)
                )
        # Only one label read (e.g. the title and points) is not enough.
        self.task.texts[self.task.WEEKLY_REWARD_ROI] = [
            Box(970, 460, 430, 130, name="止步四强"), Box(640, 840, 200, 50, name="世界积分:")
        ]
        self.assertEqual(
            VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.UNKNOWN
        )

    def test_elimination_page_then_open_world_finishes_the_event(self):
        self.task.is_in_team = Mock(return_value=None)
        page = WeeklyScreen(WeeklyPage.COMPLETE, button=self.button)
        self.assertTrue(self.tick(page, 0))
        self.task.operate_click.assert_called_once()
        self.task.info_set.assert_any_call(self.task.INFO_LEVEL_STATUS, "周赛: 已淘汰, 点击继续")
        self.assertFalse(self.task._lw_weekly_champion)
        self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 1)
        self.assertFalse(self.task.lw_weekly_complete())
        self.task.is_in_team.return_value = Box(0, 0, 10, 10)
        self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 2)
        self.assertTrue(self.task.lw_weekly_complete())
        self.task.info_set.assert_any_call(self.task.INFO_WEEKLY_RESULT, "未夺冠")

    def test_ocr_leave_needs_no_continue_button(self):
        leave = Box(150, 1000, 70, 40, name="離開")
        self.task.texts[self.task.WEEKLY_ACTIONS_ROI] = [leave]
        screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
        self.assertEqual((screen.page, screen.button), (WeeklyPage.LEAVE, leave))
        self.task.texts[self.task.WEEKLY_ACTIONS_ROI] = [leave, self.button.copy(name="继续比赛")]
        self.assertEqual(
            VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.RESULT
        )

    def test_champion_leaves_at_once_and_finishes_in_open_world(self):
        leave = Box(150, 1000, 70, 40, name="离开")
        self.task.is_in_team = Mock(return_value=None)
        self.tick(WeeklyScreen(WeeklyPage.COMPLETE, button=self.button, champion=True), 0)
        self.task.operate_click.reset_mock()
        self.tick(WeeklyScreen(WeeklyPage.LEAVE, button=leave), 1)
        self.task.operate_click.assert_called_once_with(leave, after_sleep=0.5)
        self.assertEqual(self.task.match_count, 1)
        # Loading frames keep waiting without input until the open world appears.
        self.assertTrue(self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 10))
        self.assertFalse(self.task.lw_weekly_complete())
        self.task.is_in_team.return_value = Box(0, 0, 10, 10)
        self.assertTrue(self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 12))
        self.assertTrue(self.task.lw_weekly_complete())
        self.assertEqual(self.task.operate_click.call_count, 1)
        self.assertEqual(self.task.match_count, 1)
        # 12-22: the status row moved on within 4s; the outcome keeps its own row.
        self.task.info_set.assert_any_call(self.task.INFO_WEEKLY_RESULT, "获得冠军")
        self.task.info_set.assert_any_call(
            self.task.INFO_LEVEL_STATUS, "周赛: 已离开, 完成(获得冠军)"
        )

    def test_champion_page_reopened_after_the_title_is_closed_with_its_x(self):
        # User 2026-11-24: started again after this week's title, the court opened the
        # champion page directly; nine centre taps in 45s did nothing until the timeout.
        self.task.is_in_team = Mock(return_value=None)
        champion = WeeklyScreen(WeeklyPage.COMPLETE, button=self.button, champion=True)
        for now in (0, 5, 10):
            self.tick(champion, now)
        clicks = [call.args[0] for call in self.task.operate_click.call_args_list]
        self.assertEqual(clicks[:2], [self.button, self.button])
        self.assertEqual(clicks[2], self.task.box_of_screen(*self.task.WEEKLY_CLOSE_ROI))
        self.task.info_set.assert_any_call(
            self.task.INFO_LEVEL_STATUS, "周赛: 本周已获得冠军, 关闭结算页"
        )
        # Closed: the open world finishes the event without another match.
        self.task.is_in_team.return_value = Box(0, 0, 10, 10)
        self.assertTrue(self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 12))
        self.assertTrue(self.task.lw_weekly_complete())

    def test_event_ending_on_a_won_knockout_match_is_champion_when_ocr_misses_the_title(self):
        # User 2026-11-17: the championship was won but the page was taken as eliminated.
        leave = WeeklyScreen(WeeklyPage.LEAVE, button=Box(150, 1000, 70, 40, name="离开"))
        self.tick(WeeklyScreen(WeeklyPage.CHAMPIONSHIP, button=self.button.copy(name="开始比赛")), 0)
        self.task.lw_weekly_match_running()
        self.tick(WeeklyScreen(WeeklyPage.COMPLETE, button=self.button), 10)
        self.tick(leave, 11)
        self.tick(leave, 12.1)
        self.task.info_set.assert_any_call(self.task.INFO_LEVEL_STATUS, "周赛: 已获得冠军, 离开")
        self.assertTrue(self.task._lw_weekly_champion)
        self.assertEqual((self.task.match_count, self.task.win_count), (1, 1))

    def test_event_ending_on_a_won_group_match_is_not_champion(self):
        leave = WeeklyScreen(WeeklyPage.LEAVE, button=Box(150, 1000, 70, 40, name="离开"))
        self.task.lw_weekly_match_running()
        self.tick(WeeklyScreen(WeeklyPage.COMPLETE, button=self.button), 10)
        self.tick(leave, 11)
        self.tick(leave, 12.1)
        self.task.info_set.assert_any_call(self.task.INFO_LEVEL_STATUS, "周赛: 已结束, 离开")
        self.assertFalse(self.task._lw_weekly_champion)

    def test_reward_page_logs_its_text_and_keeps_a_screenshot_once(self):
        self.task.texts[self.task.WEEKLY_REWARD_ROI] = [
            Box(640, 690, 200, 50, name="方斯奖励:"), Box(640, 840, 200, 50, name="世界积分:")
        ]
        screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
        self.assertEqual(screen.page, WeeklyPage.COMPLETE)
        self.task.screenshot.assert_called_once_with("weekly_complete")
        self.assertIn("周赛结算页 OCR", self.task.log_info.call_args.args[0])
        self.task._lw_weekly_settled = True
        VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
        self.task.screenshot.assert_called_once()

    def test_elimination_leave_must_persist_before_clicking(self):
        leave = WeeklyScreen(WeeklyPage.LEAVE, button=Box(150, 1000, 70, 40, name="离开"))
        self.task.get_match_outcome.return_value = False
        self.tick(leave, 0)
        self.tick(leave, 0.9)
        self.task.operate_click.assert_not_called()
        # Another page in between restarts the confirmation.
        self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 1.0)
        self.tick(leave, 1.1)
        self.tick(leave, 2.0)
        self.task.operate_click.assert_not_called()
        self.tick(leave, 2.1)
        self.task.operate_click.assert_called_once()
        self.assertEqual((self.task.match_count, self.task.loss_count), (1, 1))
        self.task.info_set.assert_any_call(self.task.INFO_LEVEL_STATUS, "周赛: 已结束, 离开")

    def test_finished_weekly_hands_over_to_exp_or_stops_by_option(self):
        self.task.lw_enter_exp = Mock()
        self.task.config[self.task.CONF_WEEKLY_THEN_EXP] = False
        self.assertFalse(self.task.lw_weekly_continue_exp())
        self.task.lw_enter_exp.assert_not_called()
        self.assertEqual(volleyball_mode(self.task), self.task.MODE_WEEKLY)
        self.task._lw_weekly_completed = True
        self.task.config[self.task.CONF_WEEKLY_THEN_EXP] = True
        self.assertTrue(self.task.lw_weekly_continue_exp())
        self.task.lw_enter_exp.assert_called_once()
        self.assertEqual(volleyball_mode(self.task), self.task.MODE_EXP)
        self.assertFalse(self.task.lw_weekly_complete())
        self.assertEqual(self.task.config[self.task.CONF_MODE], self.task.MODE_WEEKLY)

    def test_auto_play_returns_after_weekly_when_exp_handover_is_off(self):
        self.task.config[self.task.CONF_WEEKLY_THEN_EXP] = False
        self.task._lw_weekly_completed = True
        self.task.get_task_by_class = Mock(return_value=Mock())
        self.task.get_match_state = Mock(return_value=None)
        self.task.should_handle_match_end = Mock(return_value=True)
        self.task.handle_match_end = Mock(return_value=True)
        self.task.sleep = Mock()
        VolleyballTask.auto_play(self.task)
        self.task.handle_match_end.assert_called_once()
        self.task.sleep.assert_not_called()

    def test_map_icon_found_at_scaled_resolution_and_absent_on_blank_map(self):
        template = cv2.imread(VolleyballWeeklyMixin.WEEKLY_MAP_ICON_PATH)
        self.task.frame = np.full((1440, 2560, 3), 30, dtype=np.uint8)
        self.assertIsNone(self.task.lw_find_weekly_map_icon())
        icon = cv2.resize(template, (26, 26))
        self.task.frame[640:666, 950:976] = icon
        found = self.task.lw_find_weekly_map_icon()
        self.assertIsNotNone(found)
        self.assertEqual((found.x, found.y, found.width, found.height), (950, 640, 26, 26))

    def test_entry_requires_start_text_next_to_interaction_icon(self):
        self.task.width_of_screen = lambda ratio: ratio * 1920
        self.task.find_interac = Mock(return_value=[])
        self.assertFalse(self.task.lw_find_weekly_entry())
        self.task.find_interac.return_value = [Box(1150, 565, 47, 49)]  # RU returns a list
        self.task.ocr = Mock(return_value=[Box(1210, 570, 100, 30, name="对话")])
        self.assertFalse(self.task.lw_find_weekly_entry())
        self.task.ocr.return_value = [Box(1210, 570, 100, 30, name="开始比赛")]
        self.assertTrue(self.task.lw_find_weekly_entry())

    def test_entry_is_skipped_outside_open_world(self):
        self.task.is_in_team = Mock(return_value=None)
        self.task.get_task_by_class = Mock()
        self.assertFalse(self.task.lw_enter_weekly())
        self.task.get_task_by_class.assert_not_called()

    def test_unknown_page_after_start_is_tapped_slowly_until_page_timeout(self):
        self.task._lw_weekly_roles_verified = True
        self.tick(self.preparation(("薄荷", "残虹")), 0)
        self.task.operate_click.reset_mock()
        self.task.info_set.reset_mock()
        tap = self.task.box_of_screen(*self.task.WEEKLY_TAP_ROI)
        for now in (1, 2.9):
            self.assertTrue(self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), now))
        self.task.operate_click.assert_not_called()
        self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 3)
        self.task.operate_click.assert_called_once_with(tap, after_sleep=0.2)
        self.task.info_set.assert_called_once_with(
            self.task.INFO_LEVEL_STATUS, "周赛: 点击屏幕继续"
        )
        # Loading frames between taps must not count as failed attempts.
        for now in (5, 8, 10, 13, 18, 23):
            self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), now)
        self.assertEqual(self.task.operate_click.call_count, 5)
        self.assertEqual(self.task.info_set.call_count, 5)
        with self.assertRaises(RuntimeError):
            self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 48)

    def test_unknown_page_after_skip_intro_is_tapped_and_match_hud_stops_tapping(self):
        skip = Box(2454, 71, 42, 28)
        self.tick(WeeklyScreen(WeeklyPage.INTRO, button=skip), 0)
        self.task.operate_click.reset_mock()
        self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 3)
        self.task.operate_click.assert_called_once_with(
            self.task.box_of_screen(*self.task.WEEKLY_TAP_ROI), after_sleep=0.2
        )
        self.task.lw_weekly_match_running()
        self.assertFalse(self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 20))
        self.assertEqual(self.task.operate_click.call_count, 1)

    def test_unknown_page_is_not_tapped_without_start_or_after_other_actions(self):
        for now in (3, 10):
            self.assertTrue(self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), now))
        self.task.operate_click.assert_not_called()
        for screen in (
            WeeklyScreen(WeeklyPage.RESULT, button=self.button),
            WeeklyScreen(WeeklyPage.PROGRESSION, button=self.button),
            WeeklyScreen(WeeklyPage.PROMOTION, button=self.button),
            self.preparation(),
        ):
            with self.subTest(page=screen.page):
                self.task.lw_reset_weekly_flow()
                self.tick(screen, 20)
                self.task.operate_click.reset_mock()
                self.tick(WeeklyScreen(WeeklyPage.UNKNOWN), 30)
                self.task.operate_click.assert_not_called()

    def test_ocr_schedule_overview_is_recognized_without_round_title(self):
        self.task.texts[self.task.WEEKLY_SCHEDULE_ROI] = [Box(0, 0, 80, 30, name="賽程進度")]
        screen = VolleyballWeeklyMixin.lw_read_weekly_screen(self.task)
        self.assertEqual(screen.page, WeeklyPage.SCHEDULE)
        self.assertEqual(screen.button, self.task.box_of_screen(*self.task.WEEKLY_TAP_ROI))
        self.task.texts[self.task.WEEKLY_TITLE_ROI] = [Box(0, 0, 50, 20, name="小组赛排名")]
        self.assertNotEqual(
            VolleyballWeeklyMixin.lw_read_weekly_screen(self.task).page, WeeklyPage.SCHEDULE
        )

    def test_schedule_overview_after_entry_is_tapped_slowly_without_attempt_limit(self):
        # Entry from the open world resets the flow, so the generic unknown-page tap is off.
        self.task.lw_reset_weekly_flow()
        tap = self.task.box_of_screen(*self.task.WEEKLY_TAP_ROI)
        schedule = WeeklyScreen(WeeklyPage.SCHEDULE, button=tap)
        self.assertTrue(self.tick(schedule, 0))
        self.task.operate_click.assert_called_once_with(tap, after_sleep=0.2)
        self.task.info_set.assert_called_with(self.task.INFO_LEVEL_STATUS, "周赛: 关闭赛程进度")
        for now in (1, 4.9):
            self.tick(schedule, now)
        self.assertEqual(self.task.operate_click.call_count, 1)
        for now in (5, 10, 15, 20):
            self.tick(schedule, now)
        self.assertEqual(self.task.operate_click.call_count, 5)
        self.task.reset_match_state.assert_called()


if __name__ == "__main__":
    unittest.main()
