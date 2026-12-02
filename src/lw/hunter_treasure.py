"""[lw] 异象追猎走向 BOSS 宝箱: 先把镜头转向宝箱, 再交给通用的 walk_to_box 走过去。

宝箱在画面外时, 游戏把宝箱标记钉在屏幕中央附近, 旁边多画一个白色小三角指向真实方向
(2026-11-30 截图: 三角在标记右侧 = 宝箱在右边画面外, 在左下 = 宝箱在身后偏左)。
walk_to_box 只看标记坐标, 会把这个"指路标记"当成宝箱本身: 横移或倒退跑个不停, 撞墙也不停。
这里先认出指路三角, 按它的方向转身(点方向键让角色转向 + 中键把镜头摆回身后),
等标记不再带三角才开始走; 走的途中宝箱再跑出画面就停下重新转向。

同一个图标也标在活着的 BOSS 头上(2026-11-30 晚: BOSS 一时锁不到, 战斗被判结束, 标记其实是
BOSS)。所以走的途中一旦进入战斗, 先打完再接着找宝箱。标记上方的距离字("5m")不是三角:
三角按独立色块认, 色块中心要落在紧贴菱形外的一圈里, 距离字离得更远。
这一圈按认到的标记大小缩放, 不按画面宽度: 宝箱远时标记变小, 距离字也贴得更近(2026-12-02 "21m")。

RU 的 find_boss_treasure 只试 1.0/0.9 倍模板, 远处(2026-12-02 刚传送过去, 宝箱 21m)的标记只有
0.8 倍大, 认不出就判失败; 这里认不到时再试小一号的模板, 还认不到就原地转一圈找一次。
"""

import math
import time

import cv2
import numpy as np

from src.Labels import Labels

# 2560 宽画面里实测(标记按 1.0 倍模板认到, 框高 34px): 三角中心离标记中心约 33px,
# 菱形外框半径约 22px, 距离字中心约 44px。下面的像素值都按框高 34px 写, 用时按实际框高缩放。
MARKER_BOX_HEIGHT_PX = 34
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
# RU 只试 1.0/0.9 倍; 宝箱 21m 时标记约 0.8 倍。0.7 倍会认到交互提示里的同款小图标, 那时已在宝箱旁。
FAR_MARKER_SCALES = (0.8, 0.7)


class TreasureOffScreen(Exception):
    """走路途中宝箱跑出了画面, 需要停下重新转向。"""

    def __init__(self, direction):
        super().__init__(direction)
        self.direction = direction


def offscreen_direction(frame, box) -> float | None:
    """标记旁有指路三角时返回三角所在方向(度, 屏幕坐标: 0=右, 90=下, 180=左, 270=上), 否则 None。"""
    if frame is None or box is None:
        return None
    height = getattr(box, "height", None)
    scale = height / MARKER_BOX_HEIGHT_PX if height else frame.shape[1] / 2560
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


def _find_far_marker(task):
    """用小一号的模板找宝箱标记(宝箱离得远时标记变小)。"""
    mat = cv2.cvtColor(task.get_feature_by_name(Labels.boss_treasure).mat, cv2.COLOR_BGR2GRAY)
    mat_h, mat_w = mat.shape[:2]
    for scale in FAR_MARKER_SCALES:
        template = cv2.resize(
            mat, (int(mat_w * scale), int(mat_h * scale)), interpolation=cv2.INTER_NEAREST
        )
        if result := task.find_one(
            feature_name=Labels.boss_treasure,
            template=template,
            box=task.pos.screen.main_viewport.to_box(),
            threshold=task.BOSS_TREASURE_THRESHOLD,
            frame_processor=lambda frame: cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY),
        ):
            return result
    return None


def find_treasure_marker(task):
    """先用 RU 的识别(近处), 认不到再试小一号模板(远处)。"""
    return task.find_boss_treasure() or _find_far_marker(task)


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
        box = find_treasure_marker(task)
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
        box = find_treasure_marker(task)
        if box and (direction := offscreen_direction(task.frame, box)) is not None:
            raise TreasureOffScreen(direction)
        return box

    arrived = []

    def arrived_or_fighting():
        # 记下走到时认到的交互提示: 提示会闪, 走完再认一次可能落空(2026-12-02 已站在宝箱旁仍判失败)
        if box := task.find_interac():
            arrived.append(box)
            return box
        return task.in_combat()

    fights = 0
    searched = False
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
            if searched or not task.rotate_and_find(
                lambda: task.find_interac() or find_treasure_marker(task), task.is_boss
            ):
                task.log_info("走向宝箱途中找不到宝箱标记")
                return False
            searched = True
            task.log_info("宝箱标记一时认不到, 原地转一圈找到了, 接着走")
            continue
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
        if arrived:
            return True
        if not task.in_combat():
            return bool(task.find_interac())
    return False
