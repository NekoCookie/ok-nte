"""[lw] Leave balls landing near the teammate to the teammate instead of racing for them."""

from __future__ import annotations

import time
from dataclasses import dataclass

import cv2
import numpy as np

from src.lw.volleyball_diagnostics import record_volleyball_frame

# The controlled player's ground ring and the landing marker both sit on the lower court.
# The bottom strip is excluded: the green network-latency bars there merged into the ring.
LANDING_SEARCH_ROI = (0.0, 0.70, 0.86, 0.97)
# Ring: green (OpenCV H~70, S~77, V~210 on the supplied 2000x1125 screenshots).
# Once the camera pulls back mid-rally the ring turns thin and pale: S 27-54 (median 38) on
# the 2026-11-17 理想馆 snapshots, so S>=45 missed the ring whenever the marker was up and
# 薄荷's balls were raced. Over 365 logged snapshots S>=14 still found only real rings;
# 22 keeps headroom for full-resolution floor noise the downscaled snapshots smooth out.
RING_HSV = ((50, 22, 140), (88, 255, 255))
# Marker: H~105, V>=237; the same-hue court lines never exceeded V 210.
MARKER_HSV = ((96, 60, 228), (112, 200, 255))
RING_MIN_AREA_RATIO = 0.00005
# Observed ring widths: 0.10-0.17 of the screen width; a 0.28 box was merged clutter.
RING_WIDTH_RATIO = (0.06, 0.22)
# Half width / half height measured 3.68-3.82 on unoccluded rings; legs often hide the
# top arc, so the height comes from the width instead of the clipped box.
RING_ASPECT = 3.75
MARKER_MIN_AREA_RATIO = 0.00006
MARKER_MAX_AREA_RATIO = 0.0012
MARKER_ASPECT = (2.0, 7.0)
# Far marker pieces (see find_far_marker); fractions of the frame area / width.
FAR_MARKER_HSV = ((96, 40, 210), (112, 200, 255))
FAR_MARKER_PART_AREA_RATIO = (0.000004, 0.0004)
FAR_MARKER_RING_MIN_AREA_RATIO = 0.00002  # whole mid-court rings measured 208-221px
FAR_MARKER_DOT_ASPECT = 2.0
FAR_MARKER_DOT_MIN_V = 240
FAR_MARKER_MAX_GAP = 1.2  # of the dot width
FAR_MARKER_END_RATIO = 2.5  # farther end / nearer end, centre to centre
FAR_MARKER_SPAN_RATIO = (0.012, 0.06)  # observed 62-91px at 2560 wide
# The ring is a ground circle: offsets divided by its half axes are ground distances in
# ring radii, so depth foreshortening does not shrink the teammate side.
# Teammate (薄荷): her cyan hair says who she is and her brown wooden-heel sandals say where
# her feet are; the camera sits at head height, so the hair alone cannot give ground depth.
TEAMMATE_SEARCH_ROI = (0.0, 0.25, 0.86, 0.97)
TEAMMATE_ANALYSIS_WIDTH = 1280
# Hair: H 93-99, S~227, V 144-225; sea (H~104, S<140) and umbrella teal (S~98) stay out.
HAIR_HSV = ((90, 180, 120), (100, 255, 255))
HAIR_AREA_RATIO = (0.00013, 0.009)
HAIR_MAX_ASPECT = 3.0
# Heels: dark brown; skin is far brighter and sand shadows are unsaturated.
SHOE_HSV = ((0, 60, 40), (25, 200, 150))
SHOE_AREA_RATIO = (0.000005, 0.00018)
SHOE_MIN_FILL = 0.35  # dark leg outlines are thin lines, heels are compact
SHOE_BELOW_HAIR_RATIO = 0.08  # of the frame height
SHOE_SIDE_RATIO = 0.09  # of the frame width, either side of the hair
# A heel has her leg right above it; the in-flight ball's shadow on the floor is just as
# dark-brown but has bare floor above (live run 2026-11-24: the shadow, lower than her real
# heels, was taken as her feet and a 2.9-radii ball turned into a 4.3-radii one for us).
# Replayed over 540 logged snapshots it dropped both ball shadows and mostly wrong picks
# (floor under 残虹's skirt, a scoreboard); real heels lost were cut by the screen edge.
SKIN_HSV = ((0, 40, 150), (25, 160, 255))  # legs: H~6-11, S~67-100, V~210
# The dark blob is often just the sole's edge, so the box reaches a fixed height above it.
SHOE_LEG_BOX = (0.03, 0.012)  # height above the blob, side padding; of the frame height/width
SHOE_LEG_MIN_RATIO = 0.5
# Our own heels sit inside our ring; anything there is never the teammate.
OWN_SHOE_RADII = (0.8, 4.0, 2.0)  # |dx| <= 0.8 rx, -4 ry <= dy <= 2 ry
# Wooden loungers behind the far sideline share the heel color; live run 2026-11-02 put
# them at y 0.56-0.66 while real teammate feet were 0.73-0.80. Missing her is safe (keys
# keep going), a wrong spot is not, so the floor stays on the conservative side.
TEAMMATE_FEET_MIN_Y = 0.68
# Closer than this the two players overlap and who-is-who is unreliable: keep pressing.
TEAMMATE_MIN_RADII = 2.0
CONF_SELF_MARGIN = "偏向自己接的余量(环半径)"
# Live run 2026-11-03: a landing 2.13 vs 2.15 radii away flipped four times in half a
# second; near-ties stay ours.
SELF_MARGIN_RADII = 0.5
SELF_MARGIN_RANGE = (0.0, 5.0)
# A landing far from both players is ours too. Live run 2026-11-02: landings the teammate
# clearly took were 0.7-3.1 radii from her feet; 5+ radii were balls far from everyone.
CONF_TEAMMATE_REACH = "队友接球范围(环半径)"
TEAMMATE_REACH_RADII = 3.0
TEAMMATE_REACH_RANGE = (0.5, 10.0)
LANDING_CONFIG_DEFAULTS = {
    CONF_TEAMMATE_REACH: TEAMMATE_REACH_RADII,
    CONF_SELF_MARGIN: SELF_MARGIN_RADII,
}
LANDING_CONFIG_DESCRIPTIONS = {
    CONF_TEAMMATE_REACH: "落点离薄荷的脚不超过这个距离(以绿环半径为单位)时才可能让给她; 离双方都远的球由自己接; "
    "可设置0.5到10.0, 默认3.0; 调小则自己接得更多",
    CONF_SELF_MARGIN: "落点离薄荷的脚要比离自己的绿环中心近出这么多(以绿环半径为单位), 才暂停 J/K 让给薄荷; "
    "可设置0.0到5.0, 默认0.5即离双方差不多远时自己接; 调大则自己接得更多. 日志 volleyball landing 一行会打印两个距离供参考",
}
# One reading takes ~8ms at 2560x1440; rally keys are at least 0.1s apart anyway.
LANDING_CHECK_INTERVAL = 0.1
# Whatever cannot be judged is received by us, except right after leaving a ball to the
# teammate: live run 2026-11-03 resumed J within 0.1s in 5 of 7 yields because she stepped
# onto the marker (or our hair hid her heels). That ball stays hers until the marker shows
# up within this many radii of us, a fresh reading says it is ours, or the marker has been
# gone for the hold time. While the marker stays up away from us the hold does not run out:
# live run 2026-11-24 理想馆, 薄荷 jumped by the marker 7.3 radii from us, her feet left the
# ground and vanished, the 1s hold expired and 残虹 ran in from outside the court with 12 J.
LANDING_HOLD_SECONDS = 1.0
LANDING_OURS_RADII = 2.0
# The diagnostic court crop cuts the left and bottom edges where rings and markers often
# are, so every logged landing decision also keeps an annotated whole-screen snapshot.
LANDING_SNAPSHOT_WIDTH = 1280
# 300 ran out 27 minutes into a 2-hour run (2026-11-10).
LANDING_SNAPSHOT_LIMIT = 1500


