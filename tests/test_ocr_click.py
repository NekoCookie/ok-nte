"""[lw] OCR click task word parsing and priority selection."""

import itertools
import unittest
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from ok import Box

from src.lw.ocr_click_ext import (
    OcrClickTaskMixin, choose_match, offset_box, parse_offsets, parse_words,
    pick_text, rank_matches,
)


class _Stop(Exception):
    pass


class _FakeTask(OcrClickTaskMixin):
    def __init__(self, words, screens):
        self.default_config, self.config_description = {}, {}
        self.configure_ocr_click()
        self.config = dict(self.default_config, **{self.CONF_CLICK_INTERVAL: 0.5})
        self.config[self.CONF_WORDS] = words
        self.screens = iter(screens)
        self.edits = {}
        self.sleeps = 0
        self.operate_click = MagicMock(return_value=True)
        self.log_info = self.log_error = self.info_set = MagicMock()
        self.next_frame = MagicMock()
        self.in_combat = MagicMock(return_value=False)
        self.turn_policy = []
        self.lw_combat_run = MagicMock(side_effect=lambda: self.turn_policy.append(self.turning))
        self.turning = False
        self.is_in_team = MagicMock(return_value=False)
        self.lw_enemy_in_sight = MagicMock(return_value=False)
        self.middle_click = self.send_key = MagicMock()
        self.send_key_down, self.send_key_up = MagicMock(), MagicMock()
        self.stop_after_sleeps = 3

    @contextmanager
    def retarget_turn_policy(self, enable=True):
        old, self.turning = self.turning, enable
        try:
            yield
        finally:
            self.turning = old

    def ocr(self, threshold):
        return [Box(200 * i, 100, 60, 20, name=name) for i, name in enumerate(next(self.screens))]

    def sleep(self, seconds):
        self.sleeps += 1
        self.config.update(self.edits.pop(self.sleeps, {}))
        if self.sleeps >= self.stop_after_sleeps:
            raise _Stop


