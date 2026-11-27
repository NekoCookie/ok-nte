import os
import tempfile
import time
import unittest
from pathlib import Path

from src.lw.diag_retention import old_files, old_run_folders, prune_files, prune_run_folders


class TestDiagRetention(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _runs(self, *names):
        for name in names:
            (self.root / name).mkdir()
            (self.root / name / "a.png").write_bytes(b"x")

    def test_keeps_newest_run_folders_and_leaves_other_entries(self):
        self._runs("20261010-134320-029385", "20261117-031426", "20261124-053901-576641")
        (self.root / "analysis").mkdir()
        (self.root / "timing_test_stats.json").write_text("{}", encoding="utf-8")

        self.assertEqual(
            [p.name for p in old_run_folders(self.root, keep=1)],
            ["20261010-134320-029385", "20261117-031426"],
        )
        prune_run_folders(self.root, keep=1, background=False)

        self.assertEqual(
            sorted(p.name for p in self.root.iterdir()),
            ["20261124-053901-576641", "analysis", "timing_test_stats.json"],
        )

    def test_nothing_to_prune_when_under_the_limit_or_root_missing(self):
        self._runs("20261124-053901")
        self.assertEqual(old_run_folders(self.root, keep=4), [])
        self.assertEqual(old_run_folders(self.root / "missing", keep=4), [])
        self.assertIsNone(prune_run_folders(self.root / "missing", keep=4))

    def test_flat_folder_keeps_newest_images_by_modification_time(self):
        now = time.time()
        for index in range(5):
            path = self.root / f"{index:03d}.png"
            path.write_bytes(b"x")
            os.utime(path, (now - 100 + index, now - 100 + index))
        (self.root / "notes.txt").write_text("keep", encoding="utf-8")

        self.assertEqual([p.name for p in old_files(self.root, keep=2)], ["000.png", "001.png", "002.png"])
        prune_files(self.root, keep=2, background=False)

        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["003.png", "004.png", "notes.txt"])


if __name__ == "__main__":
    unittest.main()