@dataclass(frozen=True)
class LandingReading:
    ring: tuple[float, float, float, float] | None = None  # cx, cy, rx, ry in pixels
    marker: tuple[float, float] | None = None
    distance_radii: float | None = None  # marker to our ring center
    teammate: tuple[float, float] | None = None  # teammate's feet in pixels
    teammate_radii: float | None = None  # teammate's feet to our ring center
    marker_teammate_radii: float | None = None  # marker to the teammate's feet

    @property
    def decided(self) -> bool:
        """Marker and both players located, and the players are apart enough to tell."""
        return (
            self.marker_teammate_radii is not None
            and self.teammate_radii >= TEAMMATE_MIN_RADII
        )

    def leave_to_teammate(self, margin_radii: float, reach_radii: float = TEAMMATE_REACH_RADII) -> bool:
        return (
            self.decided
            and self.marker_teammate_radii <= reach_radii
            and self.marker_teammate_radii + margin_radii < self.distance_radii
        )

    def describe(self) -> str:
        if self.marker is None:
            return "marker hidden"
        us = "?" if self.distance_radii is None else f"{self.distance_radii:.2f}"
        text = f"marker ({self.marker[0]:.0f},{self.marker[1]:.0f}) to us {us}"
        if self.teammate is None:
            return text + ", teammate feet not found"
        text += (
            f", teammate feet ({self.teammate[0]:.0f},{self.teammate[1]:.0f}) "
            f"{self.teammate_radii:.2f} from us, marker to teammate {self.marker_teammate_radii:.2f}"
        )
        return text if self.decided else text + " (players overlap)"


