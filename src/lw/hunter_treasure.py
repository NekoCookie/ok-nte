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
import os
import time

import cv2
import numpy as np

from ok import Logger

from src.Labels import Labels
from src.utils import clock

logger = Logger.get_logger(__name__)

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
# F 提示条: 粉色才能领, 灰色时按 F 不出领奖页面(2026-12-02 17:52/17:57 两次, 灰色提示按 5 秒没反应;
# 05:19 站在宝箱跟前时是粉色)。按 2560 宽量: 提示条在交互图标右侧, 粉色像素约占 38%, 灰色为 0。
PROMPT_BAR_OFFSET_PX = (5, 300)  # 交互图标右缘往右
PROMPT_BAR_INSET_PX = 20  # 图标上下各收进
PROMPT_PINK_MIN_RATIO = 0.15
# 用户观察(2026-12-02): 灰色提示多在黑羽开大处于魔女状态时(两张灰色现场图黑羽头像旁都挂着黑羽毛,
# 粉色的没有), 围着宝箱稍微挪一下就会变粉。灰色时先左右小步挪几下再看。
NUDGE_KEYS = ("a", "d", "d", "a")
NUDGE_SECONDS = 0.3
# 失败现场图存 logs 下: screenshots/ 每次启动会被清空, 用户重启后就看不到了。
DIAG_DIR = os.path.join("logs", "anomaly_hunter_diag")
DIAG_KEEP_FILES = 60
_diag_pruned = False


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
        # 灰色提示不算到达, 接着往宝箱走
        if box := find_active_interac(task):
            arrived.append(box)
            return box
        return task.in_combat()

    fights = 0
    searched = False
    deadline = clock.now() + TREASURE_WALK_TOTAL_SECONDS
    while deadline - clock.now() > 0:
        if task.in_combat():
            if fights >= TREASURE_WALK_FIGHTS:
                task.log_info(f"走向宝箱途中又进入战斗, 已打过 {fights} 次, 放弃")
                return False
            fights += 1
            task.log_info("走向宝箱途中进入战斗, BOSS 还活着, 先打完再找宝箱")
            task.combat_once(retarget_turn=False)
            deadline = clock.now() + TREASURE_WALK_TOTAL_SECONDS
            continue
        if find_active_interac(task):
            return True
        if not face_boss_treasure(task):
            # 就站在宝箱上(标记成了金圈认不到)但提示是灰的: 挪一下让它变粉
            if task.find_interac() and nudge_until_prompt_pink(task):
                return True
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
                time_out=min(walk_timeout, max(0.5, deadline - clock.now())),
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
            if find_active_interac(task):
                return True
            if prompt := interac_prompt(task):
                task.log_info(
                    f"走完交互提示仍是灰色(粉色占比 {_fmt(prompt_pink_ratio(task.frame, prompt))}), 接着走"
                )
                continue
            task.log_info(f"走完没出现交互提示, 最后看到: {describe_marker(find_treasure_marker(task))}")
            return False
    # 时间用完时提示还是灰的, 也交给领取那步试按 F, 领不到会记原因并存图
    if task.find_interac():
        task.log_info("走向宝箱时间用完, 交互提示仍是灰色, 试着领取")
        return True
    return False


