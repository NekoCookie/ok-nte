import unittest
from types import SimpleNamespace

import numpy as np
from ok import Box

from src.Labels import Labels
from src.tasks.daily.GiftTask import GiftTask


class TestGiftTask(unittest.TestCase):
    def test_ui_commands_prepare_the_task_mode_and_capture_state(self):
        task = object.__new__(GiftTask)
        task.capture_frame = object()
        task.capture_name = "stale"
        task.capture_blocked_slots = (1,)
        task.capture_error = "stale"

        GiftTask.capture_profile(task, "profile-1")

        self.assertEqual(task.mode, GiftTask.MODE_CAPTURE)
        self.assertEqual(task.capture_profile_id, "profile-1")
        self.assertIsNone(task.capture_frame)
        self.assertEqual(task.capture_name, "")
        self.assertEqual(task.capture_blocked_slots, ())
        self.assertEqual(task.capture_error, "")

        GiftTask.run_gift_mode(task)

        self.assertEqual(task.mode, GiftTask.MODE_RUN)

    def test_layout_boxes_are_derived_from_full_frame_size(self):
        task = object.__new__(GiftTask)
        task._executor = SimpleNamespace(frame=np.zeros((100, 200, 3), dtype=np.uint8))
        frame = np.zeros((200, 400, 3), dtype=np.uint8)
        resized = GiftTask.resize_captured_frame(task, frame)
        task.box_of_screen = lambda x, y, to_x, to_y, name: Box(
            round(x * 200),
            round(y * 100),
            round((to_x - x) * 200),
            round((to_y - y) * 100),
            name=name,
        )
        name_box = GiftTask.get_name_box(task)
        gift_boxes = GiftTask.get_gift_boxes(task)
        self.assertGreater(name_box.width, 0)
        self.assertGreater(name_box.height, 0)
        self.assertEqual(resized.shape[:2], task._executor.frame.shape[:2])
        self.assertEqual(len(gift_boxes), 10)
        self.assertEqual(gift_boxes[0].name, "gift_slot_0")
        self.assertGreater(gift_boxes[-1].x, gift_boxes[0].x)
        self.assertEqual(
            gift_boxes[0].crop_frame(frame).shape[:2],
            (gift_boxes[0].height, gift_boxes[0].width),
        )
        task.get_gift_boxes = lambda: gift_boxes
        badge_boxes = GiftTask.get_unlimit_gift_boxes(task)
        self.assertEqual(len(badge_boxes), 10)
        self.assertLess(badge_boxes[0].x, gift_boxes[0].x)
        self.assertLess(badge_boxes[0].y, gift_boxes[0].y)
        self.assertEqual(
            GiftTask.get_unlimit_gift_box(task, gift_boxes[0]).name, "gift_slot_0_unlimit_badge"
        )

    def test_character_match_delegates_template_matching_to_find_one(self):
        task = object.__new__(GiftTask)
        frame = np.full((100, 200, 3), 100, dtype=np.uint8)
        task.manager = SimpleNamespace(load_frame=lambda _profile: frame)
        task._executor = SimpleNamespace(frame=frame)
        task.get_name_box = lambda: Box(0, 0, 45, 7, name="gift_character_name")
        task._report = lambda _message: None
        calls = []
        task.find_one = lambda *args, **kwargs: calls.append((args, kwargs)) or Box(0, 0, 1, 1)

        profile_id = GiftTask._match_current_profile(
            task, {"profile": {"display_name": "角色", "frame_id": "frame"}}
        )

        self.assertEqual(profile_id, "profile")
        self.assertEqual(len(calls), 1)
        ((call_args, call_kwargs),) = calls
        self.assertEqual(call_args, ("gift_name_profile",))
        self.assertEqual(call_kwargs["box"].name, "gift_character_name")
        self.assertEqual(
            call_kwargs["template"].shape[:2],
            task.get_name_box().crop_frame(frame).shape[:2],
        )

    def test_give_profile_respects_target_and_global_limit(self):
        task = object.__new__(GiftTask)
        task._report = lambda _message: None
        task.sleep = lambda _seconds: None
        task.screenshot = lambda _name: None
        task.ocr = lambda *_args, **_kwargs: False
        remaining = [3]
        task._read_character_gift_remaining = lambda: remaining[0]
        task._find_gift_box = lambda _profile: object()
        attempts = []
        task._give_once = lambda _box, previous: (
            attempts.append(previous) or (remaining.__setitem__(0, remaining[0] - 1) or True)
        )
        profile = {"display_name": "角色", "target_count": 3, "selected_slots": [0]}
        summary = {"success": 0, "skipped": [], "failed": []}

        GiftTask._give_profile(task, "profile", profile, summary)
        self.assertEqual(summary["success"], 3)
        self.assertEqual(attempts, [3, 2, 1])
        self.assertEqual(summary["processed_profiles"], {"profile"})

        attempts.clear()
        capped = {"success": GiftTask.MAX_TOTAL_GIFTS, "skipped": [], "failed": []}
        GiftTask._give_profile(task, "profile", profile, capped)
        self.assertEqual(attempts, [])

    def test_missing_gifts_fail_after_giving_to_remaining_characters(self):
        task = object.__new__(GiftTask)
        profiles = {name: {"display_name": name, "target_count": 1} for name in "甲乙丙"}
        task.manager = SimpleNamespace(get_enabled_profiles=lambda: profiles)
        task.ensure_main = lambda: None
        task._enter_gift_page_from_main = lambda: None
        task._scroll_sidebar_to_top = lambda: None
        task.operate_click = lambda *_args: None
        task.sleep = lambda _seconds: None
        task._report = lambda _message: None
        task.screenshot = lambda _name: None
        task._match_current_profile = lambda remaining: next(iter(remaining))
        task._read_character_gift_remaining = lambda: 3
        task.ocr = lambda *_args, **_kwargs: []
        gift = object()
        task._find_gift_box = lambda profile: gift if profile["display_name"] == "丙" else None
        sent = []
        task._give_once = lambda box, _previous: sent.append(box) or True
        task.info = {}
        task.info_set = task.info.__setitem__

        for chinese, message in (
            (True, "首屏没有已配置礼物"),
            (False, "No gift on page 1"),
        ):
            with self.subTest(chinese=chinese):
                sent.clear()
                task.is_chinese = lambda: chinese
                self.assertIs(task.do_run(), False)
                self.assertEqual(sent, [gift])
                reason = task.info[task.INFO_DAILY_FAILURE_REASON]
                self.assertEqual(reason, f"甲: {message}\n乙: {message}")

    def test_give_profile_does_not_count_unchanged_counter(self):
        task = object.__new__(GiftTask)
        task._report = lambda _message: None
        task.screenshot = lambda _name: None
        task.ocr = lambda *_args, **_kwargs: False
        task._read_character_gift_remaining = lambda: 3
        task._find_gift_box = lambda _profile: object()
        # [lw] Fixtures for the LW resend-on-missed-click retry.
        task.find_one = lambda *_args, **_kwargs: None
        task.get_unlimit_gift_box = lambda box: box
        task.log_info = lambda _message: None
        attempts = []
        task._give_once = lambda _box, _previous: attempts.append(1) and False
        summary = {"success": 0, "skipped": [], "failed": []}

        GiftTask._give_profile(
            task,
            "profile",
            {"display_name": "角色", "target_count": 1, "selected_slots": [0]},
            summary,
        )
        self.assertEqual(summary["success"], 0)
        self.assertEqual(len(summary["failed"]), 1)
        self.assertEqual(len(attempts), 3)  # first try plus two retries

    def _retry_task(self, give_results, counters):
        task = object.__new__(GiftTask)
        task.find_one = lambda *_args, **_kwargs: None
        task.get_unlimit_gift_box = lambda box: box
        task.log_info = lambda _message: None
        results, reads = list(give_results), list(counters)
        task.gives = []
        task._give_once = lambda box, previous: task.gives.append(previous) or results.pop(0)
        task._read_character_gift_remaining = lambda: reads.pop(0)
        return task

    def test_gift_not_taken_by_the_game_is_sent_again(self):
        # 2026-11-25: 哈尼娅's second gift never went out and the last two were given up.
        task = self._retry_task(give_results=[False, True], counters=[2])

        self.assertTrue(GiftTask.lw_give_with_retry(task, "slot", 2))
        self.assertEqual(task.gives, [2, 2])

    def test_late_counter_counts_as_sent_without_clicking_again(self):
        task = self._retry_task(give_results=[False], counters=[1])

        self.assertTrue(GiftTask.lw_give_with_retry(task, "slot", 2))
        self.assertEqual(task.gives, [2])

    def test_unlimited_gift_is_not_retried(self):
        task = self._retry_task(give_results=[False], counters=[2])
        task.find_one = lambda label, box: label == Labels.unlimit_gift

        self.assertFalse(GiftTask.lw_give_with_retry(task, "slot", 2))
        self.assertEqual(task.gives, [2])

    def test_unvisited_profiles_fail_unless_total_cap_was_reached(self):
        profiles = {"a": {"display_name": "甲"}}
        for success, key in ((0, "failed"), (GiftTask.MAX_TOTAL_GIFTS, "skipped")):
            task = object.__new__(GiftTask)
            task.manager = SimpleNamespace(get_enabled_profiles=lambda: dict(profiles))
            task._report = lambda _message: None
            task.ensure_main = lambda: None
            task._enter_gift_page_from_main = lambda: None
            task._scan_character_list = lambda _profiles, summary, s=success: summary.update(
                success=s
            )

            summary = GiftTask.run_gifts(task)

            self.assertEqual(len(summary[key]), 1, key)

    def test_give_once_does_not_click_an_unlimited_gift(self):
        task = object.__new__(GiftTask)
        gift_box = SimpleNamespace(name="gift_slot_0")
        task.get_unlimit_gift_box = lambda box: box
        task.find_one = lambda label, box: label == Labels.unlimit_gift and box is gift_box
        task.log_warning = lambda _message: None
        task.operate_click = lambda *_args: self.fail("must not click an unlimited gift")

        self.assertFalse(GiftTask._give_once(task, gift_box, previous_count=3))

    def test_give_profile_does_not_click_when_character_already_reached_target(self):
        task = object.__new__(GiftTask)
        task._report = lambda _message: None
        task.screenshot = lambda _name: None
        task._read_character_gift_remaining = lambda: 1
        task._find_gift_box = lambda _profile: self.fail(
            "must not search gifts at the configured target"
        )
        task._give_once = lambda _box, _previous: self.fail(
            "must not click at the configured target"
        )
        summary = {"success": 0, "skipped": [], "failed": []}

        GiftTask._give_profile(
            task,
            "profile",
            {"display_name": "角色", "target_count": 1, "selected_slots": [0]},
            summary,
        )

        self.assertEqual(summary["success"], 0)
        self.assertEqual(summary["skipped"], ["角色: 已达赠送目标 2/1"])

    def test_sidebar_scan_rechecks_only_fifth_slot_after_small_scrolls(self):
        task = object.__new__(GiftTask)
        task.MAX_SIDEBAR_PAGES = 1
        task._scroll_sidebar_to_top = lambda: None
        task.sleep = lambda _seconds: None
        clicked_slots = []
        task.operate_click = lambda _x, y, interval=None: clicked_slots.append(y)
        task._match_current_profile = lambda _profiles: None
        task._give_profile = lambda _profile_id, _profile, _summary: None
        task._executor = SimpleNamespace(frame=np.zeros((1, 1, 3), dtype=np.uint8))
        task._sidebar_box = lambda: Box(0, 0, 1, 1)

        scroll_count = [0]
        task.scroll_and_is_end = lambda *_args, **_kwargs: (
            scroll_count.__setitem__(0, scroll_count[0] + 1) or False
        )

        GiftTask._scan_character_list(
            task,
            {"unmatched": {"display_name": "未匹配"}},
            {"success": 0, "skipped": [], "failed": []},
        )

        expected_clicked_slots = list(GiftTask.CHARACTER_SLOT_YS)
        expected_clicked_slots.extend(
            [GiftTask.CHARACTER_SLOT_YS[-1]] * GiftTask.SIDEBAR_SCROLLS_PER_CHARACTER
        )
        self.assertEqual(clicked_slots, expected_clicked_slots)