def _mask(hsv, bounds):
    low, high = bounds
    return cv2.inRange(hsv, np.array(low, np.uint8), np.array(high, np.uint8))


def analyze_landing(frame) -> LandingReading:
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.size == 0:
        return LandingReading()
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = LANDING_SEARCH_ROI
    ox, oy = round(x0 * w), round(y0 * h)
    region = frame[oy:round(y1 * h), ox:round(x1 * w), :3]
    if region.size == 0:
        return LandingReading()
    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    area = w * h

    # Legs split the ring into arcs: grow from the largest arc, joining only arcs that lie
    # next to it, so unrelated green elsewhere on screen never widens the ring.
    count, _, stats, _ = cv2.connectedComponentsWithStats(_mask(hsv, RING_HSV))
    arcs = sorted(
        (s for s in stats[1:count] if s[4] >= area * RING_MIN_AREA_RATIO),
        key=lambda s: s[4], reverse=True,
    )
    ring = None
    if arcs:
        left, top = arcs[0][0], arcs[0][1]
        right, bottom = left + arcs[0][2], top + arcs[0][3]
        grown = True
        while grown:
            grown = False
            reach_x = max(right - left, w * 0.08)
            reach_y = max(bottom - top, h * 0.03)
            for x, y, bw, bh, _ in arcs:
                if (
                    x >= left and y >= top and x + bw <= right and y + bh <= bottom
                ) or not (
                    x <= right + reach_x and x + bw >= left - reach_x
                    and y <= bottom + reach_y and y + bh >= top - reach_y
                ):
                    continue
                new = (min(left, x), min(top, y), max(right, x + bw), max(bottom, y + bh))
                if new[2] - new[0] > w * RING_WIDTH_RATIO[1]:
                    continue
                left, top, right, bottom = new
                grown = True
        width = right - left
        if (
            w * RING_WIDTH_RATIO[0] <= width <= w * RING_WIDTH_RATIO[1]
            and width >= 2.2 * (bottom - top)
        ):
            rx = width / 2
            # The front (bottom) arc is the one least often hidden by the legs.
            ry = rx / RING_ASPECT
            ring = (ox + (left + right) / 2, oy + bottom - ry, rx, ry)

    count, labels, stats, centers = cv2.connectedComponentsWithStats(_mask(hsv, MARKER_HSV))
    marker = None
    best = 0
    for i in range(1, count):
        x, y, bw, bh, a = stats[i]
        if not (area * MARKER_MIN_AREA_RATIO <= a <= area * MARKER_MAX_AREA_RATIO):
            continue
        if not (MARKER_ASPECT[0] <= bw / max(1, bh) <= MARKER_ASPECT[1]):
            continue
        # The marker is a ring around a separate dot; plain bright blue patches are not.
        cx, cy = x + bw / 2, y + bh / 2
        has_dot = any(
            j != i
            and abs(centers[j][0] - cx) <= bw * 0.2
            and abs(centers[j][1] - cy) <= bh * 0.3
            and stats[j][2] < bw * 0.6
            for j in range(1, count)
        )
        if has_dot and a > best:
            best = a
            marker = (ox + cx, oy + cy)
    if marker is None:
        far = find_far_marker(hsv, area, w)
        if far is not None:
            marker = (ox + far[0], oy + far[1])

    if not (ring and marker):
        return LandingReading(ring, marker)
    cx, cy, rx, ry = ring

    def radii(a, b):
        return float(np.hypot((a[0] - b[0]) / rx, (a[1] - b[1]) / ry))

    distance = radii(marker, ring)
    feet = find_teammate_feet(frame, ring)
    if feet is None:
        return LandingReading(ring, marker, distance)
    return LandingReading(ring, marker, distance, feet, radii(feet, ring), radii(marker, feet))


