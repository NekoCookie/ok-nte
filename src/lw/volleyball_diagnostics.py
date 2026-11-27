"""[lw] Bounded local volleyball evidence; all image and log writes run off the input thread."""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections import deque
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger(__name__)


class VolleyballRecorder:
    SAMPLE_INTERVAL = 0.05
    MAX_SAMPLES = 3000
    MAX_EVENTS = 10000
    HUD_ROI = (0.84, 0.35, 1.0, 0.955)
    COURT_ROI = (0.15, 0.10, 0.84, 0.90)

    def __init__(self, root: Path, nr: str):
        self.root = root
        self.nr = nr
        self.history = deque(maxlen=20)
        self.jobs = queue.Queue(maxsize=4)
        self.stop = threading.Event()
        self.error: str | None = None
        self.dropped = 0
        self.samples = 0
        self.events = 0
        self.last_sample_at = -float("inf")
        self.last_frame = None
        self.capture_until = -float("inf")
        self.worker = threading.Thread(target=self._write, name="volleyball-evidence", daemon=True)
        self.worker.start()

    @staticmethod
    def crop(frame, roi, max_width=None):
        h, w = frame.shape[:2]
        x, y, x2, y2 = roi
        image = frame[round(y * h):round(y2 * h), round(x * w):round(x2 * w), :3]
        if image.size == 0:
            return None
        if max_width and image.shape[1] > max_width:
            scale = max_width / image.shape[1]
            image = cv2.resize(image, (max_width, max(1, round(image.shape[0] * scale))))
        return image.copy()

    def observe(self, frame, data, cue_roi, now=None):
        now = time.monotonic() if now is None else now
        if (
            self.stop.is_set() or self.error or self.samples >= self.MAX_SAMPLES
            or now - self.last_sample_at < self.SAMPLE_INTERVAL
            or frame is None or frame is self.last_frame or frame.size == 0
        ):
            return
        self.last_sample_at = now
        self.last_frame = frame
        self.samples += 1
        sample = {
            "id": self.samples, "monotonic": now, "nr": self.nr,
            "resolution": [frame.shape[1], frame.shape[0]], **data,
        }
        images = {
            "hud": self.crop(frame, self.HUD_ROI, 384),
            "court": self.crop(frame, self.COURT_ROI, 512),
            "cue": self.crop(frame, cue_roi),
        }
        self.history.append((sample, images))
        if data.get("service_active") or data.get("spike_active") or now <= self.capture_until:
            self._submit(None, [self.history[-1]])

    def event(self, name, data, now=None):
        if self.stop.is_set() or self.error or self.events >= self.MAX_EVENTS:
            return
        now = time.monotonic() if now is None else now
        self.events += 1
        event = {
            "event": name, "monotonic": now, "nr": self.nr,
            "last_sample_id": self.samples, **data,
        }
        # Ordinary keys also retain nearby frames so missed blue cues remain diagnosable.
        self.capture_until = now + 1.0
        self._submit(event, list(self.history))

    def _submit(self, event, samples):
        try:
            self.jobs.put_nowait((event, samples))
        except queue.Full:
            self.dropped += 1

    def _write(self):
        written = set()
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            with (self.root / "trace.jsonl").open("w", encoding="utf-8") as log:
                log.write(json.dumps({
                    "event": "session", "nr": self.nr, "sample_interval": self.SAMPLE_INTERVAL,
                    "max_samples": self.MAX_SAMPLES,
                    "wall_time": datetime.now().isoformat(), "monotonic": time.monotonic(),
                    "regions": {"hud": self.HUD_ROI, "court": self.COURT_ROI},
                    "note": "NR label is user-supplied; sample time is observation time",
                }) + "\n")
                while not self.stop.is_set() or not self.jobs.empty():
                    try:
                        event, samples = self.jobs.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    for sample, images in samples:
                        if sample["id"] in written:
                            continue
                        files = {}
                        for region, image in images.items():
                            if image is None:
                                continue
                            extension = ".png" if region == "cue" else ".jpg"
                            filename = f"{sample['id']:05d}_{region}{extension}"
                            # Preserve cue colors exactly; preview crops use JPEG.
                            ok, encoded = cv2.imencode(
                                extension, image, [cv2.IMWRITE_JPEG_QUALITY, 95]
                                if extension == ".jpg" else []
                            )
                            if not ok:
                                raise OSError("volleyball diagnostic image encoding failed")
                            encoded.tofile(self.root / filename)
                            files[region] = filename
                        log.write(json.dumps({"sample": sample, "images": files}) + "\n")
                        written.add(sample["id"])
                    if event:
                        log.write(json.dumps(event) + "\n")
                    log.flush()
                log.write(json.dumps({
                    "event": "session_end", "dropped_packets": self.dropped,
                    "sample_limit_reached": self.samples >= self.MAX_SAMPLES,
                }) + "\n")
        except Exception as exc:
            self.error = type(exc).__name__
            logger.error("volleyball diagnostic writer failed: %s", self.error)

    def close(self):
        self.stop.set()
        self.history.clear()
        self.last_frame = None
        self.worker.join(timeout=2.0)


