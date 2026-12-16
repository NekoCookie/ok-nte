"""[lw] 临时诊断: 技能/大招冷却 OCR, LW 固定长条 vs RU 按框识别 (1e9f66d5) 逐帧对照.

用户 2026-12-17 同意加, 打一两场看两边是否有分歧后整个删除 (连同 lw_refresh_cd 里的一行调用).
只额外读一遍做对比, 不改变 LW 的冷却判断. 最多每 0.2 秒对比一次.
不一致时写一行日志, 并存冷却区域小图到 logs/cd_ocr_compare/<本次运行>/ (每次运行最多 200 张).
每对比 200 次在日志里汇总一次.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import cv2
from ok import Logger, get_bounding_box

from src.Labels import Labels
from src.utils import clock
from src.utils import game_filters as gf
from src.utils import image_utils as iu

logger = Logger.get_logger(__name__)

INTERVAL = 0.2
MAX_IMAGES = 200
SUMMARY_EVERY = 200
SAME_TOLERANCE = 0.15
# Saved crop covers the LW strip and both enlarged RU boxes.
CROP = (0.848, 0.875, 0.968, 0.924)
FOLDER = Path("logs") / "cd_ocr_compare"


class _State:
    def __init__(self):
        self.last_at = None
        self.total = 0
        self.lw_only = 0
        self.ru_only = 0
        self.differ = 0
        self.images = 0
        self.failed = False
        self.folder = FOLDER / datetime.now().strftime("%Y%m%d-%H%M%S")


def _state(task) -> _State:
    state = getattr(task, "_lw_cd_ocr_compare", None)
    if state is None:
        state = _State()
        task._lw_cd_ocr_compare = state
    return state


def ru_read(task, cd_regex, convert_cd) -> dict:
    """RU 1e9f66d5 的读法: 技能框/大招框各放大 1.5 倍, 框外涂白, 按框归属."""
    cd_boxes = [
        task.get_box_by_name(Labels.box_skill).scale(1.5),
        task.get_box_by_name(Labels.box_ultimate).scale(1.5),
    ]

    def process(image):
        return iu.mask_outside_boxes(gf.isolate_text_to_black(image), cd_boxes)

    texts = task.ocr(box=get_bounding_box(cd_boxes), frame_processor=process, match=cd_regex)
    result = {"skill": None, "ultimate": None}
    for name, box in zip(("skill", "ultimate"), cd_boxes):
        for text in box.in_boundary(texts):
            result[name] = convert_cd(text)
    return result


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= SAME_TOLERANCE


def _fmt(value) -> str:
    return "-" if value is None else f"{value:g}"


def compare(task, index: int, lw_cds: dict, cd_regex, convert_cd) -> None:
    """Read again the RU way and log where it disagrees with LW's reading of this frame."""
    state = _state(task)
    if state.failed:
        return
    now = clock.now()
    if state.last_at is not None and now - state.last_at < INTERVAL:
        return
    state.last_at = now
    try:
        ru_cds = ru_read(task, cd_regex, convert_cd)
    except Exception as error:  # noqa: BLE001 - a diagnostic must never break combat
        state.failed = True
        logger.warning(
            f"CD OCR 对照: RU 读法出错, 本次运行不再对照 {type(error).__name__}: {error}"
        )
        return
    state.total += 1
    diffs = []
    for box in ("skill", "ultimate"):
        lw, ru = lw_cds.get(box), ru_cds.get(box)
        if _same(lw, ru):
            continue
        if ru is None:
            state.lw_only += 1
        elif lw is None:
            state.ru_only += 1
        else:
            state.differ += 1
        diffs.append(f"{box} LW={_fmt(lw)} RU={_fmt(ru)}")
    if diffs:
        image = _save_crop(task, state, index, diffs)
        logger.info(f"CD OCR 对照不一致: char{index + 1} {'; '.join(diffs)}{image}")
    if state.total % SUMMARY_EVERY == 0:
        logger.info(
            f"CD OCR 对照累计: {state.total} 次, LW读到RU没读到 {state.lw_only}, "
            f"RU读到LW没读到 {state.ru_only}, 数值不同 {state.differ}"
        )


def _save_crop(task, state: _State, index: int, diffs: list[str]) -> str:
    frame = getattr(task, "frame", None)
    if frame is None or state.images >= MAX_IMAGES:
        return ""
    try:
        height, width = frame.shape[:2]
        x1, y1, x2, y2 = CROP
        crop = frame[int(y1 * height) : int(y2 * height), int(x1 * width) : int(x2 * width)]
        state.folder.mkdir(parents=True, exist_ok=True)
        tag = "_".join(d.replace(" ", "").replace("=", "") for d in diffs)
        path = state.folder / f"{state.images:03d}_char{index + 1}_{tag}.png"
        cv2.imwrite(str(path), crop)
        state.images += 1
        return f" | {path.as_posix()}"
    except Exception as error:  # noqa: BLE001
        logger.warning(f"CD OCR 对照: 存图失败 {error}")
        return ""