def find_far_marker(hsv, area, frame_width) -> tuple[float, float] | None:
    """A distant landing marker the strict test misses; returns its centre dot.

    2026-11-17 理想馆 full-resolution strips, two shapes:
    - mid-court: the ring is whole but 208-221px, just under the strict minimum area;
    - back court: the thin front and back arcs fall below MARKER_HSV, leaving a left end,
      the dot and a right end of 20-130px each in one row.
    Either way 残虹 dashed for balls landing at 薄荷's feet.
    """
    count, labels, stats, centers = cv2.connectedComponentsWithStats(_mask(hsv, FAR_MARKER_HSV))
    low, high = (area * r for r in FAR_MARKER_PART_AREA_RATIO)
    parts = [i for i in range(1, count) if low <= stats[i][4] <= high]
    span_low, span_high = (r * frame_width for r in FAR_MARKER_SPAN_RATIO)

    def glows(i):
        # The dot glows (V90 243-255 on 30 real markers); the beach court's blue boundary
        # beam, cut into segments by its dark ticks, stays at V90 211-234.
        return np.percentile(hsv[labels == i][:, 2], 90) >= FAR_MARKER_DOT_MIN_V

    best, best_area = None, 0
    for r in range(1, count):
        x, y, bw, bh, a = (int(v) for v in stats[r])
        if not (area * FAR_MARKER_RING_MIN_AREA_RATIO <= a <= area * MARKER_MAX_AREA_RATIO):
            continue
        if not (MARKER_ASPECT[0] <= bw / max(1, bh) <= MARKER_ASPECT[1] and span_low <= bw <= span_high):
            continue
        cx, cy = x + bw / 2, y + bh / 2
        for d in parts:
            if (
                d != r and stats[d][2] < bw * 0.6
                and abs(centers[d][0] - cx) <= bw * 0.2 and abs(centers[d][1] - cy) <= bh * 0.3
                and a > best_area and glows(d)
            ):
                best, best_area = (float(centers[d][0]), float(centers[d][1])), a
    if best is not None:
        return best

    found = _dot_between_ends(hsv, labels, stats, centers, parts, span_low, span_high)
    if found is not None:
        return found
    # 2026-11-24 理想馆: a far ring flat enough that its pale arcs touch the dot is one blob
    # under FAR_MARKER_HSV, while the strict mask still shows left end, dot and right end.
    count, labels, stats, centers = cv2.connectedComponentsWithStats(_mask(hsv, MARKER_HSV))
    parts = [i for i in range(1, count) if low <= stats[i][4] <= high]
    return _dot_between_ends(hsv, labels, stats, centers, parts, span_low, span_high)