class TestOcrClick(unittest.TestCase):
    def test_parse_words_splits_separators_and_drops_short_words(self):
        self.assertEqual(
            parse_words("无尽 挑战/开始挑战\uFF0C确认\n领取、再来一次;是"),
            ["无尽挑战", "开始挑战", "确认", "领取", "再来一次"],
        )
        self.assertEqual(parse_words(None), [])

    def test_earlier_word_wins_over_earlier_box(self):
        names = ["开始挑战", "无 尽挑战"]
        self.assertEqual(pick_text(names, ["无尽挑战", "开始挑战"]), (1, "无尽挑战"))

    def test_no_match_returns_none(self):
        self.assertIsNone(pick_text(["设置", "返回"], ["开始挑战"]))

    def test_candidates_prefer_exact_text_then_lower_boxes(self):
        prompt = Box(400, 300, 200, 20, name="确认要退出吗")
        title = Box(450, 200, 60, 20, name="确认")
        button = Box(500, 500, 60, 20, name="确 认")
        self.assertEqual(
            rank_matches([prompt, title, button], ["取消", "确认"]),
            [("确认", button), ("确认", title), ("确认", prompt)],
        )
        self.assertEqual(rank_matches([prompt], ["取消"]), [])

    def test_rank_matches_keeps_word_priority_before_position(self):
        prompt = Box(400, 300, 200, 20, name="是否确认离开对战")
        button = Box(500, 500, 60, 20, name="确认")
        self.assertEqual(
            rank_matches([prompt, button], ["离开", "确认"]),
            [("离开", prompt), ("确认", button)],
        )

    def test_choose_match_skips_tried_boxes_and_falls_through_to_later_words(self):
        prompt = Box(400, 300, 200, 20, name="是否确认离开对战")
        button = Box(500, 500, 60, 20, name="确认")
        ranked = rank_matches([prompt, button], ["离开", "确认"])
        self.assertEqual(choose_match(ranked, []), (0, []))
        self.assertEqual(choose_match(ranked, [(500, 310)]), (1, [(500, 310)]))
        # Everything visible was tried: start over.
        self.assertEqual(choose_match(ranked, [(500, 310), (530, 510)]), (0, []))
        # A tried center whose box vanished was a real click and is forgotten.
        self.assertEqual(choose_match(ranked[1:], [(500, 310)]), (0, []))

    def test_unchanged_screen_cycles_to_the_other_match_and_resets_when_gone(self):
        task = _FakeTask("确认", [["确认", "确认"]] * 3 + [["设置"]] + [["确认", "确认"]])
        task.stop_after_sleeps = 5
        clock = itertools.count(step=1.0)
        with patch("src.lw.ocr_click_ext.time.monotonic", lambda: next(clock)):
            with self.assertRaises(_Stop):
                task.ocr_click_run()
        clicked = [call.args[0].x for call in task.operate_click.call_args_list]
        # Same two boxes stay: 0 -> 200 -> 0; after they vanish the rotation starts over at 0.
        self.assertEqual(clicked, [0, 200, 0, 0])

    def test_stuck_prompt_word_falls_through_to_lower_priority_button(self):
        screen = [["是否确认离开对战", "确认"]] * 3
        task = _FakeTask("前往/离开/确认", screen)
        task.stop_after_sleeps = 3
        clock = itertools.count(step=1.0)
        with patch("src.lw.ocr_click_ext.time.monotonic", lambda: next(clock)):
            with self.assertRaises(_Stop):
                task.ocr_click_run()
        clicked = [call.args[0].name for call in task.operate_click.call_args_list]
        self.assertEqual(clicked, ["是否确认离开对战", "确认", "是否确认离开对战"])

    def test_latin_words_match_ignoring_case(self):
        self.assertEqual(pick_text(["Esc", "前往"], ["ESC"]), (0, "ESC"))

    def test_esc_word_presses_the_key_instead_of_clicking(self):
        task = _FakeTask("ESC/开始挑战", [["Esc", "开始挑战"]] * 3)
        task.send_key = MagicMock(return_value=True)
        with self.assertRaises(_Stop):
            task.ocr_click_run()
        task.send_key.assert_called_with("esc")
        task.operate_click.assert_not_called()
        self.assertIn(("状态", "已按键: ESC"), [c.args for c in task.info_set.call_args_list])

    def test_parse_offsets_accepts_mixed_separators_and_skips_bad_lines(self):
        self.assertEqual(
            parse_offsets("ESC=0,-2\n开始 挑战: 0.5，1;坏行;返回=1"),
            {"ESC": (0.0, -2.0), "开始挑战": (0.5, 1.0)},
        )
        self.assertEqual(parse_offsets(None), {})

    def test_offset_box_shifts_by_text_height_and_keeps_original_without_offset(self):
        box = Box(60, 90, 40, 20, name="ESC")
        shifted = offset_box(box, (0.5, -2))
        self.assertEqual((shifted.x, shifted.y, shifted.width, shifted.height), (70, 50, 40, 20))
        self.assertEqual(shifted.name, "ESC")
        self.assertIs(offset_box(box, None), box)
        self.assertIs(offset_box(box, (0, 0)), box)

    def test_configured_offset_moves_the_click_target(self):
        task = _FakeTask("返回/开始挑战", [["返回", "开始挑战"]] * 3)
        task.config[task.CONF_CLICK_OFFSET] = "返回=0,-2"
        task.ocr = lambda threshold: [Box(60, 90, 40, 20, name="返回"), Box(500, 500, 80, 20, name="开始挑战")]
        with self.assertRaises(_Stop):
            task.ocr_click_run()
        target = task.operate_click.call_args_list[0].args[0]
        self.assertEqual((target.x, target.y), (60, 50))

    def test_words_added_mid_run_take_effect(self):
        task = _FakeTask("下一关", [["开始挑战"], ["开始挑战"], ["开始挑战"]])
        task.edits = {1: {task.CONF_WORDS: "下一关/开始挑战"}}
        with self.assertRaises(_Stop):
            task.ocr_click_run()
        clicked = [call.args[0].name for call in task.operate_click.call_args_list]
        self.assertEqual(clicked, ["开始挑战"])

    def test_combat_is_fought_before_resuming_ocr_clicks(self):
        task = _FakeTask("开始挑战", [["开始挑战"]] * 3)
        task.in_combat.side_effect = [True] + [False] * 3
        with self.assertRaises(_Stop):
            task.ocr_click_run()
        task.lw_combat_run.assert_called_once()
        self.assertEqual(task.operate_click.call_count, 1)

    def test_lost_target_turns_around_before_the_combat_ends(self):
        # Live 2026-11-04: a monster out of view ended the fight after a middle click only,
        # and the task walked forward away from it.
        task = _FakeTask("开始挑战", [["开始挑战"]] * 3)
        task.in_combat.side_effect = [True] + [False] * 3
        with self.assertRaises(_Stop):
            task.ocr_click_run()
        self.assertEqual(task.turn_policy, [True])
        self.assertFalse(task.turning)

    def test_a_settlement_word_skips_the_turning_retarget(self):
        task = _FakeTask("下一关", [["下一关"], ["设置"]])
        self.assertTrue(task.lw_retarget_interrupt())
        self.assertFalse(task.lw_retarget_interrupt())

    def test_auto_combat_can_be_disabled(self):
        task = _FakeTask("开始挑战", [["开始挑战"]] * 3)
        task.config[task.CONF_AUTO_COMBAT] = False
        task.in_combat.return_value = True
        with self.assertRaises(_Stop):
            task.ocr_click_run()
        task.lw_combat_run.assert_not_called()

    def test_walk_stops_on_combat_and_releases_forward_key(self):
        task = _FakeTask("开始挑战", [])
        task.is_in_team.return_value = True
        task.in_combat.side_effect = [False, True]
        self.assertEqual(task.ocr_click_walk(10, ["开始挑战"]), "combat")
        task.send_key_down.assert_called_once_with("w")
        task.send_key_up.assert_called_once_with("w")

    def test_walk_releases_w_before_locking_on_and_walks_on_after_a_failed_lock(self):
        task = _FakeTask("开始挑战", [])
        task.is_in_team.return_value = True
        task.stop_after_sleeps = 100
        task.lw_enemy_in_sight.side_effect = [True, False]  # poll 2: a far enemy, lock fails
        w_down_at_lock_on = []

        def in_combat():
            w_down_at_lock_on.append(
                task.send_key_down.call_count > task.send_key_up.call_count
            )
            return len(w_down_at_lock_on) >= 3

        task.in_combat.side_effect = in_combat
        self.assertEqual(task.ocr_click_walk(10, ["开始挑战"]), "combat")
        # Poll 1: not walking yet. Poll 2: enemy in sight, W up. Poll 3: walking again.
        self.assertEqual(w_down_at_lock_on, [False, False, True])
        self.assertEqual(task.send_key_down.call_count, 2)
        self.assertEqual(task.send_key_up.call_count, 2)

    def test_walk_stops_when_configured_text_appears(self):
        task = _FakeTask("下一关", [["下一关"]])
        task.WALK_TEXT_SCAN_INTERVAL = 0
        task.is_in_team.return_value = True
        self.assertEqual(task.ocr_click_walk(10, ["下一关"]), "text")
        task.send_key_up.assert_not_called()

    def test_walk_runs_once_until_next_combat_or_click(self):
        task = _FakeTask("开始挑战", [["设置"]] * 6)
        task.stop_after_sleeps = 4
        task.is_in_team.return_value = True
        task.ocr_click_walk = MagicMock(return_value="timeout")
        with self.assertRaises(_Stop):
            task.ocr_click_run()
        task.ocr_click_walk.assert_called_once()

    def test_walk_disabled_by_zero_seconds(self):
        task = _FakeTask("开始挑战", [["设置"]] * 3)
        task.config[task.CONF_WALK_SECONDS] = 0
        task.is_in_team.return_value = True
        task.ocr_click_walk = MagicMock()
        with self.assertRaises(_Stop):
            task.ocr_click_run()
        task.ocr_click_walk.assert_not_called()


if __name__ == "__main__":
    unittest.main()
