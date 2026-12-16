"""日志：文件日志 + 线程安全的 Qt 信号桥。"""
from __future__ import annotations

import logging
import os

from PyQt6.QtCore import QObject, pyqtSignal


class QtLogBridge(QObject):
    """线程安全的日志桥：任意线程 emit 都会安全投递到 UI 线程。"""

    message = pyqtSignal(str)
    technical = pyqtSignal(str)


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
    return logger