import time
import unittest
from unittest import mock

import cv2
import numpy as np
from ok import Box

from src.Labels import Labels
from src.lw.fish_catch_ext import FishCatchingTaskMixin
from src.tasks.FishCatchingTask import FishCatchingTask
from src.utils import game_filters as gf


class TestFishCatchingVision(unittest.TestCase):
    def test_default_rounds_allow_infinite_mode(self):
        self.assertEqual(FishCatchingTask.DEFAULT_ROUNDS, 0)

    def test_do_run_uses_shared_round_lifecycle(self):
        from src.tasks.mixin.RoundMixin import RoundState

        task = object.__new__(FishCatchingTask)
        task.name = "自动捕鱼"
        task.config = {task.CONF_ROUNDS: 2, task.CONF_TIMEOUT_SECONDS: 1}
        task._round_state = RoundState()
        task.info_set = mock.Mock()
        task.log_info = mock.Mock()
        task.log_error = mock.Mock()
        task.log_warning = mock.Mock()
        task.ensure_catch_prepare = mock.Mock(return_value=True)
        task.click_catch_start = mock.Mock()
        task.run_fish_catch_round = mock.Mock(return_value=True)
        task.wait_for_catch_start = mock.Mock(return_value=Box(0, 0, 10, 10))

        task.do_run()

        self.assertEqual(task.run_fish_catch_round.call_count, 2)
        task.wait_for_catch_start.assert_called_once()
        self.assertEqual(task._round_state.success_count, 2)

    @staticmethod
    def _prepare_task():
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.has_catch_result = mock.Mock(return_value=False)
        task.log_info = mock.Mock()
        task.wait_until = lambda condition, **kwargs: condition()
        return task

    def test_prepare_skips_interaction_when_already_in_catch_scene(self):
        task = self._prepare_task()
        task.read_catch_timer = mock.Mock(return_value=46)
        task.find_catch_start_button = mock.Mock(return_value=None)
        task.enter_catch_from_interaction = mock.Mock()

        self.assertFalse(task.ensure_catch_prepare())
        task.enter_catch_from_interaction.assert_not_called()

    def test_prepare_returns_scene_when_interaction_flow_ends_in_catch_scene(self):
        task = self._prepare_task()
        task.read_catch_timer = mock.Mock(return_value=None)
        task.find_catch_start_button = mock.Mock(return_value=None)
        task.enter_catch_from_interaction = mock.Mock(return_value="scene")

        self.assertFalse(task.ensure_catch_prepare())

    def test_interaction_confirm_is_not_clicked_once_catch_scene_is_loaded(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.log_info = mock.Mock()
        task.find_catch_start_button = mock.Mock(return_value=None)
        task.find_interac = mock.Mock(return_value=Box(0, 0, 10, 10))
        task.find_confirm = mock.Mock(return_value=Box(2400, 1200, 80, 80))
        task.box_of_screen = mock.Mock(return_value=Box(0, 0, 10, 10))
        task.send_key = mock.Mock()
        task.operate_click = mock.Mock()
        timers = iter([None, None, None, 45, 45, 45])
        task.read_catch_timer = lambda: next(timers, 45)

        def fake_wait_until(condition, pre_action=None, post_action=None, **kwargs):
            if pre_action:
                pre_action()
            return condition()

        task.wait_until = fake_wait_until

        self.assertEqual(task.enter_catch_from_interaction(), "scene")
        task.operate_click.assert_not_called()

    def test_blind_click_position_matches_reference_box_center(self):
        self.assertEqual(FishCatchingTaskMixin.BLIND_CLICK_POSITION, (0.490, 0.404))

    def test_start_visual_rejects_market_quick_submit_button(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        icon = mock.Mock()
        icon.crop_frame.return_value = np.full((20, 20, 3), 230, dtype=np.uint8)
        button = mock.Mock()
        button.crop_frame.return_value = np.full((20, 20, 3), 230, dtype=np.uint8)
        task.box_of_screen = mock.Mock(side_effect=[icon, button])
        task.frame = np.zeros((20, 20, 3), dtype=np.uint8)

        self.assertIsNone(task.find_catch_start_button_visual())
        button.crop_frame.assert_not_called()

    def test_start_visual_accepts_catch_panel_fish_icon(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        icon = mock.Mock()
        icon.crop_frame.return_value = np.zeros((20, 20, 3), dtype=np.uint8)
        button = mock.Mock()
        button.crop_frame.return_value = np.full((20, 20, 3), 230, dtype=np.uint8)
        task.box_of_screen = mock.Mock(side_effect=[icon, button])
        task.frame = np.zeros((20, 20, 3), dtype=np.uint8)

        self.assertIs(task.find_catch_start_button_visual(), button)

    def test_catch_inventory_uses_panel_fish_icon_instead_of_q(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.find_one = mock.Mock(return_value=True)
        task.operate_click = mock.Mock(return_value=True)
        task.send_key = mock.Mock()
        task.log_warning = mock.Mock()
        task.log_info = mock.Mock()

        def fake_wait_until(condition, pre_action=None, **kwargs):
            if pre_action:
                pre_action()
            self.assertTrue(condition())
            return True

        task.wait_until = fake_wait_until

        def fake_wait_click_confirm(action, **kwargs):
            action()
            return True

        task.wait_click_confirm = fake_wait_click_confirm

        self.assertTrue(task.sell_catch_fish())
        task.send_key.assert_not_called()
        self.assertEqual(
            task.operate_click.call_args_list[0].args,
            FishCatchingTaskMixin.CATCH_FISH_INVENTORY_BUTTON_POS,
        )
        self.assertEqual(
            task.operate_click.call_args_list[0].kwargs,
            {"interval": 2, "action_name": "fish_catch_open_sell"},
        )

    @staticmethod
    def _skill_task(cooldowns):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.read_fish_skill_cooldowns = mock.Mock(side_effect=lambda: dict(cooldowns))
        task.log_debug = mock.Mock()
        task.log_info = mock.Mock()
        task.reset_fish_skill_state()
        return task

    def test_skill_order_is_e_w_q(self):
        cooldowns = {"e": 0.0, "w": 0.0, "q": 0.0}
        task = self._skill_task(cooldowns)

        self.assertEqual(task.next_fish_skill(), "e")
        cooldowns["e"] = 10.0
        self.assertEqual(task.next_fish_skill(), "w")
        cooldowns["w"] = 5.0
        self.assertEqual(task.next_fish_skill(), "q")
        cooldowns["q"] = 0.7
        self.assertIsNone(task.next_fish_skill())

    def test_ready_skill_is_used_as_soon_as_screen_shows_no_cooldown(self):
        cooldowns = {"e": 3.0, "w": 0.0, "q": 0.0}
        task = self._skill_task(cooldowns)

        self.assertEqual(task.next_fish_skill(), "w")
        cooldowns["e"] = 0.0
        self.assertEqual(task.next_fish_skill(), "e")

    def test_backed_off_skill_is_skipped(self):
        cooldowns = {"e": 0.0, "w": 0.0, "q": 0.0}
        task = self._skill_task(cooldowns)
        task._fish_skill["backoff_until"]["e"] = time.monotonic() + 5

        self.assertEqual(task.next_fish_skill(), "w")

    @staticmethod
    def _cast_task(readings):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.send_key = mock.Mock()
        task.sleep = mock.Mock()
        task.next_frame = mock.Mock()
        task.operate_click = mock.Mock(return_value=True)
        task.log_info = mock.Mock()
        values = iter(readings)
        last = {"value": readings[-1]}

        def read():
            last["value"] = next(values, last["value"])
            return dict(last["value"])

        task.read_fish_skill_cooldowns = read
        task.FISH_SKILL_CONFIRM_TIMEOUT = 0.05
        task.reset_fish_skill_state()
        return task

    def test_cast_skill_selects_key_then_clicks_reference_center(self):
        task = self._cast_task([{"q": 0.0, "w": 0.0, "e": 9.8}])

        self.assertTrue(task.cast_fish_skill("e"))
        task.send_key.assert_called_once_with(
            "e", down_time=0.03, action_name="fish_catch_select_e", interval=0.15
        )
        task.operate_click.assert_called_once_with(
            0.490,
            0.404,
            down_time=0.01,
            action_name="fish_catch_target",
        )

    def test_swallowed_cast_is_reclicked_until_cooldown_appears(self):
        ready = {"q": 0.0, "w": 0.0, "e": 0.0}
        task = self._cast_task([ready, ready, {"q": 0.0, "w": 4.6, "e": 0.0}])
        task.FISH_SKILL_CONFIRM_TIMEOUT = 2.0
        clock = iter(i * 0.25 for i in range(100))

        with mock.patch("src.lw.fish_catch_ext.time.monotonic", side_effect=lambda: next(clock)):
            self.assertTrue(task.cast_fish_skill("w"))

        self.assertGreaterEqual(task.operate_click.call_count, 2)
        task.send_key.assert_called_once()
        self.assertEqual(task._fish_skill["misses"].get("w"), 0)

    def test_unconfirmed_skill_backs_off_but_base_skill_never_does(self):
        ready = {"q": 0.0, "w": 0.0, "e": 0.0}
        task = self._cast_task([ready])

        self.assertFalse(task.cast_fish_skill("w"))
        self.assertGreater(task._fish_skill["backoff_until"]["w"], time.monotonic())
        self.assertFalse(task.cast_fish_skill("q"))
        self.assertNotIn("q", task._fish_skill["backoff_until"])

    def test_skill_locked_after_repeated_misses_uses_long_backoff(self):
        ready = {"q": 0.0, "w": 0.0, "e": 0.0}
        task = self._cast_task([ready])
        for _ in range(task.FISH_SKILL_MISS_LIMIT):
            task.cast_fish_skill("e")

        remaining = task._fish_skill["backoff_until"]["e"] - time.monotonic()
        self.assertGreater(remaining, task.FISH_SKILL_MISS_BACKOFF)
        task.log_info.assert_called_once()

    def test_skill_bar_ocr_assigns_cooldown_digits_by_icon_position(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.box_of_screen = lambda x1, y1, x2, y2, name=None: Box(
            int(x1 * 2560), int(y1 * 1440), int((x2 - x1) * 2560), int((y2 - y1) * 1440), name=name
        )
        task.ocr = mock.Mock(
            return_value=[
                Box(195, 1225, 30, 30, name="0.7"),
                Box(650, 1225, 40, 30, name="12.5"),
            ]
        )
        task.log_debug = mock.Mock()

        self.assertEqual(task.read_fish_skill_cooldowns(), {"q": 0.7, "w": 0.0, "e": 12.5})
        task.ocr.assert_called_once()
        self.assertIs(task.ocr.call_args.kwargs["frame_processor"], gf.isolate_text_to_black)

    def test_failed_skill_click_is_not_confirmed(self):
        task = self._cast_task([{"q": 0.0, "w": 0.0, "e": 0.0}])
        task.operate_click = mock.Mock(return_value=False)

        self.assertFalse(task.cast_fish_skill("e"))
        task.operate_click.assert_called_once()

    def test_trace_writes_skill_events_to_log_folder(self):
        import tempfile
        from pathlib import Path

        from src.lw.fish_catch_trace import FishCatchTrace

        with tempfile.TemporaryDirectory() as folder:
            task = self._cast_task([{"q": 0.0, "w": 0.0, "e": 9.8}])
            task._fish_trace = FishCatchTrace(Path(folder) / "run")
            task.box_of_screen = mock.Mock(return_value=Box(0, 0, 4, 4))
            task.frame = np.zeros((10, 10, 3), dtype=np.uint8)
            task.cast_fish_skill("e")
            task.stop_fish_trace()
            text = (Path(folder) / "run" / "trace.log").read_text(encoding="utf-8")

        self.assertIn("放 E: 已按键+点击", text)
        self.assertIn("放 E: 确认 CD=9.8", text)

    def test_detects_separate_neon_fish_shapes(self):
        image = np.zeros((240, 400, 3), dtype=np.uint8)
        image[:] = (170, 130, 80)
        cv2.ellipse(image, (110, 90), (42, 14), 15, 0, 360, (255, 255, 255), 4)
        cv2.ellipse(image, (290, 160), (28, 10), -20, 0, 360, (90, 255, 170), 4)

        targets = FishCatchingTaskMixin.detect_fish_components(image)

        self.assertGreaterEqual(len(targets), 2)
        centers = {(x + width // 2, y + height // 2) for x, y, width, height in targets}
        self.assertTrue(any(abs(x - 110) < 20 and abs(y - 90) < 20 for x, y in centers))
        self.assertTrue(any(abs(x - 290) < 20 and abs(y - 160) < 20 for x, y in centers))

    def test_result_overlay_is_detected_with_fishing_success_label(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.find_one = mock.Mock(return_value="result")

        self.assertTrue(task.has_catch_result())
        task.find_one.assert_called_once_with(Labels.fish_sucess)

    def test_result_overlay_is_detected_from_close_prompt_when_template_is_missing(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.find_one = mock.Mock(return_value=None)
        task.box_of_screen = mock.Mock(return_value=Box(0, 0, 500, 500))
        task.ocr = mock.Mock(return_value=[Box(120, 240, 160, 36, name="点击 空白区域 关闭")])

        self.assertTrue(task.has_catch_result())

    def test_bag_full_notice_is_detected_from_ocr(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.box_of_screen = mock.Mock(return_value=Box(0, 0, 500, 500))
        task.ocr = mock.Mock(
            return_value=[Box(120, 240, 160, 36, name="背包没有足够的空间， 请先清理背包")]
        )

        self.assertTrue(task.has_catch_bag_full())

    def test_bag_full_notice_tolerates_missing_punctuation(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.box_of_screen = mock.Mock(return_value=Box(0, 0, 500, 500))
        task.ocr = mock.Mock(
            return_value=[Box(120, 240, 160, 36, name="背包没有足够的空间请先清理背包")]
        )

        self.assertTrue(task.has_catch_bag_full())

    def test_bag_full_recovery_escapes_sells_and_returns_to_start(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.send_key = mock.Mock()
        task.wait_for_catch_start = mock.Mock(
            side_effect=[Box(0, 0, 10, 10), Box(0, 0, 10, 10)]
        )
        task.sell_catch_fish = mock.Mock(return_value=True)
        task.log_warning = mock.Mock()

        self.assertTrue(task.handle_catch_bag_full())
        self.assertEqual(task.send_key.call_count, 2)
        task.sell_catch_fish.assert_called_once_with()

    def test_result_overlay_is_closed_by_clicking_blank_area(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.find_one = mock.Mock(return_value="result")
        task.box_of_screen = mock.Mock(return_value=Box(0, 0, 500, 500))
        task.ocr = mock.Mock(return_value=[])
        task.operate_click = mock.Mock()
        task.wait_until = mock.Mock()
        task.log_info = mock.Mock()

        self.assertTrue(task.close_catch_result())
        task.operate_click.assert_called_once_with(
            0.503,
            0.887,
            action_name="close_fish_catch_result_fallback",
            interval=0,
        )
        task.wait_until.assert_called_once()

    def test_result_overlay_clicks_close_prompt_when_ocr_finds_it(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        prompt = Box(120, 240, 160, 36, name="点击空白区域关闭")
        task.find_one = mock.Mock(return_value="result")
        task.box_of_screen = mock.Mock(return_value=Box(0, 0, 500, 500))
        task.ocr = mock.Mock(return_value=[prompt])
        task.operate_click = mock.Mock()
        task.wait_until = mock.Mock()
        task.log_info = mock.Mock()

        self.assertTrue(task.close_catch_result())
        task.operate_click.assert_called_once_with(
            prompt,
            action_name="close_fish_catch_result",
            interval=0,
        )

    def test_result_overlay_retries_when_first_close_does_not_clear_overlay(self):
        task = FishCatchingTaskMixin.__new__(FishCatchingTaskMixin)
        task.find_one = mock.Mock(return_value="result")
        task.find_catch_result_close_prompt = mock.Mock(return_value=None)
        task.operate_click = mock.Mock()
        task.wait_until = mock.Mock(side_effect=[False, True])
        task.sleep = mock.Mock()
        task.log_info = mock.Mock()

        self.assertTrue(task.close_catch_result())
        self.assertEqual(task.operate_click.call_count, 2)
        self.assertEqual(task.wait_until.call_count, 2)


if __name__ == "__main__":
    unittest.main()
