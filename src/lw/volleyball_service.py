"""[lw] Re-press the service toss the game silently dropped, then replay the whole serve."""

from __future__ import annotations

import time

import cv2
import numpy as np

from src.lw.volleyball_diagnostics import record_volleyball_frame
from src.lw.volleyball_timing_test import lw_serve_toss_seen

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
# Live 2026-12-28: J and both retries were dropped and the task waited 19 minutes. In 471 logged
# serves the serve HUD was gone 4.74s after K at the latest.
SERVICE_RESTART_AFTER_K_SECONDS = 7.0
SERVICE_MAX_RESTARTS = 5
# K used to wait for the first recognition turn past its due time, landing 0-50ms late
# (2277 logged serves: 2.500-2.562s for a 2.5s delay; monotonic only ticks every 15.6ms on
# Windows). A turn this close to the due time sleeps the rest on the perf counter instead.
SERVICE_K_LOOKAHEAD_SECONDS = 0.15
SERVICE_K_CLOCK_SLACK_SECONDS = 0.05


def lw_note_service_j(task) -> None:
    """Anchor the service K on a precise clock right after J is sent."""
    task._lw_service_j_perf = time.perf_counter()
    task._lw_serve_trial = None  # decided again once this toss is seen


def lw_service_k_ready(task, now: float) -> bool:
    """Whether K goes now; within the lookahead the remaining wait is slept precisely."""
    due = getattr(task, "_service_k_due_at", None)
    if due is None:
        return False
    remaining = due - now
    if remaining <= 0:
        return True
    if remaining > SERVICE_K_LOOKAHEAD_SECONDS:
        return False
    j_perf = getattr(task, "_lw_service_j_perf", None)
    if j_perf is None:
        return False
    fine = j_perf + (due - task._service_j_sent_at) - time.perf_counter()
    if fine > SERVICE_K_LOOKAHEAD_SECONDS + SERVICE_K_CLOCK_SLACK_SECONDS:
        return False  # the two clocks disagree; the coarse due time decides on a later turn
    if fine > 0:
        time.sleep(fine)
    return True


def lw_service_k_elapsed(task) -> float | None:
    j_perf = getattr(task, "_lw_service_j_perf", None)
    return None if j_perf is None else time.perf_counter() - j_perf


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


def lw_service_restart_due(task, now: float) -> bool:
    """Whether the serve starts over with J; raises once the restarts are used up.

    The serve HUD alone proves nothing: it can stay lit while the match goes on, and a restart
    by time only once quit running matches (2026-10-10). The court must be as still as it was
    right after the last J, which no J of this serve moved.
    """
    if getattr(task, "_service_k_due_at", None) is not None:
        return False
    j_at = getattr(task, "_service_j_sent_at", 0.0)
    if not j_at or getattr(task, "_lw_toss_j_at", None) != j_at or task._lw_toss_seen:
        return False
    if now - j_at < task.get_serve_delay() + SERVICE_RESTART_AFTER_K_SECONDS:
        return False
    image = service_toss_image(getattr(task, "frame", None))
    if image is None or task._lw_toss_ref is None:
        return False
    if float(np.mean(np.abs(image - task._lw_toss_ref))) >= SERVICE_TOSS_MOTION_THRESHOLD:
        return False
    restarts = getattr(task, "_lw_service_restarts", 0)
    if restarts >= SERVICE_MAX_RESTARTS:
        task.screenshot("volleyball_serve_stuck")
        raise RuntimeError(f"发球重来 {restarts} 轮, 游戏都没有反应, 已停止")
    task._lw_service_restarts = restarts + 1
    task.log_warning(
        f"volleyball serve got no reaction, court still {now - j_at:.1f}s after J; "
        f"serving again {restarts + 1}/{SERVICE_MAX_RESTARTS}"
    )
    record_volleyball_frame(task, "service_restart", restart=restarts + 1, idle=now - j_at)
    return True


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
        if task._lw_toss_seen:
            lw_serve_toss_seen(task, now - j_at)  # an early toss is our own serve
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
        lw_note_service_j(task)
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