def _dot_between_ends(hsv, labels, stats, centers, parts, span_low, span_high):
    """A glowing flat dot with a ring end on each side in the same row; returns the dot."""

    def glows(i):
        return np.percentile(hsv[labels == i][:, 2], 90) >= FAR_MARKER_DOT_MIN_V

    best, best_area = None, 0
    for c in parts:
        x, y, bw, bh, a = (int(v) for v in stats[c])
        if bw < FAR_MARKER_DOT_ASPECT * bh or a <= best_area:
            continue
        cx, cy = x + bw / 2, y + bh / 2

        def nearest_end(left):
            # An end lies beyond the dot's edge by its centre; its box may overlap the dot
            # (seen: a left end reaching 15px into a 22px dot).
            ends = []
            for p in parts:
                px, py, pw, ph, _ = (int(v) for v in stats[p])
                if p == c or abs(py + ph / 2 - cy) > max(bh, ph):
                    continue
                pcx = px + pw / 2
                if (pcx >= x) if left else (pcx <= x + bw):
                    continue
                gap = x - (px + pw) if left else px - (x + bw)
                if gap <= FAR_MARKER_MAX_GAP * bw:
                    ends.append((abs(pcx - cx), p))
            return min(ends) if ends else None

        left, right = nearest_end(True), nearest_end(False)
        if not (left and right):
            continue
        if max(left[0], right[0]) > FAR_MARKER_END_RATIO * min(left[0], right[0]):
            continue  # the two ends sit roughly symmetrically around the dot
        span = stats[right[1]][0] + stats[right[1]][2] - stats[left[1]][0]
        if not (span_low <= span <= span_high) or not glows(c):
            continue
        best, best_area = (cx, cy), a
    return best


