import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from ok import TaskDisabledException

from src.lw.dsd_loot import (
    CONF_DRY,
    CONF_TRACE,
    DropTracker,
    LootMonitor,
    _read_balance,
    _read_row,
    _read_rows,
    add_loot_config,
)
from src.tasks.mixin.RoundMixin import RoundState
from src.tasks.onetime.DSDFarmTask import DSDFarmTask


def coins(*amounts):
    return [f"沃伦金币×{n}" for n in amounts]


def boxes(*lines):
    return [SimpleNamespace(name=text, x=0, y=y * 58 + 20, height=36) for y, text in enumerate(lines)]


class TestDsdLoot(unittest.TestCase):
    def _track(self, *frames):
        """frames 为 (毫秒, {行号: 文字}) 或 (毫秒, [从首行起的文字])。"""
        tracker = DropTracker()
        for ms, rows in frames:
            rows = rows if isinstance(rows, dict) else dict(enumerate(rows))
            reads = {int(row): _read_row(text) for row, text in rows.items()}
            tracker.observe(ms, {row: read for row, read in reads.items() if read})
        return tracker

    def _amounts(self, tracker):
        return [drop.amount for drop in tracker.drops]

    def test_recorded_rounds_match_bag(self):
        """实机两轮的识别文字, 含遮挡, 淡出, 伤害数字和残缺数量, 合计须等于背包差值。"""
        path = Path(__file__).parent / "assets" / "dsd_loot_rounds.json"
        for number, data in json.loads(path.read_text(encoding="utf-8")).items():
            with self.subTest(round=number):
                tracker = self._track(*data["frames"])
                buttons = tracker.buttons
                self.assertEqual(len(tracker.drops), data["drops"])
                self.assertNotIn(None, buttons)
                self.assertEqual(sum(buttons), data["gained"])

    def test_misread_amount_is_not_a_new_drop(self):
        tracker = self._track(
            (0, [*coins(2360), "神秘纽扣050"]),
            (400, [*coins(2360), "神秘纽扣x55"]),
            (800, [*coins(2360), "神秘纽扣x50"]),
            (1200, ["沃伦金币", "神秘纽"]),
            (1600, [*coins(2360), "神秘纽扣x50"]),
            (2000, {1: "神秘72"}),
        )
        self.assertEqual(self._amounts(tracker), [2360, 50])
        self.assertEqual(tracker.buttons, [50])

    def test_damage_digits_over_amount_are_outvoted(self):
        rows = [(0, coins(328)), (500, coins(328)), (2280, coins(3156196)), (2500, coins(328))]
        self.assertEqual(self._amounts(self._track(*rows)), [328])

    def test_scroll_with_hidden_rows_and_equal_amounts(self):
        tracker = self._track(
            (0, coins(1, 2, 3)),
            (3000, {1: coins(3)[0], 2: "神秘纽扣x50"}),
            (3300, [*coins(3), "神秘纽扣x50", "神秘纽扣x50"]),
            (5000, ["神秘纽扣x50", "神秘纽扣x50", "神秘纽扣x50"]),
        )
        self.assertEqual(self._amounts(tracker), [1, 2, 3, 50, 50, 50])

    def test_same_drop_after_expiry_is_counted_again(self):
        self.assertEqual(self._track((0, ["神秘纽扣x50"]), (3000, ["神秘纽扣x50"])).buttons, [50])
        self.assertEqual(self._track((0, ["神秘纽扣x50"]), (6000, ["神秘纽扣x50"])).buttons, [50, 50])

    def test_unreadable_button_is_reported_not_dropped(self):
        task = self._task(30)
        self._round(task, boxes(*coins(1), "神秘纽扣×?"))
        self.assertEqual(task.info["最后掉纽扣轮次"], 1)
        self.assertIn("1 条数量没读清", task.info["纽扣核对"])

    def test_total_is_checked_against_bag(self):
        for gained, expected in [(75, "与背包一致"), (100, "对不上")]:
            task = self._task(30)
            with patch("src.lw.dsd_loot._read_balance", side_effect=[1000, 1000 + gained]):
                task.begin_round()

                def combat():
                    task.lw_check_buttons(initial=True)
                    task.lw_check_buttons()
                    return True

                task.ocr.return_value = boxes("神秘纽扣×50", *coins(7), "神秘纽扣×25")
                task._lw_loot._keep_sample(0, np.zeros((30, 150, 3), np.uint8), [False])
                task.lw_run_round(combat)
            self.assertIn("掉落条 75 (2 条)", task.info["纽扣核对"])
            self.assertIn(expected, task.info["纽扣核对"])

    def test_capture_filters_blank_and_repeated_frames(self):
        monitor = LootMonitor(30, False)
        frame = np.zeros((1440, 2560, 3), dtype=np.uint8)
        with patch("src.lw.dsd_loot.clock.now", side_effect=[1, 2, 2.02, 3, 4]):
            monitor.capture(frame)
            frame[655:685:2, 146:340] = (255, 60, 0)
            monitor.capture(frame)
            monitor.capture(frame)
            monitor.capture(frame)
            frame[713:743:2, 146:340] = (0, 160, 255)
            monitor.capture(frame)
        self.assertEqual(len(monitor.samples), 2)
        self.assertEqual(monitor.samples[0][1].shape, (377, 389, 3))

    def _task(self, limit=3):
        task = object.__new__(DSDFarmTask)
        task._round_state = RoundState(total=120)
        task.config = {task.CONF_ROUNDS: 120, CONF_DRY: limit}
        task.name = "999"
        task.info = {}
        task.info_set = task.info.__setitem__
        task.log_info = task.log_warning = task.log_error = Mock()
        task.lw_wait_until_input_allowed = Mock()
        task.ocr = Mock()
        task.start_rounds()
        return task

    def _round(self, task, *results, step=200):
        self.assertTrue(task.begin_round())
        task.ocr.side_effect = results

        def combat():
            for i in range(len(results)):
                task._lw_loot._keep_sample(i * step, np.zeros((30, 150, 3), np.uint8), [False])
            return True

        task.lw_run_round(combat)

    def test_threshold_checked_after_last_batch_and_across_rounds(self):
        task = self._task()
        self._round(task, boxes(*coins(1, 2, 3)), boxes("神秘纽扣×25", *coins(4)), step=5000)
        self._round(task, [], boxes("不可读"))
        self._round(task, boxes(*coins(5, 6)))
        self.assertFalse(task.begin_round())
        self.assertEqual(task.info["疑似刷满轮次"], 3)
        self.assertEqual(task.info["最后掉纽扣轮次"], 1)
        self.assertNotIn("累计新增纽扣", task.info)
        self.assertEqual(task.info["成功次数"], 3)

    def test_full_cache_keeps_sampling_to_end_and_can_stop(self):
        task = self._task(30)
        monitor = task._lw_loot
        task.begin_round()
        for i in range(240):
            monitor._keep_sample(5000 * i, np.zeros((30, 150, 3), np.uint8), [False])
        self.assertEqual(len(monitor.samples), 80)
        self.assertEqual(monitor.samples[-1][0], 239 * 5000)
        task.ocr.side_effect = [boxes(*coins(ms)) for ms, _, _ in monitor.samples]
        task.lw_run_round(lambda: True)
        self.assertFalse(task.begin_round())
        self.assertEqual(task.info["疑似刷满轮次"], 1)

    def test_button_after_full_cache_prevents_false_stop(self):
        task = self._task()
        monitor = task._lw_loot
        task.begin_round()
        for i in range(180):
            monitor._keep_sample(5000 * i, np.zeros((30, 150, 3), np.uint8), [i == 178])
        task.ocr.side_effect = [
            boxes("神秘纽扣×50") if any(pattern) else boxes(*coins(ms))
            for ms, _, pattern in monitor.samples
        ]
        task.lw_run_round(lambda: True)
        self.assertTrue(task.begin_round())
        self.assertEqual(task.info["最后掉纽扣轮次"], 1)

    def test_faded_prefix_and_split_ocr_do_not_recount_old_rows(self):
        task = self._task(30)
        partial = boxes("仑金币x1,765", "沃伦金币", "神秘纽扣x50", *coins(349))
        partial.append(SimpleNamespace(name="2,243", y=80, x=130, height=33))
        self._round(task, boxes(*coins(1765, 2243), "神秘纽扣×50"), partial,
                    boxes(*coins(2243), "神秘纽扣×50", *coins(349, 424)))
        self.assertEqual(task.info["最后掉纽扣轮次"], 1)
        self.assertEqual(task.info["连续无纽扣"], "2/30")

    def test_damage_text_is_not_appended_to_button_amount(self):
        rows = boxes("沃伦金币x1,880", "神秘纽扣x72")
        rows.append(SimpleNamespace(name="2", y=76, x=187, height=189))
        self.assertEqual(_read_rows(rows), {0: "沃伦金币x1,880", 1: "神秘纽扣x72"})

    def test_missing_initial_balance_never_counts_existing_stash(self):
        task = self._task()
        with patch("src.lw.dsd_loot._read_balance", side_effect=[None, 20046, 20546]):
            def combat():
                task.lw_check_buttons(initial=True)
                task.lw_check_buttons()
                return True

            task.begin_round()
            task.lw_run_round(combat)
            self.assertEqual(task.info["累计新增纽扣"], "未核实")
            task.begin_round()
            task.lw_run_round(combat)
            self.assertEqual(task.info["累计新增纽扣"], "500 (从第 2 轮起)")

    def test_bag_needs_matching_frames_and_closes_before_return(self):
        task = self._task()
        task.send_key = Mock()
        task.wait_until = Mock(return_value=True)
        task.next_frame = Mock()
        task.sleep = Mock()
        title = boxes("背包")
        task.ocr.side_effect = [[], title, boxes("10,04"), title, boxes("100,045"),
                                title, boxes("100,046"), title, boxes("100,046")]
        self.assertEqual(_read_balance(task), 100046)
        self.assertEqual([c.args[0] for c in task.send_key.call_args_list], ["b", "esc"])
        task.send_key.reset_mock()
        task.ocr.side_effect = None
        task.ocr.return_value = boxes("其他")
        self.assertIsNone(_read_balance(task))
        self.assertEqual([c.args[0] for c in task.send_key.call_args_list], ["b", "b"])

    def test_bag_reopened_once_after_failed_read(self):
        with patch("src.lw.dsd_loot._read_balance_once", side_effect=[None, 645]) as read:
            self.assertEqual(_read_balance(Mock()), 645)
        self.assertEqual(read.call_count, 2)

    def test_balance_deltas_and_missing_round(self):
        task = self._task(1)
        with patch("src.lw.dsd_loot._read_balance", side_effect=[20046, 20546, None, 21746, 21746]) as read:
            for n in range(1, 5):
                task.begin_round()
                def combat():
                    task.lw_check_buttons(initial=True)
                    task.lw_check_buttons()
                    return True
                task.ocr.return_value = boxes("神秘纽扣×1007549", *coins(5)) if n == 1 else []
                task._lw_loot._keep_sample(0, np.zeros((30, 150, 3), np.uint8), [False])
                task.lw_run_round(combat)
                self.assertEqual(task.info["本轮新增纽扣"], [500, "未核实", "未核实", 0][n-1])
                self.assertEqual(task.info["累计新增纽扣"], [500, "未核实", 1700, 1700][n-1])
                self.assertNotIn("疑似刷满轮次", task.info)
            self.assertEqual(read.call_count, 5)

    def test_bag_check_charged_to_wait_and_runs_even_after_timeout(self):
        for duration, wait, expected in [(40, True, 18), (65, True, 0), (30, False, 0)]:
            task = self._task()
            task.config.update({task.CONF_MAX_COMBAT_TIME: 60, task.CONF_WAIT_FULL_DURATION: wait})
            task.combat_session = SimpleNamespace()
            task.clock = Mock()
            elapsed = [0]
            task.clock.now.side_effect = lambda: elapsed[0]
            task.is_in_team = Mock(return_value=True)
            task.combat_once = Mock(side_effect=lambda **kw: elapsed.__setitem__(0, duration))
            task.sleep = Mock()
            task.begin_round()
            def read(_):
                self.assertEqual(elapsed[0], duration)
                elapsed[0] += 2
                return 100046
            with patch("src.lw.dsd_loot._read_balance", side_effect=read) as check:
                task.lw_run_round(lambda: task.deside_combat_action() or True)
                check.assert_called_once()
                self.assertEqual([c.args[0] for c in task.sleep.call_args_list], [expected] if expected else [])

    def test_cancellation_propagates(self):
        task = self._task()
        task.lw_wait_until_input_allowed.side_effect = TaskDisabledException()
        with self.assertRaises(TaskDisabledException):
            self._round(task, boxes(*coins(1)))
        self.assertFalse(task._lw_sampling)

    def test_standalone_off_by_default(self):
        config = SimpleNamespace(default_config={}, config_description={})
        add_loot_config(config, store=False)
        self.assertEqual(config.default_config[CONF_DRY], 0)
        self.assertFalse(config.default_config[CONF_TRACE])
        task = self._task(0)
        task.begin_round()
        task.lw_run_round(lambda: True)
        task.ocr.assert_not_called()

    def test_diagnostic_files_reused_across_runs(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            task = self._task()
            for _ in range(2):
                task._lw_loot = LootMonitor(30, True, root)
                task._lw_loot.HISTORY = 3
                self._round(task, boxes(*coins(1)), boxes(*coins(1, 2)))
            self.assertEqual(len(list(root.glob("*.jpg"))), 3)
            self.assertEqual(len(list(root.glob("*.json"))), 3)
            records = [json.loads(p.read_text(encoding="utf-8")) for p in root.glob("*.json")]
            self.assertTrue(any(r["round"] == 2 and r["total"] == 2 for r in records))
            self.assertEqual(sum(r["round"] == 1 for r in records), 1)

    def test_captures_only_in_999_combat_and_reads_after_round(self):
        task = self._task(1)
        task._executor = SimpleNamespace(frame=np.zeros((1440, 2560, 3), dtype=np.uint8))
        task.executor.frame[655:685:2, 146:340] = (255, 60, 0)
        task.ocr.return_value = boxes(*coins(42))
        task.begin_round()

        def combat():
            task._in_combat = False
            self.assertIs(task.frame, task.executor.frame)
            self.assertEqual(task._lw_loot.checked, 0)
            task._in_combat = True
            self.assertIs(task.frame, task.executor.frame)
            task.ocr.assert_not_called()
            return True

        task.lw_run_round(combat)
        task.ocr.assert_called_once()
        self.assertFalse(task.begin_round())
        self.assertEqual(task._lw_loot.samples, [])
