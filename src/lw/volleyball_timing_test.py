"""[lw] Perfect-serve detection and the rotating serve/spike timing test.

User 2026-11-09: try a few small timing offsets in turn during real matches and count how
often each one comes out perfect, instead of guessing the timing from a handful of balls.
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from src.lw.volleyball_diagnostics import record_volleyball_frame

CONF_TIMING_TEST = "发球扣球时间分档测试"
CONF_SERVE_STEPS = "发球微调档位(秒)"
CONF_SPIKE_STEPS = "扣球微调档位(秒)"
CONF_TIMING_TEST_EXP_ONLY = "分档测试只在刷经验时进行"
# 2026-11-24 星沉湾 totals for the old -0.06..+0.06 spike tiers rose with the delay, the
# latest tier hitting 12/12: the tiers now scan from the base towards later to find where
# late becomes too late. Serves are settled: around 66 per tier at 星沉湾 by 2026-11-24
# 05:58, the 2.50s base came out perfect 85% against 50-71% for ±0.02-0.04s, so serves
# stay at the base ("0") and only spikes rotate.
# 2026-11-27 星沉湾 spike totals over 0.60..0.72: 44% / 72% / 88% (50/57) / 76% / 55%, so the
# base moved to 0.66s and spikes stop rotating too ("0"); stats keep accumulating at the base.
TIMING_TEST_DEFAULTS = {
    CONF_TIMING_TEST: False,
    CONF_TIMING_TEST_EXP_ONLY: True,
    CONF_SERVE_STEPS: "0",
    CONF_SPIKE_STEPS: "0",
}
TIMING_TEST_DESCRIPTIONS = {
    CONF_TIMING_TEST: "开启后, 残虹每次发球和扣球轮流使用下面各档微调时间, 并按完美特效统计每档成功率; "
    "累计结果按场地(理想馆/星沉湾)写入 logs/volleyball/timing_test_stats.json, 跨次运行累加; 关闭时按原时间打, 仍统计完美发球",
    CONF_TIMING_TEST_EXP_ONLY: "开启后分档测试只在刷经验(星沉湾)时进行, 周赛按原时间打, 不拿已知较差的档位去打比赛; "
    "关闭则周赛也测试",
    CONF_SERVE_STEPS: "加在发球等待时间上的各档微调, 逗号分隔, 每档 -0.3 到 0.3 秒, 例如 -0.04,-0.02,0,0.02,0.04; 默认 0 即不测发球(2.50秒已测定为最佳)",
    CONF_SPIKE_STEPS: "加在扣球提示消失后 0.66 秒上的各档微调, 逗号分隔, 每档 -0.3 到 0.3 秒; 默认 0 即不测扣球(0.66秒已测定为最佳)",
}
# 分档测试关闭时下面三项不生效, 界面上一并收起.  # [lw]
TIMING_TEST_CONFIG_TYPE = {
    CONF_TIMING_TEST: {
        "sub_configs": {True: [CONF_TIMING_TEST_EXP_ONLY, CONF_SERVE_STEPS, CONF_SPIKE_STEPS]},
    },
}
STEP_LIMIT = 0.3
STATS_PATH = Path("logs") / "volleyball" / "timing_test_stats.json"
# The perfect effects look different on each court (星沉湾's bright sky washes out the
# serve outline), so results are kept per venue, named after the mode that plays there.
VENUES = {"自动周赛": "理想馆(周赛)", "刷经验": "星沉湾(刷经验)"}
# Every judged serve/spike keeps the frames it was judged on, apart from the sampled
# diagnostics (their 3000-sample budget ran out 5 minutes into a 2-hour run on 2026-11-10).
RESULT_FRAME_LIMIT = 3000
RESULT_FRAME_WIDTH = 512

# Our own toss starts moving 0.22-0.5s after J; teammate or opponent serves at 0.98-1.16s.
SERVE_OURS_MAX_SECONDS = 0.8
# Perfect serves on the recorded 理想馆 matches (2026-11-09, 9 perfect / 3 not): a gold
# outline (hue 12-20, saturation 60-140, brightness >=190) bursts around the ball in the
# upper court 0.30-0.45s after K; the largest connected outline had 250-512 pixels on the
# 512-wide court image, against 0-114 for the non-perfect serves in the same window.
SERVE_BURST_ROI = (0.15, 0.10, 0.84, 0.90)  # same crop as the diagnostic court images
SERVE_BURST_WIDTH = 512
SERVE_BURST_TOP = 0.45
SERVE_BURST_HSV = ((12, 60, 190), (20, 140, 255))
SERVE_BURST_MIN_BOX = (30, 25)
SERVE_BURST_MIN_PIXELS = 200
SERVE_BURST_WINDOW = (0.28, 0.47)


def parse_steps(text) -> list[float] | None:
    try:
        steps = [float(part) for part in str(text).replace("，", ",").split(",") if part.strip()]
    except ValueError:
        return None
    if not steps or any(abs(step) > STEP_LIMIT for step in steps):
        return None
    return steps


def validate_timing_test_config(key, value) -> str | None:
    if key in (CONF_SERVE_STEPS, CONF_SPIKE_STEPS) and parse_steps(value) is None:
        return f"{key}需要逗号分隔的数字, 每档在 -{STEP_LIMIT} 到 {STEP_LIMIT} 秒之间"
    return None


def timing_test_on(task) -> bool:
    config = getattr(task, "config", None)
    if not hasattr(config, "get") or not config.get(CONF_TIMING_TEST, False):
        return False
    if config.get(CONF_TIMING_TEST_EXP_ONLY, True):
        return timing_venue(task) == VENUES["刷经验"]
    return True


def current_offset(task, kind: str) -> float:
    """The tier for the next serve/spike; it only moves on once a result is counted."""
    if not timing_test_on(task):
        return 0.0
    key = CONF_SERVE_STEPS if kind == "serve" else CONF_SPIKE_STEPS
    steps = parse_steps(task.config.get(key, TIMING_TEST_DEFAULTS[key])) or [0.0]
    index = getattr(task, "_lw_timing_index", {}).get(kind, 0)
    return steps[index % len(steps)]


def timing_venue(task) -> str:
    from src.lw.volleyball_weekly import volleyball_mode

    try:
        mode = volleyball_mode(task)
    except (AttributeError, TypeError):
        mode = None
    return VENUES.get(mode, str(mode or "其他"))


def result_crop(frame):
    """The court crop (as in the diagnostics) kept for a judged serve/spike."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.size == 0:
        return None
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = SERVE_BURST_ROI
    crop = frame[round(y0 * h):round(y1 * h), round(x0 * w):round(x1 * w), :3]
    if crop.size == 0:
        return None
    if crop.shape[1] > RESULT_FRAME_WIDTH:
        scale = RESULT_FRAME_WIDTH / crop.shape[1]
        crop = cv2.resize(
            crop, (RESULT_FRAME_WIDTH, max(1, round(crop.shape[0] * scale))),
            interpolation=cv2.INTER_AREA,
        )
    return crop.copy()


