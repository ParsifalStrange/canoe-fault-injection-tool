"""程序入口。运行方式（在项目根目录）：python -m app.main"""
from __future__ import annotations

import sys

from PyQt6.QtWidgets import QApplication

from app import __version__
from app.ui.main_window import MainWindow
from app.utils.logger import configure_logging


def main() -> int:
    configure_logging()
    app = QApplication(sys.argv)
    app.setApplicationVersion(__version__)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())