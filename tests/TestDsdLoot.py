import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from ok import TaskDisabledException

from src.lw.dsd_loot import CONF_DRY, CONF_TRACE, DropCounter, LootMonitor, add_loot_config
from src.tasks.mixin.RoundMixin import RoundState
from src.tasks.onetime.DSDFarmTask import DSDFarmTask


def coins(*amounts):
    return [f"沃伦金币×{n}" for n in amounts]


def boxes(*lines):
    return [SimpleNamespace(name=text, y=y) for y, text in enumerate(lines)]


class TestDsdLoot(unittest.TestCase):
    def test_fast_scroll_fade_ocr_miss_and_duplicate_amounts(self):
        counter = DropCounter()
        counter.observe(["沃伦金币×1,872", "神秘纽扣 x 50", *coins(366)], 1)
        self.assertEqual((counter.buttons, counter.dry), (50, 1))
        for rows in ([], ["获得道具"], coins(1872, 366), coins(366)):
            self.assertFalse(counter.observe(rows, 1))
        counter.observe(["神秘纽扣×50", *coins(366, 371, 371, 335)], 1)
        self.assertEqual((counter.buttons, counter.dry), (50, 4))
        counter.observe([*coins(371, 371, 335, 1613), "神秘纽扣×72"], 1)
        self.assertEqual((counter.buttons, counter.dry, counter.last_button_round), (122, 0, 1))
        counter.observe(["其他道具×100"], 2)
        self.assertEqual(counter.dry, 1)
        counter.observe(["神秘纽扣×?"], 2)
        self.assertEqual((counter.dry, counter.buttons), (0, 122))

    def test_rapid_batch_append_with_missing_old_row(self):
        counter = DropCounter()
        counter.observe(coins(1, 2, 3), 1)
        counter.observe(coins(1, 3, 4, 5, 6), 1)
        self.assertEqual(counter.dry, 6)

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

    def _round(self, task, *results, overflow=False):
        self.assertTrue(task.begin_round())
        task.ocr.side_effect = results

        def combat():
            task._lw_loot.samples = [(i, np.zeros((30, 150, 3), np.uint8)) for i in range(len(results))]
            task._lw_loot.overflow = overflow
            return True

        task.lw_run_round(combat)

    def test_threshold_checked_after_last_batch_and_across_rounds(self):
        task = self._task()
        self._round(task, boxes(*coins(1, 2, 3)), boxes("神秘纽扣×25", *coins(4)))
        self._round(task, [], boxes("不可读"))
        self._round(task, boxes(*coins(5, 6)))
        self.assertFalse(task.begin_round())
        self.assertEqual(task.info["疑似刷满轮次"], 3)
        self.assertEqual(task.info["最后掉纽扣轮次"], 1)
        self.assertEqual(task.info["识别纽扣总数"], 25)
        self.assertEqual(task.info["成功次数"], 3)

    def test_overflow_does_not_stop_and_cancellation_propagates(self):
        task = self._task()
        self._round(task, boxes(*coins(1, 2, 3)), overflow=True)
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
            self.assertTrue(any(r["round"] == 2 and r["dry"] == 2 for r in records))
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
