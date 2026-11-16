"""[lw] Temporary diagnostic of Blackbird's ring read late after her E."""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np

from src.lw import dark_star_ring_diag


class TestDarkStarRingDiag(unittest.TestCase):
    def setUp(self):
        self.diag_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.diag_dir.cleanup)
        for name, value in (("DIAG_DIR", self.diag_dir.name), ("_saved", 0)):
            patcher = mock.patch.object(dark_star_ring_diag, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.clock = [100.0]
        patcher = mock.patch.object(dark_star_ring_diag.time, "time", lambda: self.clock[0])
        patcher.start()
        self.addCleanup(patcher.stop)
        frame = np.zeros((1440, 2560, 3), np.uint8)
        frame[1300:] = 200
        self.char = SimpleNamespace(
            index=2,
            last_skill_time=99.0,
            skill_available=lambda: False,
            logger=mock.Mock(),
            task=SimpleNamespace(frame=frame, skill_ocr_raw=lambda index: 4.6),
        )

    def test_records_the_bottom_strip_only_once_the_wait_runs_long(self):
        diag = dark_star_ring_diag.RingWaitDiag(self.char)
        diag.tick(ring_full=False)
        self.assertEqual(os.listdir(self.diag_dir.name), [])

        self.clock[0] += dark_star_ring_diag.START_AFTER
        diag.tick(ring_full=False)
        diag.tick(ring_full=False)  # within INTERVAL of the last record
        saved = os.listdir(self.diag_dir.name)
        self.assertEqual(len(saved), 1)
        strip = cv2.imread(os.path.join(self.diag_dir.name, saved[0]))
        self.assertEqual(strip.shape[:2], (240, 2560))
        message = self.char.logger.info.call_args.args[0]
        self.assertIn("E ready False", message)
        self.assertIn("E cd ocr 4.6", message)

        self.clock[0] += dark_star_ring_diag.INTERVAL
        diag.tick(ring_full=True)
        self.assertEqual(len(os.listdir(self.diag_dir.name)), 2)


if __name__ == "__main__":
    unittest.main()