def save_result_frames(task, kind: str, label: str, crops) -> str:
    """Write the judged frames side by side next to the diagnostics; returns the name."""
    recorder = getattr(task, "_lw_volleyball_recorder", None)
    crops = [crop for crop in crops or () if crop is not None]
    root = getattr(recorder, "root", None)
    if recorder is None or getattr(recorder, "error", None) or root is None or not crops:
        return ""
    count = getattr(recorder, "lw_result_frames", 0)
    if not isinstance(count, int) or count >= RESULT_FRAME_LIMIT:
        return ""
    recorder.lw_result_frames = count + 1
    height = min(crop.shape[0] for crop in crops)
    name = f"{kind}_{count + 1:04d}_{label}.jpg"
    try:
        image = np.hstack([crop[:height] for crop in crops])
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            return ""
        Path(root).mkdir(parents=True, exist_ok=True)
        encoded.tofile(Path(root) / name)
    except (OSError, ValueError, cv2.error):
        return ""
    return name


def _load_stats() -> dict:
    try:
        return json.loads(STATS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def record_timing_result(task, kind: str, trial: dict, perfect: bool) -> None:
    """Count a judged serve/spike; in the test also advance to the next tier."""
    label = "发球" if kind == "serve" else "扣球"
    if not trial.get("test"):
        return
    indexes = getattr(task, "_lw_timing_index", None) or {}
    indexes[kind] = indexes.get(kind, 0) + 1
    task._lw_timing_index = indexes
    stats = _load_stats()
    venue = timing_venue(task)
    bucket = stats.setdefault(venue, {}).setdefault(kind, {})
    key = f"{trial['delay']:.3f}"
    counts = bucket.setdefault(key, [0, 0])
    counts[0] += bool(perfect)
    counts[1] += 1
    try:
        STATS_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATS_PATH.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    summary = " ".join(
        f"{delay}s:{ok}/{total}"
        for delay, (ok, total) in sorted(bucket.items(), key=lambda item: float(item[0]))
    )
    task.info_set(f"{label}分档", summary)
    task.log_info(
        f"volleyball timing test {kind} at {venue}: delay {trial['delay']:.3f}s "
        f"(offset {trial['offset']:+.3f}) {'perfect' if perfect else 'not perfect'}; "
        f"totals {summary}"
    )


# ---- serve -------------------------------------------------------------------------


def serve_burst_pixels(frame) -> int:
    """Pixels of the largest gold outline in the upper court (the perfect-serve burst)."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.size == 0:
        return 0
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = SERVE_BURST_ROI
    crop = frame[round(y0 * h):round(y1 * h), round(x0 * w):round(x1 * w), :3]
    if crop.size == 0:
        return 0
    if crop.shape[1] != SERVE_BURST_WIDTH:
        scale = SERVE_BURST_WIDTH / crop.shape[1]
        crop = cv2.resize(
            crop, (SERVE_BURST_WIDTH, max(1, round(crop.shape[0] * scale))),
            interpolation=cv2.INTER_AREA,
        )
    top = crop[:int(crop.shape[0] * SERVE_BURST_TOP)]
    mask = cv2.inRange(cv2.cvtColor(top, cv2.COLOR_BGR2HSV), *SERVE_BURST_HSV)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(
        cv2.dilate(mask, np.ones((5, 5), np.uint8))
    )
    best = 0
    for label in range(1, count):
        x, y, bw, bh, _area = (int(v) for v in stats[label])
        if bw < SERVE_BURST_MIN_BOX[0] or bh < SERVE_BURST_MIN_BOX[1]:
            continue
        own = (labels[y:y + bh, x:x + bw] == label) & (mask[y:y + bh, x:x + bw] > 0)
        best = max(best, int(own.sum()))
    return best


def lw_serve_toss_seen(task, after_j: float) -> None:
    """The toss moved ``after_j`` seconds after J: an early toss is our own serve."""
    if after_j > SERVE_OURS_MAX_SECONDS or getattr(task, "_service_k_due_at", None) is None:
        return
    test = timing_test_on(task)
    offset = current_offset(task, "serve")
    base = task._service_k_due_at - task._service_j_sent_at
    task._service_k_due_at += offset
    task._lw_serve_trial = {"offset": offset, "delay": base + offset, "test": test}
    task.log_info(
        f"service is ours (toss {after_j:.2f}s after J); K at {base + offset:.3f}s"
        + (f" (timing test offset {offset:+.3f})" if test else "")
    )


def lw_reset_serve_trial(task) -> None:
    task._lw_serve_trial = None


def lw_serve_k_sent(task, k_at: float) -> None:
    trial = getattr(task, "_lw_serve_trial", None)
    task._lw_serve_trial = None
    if trial is not None:
        task._lw_serve_result = {"k_at": k_at, "trial": trial, "frames": 0, "best": 0,
                                 "last_frame": None, "crops": [], "pixels": []}


def lw_watch_serve_result(task, now: float) -> None:
    pending = getattr(task, "_lw_serve_result", None)
    if pending is None:
        return
    elapsed = now - pending["k_at"]
    start, end = SERVE_BURST_WINDOW
    if elapsed < start:
        return
    if elapsed <= end:
        frame = getattr(task, "frame", None)
        if frame is None or frame is pending["last_frame"]:
            return
        pending["last_frame"] = frame
        pending["frames"] += 1
        pixels = serve_burst_pixels(frame)
        pending["best"] = max(pending["best"], pixels)
        pending.setdefault("pixels", []).append(pixels)
        pending.setdefault("crops", []).append(result_crop(frame))
        if pending["best"] < SERVE_BURST_MIN_PIXELS:
            return
    task._lw_serve_result = None
    trial = pending["trial"]
    if pending["frames"] == 0:
        task.log_info("volleyball serve result: unchecked, no frames after K")
        record_volleyball_frame(task, "serve_result", perfect=None, **trial)
        return
    perfect = pending["best"] >= SERVE_BURST_MIN_PIXELS
    stats = getattr(task, "_lw_serve_stats", None) or [0, 0]
    stats[0] += perfect
    stats[1] += 1
    task._lw_serve_stats = stats
    task.info_set("完美发球", f"{stats[0]}/{stats[1]}")
    verdict = "perfect" if perfect else "notperfect"
    image = save_result_frames(
        task, "serve", f"{verdict}_{pending['best']}px", pending.get("crops")
    )
    task.log_info(
        f"volleyball serve result: {'perfect' if perfect else 'not perfect'}, gold outline "
        f"{pending['best']}px in {pending['frames']} frames {pending.get('pixels', [])}; "
        f"K at {trial['delay']:.3f}s; perfect {stats[0]}/{stats[1]}"
        + (f" [{image}]" if image else "")
    )
    record_volleyball_frame(
        task, "serve_result", perfect=perfect, outline=pending["best"],
        frames=pending["frames"], pixels=pending.get("pixels", []), image=image or None,
        venue=timing_venue(task), **trial,
    )
    record_timing_result(task, "serve", trial, perfect)


# ---- spike -------------------------------------------------------------------------


def lw_spike_trial(task) -> dict:
    """The K delay after the cue clears for this spike (the base plus the test tier)."""
    test = timing_test_on(task)
    offset = current_offset(task, "spike")
    base = getattr(task, "SPIKE_DELAY_AFTER_CLEAR_SECONDS", 0.6)
    return {"offset": offset, "delay": base + offset, "test": test}
