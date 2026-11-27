"""诊断截图的保留上限: 每次运行新建文件夹的诊断只留最近几次, 平铺存图的目录只留最新若干张.  # [lw]

清理在后台线程里做: 机械盘上删上万个文件要十几秒, 不能挡住任务启动。
"""

import os
import re
import shutil
import threading
from pathlib import Path

from ok import Logger

logger = Logger.get_logger(__name__)

RUN_FOLDER_RE = re.compile(r"^\d{8}-\d{6}")


def _run_in_background(name: str, work) -> threading.Thread:
    def target():
        try:
            work()
        except Exception as error:  # a failed cleanup must never stop a task
            logger.warning(f"{name} failed: {error}")

    thread = threading.Thread(target=target, name=name, daemon=True)
    thread.start()
    return thread


def old_run_folders(root: Path, keep: int) -> list[Path]:
    """root 下按时间命名的运行文件夹里, 除最新 keep 个以外的那些 (名字即时间, 按名字排序)。"""
    root = Path(root)
    if not root.is_dir():
        return []
    runs = sorted(
        (entry for entry in root.iterdir() if entry.is_dir() and RUN_FOLDER_RE.match(entry.name)),
        key=lambda entry: entry.name,
    )
    return runs[: max(0, len(runs) - keep)]


def prune_run_folders(root: Path, keep: int, background: bool = True):
    """删除 root 下较早的运行文件夹, 只留最新 keep 个; 非时间命名的文件和文件夹不动。"""
    folders = old_run_folders(root, keep)
    if not folders:
        return None

    def work():
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)
        logger.info(f"诊断清理: {root} 删除 {len(folders)} 个旧运行文件夹, 保留最近 {keep} 个")

    if background:
        return _run_in_background("diag-prune-runs", work)
    work()
    return None


def old_files(folder: Path, keep: int, suffixes=(".png", ".jpg")) -> list[Path]:
    """folder 下的图片里, 除修改时间最新的 keep 张以外的那些。"""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    images = sorted(
        (
            entry
            for entry in folder.iterdir()
            if entry.is_file() and entry.suffix.lower() in suffixes
        ),
        key=lambda entry: entry.stat().st_mtime,
    )
    return images[: max(0, len(images) - keep)]


def prune_files(folder, keep: int, background: bool = True):
    """平铺存图的诊断目录只留最新 keep 张图片。"""
    files = old_files(Path(folder), keep)
    if not files:
        return None

    def work():
        for file in files:
            try:
                os.remove(file)
            except OSError:
                pass
        logger.info(f"诊断清理: {folder} 删除 {len(files)} 张旧图, 保留最新 {keep} 张")

    if background:
        return _run_in_background("diag-prune-files", work)
    work()
    return None
