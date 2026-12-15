# [lw] 切人诊断截图: 切出/切入黑羽魔女形态时, 切人等待期间每 0.1 秒存一帧, 确认后再存 0.6 秒,
# 每帧日志记下在场标记识别结果和血条是否变化, 由用户对照画面判断游戏到底切没切。
# 黑羽魔女形态的站场段(Q1 段, A1-A4 段, 回场等强化E)也每 0.1 秒存一帧, 日志记技能图标读数。
# 图片由后台线程写 JPEG, 不阻塞战斗主线程。
import os
import queue
import threading
import time

import cv2
from ok import Logger
from src.utils import clock

logger = Logger.get_logger(__name__)

FOLDER = os.path.join("screenshots", "switch_diag")
INTERVAL = 0.1
WAIT_LIMIT = 3.0
STINT_LIMIT = 6.0
TAIL_SECONDS = 0.6
# Leaving Blackbird with the heavy's A3 queued: long enough to see it play out off field.
A3_TAIL_SECONDS = 1.5
JPEG_QUALITY = 85

_queue: queue.Queue | None = None
_lock = threading.Lock()


def _worker(jobs: queue.Queue) -> None:
    while True:
        path, frame = jobs.get()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            cv2.imwrite(path, frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        except Exception as error:  # a lost diagnostic frame must not stop anything
            logger.warning(f"switch diag save failed {path}: {error}")
        finally:
            jobs.task_done()


def _submit(path: str, frame) -> None:
    global _queue
    with _lock:
        if _queue is None:
            _queue = queue.Queue()
            threading.Thread(
                target=_worker, args=(_queue,), name="lw-switch-diag", daemon=True
            ).start()
    _queue.put((path, frame.copy()))


def _name(char) -> str:
    return type(char).__name__ if char is not None else "None"


def _wall_stamp() -> str:
    """Folder names use the wall clock; durations use the runtime clock."""
    now = time.time()
    return time.strftime("%H%M%S", time.localtime(now)) + f"_{int(now * 1000) % 1000:03d}"


class SwitchDiag:
    """Frames of one switch: the wait for confirmation, then a short tail after it."""

    def __init__(self, current_char, switch_to, describe, tail_seconds=TAIL_SECONDS):
        self.start = clock.now()
        self.folder = os.path.join(
            FOLDER, f"{_wall_stamp()}_{_name(current_char)}_to_{_name(switch_to)}"
        )
        self.describe = describe
        self.last = -1.0
        self.count = 0
        self.tail_until = None
        self.tail_seconds = tail_seconds

    def _save(self, frame, tag: str) -> None:
        elapsed = clock.now() - self.start
        self.last = elapsed
        self.count += 1
        file = f"{self.count:02d}_{elapsed:05.2f}s_{tag}.jpg"
        _submit(os.path.join(self.folder, file), frame)
        logger.info(f"switch diag {os.path.basename(self.folder)}/{file}: {self.describe(frame)}")

    def waiting(self, frame) -> None:
        if frame is None:
            return
        elapsed = clock.now() - self.start
        if elapsed > WAIT_LIMIT or (self.last >= 0 and elapsed - self.last < INTERVAL - 0.005):
            return
        self._save(frame, "wait")

    def detected(self, frame, reason: str) -> None:
        if frame is not None:
            self._save(frame, "detected_" + reason.replace(" ", "_"))
        self.tail_until = clock.now() + self.tail_seconds

    def tail(self, frame) -> bool:
        """Save a tail frame; False once the tail is over."""

        if self.tail_until is None or clock.now() > self.tail_until:
            return False
        if frame is not None and clock.now() - self.start - self.last >= INTERVAL - 0.005:
            self._save(frame, "after")
        return True


class StintDiag:
    """Frames of one on-field stint, every INTERVAL up to STINT_LIMIT."""

    def __init__(self, char, label: str, describe):
        self.start = clock.now()
        slug = "".join(c if c.isalnum() else "_" for c in label).strip("_")
        self.folder = os.path.join(FOLDER, f"{_wall_stamp()}_{_name(char)}_{slug}")
        self.describe = describe
        self.last = -1.0
        self.count = 0

    def capture(self, frame, tag: str) -> None:
        if frame is None:
            return
        elapsed = clock.now() - self.start
        if elapsed > STINT_LIMIT or (self.last >= 0 and elapsed - self.last < INTERVAL - 0.005):
            return
        self.last = elapsed
        self.count += 1
        file = f"{self.count:02d}_{elapsed:05.2f}s_{tag}.jpg"
        _submit(os.path.join(self.folder, file), frame)
        logger.info(f"stint diag {os.path.basename(self.folder)}/{file}: {self.describe()}")