def prompt_pink_ratio(frame, box) -> float | None:
    """交互图标右侧提示条里粉色像素的占比; 量不了返回 None。"""
    if not isinstance(frame, np.ndarray) or not all(
        hasattr(box, attr) for attr in ("x", "y", "width", "height")
    ):
        return None
    scale = frame.shape[1] / 2560
    x0 = int(box.x + box.width + PROMPT_BAR_OFFSET_PX[0] * scale)
    x1 = int(box.x + box.width + PROMPT_BAR_OFFSET_PX[1] * scale)
    inset = int(PROMPT_BAR_INSET_PX * scale)
    y0, y1 = int(box.y + inset), int(box.y + box.height - inset)
    bar = frame[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
    if bar.size == 0:
        return None
    hsv = cv2.cvtColor(bar[..., :3], cv2.COLOR_BGR2HSV)
    pink = (hsv[..., 0] >= 145) & (hsv[..., 0] <= 178) & (hsv[..., 1] >= 60) & (hsv[..., 2] >= 80)
    return float(pink.mean())


def _fmt(ratio) -> str:
    return "?" if ratio is None else f"{ratio:.2f}"


def prompt_active(frame, box) -> bool:
    """F 提示条是粉色(能领)。量不了时当作能领, 不挡住原来的流程。"""
    ratio = prompt_pink_ratio(frame, box)
    return ratio is None or ratio >= PROMPT_PINK_MIN_RATIO


def interac_prompt(task):
    """F 提示框; RU find_interac 返回列表 (2026-10-14 e7cb9484), 取第一个, 同 RU AnomalyHunter。"""
    interacs = task.find_interac()
    return interacs[0] if interacs else None


def find_active_interac(task):
    """认到 F 提示且提示条是粉色才返回提示框。"""
    box = interac_prompt(task)
    return box if box and prompt_active(task.frame, box) else None


def nudge_until_prompt_pink(task) -> bool:
    """交互提示是灰色时左右小步挪几下, 变粉色就返回 True。"""
    for key in NUDGE_KEYS:
        task.send_key(key, down_time=NUDGE_SECONDS, after_sleep=0.3)
        task.next_frame()
        if find_active_interac(task):
            task.log_info(f"按 {key} 挪了一下, 交互提示变粉色了")
            return True
    return False


def describe_marker(box) -> str:
    """一次找宝箱看到的东西, 写进日志: 标记中心、框高(34px=1.0倍模板)、相似度。"""
    if not box:
        return "无"
    cx, cy = box.center()
    confidence = getattr(box, "confidence", None)
    conf = f" 相似{confidence:.2f}" if isinstance(confidence, (int, float)) else ""
    return f"标记({cx:.0f},{cy:.0f}) 高{getattr(box, 'height', '?')}{conf}"


def save_diag_frame(frame, label: str) -> str | None:
    """把现场图存到 DIAG_DIR(只留最新 DIAG_KEEP_FILES 张), 返回文件名; 存不了返回 None。"""
    global _diag_pruned
    if not isinstance(frame, np.ndarray):
        return None
    if not _diag_pruned:
        from src.lw.diag_retention import prune_files

        prune_files(DIAG_DIR, keep=DIAG_KEEP_FILES)
        _diag_pruned = True
    now = time.time()  # wall clock: file name timestamp
    stamp = time.strftime("%m%d-%H%M%S", time.localtime(now)) + f".{int(now % 1 * 1000):03d}"
    name = f"{stamp}_{label}.png"
    try:
        os.makedirs(DIAG_DIR, exist_ok=True)
        ok, buffer = cv2.imencode(".png", frame)
        if not ok:
            return None
        buffer.tofile(os.path.join(DIAG_DIR, name))
    except OSError as error:
        logger.warning(f"anomaly hunter diag frame not saved: {error}")
        return None
    return name


def save_failure_frames(task, start_frame, label: str):
    """失败时存两张: 刚打完那一帧和失败时这一帧, 并把文件名写进日志。"""
    names = [
        save_diag_frame(start_frame, f"{label}_after_fight"),
        save_diag_frame(task.frame, f"{label}_at_failure"),
    ]
    task.log_info(f"异象追猎现场图: {DIAG_DIR} {', '.join(n for n in names if n) or '未保存'}")


def search_and_walk_to_treasure(task, walk_timeout: float) -> bool:
    """打完后找宝箱并走过去; 每一步看到什么都写日志, 失败时存现场图。"""
    start_frame = task.frame
    # 打完就站在宝箱旁时标记变成金圈认不到, F 提示已出现就直接去领(提示会闪, 多看几帧)
    prompt = task.wait_until(lambda: interac_prompt(task), time_out=1, raise_if_not_found=False)
    if prompt:
        if prompt_active(task.frame, prompt):
            task.log_info("打完已在宝箱旁(交互提示是粉色), 直接领取")
            return True
        task.log_info(
            f"打完交互提示已出现但是灰色(粉色占比 {_fmt(prompt_pink_ratio(task.frame, prompt))}),"
            f" 按 F 领不了, 先左右挪几下; 现场图: {save_diag_frame(task.frame, 'prompt_grey')}"
        )
        if nudge_until_prompt_pink(task):
            return True
        task.log_info("挪了几下提示还是灰色, 走向宝箱")

    looks = []
    boss_seen = []

    def look():
        if box := task.find_interac():
            looks.append("交互提示")
            return box
        # 打完后宝箱可能离得远, 标记变小, 也用小一号模板找(开打前的检查不用: BOSS 头上是同款图标)
        box = find_treasure_marker(task)
        looks.append(describe_marker(box))
        return box

    def boss_alive():
        if task.is_boss():
            boss_seen.append(True)
            return True
        return False

    found = task.rotate_and_find(look, boss_alive)
    task.log_info(f"打完找宝箱, 每次看到: {' | '.join(looks) or '未看'}")
    if not found:
        if boss_seen:
            task.log_warning("找宝箱时 BOSS 等级字还在, 战斗可能没真正结束, 没找到宝箱")
        else:
            task.log_warning("转了一圈没找到BOSS宝箱标记")
        save_failure_frames(task, start_frame, "treasure_not_found")
        return False

    task.log_warning("前往BOSS宝箱中")
    # 宝箱在画面外时先按指路三角转身再走, 走的途中跑出画面就重新转向
    if walk_to_boss_treasure(task, walk_timeout):
        return True
    task.log_warning("前往BOSS宝箱超时, 判定为失败")
    save_failure_frames(task, start_frame, "treasure_walk_failed")
    return False


def log_claim_page_missing(task) -> None:
    """[lw] The claim page did not open after F: log it with a scene image and the prompt colour.

    Diagnostics only; a failure here never changes the claim result.
    """
    task.log_warning("交互 5 秒没出现奖励领取页面")
    try:
        frame = task.frame
        task.log_info(
            f"现场图: {save_diag_frame(frame, 'claim_page_missing')}"
            f", 交互提示粉色占比: {prompt_pink_ratio(frame, interac_prompt(task))}"
        )
    except Exception as error:  # noqa: BLE001 - diagnostics must not break the claim flow
        task.log_info(f"领奖诊断未记录: {error}")
