"""日志：文件日志 + 线程安全的 Qt 信号桥。"""
from __future__ import annotations

import logging
import os

from PyQt6.QtCore import QObject, pyqtSignal


class QtLogBridge(QObject):
    """线程安全的日志桥：任意线程 emit 都会安全投递到 UI 线程。"""

    message = pyqtSignal(str)
    technical = pyqtSignal(str)
    canoe = pyqtSignal(object,str)


def configure_logging(log_dir: str = "logs") -> logging.Logger:
    """配置文件日志，返回模块级 logger。"""
    os.makedirs(log_dir, exist_ok=True)
    logger = logging.getLogger("fi_panel")
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return logger

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = logging.FileHandler(
        os.path.join(log_dir, "fault_injection.log"), encoding="utf-8"
    )
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    technical=logging.getLogger("fi_panel.technical")
    technical.setLevel(logging.INFO)
    technical.propagate=False
    tech_file=logging.FileHandler(os.path.join(log_dir,"technical.log"),encoding="utf-8")
    tech_file.setFormatter(fmt)
    technical.addHandler(tech_file)
    canoe=logging.getLogger("fi_panel.canoe")
    canoe.setLevel(logging.INFO)
    canoe.propagate=False
    canoe_file=logging.FileHandler(os.path.join(log_dir,"canoe_write.log"),encoding="utf-8")
    canoe_file.setFormatter(fmt)
    canoe.addHandler(canoe_file)
    return logger