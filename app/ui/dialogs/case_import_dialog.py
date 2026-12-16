"""导入用例后的选择 / 批量执行对话框。"""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.core.models import FAULT_TYPE_LABELS, FaultRequest


class CaseImportDialog(QDialog):
    """展示导入的全部用例，支持勾选后批量注入或加载到表单。

    通过 ``outcome()`` 读取结果：(是否批量, 选中的用例列表)。
    """

    def __init__(self, reqs: list[FaultRequest], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("导入的用例")
        self.resize(820, 440)
        self._reqs = reqs
        self._batch = False
        self._selected: list[FaultRequest] = []

        layout = QVBoxLayout(self)
        self._table = QTableWidget(len(reqs), 6)
        self._table.setHorizontalHeaderLabels(
            ["选择", "故障类型", "目标", "值", "触发方式", "备注"]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        for row, req in enumerate(reqs):
            target = req.message_name or ""
            if req.signal_name:
                target = f"{target} / {req.signal_name}"
            check_item = QTableWidgetItem()
            check_item.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
            )
            check_item.setCheckState(Qt.CheckState.Checked)
            self._table.setItem(row, 0, check_item)
            self._table.setItem(
                row, 1,
                QTableWidgetItem(FAULT_TYPE_LABELS.get(req.fault_type, req.fault_type.value)),
            )
            self._table.setItem(row, 2, QTableWidgetItem(target))
            self._table.setItem(row, 3, QTableWidgetItem(req.value or "-"))
            self._table.setItem(row, 4, QTableWidgetItem(req.trigger_mode.value))
            self._table.setItem(row, 5, QTableWidgetItem(req.note or ""))
        layout.addWidget(self._table)

        select_bar = QHBoxLayout()
        all_btn = QPushButton("全选")
        none_btn = QPushButton("全不选")
        all_btn.clicked.connect(lambda: self._set_all(Qt.CheckState.Checked))
        none_btn.clicked.connect(lambda: self._set_all(Qt.CheckState.Unchecked))
        select_bar.addWidget(all_btn)
        select_bar.addWidget(none_btn)
        select_bar.addStretch(1)
        layout.addLayout(select_bar)

        button_bar = QHBoxLayout()
        batch_btn = QPushButton("批量注入选中用例")
        load_btn = QPushButton("仅加载选中到表单")
        cancel_btn = QPushButton("取消")
        batch_btn.clicked.connect(self._on_batch)
        load_btn.clicked.connect(self._on_load)
        cancel_btn.clicked.connect(self.reject)
        button_bar.addWidget(batch_btn)
        button_bar.addWidget(load_btn)
        button_bar.addStretch(1)
        button_bar.addWidget(cancel_btn)
        layout.addLayout(button_bar)

    def _set_all(self, state: Qt.CheckState) -> None:
        for row in range(self._table.rowCount()):
            item = self._table.item(row, 0)
            if item:
                item.setCheckState(state)

    def _collect_checked(self) -> list[FaultRequest]:
        return [
            self._reqs[row]
            for row in range(self._table.rowCount())
            if self._table.item(row, 0).checkState() == Qt.CheckState.Checked
        ]

    def _on_batch(self) -> None:
        self._selected = self._collect_checked()
        self._batch = True
        self.accept()

    def _on_load(self) -> None:
        selected = self._collect_checked()
        if len(selected) > 1:
            first = selected[0]
            target = first.message_name or ""
            if first.signal_name:
                target = f"{target} / {first.signal_name}"
            if (
                QMessageBox.question(
                    self,
                    "仅加载一条",
                    f"表单一次只能加载一条用例。\n"
                    f"将只加载第 1 条：{target}，其余 {len(selected) - 1} 条不会执行。\n\n"
                    f"如需全部执行，请改用「批量注入选中用例」。",
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
        self._selected = selected
        self._batch = False
        self.accept()

    def outcome(self) -> tuple[bool, list[FaultRequest]]:
        """返回 (是否批量注入, 选中的用例列表)。"""
        return self._batch, self._selected