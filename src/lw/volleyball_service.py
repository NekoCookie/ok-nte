"""[lw] Re-press the service toss when the game silently drops the first J."""

from __future__ import annotations

import time

import cv2
import numpy as np

from src.lw.volleyball_diagnostics import record_volleyball_frame

# Same court crop as the diagnostics; the controlled server fills most of it.
SERVICE_TOSS_ROI = (0.15, 0.10, 0.84, 0.90)
SERVICE_TOSS_SIZE = (128, 84)
# The serve camera sweep can still be fading out right after J.
SERVICE_TOSS_SETTLE_SECONDS = 0.15
# Recorded serves: an accepted J moves the court >=15 within 0.22-0.5s; teammate or opponent
# serves start moving at 0.98-1.16s; the dropped J stayed below 8 until K at 2.5s.
SERVICE_TOSS_MOTION_THRESHOLD = 15.0
SERVICE_TOSS_MOTION_FRAMES = 2
SERVICE_TOSS_DEADLINE_SECONDS = 1.5
SERVICE_TOSS_MAX_RETRIES = 2


def service_toss_image(frame) -> np.ndarray | None:
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.size == 0:
        return None
    h, w = frame.shape[:2]
    x, y, x2, y2 = SERVICE_TOSS_ROI
    crop = frame[round(y * h):round(y2 * h), round(x * w):round(x2 * w), :3]
    if crop.size == 0:
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, SERVICE_TOSS_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)


def lw_check_service_toss(task, now: float) -> bool:
    """Called on recognized service frames before K; returns True when J was re-sent."""
    j_at = getattr(task, "_service_j_sent_at", 0.0)
    if getattr(task, "_service_k_due_at", None) is None or not j_at:
        return False
    phase = getattr(task, "_service_phase_started_at", None)
    if getattr(task, "_lw_toss_phase", None) != phase:
        task._lw_toss_phase = phase
        task._lw_toss_retries = 0
    if getattr(task, "_lw_toss_j_at", None) != j_at:
        task._lw_toss_j_at = j_at
        task._lw_toss_ref = None
        task._lw_toss_hits = 0
        task._lw_toss_seen = False
        task._lw_toss_last_frame = None
    if task._lw_toss_seen or now - j_at < SERVICE_TOSS_SETTLE_SECONDS:
        return False
    frame = getattr(task, "frame", None)
    if frame is None or frame is task._lw_toss_last_frame:
        return False
    image = service_toss_image(frame)
    if image is None:
        return False
    task._lw_toss_last_frame = frame
    if task._lw_toss_ref is None:
        task._lw_toss_ref = image
        return False
    if float(np.mean(np.abs(image - task._lw_toss_ref))) >= SERVICE_TOSS_MOTION_THRESHOLD:
        # A transient sweep frame must not count; the run-up keeps moving.
        task._lw_toss_hits += 1
        task._lw_toss_seen = task._lw_toss_hits >= SERVICE_TOSS_MOTION_FRAMES
        return False
    task._lw_toss_hits = 0
    if (
        now - j_at < SERVICE_TOSS_DEADLINE_SECONDS
        or task._lw_toss_retries >= SERVICE_TOSS_MAX_RETRIES
    ):
        return False
    task._lw_toss_retries += 1
    sent = task.send_key("j")
    if sent:
        task._service_j_sent_at = time.monotonic()
        task._service_k_due_at = task._service_j_sent_at + task.get_serve_delay()
        task.log_info(
            f"volleyball input: service J retry {task._lw_toss_retries}; "
            f"server still idle {now - j_at:.3f}s after J"
        )
    else:
        task.log_warning("volleyball input rejected: service J retry")
    record_volleyball_frame(
        task, "service_j_retry", sent=bool(sent), attempt=task._lw_toss_retries,
        idle=now - j_at, due=task._service_k_due_at,
    )
    return bool(sent)
