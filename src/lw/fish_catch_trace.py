"""自动捕鱼诊断记录: 技能释放过程写入 logs/fish_catch/<时间>/trace.log, 关键时刻保存技能栏截图.  # [lw]"""

import time
from pathlib import Path

import cv2


class FishCatchTrace:
    MAX_IMAGES = 300
    KEEP_RUNS = 5
    ROOT = Path("logs") / "fish_catch"

    def __init__(self, root: Path | None = None):
        if root is None:
            from src.lw.diag_retention import prune_run_folders

            prune_run_folders(self.ROOT, keep=self.KEEP_RUNS - 1)
        self.root = root or self.ROOT / time.strftime("%Y%m%d-%H%M%S")
        self.root.mkdir(parents=True, exist_ok=True)
        self.started = time.monotonic()
        self.images = 0
        self._file = (self.root / "trace.log").open("a", encoding="utf-8")

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def event(self, message: str):
        self._file.write(f"{time.strftime('%H:%M:%S')} +{self.elapsed():8.2f}s {message}\n")
        self._file.flush()

    def save_image(self, image, tag: str) -> str | None:
        if image is None or getattr(image, "size", 0) == 0 or self.images >= self.MAX_IMAGES:
            return None
        self.images += 1
        name = f"{self.images:03d}_{self.elapsed():07.2f}_{tag}.png"
        cv2.imwrite(str(self.root / name), image)
        return name

    def close(self):
        try:
            self._file.close()
        except Exception:
            pass
