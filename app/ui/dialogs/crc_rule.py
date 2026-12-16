"""CRC rule form. Presets are never selected from a field name alone."""
from PyQt6.QtWidgets import (QDialog, QComboBox, QCheckBox, QLineEdit, QPushButton,
                             QFormLayout, QHBoxLayout, QVBoxLayout, QScrollArea, QLabel,
                             QWidget, QMessageBox)
from ...core.protection import ALGORITHMS, CUSTOM, Checker, Rule, candidates
from ..layout import ShortLabel
from ..number_input import IntegerInput


class RuleDialog(QDialog):
    def __init__(self, message, current, parent):
        super().__init__(parent)
        self.message = message
        self.tx = bool(getattr(parent, 'is_tx', False))
        self.setWindowTitle('校验规则 · ' + message.name)
        self.resize(550, min(620, self.screen().availableGeometry().height()-80))
        crcs, counters, hints = candidates(message)
        r = current or Rule(message.name, crc_field=crcs[0] if len(crcs) == 1 else '',
                            counter=counters[0] if len(counters) == 1 else '')
        if self.tx and current is None and r.counter:
            from dataclasses import replace
            s = message.get_signal_by_name(r.counter)
            maximum = s.maximum
            if (s.scale == 1 and s.offset == 0 and maximum is not None and
                    float(maximum).is_integer() and 0 < maximum < (1 << s.length) - 1):
                r = replace(r, maximum=int(maximum))
        box = QVBoxLayout(self)
        title = ShortLabel(f'{message.name}    0x{message.frame_id:X}    {message.length} 字节')
        title.setProperty('title', True)
        box.addWidget(title)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        box.addWidget(scroll)
        fields = QWidget()
        scroll.setWidget(fields)
        form = QFormLayout(fields)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.channel = IntegerInput(1, 65535)
        self.channel.setValue(r.channel)
        form.addRow('CAN 通道号' if self.tx else '日志通道号', self.channel)

        def signals(selected):
            combo = QComboBox()
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.addItem('不启用', '')
            for sig in message.signals:
                fmt = 'Intel' if sig.byte_order == 'little_endian' else 'Motorola'
                combo.addItem(f'{sig.name}   ·   {sig.length} 位 / 起始位 {sig.start} / {fmt}', sig.name)
            combo.setCurrentIndex(max(0, combo.findData(selected)))
            return combo

        self.crc_field = signals(r.crc_field)
        form.addRow('CRC 字段', self.crc_field)
        self.algorithm = QComboBox()
        self.algorithm.addItem('按项目通信规范选择算法')
        self.algorithm.addItems([*ALGORITHMS, CUSTOM])
        self.algorithm.setCurrentText(r.algorithm)
        form.addRow('CRC 算法', self.algorithm)
        self.params = QWidget()
        params = QFormLayout(self.params)
        params.setContentsMargins(0, 0, 0, 0)
        self.poly, self.init, self.xorout = QLineEdit(r.poly), QLineEdit(r.init), QLineEdit(r.xorout)
        self.poly.setPlaceholderText('十六进制，省略最高项')
        self.init.setPlaceholderText('十六进制')
        self.xorout.setPlaceholderText('十六进制')
        self.refin, self.refout = QCheckBox('输入反射'), QCheckBox('输出反射')
        self.refin.setChecked(r.refin)
        self.refout.setChecked(r.refout)
        params.addRow('Poly', self.poly)
        params.addRow('Init', self.init)
        params.addRow('XorOut', self.xorout)
        params.addRow(self.refin, self.refout)
        form.addRow(self.params)
        self.coverage = QLineEdit(r.coverage)
        form.addRow('覆盖字节', self.coverage)
        guide = QLabel('用 * 表示全部，或按顺序填 0-3,6。首字节为 0。')
        guide.setWordWrap(True)
        guide.setProperty('muted', True)
        form.addRow('', guide)
        self.zero = QComboBox()
        self.zero.addItems(['跳过 CRC 所在字节', 'CRC 所在字节置零后参与计算'])
        self.zero.setCurrentIndex(int(r.zero_crc))
        form.addRow('范围内 CRC', self.zero)
        self.prefix, self.suffix = QLineEdit(r.prefix), QLineEdit(r.suffix)
        self.prefix.setPlaceholderText('可选，固定 Data ID 等，如 12 34')
        self.suffix.setPlaceholderText('可选，按计算顺序填十六进制字节')
        if self.tx:
            self.data_id = QLineEdit()
            self.data_id.setPlaceholderText('16 位十六进制，如 01A5')
            self.convert_id = QPushButton('按参考格式填入')
            self.convert_id.setAutoDefault(False)
            self.convert_id.setToolTip('选择 CRC-8/SAE-J1850 ZERO，并将固定 Data ID 按低字节在前填入计算前缀')
            self.convert_id.clicked.connect(self._reference)
            row = QHBoxLayout()
            row.addWidget(self.data_id)
            row.addWidget(self.convert_id)
            form.addRow('Data ID 助手', row)
        form.addRow('计算前缀', self.prefix)
        form.addRow('计算后缀', self.suffix)
        self.rc = signals(r.counter)
        form.addRow('计数器字段', self.rc)
        self.low, self.high = QLineEdit(str(r.minimum)), QLineEdit('' if r.maximum is None else str(r.maximum))
        self.high.setPlaceholderText('默认按位宽，4 位时为 15')
        pair = QHBoxLayout()
        pair.addWidget(self.low, 1)
        pair.addWidget(QLabel('至'))
        pair.addWidget(self.high, 2)
        form.addRow('计数区间', pair)
        self.initial = QLineEdit(r.initial_counter)
        self.initial.setPlaceholderText('默认从下限开始')
        if self.tx:
            form.addRow('首帧计数', self.initial)
        else:
            self.initial.hide()
        info = QLabel('发送前先更新计数器，再计算 CRC。前缀请按规范填写 Data ID 的实际字节序。'
                      '参考脚本使用 CRC-8/SAE-J1850 ZERO，请核对项目参数。' if self.tx else
                      '计数器逐帧加 1，超过上限回到下限。接收端首帧只建立计数基准。')
        info.setWordWrap(True)
        info.setProperty('muted', True)
        form.addRow(info)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel, save = QPushButton('取消'), QPushButton('保存规则')
        save.setProperty('primary', True)
        save.setDefault(True)
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        box.addLayout(buttons)
        for combo in (self.crc_field, self.algorithm, self.rc):
            combo.currentIndexChanged.connect(self._toggle)
        self._toggle()

    def _reference(self):
        try:
            sig=self.message.get_signal_by_name(self.crc_field.currentData())
            if sig.length!=8:
                raise ValueError('参考格式只适用于 8 位 CRC 字段')
            self.prefix.setText(int(self.data_id.text().strip(),16).to_bytes(2,'little').hex(' ').upper())
            self.algorithm.setCurrentText('CRC-8/SAE-J1850 ZERO')
            self.data_id.clear()
        except (ValueError,OverflowError,KeyError):
            QMessageBox.warning(self,'参考格式','请选择 8 位 CRC 字段，并输入 0000 至 FFFF 的十六进制 Data ID')

    def _toggle(self):
        enabled = bool(self.crc_field.currentData())
        for widget in (self.algorithm, self.coverage, self.zero, self.prefix, self.suffix):
            widget.setEnabled(enabled)
        if self.tx:
            self.convert_id.setEnabled(enabled)
            self.data_id.setEnabled(enabled)
        self.params.setVisible(enabled and self.algorithm.currentText() == CUSTOM)
        for widget in (self.low, self.high, self.initial):
            widget.setEnabled(bool(self.rc.currentData()))

    def _save(self):
        crc, counter = self.crc_field.currentData(), self.rc.currentData()
        if self.tx and crc and self.data_id.text().strip():
            QMessageBox.warning(self, '请确认 Data ID', '请点击“按参考格式填入”应用 Data ID，或清空助手输入框')
            return
        try:
            try:
                low = int(self.low.text()) if counter else 0
                high = int(self.high.text()) if counter and self.high.text().strip() else None
            except ValueError as exc:
                raise ValueError('计数区间请填写十进制整数') from exc
            self.rule = Rule(self.message.name, self.channel.value(), crc,
                             self.algorithm.currentText() if crc and self.algorithm.currentIndex() else '',
                             self.coverage.text(), bool(self.zero.currentIndex()),
                             self.prefix.text(), self.suffix.text(), counter, low, high,
                             self.poly.text(), self.init.text(), self.xorout.text(),
                             self.refin.isChecked(), self.refout.isChecked(), self.initial.text() if counter else '')
            Checker(self.message, self.rule)
        except ValueError as exc:
            QMessageBox.warning(self, '请检查校验规则', str(exc))
            return
        self.accept()
