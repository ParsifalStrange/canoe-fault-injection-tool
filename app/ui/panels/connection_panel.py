"""顶部连接面板：工程路径、连接、测量控制、连接模式与状态。"""
from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QWidget,
)


class QtFlow(QLayout):
    """自动换行的流式布局。

    控件按可用宽度逐行排布，放不下时换行；最小宽度只取单个最宽控件，
    因此不会像 QHBoxLayout 那样把所有控件的最小宽度累加，
    从而允许主窗口横向缩小。
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._spacing = 6
        self._line_height = 0
        self._items: list = []
        self._height_for_width_cache: dict[int, int] = {}

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)
        self._clear_cache()

    def addWidget(self, widget, *args, **kwargs) -> None:  # noqa: N802
        # 兼容 QHBoxLayout.addWidget(w, stretch) 的调用形式；
        # 流式布局不适用拉伸因子，此处忽略 stretch。
        super().addWidget(widget)
        # addWidget 内部会回调 addItem，_items 已在 addItem 中登记。

    def count(self) -> int:  # noqa: N802
        return len(self._items)

    def itemAt(self, index):  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index):  # noqa: N802
        if 0 <= index < len(self._items):
            item = self._items.pop(index)
            self._clear_cache()
            return item
        return None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        cached = self._height_for_width_cache.get(width)
        if cached is not None:
            return cached
        height = self._do_layout(0, 0, width, True)
        self._height_for_width_cache[width] = height
        return height

    def setGeometry(self, rect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._clear_cache()
        self._do_layout(rect.x(), rect.y(), rect.width(), False)

    def sizeHint(self):  # noqa: N802
        return self.minimumSize()

    def minimumSize(self):  # noqa: N802
        widest = 0
        highest = self._line_height
        for i in range(self.count()):
            item = self.itemAt(i)
            if item is None:
                continue
            widget = item.widget()
            if widget is None:
                continue
            widest = max(widest, widget.minimumSizeHint().width())
            highest = max(highest, widget.minimumSizeHint().height())
        m = self.contentsMargins()
        return QSize(widest + m.left() + m.right(), highest + m.top() + m.bottom())

    def _clear_cache(self) -> None:
        self._height_for_width_cache.clear()

    def _do_layout(self, x: int, y: int, width: int, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = max(1, width - m.left() - m.right())
        current_x = m.left()
        line_height = 0
        next_y = y + m.top()

        for i in range(self.count()):
            item = self.itemAt(i)
            if item is None:
                continue
            widget = item.widget()
            if widget is None:
                continue
            hint = widget.sizeHint().expandedTo(widget.minimumSize())
            space = self._spacing + hint.width()
            if current_x + space - self._spacing > effective and line_height > 0:
                next_y += line_height + self._spacing
                current_x = m.left()
                line_height = 0
            if not test_only:
                widget.setGeometry(
                    x + current_x, next_y, hint.width(), hint.height()
                )
            current_x += space
            line_height = max(line_height, hint.height())

        total = next_y + line_height + m.bottom() - y
        self._line_height = line_height
        return total


class ConnectionPanel(QWidget):
    project_selected = pyqtSignal(str)
    connect_clicked = pyqtSignal(str, str)  # cfg_path, mode
    start_clicked = pyqtSignal()
    stop_clicked = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build_ui()

    def _build_ui(self) -> None:
        # QtFlow：空间不足时自动换行，避免把整个窗口的最小宽度顶高，
        # 从而允许用户把窗口横向缩到很小。
        layout = QtFlow(self)
        layout.setContentsMargins(6, 6, 6, 6)

        layout.addWidget(QLabel("工程路径"))

        from app.core.canoe_client import DEMO_CFG
        self._cfg_edit = QLineEdit(str(DEMO_CFG))
        self._cfg_edit.setFixedWidth(315)
        self._cfg_edit.setCursorPosition(len(self._cfg_edit.text()))
        self._cfg_edit.setToolTip(self._cfg_edit.text())
        self._cfg_edit.textChanged.connect(self._cfg_edit.setToolTip)
        self._cfg_edit.editingFinished.connect(lambda:self.project_selected.emit(self.cfg_path())
                                              if self._cfg_edit.isModified() else None)
        self._cfg_edit.setPlaceholderText("CANoe 工程路径 (*.cfg)")
        layout.addWidget(self._cfg_edit, 1)

        self._browse_btn = QPushButton("浏览")
        self._browse_btn.clicked.connect(self._on_browse)
        layout.addWidget(self._browse_btn)

        layout.addWidget(QLabel("模式"))
        self._mode_combo = QComboBox()
        self._mode_combo.addItem("模拟（无 CANoe）", "fake")
        self._mode_combo.addItem("真实 CANoe", "real")
        self._mode_combo.setCurrentIndex(1)
        layout.addWidget(self._mode_combo)

        self._connect_btn = QPushButton("连接")
        self._connect_btn.clicked.connect(self._on_connect)
        layout.addWidget(self._connect_btn)

        self._start_btn = QPushButton("启动测量")
        self._start_btn.clicked.connect(self.start_clicked.emit)
        layout.addWidget(self._start_btn)

        self._stop_btn = QPushButton("停止测量")
        self._stop_btn.clicked.connect(self.stop_clicked.emit)
        layout.addWidget(self._stop_btn)

        self._status = QLabel("● 未连接")
        self._status.setStyleSheet("color: gray; font-weight: bold;")
        layout.addWidget(self._status)

    def _on_browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 CANoe 工程", "", "CANoe 工程 (*.cfg);;所有文件 (*)"
        )
        if path:
            self._cfg_edit.setText(path)
            self.project_selected.emit(path)

    def _on_connect(self) -> None:
        self.connect_clicked.emit(
            self._cfg_edit.text().strip(), self._mode_combo.currentData()
        )

    def cfg_path(self) -> str:
        return self._cfg_edit.text().strip()

    def set_status(self, text: str, color: str) -> None:
        self._status.setText(text)
        self._status.setStyleSheet(f"color: {color}; font-weight: bold;")