def record_volleyball_frame(task, event=None, **extra):
    recorder = getattr(task, "_lw_volleyball_recorder", None)
    if recorder is None:
        return
    if recorder.error:
        if not task._lw_diag_error_reported:
            task._lw_diag_error_reported = True
            task.log_warning("排球诊断写入失败, 已停止保存; 打球继续运行")
        return
    if event is None and time.monotonic() - recorder.last_sample_at < recorder.SAMPLE_INTERVAL:
        return
    data = {
        "state": str(getattr(task, "_match_state", "unknown")),
        "service_active": bool(getattr(task, "_service_phase_active", False)),
        "spike_active": bool(getattr(task, "_spike_phase_active", False)),
        "service_k_due": getattr(task, "_service_k_due_at", None),
        "spike_metrics": None,
        "settings": {
            key: task.config.get(key)
            for key in (task.CONF_SERVE_DELAY, task.CONF_RALLY_KEY_MODE, task.CONF_PLAY_INTERVAL)
        },
    }
    frame = task.frame
    if isinstance(frame, np.ndarray) and frame.size:
        from src.lw.volleyball_ext import analyze_volleyball_spike_cue

        data["spike_metrics"] = asdict(
            analyze_volleyball_spike_cue(recorder.crop(frame, task.SPIKE_CUE_ROI))
        )
        ratios = {}
        groups = (("service", task.SERVICE_ACTION_ROIS), ("rally", task.RALLY_ACTION_ROIS))
        for group, rois in groups:
            ratios[group] = []
            for roi in rois:
                crop = recorder.crop(frame, roi)
                ratios[group].append(
                    float(np.mean(np.min(crop, axis=2) >= 244)) if crop is not None else None
                )
        data["white_ratios"] = ratios
        recorder.observe(frame, data, task.SPIKE_CUE_ROI)
    if event:
        recorder.event(event, extra)


def diagnostic_sleep(task, seconds):
    recorder = getattr(task, "_lw_volleyball_recorder", None)
    if recorder is None or recorder.error or recorder.samples >= recorder.MAX_SAMPLES:
        task.sleep(seconds)
        return
    due = time.monotonic() + seconds
    while (remaining := due - time.monotonic()) > 0:
        task.sleep(min(remaining, recorder.SAMPLE_INTERVAL))
        record_volleyball_frame(task)


class VolleyballDiagnosticsMixin:
    CONF_DIAGNOSTICS = "诊断截图"
    CONF_NR_LABEL = "诊断NR状态"
    DIAG_KEEP_RUNS = 5  # 每次运行一个文件夹(最多上万张图), 只留最近 5 次  # [lw]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lw_volleyball_recorder = None
        self._lw_diag_error_reported = False

    def lw_start_volleyball_diagnostics(self):
        self.lw_stop_volleyball_diagnostics()
        if not self.config.get(self.CONF_DIAGNOSTICS, True):
            return
        self._lw_diag_error_reported = False
        from src.lw.diag_retention import prune_run_folders

        prune_run_folders(Path("logs") / "volleyball", keep=self.DIAG_KEEP_RUNS - 1)
        folder = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self._lw_volleyball_recorder = VolleyballRecorder(
            Path("logs") / "volleyball" / folder,
            self.config.get(self.CONF_NR_LABEL, "未标注"),
        )
        self.info_set("诊断记录", f"logs/volleyball/{folder}")
        self.log_info("排球诊断已启用: logs/volleyball; 最多3000张采样, NR状态由设置标注")

    def lw_stop_volleyball_diagnostics(self):
        if self._lw_volleyball_recorder is not None:
            self._lw_volleyball_recorder.close()
            self._lw_volleyball_recorder = None
