"""[lw] Temporary: remove together with src/lw/cd_ocr_compare.py."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from src.lw import cd_ocr_compare as cmp


class _Task:
    def __init__(self):
        self.frame = np.zeros((1080, 1920, 3), dtype=np.uint8)


class TestCdOcrCompare(unittest.TestCase):
    def run_compare(self, task, lw, ru, now):
        with (
            mock.patch.object(cmp, "ru_read", return_value=ru),
            mock.patch("src.utils.clock.now", return_value=now),
        ):
            cmp.compare(task, 0, lw, None, None)

    def test_counts_each_kind_of_disagreement_and_saves_a_crop(self):
        task = _Task()
        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.object(cmp, "FOLDER", Path(folder)),
        ):
            self.run_compare(
                task, {"skill": 3.0, "ultimate": None}, {"skill": 3.1, "ultimate": None}, 1.0
            )
            self.run_compare(
                task, {"skill": 3.0, "ultimate": None}, {"skill": None, "ultimate": 9.0}, 2.0
            )
            self.run_compare(
                task, {"skill": 5.0, "ultimate": None}, {"skill": 8.0, "ultimate": None}, 3.0
            )
            state = task._lw_cd_ocr_compare
            self.assertEqual(
                (state.total, state.lw_only, state.ru_only, state.differ), (3, 1, 1, 1)
            )
            self.assertEqual(len(list(Path(folder).rglob("*.png"))), 2)

    def test_compares_at_most_every_interval(self):
        task = _Task()
        self.run_compare(task, {"skill": 1.0}, {"skill": 1.0}, 1.0)
        self.run_compare(task, {"skill": 1.0}, {"skill": 1.0}, 1.1)
        self.assertEqual(task._lw_cd_ocr_compare.total, 1)

    def test_a_failing_ru_read_stops_the_comparison_for_the_run(self):
        task = _Task()
        with mock.patch.object(cmp, "ru_read", side_effect=RuntimeError("x")) as read:
            with mock.patch("src.utils.clock.now", side_effect=[1.0, 2.0]):
                cmp.compare(task, 0, {}, None, None)
                cmp.compare(task, 0, {}, None, None)
        read.assert_called_once()


if __name__ == "__main__":
    unittest.main()
