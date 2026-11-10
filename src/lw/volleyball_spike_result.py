"""[lw] Classify each spike by the golden ring the game draws around a perfect hit."""

from __future__ import annotations

import cv2
import numpy as np

from src.lw.volleyball_diagnostics import record_volleyball_frame
from src.lw.volleyball_timing_test import record_timing_result, result_crop, save_result_frames

# Same crop and width as the diagnostic court images the thresholds were measured on.
RING_ROI = (0.15, 0.10, 0.84, 0.90)
RING_ANALYSIS_WIDTH = 512
# Recorded perfect spikes showed the ring 0.38-0.61s after K, for about 0.1-0.2s. Live
# 2026-11-09 23:25:49: a plain spike "found" a ring 0.83s after K, so the window ends at 0.7.
RING_WINDOW = (0.2, 0.7)
# Thin pale-gold line with an orange glow; skin matches the colour range but is a solid blob.
RING_HSV = ((0, 25, 170), (30, 255, 255))
RING_JOIN_PIXELS = 5
RING_SIZE_PIXELS = (28, 90)
# Over clouds part of the ring turns white, so the gold part can be an open, flattened loop.
RING_MAX_ASPECT = 2.0
# The hit happens above the net; court-level players and umbrellas sit lower.
RING_MAX_CENTER_Y = 0.45
# Measured on 12 perfect spikes in three recordings against 30 false shapes (skin, net posts,
# umbrellas, the pale-yellow point transition): rings had median hue 15-16, a 95th-percentile
# brightness >=228, 0.14-0.22 of their box covered and <=0.09 of their middle; the false
# shapes had median hue 3-9 or 22-30.
RING_HUE_MEDIAN = (12, 19)
RING_MIN_BRIGHT = 215
RING_MIN_FILL = 0.1
RING_MAX_INNER_FILL = 0.2
RING_SECTORS = 12
RING_MIN_SECTORS = 10

def find_perfect_ring(frame) -> tuple[int, int, int, int] | None:
    """Return the ring box in analysis pixels, or None."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.size == 0:
        return None
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = RING_ROI
    crop = frame[round(y0 * h):round(y1 * h), round(x0 * w):round(x1 * w), :3]
    if crop.size == 0:
        return None
    if crop.shape[1] > RING_ANALYSIS_WIDTH:
        scale = RING_ANALYSIS_WIDTH / crop.shape[1]
        crop = cv2.resize(crop, (RING_ANALYSIS_WIDTH, max(1, round(crop.shape[0] * scale))))
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, *RING_HSV)
    joined = cv2.dilate(mask, np.ones((RING_JOIN_PIXELS, RING_JOIN_PIXELS), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(joined)
    low, high = RING_SIZE_PIXELS
    for label in range(1, count):
        x, y, bw, bh, _area = (int(v) for v in stats[label])
        if not (low <= bw <= high and low <= bh <= high):
            continue
        if max(bw, bh) > RING_MAX_ASPECT * min(bw, bh):
            continue
        if y + bh / 2 > RING_MAX_CENTER_Y * crop.shape[0]:
            continue
        pixels = (mask[y:y + bh, x:x + bw] > 0) & (labels[y:y + bh, x:x + bw] == label)
        if pixels.mean() < RING_MIN_FILL:
            continue
        colours = hsv[y:y + bh, x:x + bw][pixels]
        hue = float(np.median(colours[:, 0]))
        if not RING_HUE_MEDIAN[0] <= hue <= RING_HUE_MEDIAN[1]:
            continue
        if np.percentile(colours[:, 2], 95) < RING_MIN_BRIGHT:
            continue
        inner = pixels[int(bh * 0.3):int(bh * 0.7), int(bw * 0.3):int(bw * 0.7)]
        if inner.size == 0 or inner.mean() > RING_MAX_INNER_FILL:
            continue
        ys, xs = np.nonzero(pixels)
        angles = np.arctan2(ys - bh / 2, xs - bw / 2)
        sectors = ((angles + np.pi) / (2 * np.pi) * RING_SECTORS).astype(int) % RING_SECTORS
        if len(np.unique(sectors)) >= RING_MIN_SECTORS:
            return x, y, bw, bh
    return None


def lw_start_spike_result(task, k_at: float, trial: dict | None = None, **timing):
    """Watch the frames after a sent K; timing goes into the result log."""
    task._lw_spike_result = {
        "k_at": k_at, "timing": timing, "frames": 0, "last_frame": None, "trial": trial,
        "crops": [],
    }


def lw_watch_spike_result(task, now: float):
    pending = getattr(task, "_lw_spike_result", None)
    if pending is None:
        return
    elapsed = now - pending["k_at"]
    start, end = RING_WINDOW
    if elapsed < start:
        return
    if elapsed > end:
        _finish(task, pending, None, elapsed)
        return
    frame = getattr(task, "frame", None)
    if frame is None or frame is pending["last_frame"]:
        return
    pending["last_frame"] = frame
    pending["frames"] += 1
    pending.setdefault("crops", []).append(result_crop(frame))
    ring = find_perfect_ring(frame)
    if ring is not None:
        _finish(task, pending, ring, elapsed)


def _finish(task, pending, ring, elapsed):
    task._lw_spike_result = None
    timing = " ".join(f"{key}={value:.3f}s" for key, value in pending["timing"].items())
    if pending["frames"] == 0:
        task.log_info(f"volleyball spike result: unchecked, no frames after K; {timing}")
        record_volleyball_frame(task, "spike_result", perfect=None, **pending["timing"])
        return
    perfect = ring is not None
    stats = getattr(task, "_lw_spike_stats", None) or [0, 0]
    stats[0] += perfect
    stats[1] += 1
    task._lw_spike_stats = stats
    task.info_set("完美扣球", f"{stats[0]}/{stats[1]}")
    if perfect:
        verdict = f"perfect, golden ring {elapsed:.2f}s after K"
    else:
        verdict = f"not perfect, no golden ring in {pending['frames']} frames"
    image = save_result_frames(
        task, "spike", "perfect" if perfect else "notperfect", pending.get("crops")
    )
    task.log_info(
        f"volleyball spike result: {verdict}; {timing}; perfect {stats[0]}/{stats[1]}"
        + (f" [{image}]" if image else "")
    )
    record_volleyball_frame(
        task, "spike_result", perfect=perfect, ring=list(ring) if ring else None,
        ring_after_k=elapsed if perfect else None, frames=pending["frames"],
        image=image or None, **pending["timing"],
    )
    if pending.get("trial"):
        record_timing_result(task, "spike", pending["trial"], perfect)