def find_teammate_feet(frame, ring) -> tuple[float, float] | None:
    """Teammate's feet: the lowest brown heel below a cyan hair blob, ours excluded."""
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = TEAMMATE_SEARCH_ROI
    ox, oy = round(x0 * w), round(y0 * h)
    region = frame[oy:round(y1 * h), ox:round(x1 * w), :3]
    if region.size == 0:
        return None
    scale = min(1.0, TEAMMATE_ANALYSIS_WIDTH / w)
    if scale < 1.0:
        region = cv2.resize(region, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    area = w * h * scale * scale

    def blobs(bounds, area_ratio):
        count, _, stats, _ = cv2.connectedComponentsWithStats(_mask(hsv, bounds))
        return [
            (ox + x / scale, oy + y / scale, bw / scale, bh / scale, a)
            for x, y, bw, bh, a in stats[1:count]
            if area * area_ratio[0] <= a <= area * area_ratio[1]
        ]

    skin = _mask(hsv, SKIN_HSV)

    def leg_above(x, y, bw, bh):
        pad = SHOE_LEG_BOX[1] * w
        left, right = round((x - ox - pad) * scale), round((x - ox + bw + pad) * scale)
        top = round((y - oy) * scale)
        box = skin[max(0, top - round(SHOE_LEG_BOX[0] * h * scale)):top, max(0, left):right]
        # A leg is a vertical run: count rows holding skin, so floor beside it cannot dilute.
        return box.size > 0 and (np.count_nonzero(box, axis=1) >= 2).mean() >= SHOE_LEG_MIN_RATIO

    hair = [
        b for b in blobs(HAIR_HSV, HAIR_AREA_RATIO)
        if b[2] <= HAIR_MAX_ASPECT * b[3] and b[3] <= HAIR_MAX_ASPECT * b[2]
    ]
    if not hair:
        return None
    rcx, rcy, rx, ry = ring
    side_x, own_up, own_down = OWN_SHOE_RADII
    shoes = []
    for x, y, bw, bh, a in blobs(SHOE_HSV, SHOE_AREA_RATIO):
        if bh > 1.5 * bw or a / (scale * scale) < SHOE_MIN_FILL * bw * bh:
            continue
        sx, sy = x + bw / 2, y + bh
        if sy < TEAMMATE_FEET_MIN_Y * h:
            continue
        if abs(sx - rcx) <= side_x * rx and -own_up * ry <= sy - rcy <= own_down * ry:
            continue
        if not leg_above(x, y, bw, bh):
            continue
        shoes.append((sx, sy))
    # Umbrella stripes can pass the hair colors too: the hair that has heels under it wins.
    for x, y, bw, bh, _ in sorted(hair, key=lambda b: b[4], reverse=True):
        hx = x + bw / 2
        below = [
            (sx, sy) for sx, sy in shoes
            if sy >= y + SHOE_BELOW_HAIR_RATIO * h and abs(sx - hx) <= SHOE_SIDE_RATIO * w
        ]
        if below:
            return max(below, key=lambda p: p[1])
    return None


def _setting(task, key, default, bounds) -> float:
    try:
        value = float(task.config.get(key, default))
    except (TypeError, ValueError):
        return default
    return value if bounds[0] <= value <= bounds[1] else default


def landing_self_margin(task) -> float:
    return _setting(task, CONF_SELF_MARGIN, SELF_MARGIN_RADII, SELF_MARGIN_RANGE)


def landing_teammate_reach(task) -> float:
    return _setting(task, CONF_TEAMMATE_REACH, TEAMMATE_REACH_RADII, TEAMMATE_REACH_RANGE)


def validate_landing_config(key, value) -> str | None:
    bounds = {CONF_SELF_MARGIN: SELF_MARGIN_RANGE, CONF_TEAMMATE_REACH: TEAMMATE_REACH_RANGE}.get(key)
    if bounds is None:
        return None
    low, high = bounds
    error = f"{key}必须在{low}到{high}之间"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return error
    return None if low <= number <= high else error


def save_landing_snapshot(task, reading, label) -> str:
    """Annotated whole-screen image beside the diagnostics; returns a log suffix."""
    recorder = getattr(task, "_lw_volleyball_recorder", None)
    frame = getattr(task, "frame", None)
    if recorder is None or getattr(recorder, "error", None) or not isinstance(frame, np.ndarray):
        return ""
    count = getattr(recorder, "lw_landing_snapshots", 0)
    if not isinstance(count, int) or count >= LANDING_SNAPSHOT_LIMIT:
        return ""
    recorder.lw_landing_snapshots = count + 1
    scale = min(1.0, LANDING_SNAPSHOT_WIDTH / frame.shape[1])
    image = cv2.resize(frame[:, :, :3], None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

    def point(p):
        return round(p[0] * scale), round(p[1] * scale)

    if reading.ring:
        cx, cy, rx, ry = reading.ring
        cv2.ellipse(image, point((cx, cy)), point((rx, ry)), 0, 0, 360, (0, 255, 0), 2)
    if reading.marker:
        cv2.circle(image, point(reading.marker), 8, (255, 0, 0), 2)
    if reading.teammate:
        cv2.circle(image, point(reading.teammate), 8, (0, 0, 255), 2)
    name = f"landing_{count + 1:04d}_{label}.jpg"
    try:
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            return ""
        encoded.tofile(recorder.root / name)
    except (OSError, ValueError, cv2.error):
        return ""
    return f" [{name}]"


# Diagnostics (user 2026-11-09: six opening rallies of 23:24 raced 薄荷 without a single
# landing reading, and nothing said whether the ring or the marker was missing).
LANDING_RALLY_GAP_SECONDS = 1.5  # no rally-key turn for this long: the rally is over
LANDING_DIAG_SNAPSHOTS_PER_RALLY = 3
LANDING_DIAG_SNAPSHOT_SPACING = 0.8
LANDING_RALLY_COUNTERS = (
    "checks", "ring", "marker", "both", "feet", "decided", "overlap", "yields", "faint",
)
# User 2026-11-17: 理想馆, a back-court landing beside 薄荷 was visible for 0.6s before 残虹
# dashed for it, yet MARKER_HSV never matched: the far marker was smaller and paler (S~50
# against S>=60). The 512px diagnostic court crops blur it into a smudge, so a pale-blue
# candidate the strict marker test rejects keeps a lossless full-resolution landing strip.
FAINT_MARKER_HSV = ((94, 18, 215), (114, 255, 255))
FAINT_MARKER_AREA_RATIO = (0.00001, 0.0012)
FAINT_MARKER_ASPECT = (2.0, 7.0)
# The far marker was ~55x14px at 2560 wide; floor specks are under 30px and, without this,
# triggered on 39% of that match's frames and used up the per-rally quota at rally start.
FAINT_MARKER_MIN_WIDTH_RATIO = 0.008
FAINT_MARKER_PER_RALLY = 3
FAINT_MARKER_SPACING = 0.3
FAINT_MARKER_LIMIT = 300


def _flush_landing_rally(task) -> None:
    rally = getattr(task, "_lw_landing_rally", None)
    task._lw_landing_rally = None
    if not rally or not rally["checks"]:
        return
    counts = ", ".join(f"{name} {rally[name]}" for name in LANDING_RALLY_COUNTERS)
    task.log_info(f"volleyball landing rally summary: {counts}")
    record_volleyball_frame(
        task, "landing_rally", **{name: rally[name] for name in LANDING_RALLY_COUNTERS}
    )


def has_faint_marker(frame) -> bool:
    """A pale-blue blob in the landing strip that could be a far landing marker."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.size == 0:
        return False
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = LANDING_SEARCH_ROI
    region = frame[round(y0 * h):round(y1 * h), round(x0 * w):round(x1 * w), :3]
    if region.size == 0:
        return False
    count, _, stats, _ = cv2.connectedComponentsWithStats(
        _mask(cv2.cvtColor(region, cv2.COLOR_BGR2HSV), FAINT_MARKER_HSV)
    )
    low, high = (w * h * r for r in FAINT_MARKER_AREA_RATIO)
    return any(
        low <= a <= high
        and bw >= FAINT_MARKER_MIN_WIDTH_RATIO * w
        and FAINT_MARKER_ASPECT[0] <= bw / max(1, bh) <= FAINT_MARKER_ASPECT[1]
        for _, _, bw, bh, a in stats[1:count]
    )


def save_landing_strip(task, label) -> str:
    """Lossless full-resolution landing strip; JPEG chroma subsampling would wash out a
    marker a few pixels tall. Returns the file name or ''."""
    recorder = getattr(task, "_lw_volleyball_recorder", None)
    frame = getattr(task, "frame", None)
    if recorder is None or getattr(recorder, "error", None) or not isinstance(frame, np.ndarray):
        return ""
    count = getattr(recorder, "lw_landing_strips", 0)
    if not isinstance(count, int) or count >= FAINT_MARKER_LIMIT:
        return ""
    recorder.lw_landing_strips = count + 1
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = LANDING_SEARCH_ROI
    strip = frame[round(y0 * h):round(y1 * h), round(x0 * w):round(x1 * w), :3]
    name = f"strip_{count + 1:04d}_{label}.png"
    try:
        ok, encoded = cv2.imencode(".png", strip)
        if not ok:
            return ""
        encoded.tofile(recorder.root / name)
    except (OSError, ValueError, cv2.error):
        return ""
    return name


def _note_faint_marker(task, reading: LandingReading, rally, now: float) -> None:
    if reading.marker is not None or rally.get("strips", 0) >= FAINT_MARKER_PER_RALLY:
        return
    last = rally.get("strip_at")
    if last is not None and now - last < FAINT_MARKER_SPACING:
        return
    if not has_faint_marker(getattr(task, "frame", None)):
        return
    rally["faint"] += 1
    rally["strip_at"] = now
    rally["strips"] = rally.get("strips", 0) + 1
    label = "faint_noring" if reading.ring is None else "faint"
    name = save_landing_strip(task, label)
    if name:
        task.log_info(f"volleyball landing: pale-blue blob the marker test rejected; ring "
                      f"{'missing' if reading.ring is None else 'found'} [{name}]")


def _note_landing_reading(task, reading: LandingReading, now: float, far: bool) -> None:
    last = getattr(task, "_lw_landing_rally_at", None)
    task._lw_landing_rally_at = now
    if last is None or now - last >= LANDING_RALLY_GAP_SECONDS:
        _flush_landing_rally(task)
    rally = getattr(task, "_lw_landing_rally", None)
    if rally is None:
        rally = dict.fromkeys(LANDING_RALLY_COUNTERS, 0)
        rally["snapshot_at"] = None
        task._lw_landing_rally = rally
    rally["checks"] += 1
    rally["ring"] += reading.ring is not None
    rally["marker"] += reading.marker is not None
    rally["both"] += reading.distance_radii is not None
    rally["feet"] += reading.teammate is not None
    rally["decided"] += reading.decided
    rally["overlap"] += reading.teammate_radii is not None and not reading.decided
    rally["yields"] += far
    _note_faint_marker(task, reading, rally, now)
    if reading.decided or rally.get("snapshots", 0) >= LANDING_DIAG_SNAPSHOTS_PER_RALLY:
        return
    if rally["snapshot_at"] is not None and now - rally["snapshot_at"] < LANDING_DIAG_SNAPSHOT_SPACING:
        return
    if reading.ring is None:
        label = "noring"
    elif reading.marker is None:
        return  # the ball is usually just on the other side; nothing to learn
    elif reading.teammate is None:
        label = "nofeet"
    else:
        label = "overlap"
    rally["snapshot_at"] = now
    rally["snapshots"] = rally.get("snapshots", 0) + 1
    save_landing_snapshot(task, reading, f"diag_{label}")


def lw_rally_keys_allowed(task) -> bool:
    """False while the current ball is left to the teammate."""
    if not task.config.get(getattr(task, "CONF_LANDING_YIELD", ""), True):
        return True
    now = time.monotonic()
    if now - getattr(task, "_lw_landing_checked_at", -1.0) < LANDING_CHECK_INTERVAL:
        return not getattr(task, "_lw_landing_far", False)
    task._lw_landing_checked_at = now
    reading = analyze_landing(getattr(task, "frame", None))
    margin = landing_self_margin(task)
    reach = landing_teammate_reach(task)
    held = getattr(task, "_lw_landing_far", False)
    if reading.decided:
        far = reading.leave_to_teammate(margin, reach)
    elif reading.distance_radii is not None and reading.distance_radii <= LANDING_OURS_RADII:
        far = False
    else:
        far = held and (
            reading.marker is not None
            or now - getattr(task, "_lw_landing_far_at", now) < LANDING_HOLD_SECONDS
        )
    if far and (reading.decided or reading.marker is not None):
        task._lw_landing_far_at = now  # the hold counts from the yielded marker's last sighting
    visible = reading.distance_radii is not None
    if visible and not getattr(task, "_lw_landing_marker_visible", False) and far == held:
        # A new landing marker without a decision change: still log what was measured.
        task.log_info(
            f"volleyball landing seen: {reading.describe()}; rally keys {'paused' if far else 'kept'}"
            + save_landing_snapshot(task, reading, "seen")
        )
    task._lw_landing_marker_visible = visible
    _note_landing_reading(task, reading, now, far)
    if far != held:
        task._lw_landing_far = far
        snapshot = save_landing_snapshot(task, reading, "yield" if far else "resume")
        if far:
            action = "leaving the ball to the teammate"
        elif reading.decided or reading.distance_radii is not None and reading.distance_radii <= LANDING_OURS_RADII:
            action = "rally keys resumed"
        else:
            action = "hold expired, rally keys resumed"
        task.log_info(f"volleyball landing {reading.describe()}; {action}{snapshot}")
        record_volleyball_frame(
            task, "landing_yield" if far else "landing_resume",
            distance=reading.distance_radii, teammate_distance=reading.marker_teammate_radii,
            teammate_radii=reading.teammate_radii, margin=margin, reach=reach,
            ring=reading.ring, marker=reading.marker, teammate=reading.teammate,
        )
    return not far
