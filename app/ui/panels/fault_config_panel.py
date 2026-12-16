"""故障配置面板：故障类型、目标、故障值、触发方式、干扰参数与操作按钮。"""
from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.core.models import (
    DISTURBANCE_MODES,
    FAULT_TYPE_LABELS,
    TRIGGER_MODE_LABELS,
    VALUE_KIND_LABELS,
    FaultRequest,
    FaultType,
    TriggerMode,
    ValueKind,
)


class FaultConfigPanel(QWidget):
    inject_requested = pyqtSignal(object)  # FaultRequest
    stop_requested = pyqtSignal()          # 停止当前选中的活动故障
    recover_all_requested = pyqtSignal()
    save_case_requested = pyqtSignal(object)  # FaultRequest
    load_case_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._message_name: str | None = None
        self._signal_name: str | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        title = QLabel("故障配置")
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)

        # 目标显示
        self._target_label = QLabel("目标：未选择")
        layout.addWidget(self._target_label)

        # 总线选择
        bus_row = QHBoxLayout()
        bus_row.addWidget(QLabel("总线"))
        self._bus_combo = QComboBox()
        self._bus_combo.addItems(["CAN1", "CAN2", "CAN3", "LIN1"])
        bus_row.addWidget(self._bus_combo, 1)
        layout.addLayout(bus_row)

        # 故障类型
        type_group = QGroupBox("故障类型")
        type_layout = QHBoxLayout(type_group)
        self._type_radios: dict[FaultType, QRadioButton] = {}
        self._type_group = QButtonGroup(self)
        for fault_type in FaultType:
            rb = QRadioButton(FAULT_TYPE_LABELS[fault_type])
            self._type_radios[fault_type] = rb
            self._type_group.addButton(rb)
            type_layout.addWidget(rb)
        self._type_radios[FaultType.SIGNAL_OVERRIDE].setChecked(True)
        layout.addWidget(type_group)

        # 参数
        form = QFormLayout()
        self._value_edit = QLineEdit()
        self._value_edit.setPlaceholderText("信号篡改=故障值；周期修改=新周期(ms)")
        form.addRow("故障值", self._value_edit)

        self._value_kind_combo = QComboBox()
        for kind in ValueKind:
            self._value_kind_combo.addItem(VALUE_KIND_LABELS[kind], kind)
        form.addRow("值类型", self._value_kind_combo)

        self._duration_edit = QLineEdit()
        self._duration_edit.setPlaceholderText("定时触发时使用")
        form.addRow("持续时间(ms)", self._duration_edit)
        layout.addLayout(form)

        # 触发方式
        trigger_group = QGroupBox("触发方式")
        trigger_layout = QHBoxLayout(trigger_group)
        self._trigger_radios: dict[TriggerMode, QRadioButton] = {}
        self._trigger_group = QButtonGroup(self)
        for mode in TriggerMode:
            rb = QRadioButton(TRIGGER_MODE_LABELS[mode])
            self._trigger_radios[mode] = rb
            self._trigger_group.addButton(rb)
            trigger_layout.addWidget(rb)
        self._trigger_radios[TriggerMode.IMMEDIATE].setChecked(True)
        layout.addWidget(trigger_group)

        # 干扰参数
        disturb_group = QGroupBox("干扰参数（校验和 / 计数器）")
        disturb_form = QFormLayout(disturb_group)
        self._mode_combo = QComboBox()
        self._mode_combo.setMinimumWidth(90)
        for value, label in DISTURBANCE_MODES.items():
            self._mode_combo.addItem(label, value)
        disturb_form.addRow("干扰模式", self._mode_combo)

        self._count_spin = QSpinBox()
        self._count_spin.setRange(-1, 1_000_000)
        self._count_spin.setValue(-1)
        self._count_spin.setSpecialValueText("无限")
        self._count_spin.setMinimumWidth(90)
        disturb_form.addRow("干扰次数", self._count_spin)
        layout.addWidget(disturb_group)

        # 备注与确认开关
        row = QHBoxLayout()
        row.addWidget(QLabel("备注"))
        self._note_edit = QLineEdit()
        row.addWidget(self._note_edit, 1)
        self._confirm_check = QCheckBox("注入前确认")
        self._confirm_check.setChecked(True)
        row.addWidget(self._confirm_check)
        self._dry_run_check = QCheckBox("dry-run（只出指令不写入）")
        row.addWidget(self._dry_run_check)
        layout.addLayout(row)

        # 操作按钮
        btn_row = QHBoxLayout()
        self._inject_btn = QPushButton("注入")
        self._inject_btn.setStyleSheet("font-weight: bold;")
        self._inject_btn.clicked.connect(self._on_inject)
        btn_row.addWidget(self._inject_btn)

        self._stop_btn = QPushButton("停止")
        self._stop_btn.clicked.connect(self.stop_requested.emit)
        btn_row.addWidget(self._stop_btn)

        self._recover_btn = QPushButton("全部恢复")
        self._recover_btn.clicked.connect(self.recover_all_requested.emit)
        btn_row.addWidget(self._recover_btn)
        layout.addLayout(btn_row)

        case_row = QHBoxLayout()
        self._save_btn = QPushButton("保存用例")
        self._save_btn.clicked.connect(self._on_save_case)
        case_row.addWidget(self._save_btn)
        self._load_btn = QPushButton("加载用例")
        self._load_btn.clicked.connect(self.load_case_requested.emit)
        case_row.addWidget(self._load_btn)
        layout.addLayout(case_row)

        layout.addStretch(1)

    # ---- 外部接口 ----
    def set_target(self, message_name: str, signal_name: str, bus: str | None = None) -> None:
        self._message_name = message_name or None
        self._signal_name = signal_name or None
        if bus:
            self._set_bus(bus)
        if self._signal_name:
            self._target_label.setText(f"目标：{message_name} / {signal_name}")
        else:
            self._target_label.setText(f"目标：{message_name}")
        self._update_type_enabled()

    def _set_bus(self, bus: str) -> None:
        """选中总线；若下拉中不存在则先加入。"""
        if not bus:
            return
        if self._bus_combo.findText(bus) < 0:
            self._bus_combo.addItem(bus)
        self._bus_combo.setCurrentText(bus)

    def set_available_buses(self, buses: list[str]) -> None:
        """用 DBC 实际总线列表替换下拉内容（保留当前选择）。"""
        current = self._bus_combo.currentText()
        self._bus_combo.clear()
        self._bus_combo.addItems(buses or ["CAN1"])
        idx = self._bus_combo.findText(current)
        self._bus_combo.setCurrentIndex(idx if idx >= 0 else 0)

    def confirm_enabled(self) -> bool:
        return self._confirm_check.isChecked()

    def build_request(self) -> FaultRequest:
        duration = self._parse_int(self._duration_edit.text())
        return FaultRequest(
            fault_type=self._selected_fault_type(),
            bus=self._bus_combo.currentText(),
            message_name=self._message_name,
            signal_name=self._signal_name,
            value=self._value_edit.text().strip() or None,
            value_kind=self._value_kind_combo.currentData(),
            duration_ms=duration,
            trigger_mode=self._selected_trigger_mode(),
            disturbance_mode=self._mode_combo.currentData(),
            disturbance_count=self._count_spin.value(),
            dry_run=self._dry_run_check.isChecked(),
            note=self._note_edit.text().strip(),
        )

    def apply_case(self, req: FaultRequest) -> None:
        """将用例回填到配置面板（含目标与总线）。"""
        self.set_target(req.message_name or "", req.signal_name or "", req.bus or "")
        self._set_bus(req.bus or "CAN1")
        self._type_radios[req.fault_type].setChecked(True)
        self._value_edit.setText(req.value or "")
        idx = self._value_kind_combo.findData(req.value_kind)
        self._value_kind_combo.setCurrentIndex(max(0, idx))
        self._duration_edit.setText(str(req.duration_ms) if req.duration_ms else "")
        self._trigger_radios[req.trigger_mode].setChecked(True)
        self._mode_combo.setCurrentIndex(max(0, self._mode_combo.findData(req.disturbance_mode)))
        self._count_spin.setValue(req.disturbance_count)
        self._dry_run_check.setChecked(req.dry_run)
        self._note_edit.setText(req.note or "")

    # ---- 内部 ----
    def _update_type_enabled(self) -> None:
        # 选中信号 -> 仅信号篡改可用；选中报文 -> 信号篡改不可用
        for fault_type, rb in self._type_radios.items():
            if self._signal_name:
                rb.setEnabled(fault_type == FaultType.SIGNAL_OVERRIDE)
            else:
                rb.setEnabled(fault_type != FaultType.SIGNAL_OVERRIDE)
        # 若当前选中项被禁用，则切到第一个可用项
        if not self._type_group.checkedButton().isEnabled():
            for fault_type, rb in self._type_radios.items():
                if rb.isEnabled():
                    rb.setChecked(True)
                    break

    def _selected_fault_type(self) -> FaultType:
        for fault_type, rb in self._type_radios.items():
            if rb.isChecked():
                return fault_type
        return FaultType.SIGNAL_OVERRIDE

    def _selected_trigger_mode(self) -> TriggerMode:
        for mode, rb in self._trigger_radios.items():
            if rb.isChecked():
                return mode
        return TriggerMode.IMMEDIATE

    @staticmethod
    def _parse_int(text: str) -> int | None:
        text = text.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return None

    def _on_inject(self) -> None:
        self.inject_requested.emit(self.build_request())

    def _on_save_case(self) -> None:
        self.save_case_requested.emit(self.build_request())