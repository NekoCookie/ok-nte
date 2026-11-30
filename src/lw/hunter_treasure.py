"""[lw] 异象追猎走向 BOSS 宝箱: 先把镜头转向宝箱, 再交给通用的 walk_to_box 走过去。

宝箱在画面外时, 游戏把宝箱标记钉在屏幕中央附近, 旁边多画一个白色小三角指向真实方向
(2026-11-30 截图: 三角在标记右侧 = 宝箱在右边画面外, 在左下 = 宝箱在身后偏左)。
walk_to_box 只看标记坐标, 会把这个"指路标记"当成宝箱本身: 横移或倒退跑个不停, 撞墙也不停。
这里先认出指路三角, 按它的方向转身(点方向键让角色转向 + 中键把镜头摆回身后),
等标记不再带三角才开始走; 走的途中宝箱再跑出画面就停下重新转向。

同一个图标也标在活着的 BOSS 头上(2026-11-30 晚: BOSS 一时锁不到, 战斗被判结束, 标记其实是
BOSS)。所以走的途中一旦进入战斗, 先打完再接着找宝箱。标记上方的距离字("5m")不是三角:
三角按独立色块认, 色块中心要落在紧贴菱形外的一圈里, 距离字离得更远。
"""

import math
import time

import cv2
import numpy as np

# 2560 宽画面里实测: 三角中心离标记中心约 33px, 菱形外框半径约 22px, 距离字中心约 44px。
TRIANGLE_SEARCH_PX = 56
TRIANGLE_CENTER_RING_PX = (26, 39)
TRIANGLE_MIN_PIXELS = 25
TRIANGLE_MAX_PIXELS = 400
WHITE_LEVEL = 200
FACE_TURN_LIMIT = 4
# 宝箱在正前方但在画面上沿之外: 往前走一段再看。
FORWARD_STEP_SECONDS = 1.0
TREASURE_WALK_TOTAL_SECONDS = 30
TREASURE_WALK_FIGHTS = 2


class TreasureOffScreen(Exception):
    """走路途中宝箱跑出了画面, 需要停下重新转向。"""

    def __init__(self, direction):
        super().__init__(direction)
        self.direction = direction


def offscreen_direction(frame, box) -> float | None:
    """标记旁有指路三角时返回三角所在方向(度, 屏幕坐标: 0=右, 90=下, 180=左, 270=上), 否则 None。"""
    if frame is None or box is None:
        return None
    scale = frame.shape[1] / 2560
    reach = TRIANGLE_SEARCH_PX * scale
    r_in, r_out = (r * scale for r in TRIANGLE_CENTER_RING_PX)
    cx, cy = box.center()
    x0, x1 = int(max(0, cx - reach)), int(min(frame.shape[1], cx + reach + 1))
    y0, y1 = int(max(0, cy - reach)), int(min(frame.shape[0], cy + reach + 1))
    patch = frame[y0:y1, x0:x1]
    if patch.size == 0:
        return None
    white = (patch[..., :3].min(axis=2) >= WHITE_LEVEL).astype(np.uint8)
    count, _, stats, centroids = cv2.connectedComponentsWithStats(white, connectivity=8)
    area_scale = scale * scale
    best = None
    for label in range(1, count):
        pixels = stats[label, cv2.CC_STAT_AREA]
        if not TRIANGLE_MIN_PIXELS * area_scale <= pixels <= TRIANGLE_MAX_PIXELS * area_scale:
            continue
        dx, dy = centroids[label][0] + x0 - cx, centroids[label][1] + y0 - cy
        if r_in <= math.hypot(dx, dy) <= r_out and (best is None or pixels > best[0]):
            best = (pixels, dx, dy)
    if best is None:
        return None
    return math.degrees(math.atan2(best[2], best[1])) % 360


def turn_key(direction: float) -> str:
    """按三角方向选转身键: 右 d, 下(身后) s, 左 a, 上(正前方偏上) w。"""
    if direction < 45 or direction >= 315:
        return "d"
    if direction < 135:
        return "s"
    if direction < 225:
        return "a"
    return "w"


def face_boss_treasure(task) -> bool:
    """转身直到宝箱标记不再带指路三角; 找不到标记返回 False。"""
    for _ in range(FACE_TURN_LIMIT + 1):
        box = task.find_boss_treasure()
        if not box:
            return False
        direction = offscreen_direction(task.frame, box)
        if direction is None:
            return True
        key = turn_key(direction)
        if key == "w":
            task.log_info(f"宝箱在正前方画面上沿外(指路三角 {direction:.0f}°), 往前走一段")
            task.send_key("w", down_time=FORWARD_STEP_SECONDS)
            continue
        task.log_info(f"宝箱在画面外(指路三角 {direction:.0f}°), 按 {key} 转身")
        task.send_key(key, after_sleep=0.3)
        task.middle_click(after_sleep=1)
    return True


def walk_to_boss_treasure(task, walk_timeout: float) -> bool:
    """转向宝箱后走过去, 出现交互提示即成功; 途中宝箱跑出画面就重新转向, 总时长有上限。
    途中进入战斗(标记其实是还活着的 BOSS)就先打完, 再重新计时找宝箱。"""

    def find_on_screen():
        box = task.find_boss_treasure()
        if box and (direction := offscreen_direction(task.frame, box)) is not None:
            raise TreasureOffScreen(direction)
        return box

    def arrived_or_fighting():
        return task.find_interac() or task.in_combat()

    fights = 0
    deadline = time.time() + TREASURE_WALK_TOTAL_SECONDS
    while deadline - time.time() > 0:
        if task.in_combat():
            if fights >= TREASURE_WALK_FIGHTS:
                task.log_info(f"走向宝箱途中又进入战斗, 已打过 {fights} 次, 放弃")
                return False
            fights += 1
            task.log_info("走向宝箱途中进入战斗, BOSS 还活着, 先打完再找宝箱")
            task.combat_once(retarget_turn=False)
            deadline = time.time() + TREASURE_WALK_TOTAL_SECONDS
            continue
        if task.find_interac():
            return True
        if not face_boss_treasure(task):
            task.log_info("走向宝箱途中找不到宝箱标记")
            return False
        try:
            task.walk_to_box(
                find_on_screen,
                time_out=min(walk_timeout, max(0.5, deadline - time.time())),
                end_condition=arrived_or_fighting,
                y_offset=0.1,
                x_threshold=0.15,
            )
        except TreasureOffScreen as off:
            task.log_info(f"走向宝箱途中宝箱跑出画面(指路三角 {off.direction:.0f}°), 停下重新转向")
            continue
        if not task.in_combat():
            return bool(task.find_interac())
    return False