class TestPhoneMenuEntry(unittest.TestCase):
    def make_task(self, texts):
        from unittest.mock import Mock

        from src.lw.nte_task_ext import NTETaskExtMixin

        class MenuTask(NTETaskExtMixin):
            width, height = 2000, 1125

        task = MenuTask()
        task.box_of_screen = lambda *args: args
        task.ocr = Mock(return_value=texts)
        task.operate_click = Mock()
        return task

    def test_bond_entry_is_clicked_by_caption_not_fixed_slot(self):
        caption = SimpleNamespace(name="羁遇", x=1473, y=850, width=48, height=30)
        task = self.make_task([caption])

        self.assertTrue(task.lw_click_phone_menu("羁遇"))
        x, y = task.operate_click.call_args.args
        self.assertAlmostEqual(x, 0.7485, places=3)
        self.assertAlmostEqual(y, 0.7689 - 0.062, places=3)

    def test_missing_caption_does_not_click_stale_coordinate(self):
        task = self.make_task([])
        self.assertFalse(task.lw_click_phone_menu("羁遇"))
        task.operate_click.assert_not_called()


class TestGiftFailureDoesNotStopDaily(unittest.TestCase):
    def test_missing_bond_panel_is_an_ordinary_failure_not_a_user_stop(self):
        from unittest.mock import Mock

        from ok import CannotFindException, TaskDisabledException

        task = object.__new__(GiftTask)
        task.retry_on_action = Mock(return_value=None)
        task.log_error = Mock()
        with self.assertRaises(CannotFindException) as caught:
            task._enter_gift_page_from_main()
        self.assertNotIsInstance(caught.exception, TaskDisabledException)

    def test_no_enabled_profile_is_an_ordinary_failure_not_a_user_stop(self):
        from ok import TaskDisabledException

        task = object.__new__(GiftTask)
        task.manager = SimpleNamespace(get_enabled_profiles=lambda: {})
        with self.assertRaises(Exception) as caught:
            task.run_gifts()
        self.assertNotIsInstance(caught.exception, TaskDisabledException)
