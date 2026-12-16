"""Non-modal raw-frame monitor, completely separate from the command channel."""
from pathlib import Path
import shutil
import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
    QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...core.crc_trace import Scan, frame_id
from ...core.dbc_model import DbcModel
from ...core.protection import OK, BAD, FIRST, candidates, read_rules, store_rules
from ..layout import ShortLabel
from .crc_rule import RuleDialog

ROOT = Path(__file__).resolve().parents[3]
DEMO = ROOT / 'configs' / 'crc_demo'
COLORS = {BAD:'#b83232', OK:'#06745e', FIRST:'#305fc3', '待配置':'#a05c05', '未识别':'#788698',
          '超时未更新':'#a05c05', '等待报文':'#52688a'}


def table(headers, widths):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(28)
    t.setAlternatingRowColors(True)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    t.setShowGrid(False)
    for idx, width in enumerate(widths):
        t.setColumnWidth(idx, width)
    t.horizontalHeader().setStretchLastSection(True)
    return t


def cell(t, row, col, value, tip=''):
    old = t.item(row, col)
    value = str(value)
    if old and old.text() == value and old.toolTip() == (tip or value):
        return
    item = QTableWidgetItem(value)
    item.setToolTip(tip or value)
    if value in COLORS:
        item.setForeground(QColor(COLORS[value]))
    t.setItem(row, col, item)


def pair(a, b):
    return f'{a} / {b or "—"}' if a else '—'


class Monitor(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.owner = parent
        self.setWindowTitle('CRC 与滚动计数器校验   ·   只读')
        screen = self.screen().availableGeometry()
        self.resize(min(1080, screen.width()-48), min(710, screen.height()-80))
        self.setMinimumSize(590, 405)
        self.model, self.job = None, None
        self.rules, self.rows, self.fields = {}, {}, {}
        self.demo = False
        self.logs = ROOT / 'logs' / 'crc'
        self.storage = ROOT / 'configs' / 'crc'
        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._poll)
        self._build()
        self._set_model(parent._dbc_model)

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(7)

        def button(bar, title, slot, primary=False):
            btn = QPushButton(title)
            btn.setAutoDefault(False)
            btn.setProperty('primary', primary)
            btn.clicked.connect(lambda: slot())
            bar.addWidget(btn)
            return btn

        head = QHBoxLayout()
        self.title = ShortLabel()
        self.title.setProperty('title', True)
        head.addWidget(self.title, 1)
        self.demo_btn = button(head, '运行示例', self._demo)
        self.back = button(head, '返回当前 DBC', self.restore)
        layout.addLayout(head)
        tools = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('报文 / ID / 信号')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        tools.addWidget(self.search, 1)
        self.edit = button(tools, '配置规则', self._edit, True)
        self.remove = button(tools, '移除', self._remove)
        self.load = button(tools, '导入规则', self._import)
        self.save = button(tools, '导出规则', self._export)
        layout.addLayout(tools)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(7)
        splitter.setStyleSheet('QSplitter::handle { background:#cbd9ea; border-radius:3px; }')
        layout.addWidget(splitter, 1)
        self.messages = table(['报文','CAN ID','最近一帧','异常 / 总帧','通道','CRC 字段','计数器','算法 / 提示'],
                              [167,84,96,98,55,142,140,190])
        self.messages.cellDoubleClicked.connect(lambda *_: self._edit())
        self.messages.itemSelectionChanged.connect(self._buttons)
        splitter.addWidget(self.messages)
        bottom = QWidget()
        detail = QVBoxLayout(bottom)
        detail.setContentsMargins(0, 1, 0, 0)
        row = QHBoxLayout()
        self.open = button(row, '检查 ASC / BLF', lambda:self._choose(False), True)
        self.follow = button(row, '跟踪 ASC', lambda:self._choose(True))
        self.follow.setToolTip('从当前文件末尾开始，只读取新增的完整记录。停止后可以离线检查整个文件。')
        self.stop = button(row, '停止', self._stop)
        self.direction = QComboBox()
        self.direction.addItems(['全部', 'Rx', 'Tx'])
        self.direction.setToolTip('选择记录方向。如果同帧在日志中记录两次，请选择单个方向。')
        row.addWidget(self.direction)
        row.addStretch()
        self.report = button(row, '导出报告', self._report)
        detail.addLayout(row)
        line = QHBoxLayout()
        self.stats = ShortLabel()
        self.stats.setProperty('title', True)
        line.addWidget(self.stats, 1)
        self.only_errors = QCheckBox('仅异常')
        self.only_errors.toggled.connect(self._refresh)
        line.addWidget(self.only_errors)
        detail.addLayout(line)
        self.frames = table(['时间 (s)','通道 / 方向','报文','判定','CRC 实际 / 期望','计数 实际 / 期望','说明','CAN ID','原始字节'],
                            [111,86,132,64,163,120,136,83,210])
        detail.addWidget(self.frames)
        splitter.addWidget(bottom)
        splitter.setSizes([220, 340])
        self.info = ShortLabel()
        self.info.setProperty('muted', True)
        layout.addWidget(self.info)

    def _warn(self, exc):
        QMessageBox.warning(self, 'CRC 校验', str(exc))

    def _set_model(self, model, demo=False):
        self.shutdown()
        self.model, self.demo, self.job = model, demo, None
        self.rows, self.fields, self.rules = {}, {}, {}
        self.search.clear()
        self.messages.setRowCount(0)
        self.frames.setRowCount(0)
        self.only_errors.setChecked(False)
        self.back.setVisible(demo)
        self.stats.setText('尚未校验')
        self.info.setText('双击报文配置规则。跟踪 ASC 仅读取新增记录，完整结果自动写入 logs/crc。')
        if model:
            self.local = self.storage / (model.digest + '.json')
            source = DEMO / 'rules.json' if demo else self.local
            if source.exists():
                try:
                    self.rules = read_rules(source, model)
                except Exception as exc:
                    self.info.setText(f'未加载规则，{exc}')
                    self.owner._on_log(self.info.full)
            self.fields = {m.name:candidates(m) for m in model.messages}
        self._catalog()
        if model and not self.rules and not any(any(c) for c in self.fields.values()) and not self.local.exists():
            self.info.setText('未识别到保护字段。可双击报文手动指定字段，或点击“运行示例”查看结果。')

    def restore(self):
        self._set_model(self.owner._dbc_model)

    def _catalog(self):
        model = self.model
        count = sum(any(values) for values in self.fields.values())
        title = ('示例  ·  ' if self.demo else '') + (Path(model.path).name if model else '请先在主窗口加载 DBC')
        self.title.setText(f'{title}    候选 {count}    已配置 {len(self.rules)}')
        self.messages.setRowCount(0)
        self.rows = {}
        if model:
            ordered = sorted(model.messages, key=lambda m:(m.name not in self.rules, not any(self.fields[m.name]), m.frame_id))
            self.messages.setRowCount(len(ordered))
            self.messages.setUpdatesEnabled(False)
            for row, m in enumerate(ordered):
                self.rows[m.name] = row
                crcs, counters, hints = self.fields[m.name]
                rule = self.rules.get(m.name)
                state = '等待报文' if rule else ('待配置' if crcs or counters or hints else '未识别')
                values = [m.name, f'0x{m.frame_id:X}' + ('x' if m.is_extended_frame else ''), state, '—',
                          rule.channel if rule else '—',
                          (rule.crc_field or '—') if rule else ', '.join(crcs) or '—',
                          (rule.counter or '—') if rule else ', '.join(counters) or '—',
                          (rule.algorithm or '仅计数器') if rule else ', '.join(hints) or '双击配置']
                for col, value in enumerate(values):
                    cell(self.messages, row, col, value)
            self.messages.setUpdatesEnabled(True)
        self._filter()
        self._buttons()

    def _filter(self):
        if not self.model:
            return
        query = self.search.text().strip().lower()
        first = None
        for msg in self.model.messages:
            row = self.rows.get(msg.name)
            if row is None:
                continue
            match = not query or query in f'{msg.name} 0x{msg.frame_id:X} {msg.frame_id}'.lower() or any(
                query in s.name.lower() for s in msg.signals)
            self.messages.setRowHidden(row, not match)
            if first is None and match:
                first = row
        if first is not None:
            self.messages.setCurrentCell(first, 0)
        self._buttons()

    def _selected(self):
        row = self.messages.currentRow()
        item = self.messages.item(row, 0)
        if item and not self.messages.isRowHidden(row):
            return item.text()

    def _buttons(self):
        busy = self.timer.isActive()
        name = self._selected()
        mutable = not self.demo and not busy and bool(self.model)
        self.edit.setEnabled(mutable and bool(name))
        self.remove.setEnabled(mutable and name in self.rules)
        self.load.setEnabled(mutable)
        self.save.setEnabled(bool(self.rules))
        self.open.setEnabled(not busy and bool(self.rules) and not self.demo)
        self.follow.setEnabled(not busy and bool(self.rules) and not self.demo)
        self.direction.setEnabled(not busy)
        self.demo_btn.setEnabled(not busy)
        self.stop.setEnabled(busy)
        self.report.setEnabled(not busy and self.job is not None and self.job.report.is_file())

    def _commit(self, rules):
        try:
            store_rules(self.local, self.model, rules.values(), replace=True)
        except Exception as exc:
            self._warn(exc)
            return
        self.rules = rules
        self.job = None
        self.frames.setRowCount(0)
        self.stats.setText('尚未校验')
        self.info.setText('规则已保存。请重新选择日志，或跟踪正在记录的 ASC。')
        self._catalog()

    def _edit(self):
        if not self.edit.isEnabled():
            return
        name = self._selected()
        msg = next(m for m in self.model.messages if m.name == name)
        dialog = RuleDialog(msg, self.rules.get(name), self)
        if dialog.exec():
            self._commit({**self.rules, name:dialog.rule})
            self.messages.setCurrentCell(self.rows[name], 0)

    def _remove(self):
        name = self._selected()
        if QMessageBox.question(self, '移除规则', f'移除 {name} 的本地校验规则？') == QMessageBox.StandardButton.Yes:
            self._commit({k:r for k,r in self.rules.items() if k != name})

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入相同 DBC 的规则', '', '规则 (*.json)')
        if path:
            try:
                rules = read_rules(path, self.model)
                if self.rules and QMessageBox.question(self,'导入规则', f'用导入的 {len(rules)} 条规则替换当前配置？') != QMessageBox.StandardButton.Yes:
                    return
                self._commit(rules)
            except Exception as exc:
                self._warn(exc)

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, '规则另存为新文件', 'CRC_rules.json', '规则 (*.json)')
        if path:
            try:
                store_rules(path, self.model, self.rules.values())
                self.info.setText('已导出规则  ' + path)
            except Exception as exc:
                self._warn(exc)

    def _report(self):
        path, _ = QFileDialog.getSaveFileName(self, '报告另存为新文件', self.job.report.name, '报告 (*.csv)')
        if path:
            try:
                with self.job.report.open('rb') as src, open(path, 'xb') as dest:
                    shutil.copyfileobj(src, dest)
                self.info.setText('已导出报告  ' + path)
            except Exception as exc:
                self._warn(exc)

    def _demo(self):
        try:
            self._set_model(DbcModel(str(ROOT/'sample_dbc'/'CRC_Demo.dbc')), True)
            self.direction.setCurrentIndex(0)
            self.only_errors.setChecked(False)
            self.begin(DEMO/'example.asc')
        except Exception as exc:
            self._warn(exc)

    def _choose(self, live):
        path, _ = QFileDialog.getOpenFileName(self, '跟踪新增帧' if live else '选择原始帧记录', '',
                                              'CAN 日志 (*.asc)' if live else 'CAN 日志 (*.asc *.blf)')
        if path:
            self.begin(path, live)

    def begin(self, path, live=False):
        if self.timer.isActive() or (live and self.demo):
            return
        try:
            self.job = Scan(self.model, self.rules.values(), path, self.logs, live, self.direction.currentText())
        except Exception as exc:
            self._warn(exc)
            return
        self._catalog()
        self.frames.setRowCount(0)
        self._last = None
        self.stats.setText('等待读取原始帧…')
        mode = '跟踪新增帧' if live else '离线检查'
        self.info.setText(f'{mode}   {path}   ·   仅显示最近 250 条，完整结果见 CSV')
        self.owner._on_log(f'CRC {mode}  {path}  ·  {self.direction.currentText()}')
        self.job.start()
        self.timer.start()
        if live:
            self.owner.active_table.crc_update({})
        self._buttons()

    def _refresh(self):
        self._last = None
        if self.job:
            self._poll()

    def _poll(self):
        j = self.job
        if j is None:
            return
        finished = not j.is_alive()
        counts, by_msg, latest = j.snapshot(self.only_errors.isChecked())
        live = j.live and not finished
        if live or self._last != counts:
            statuses = {}
            for name, (total, bad, verdict, received) in by_msg.items():
                row = self.rows[name]
                status = '超时未更新' if live and time.monotonic()-received > 2 else verdict.status
                description = (f'CRC {verdict.crc_state}    计数器 {verdict.rc_state}'
                               if verdict.actual_crc or verdict.actual_rc else verdict.reason)
                cell(self.messages, row, 2, status, description)
                cell(self.messages, row, 3, f'{bad} / {total}')
                rule = self.rules[name]
                statuses[(f'CAN{rule.channel}',name)] = (status, description)
            if live:
                self.owner.active_table.crc_update(statuses)
            summary = '    '.join(f'{k} {counts[k]}' for k in ('已校验', OK, FIRST, BAD, 'CRC 错', '计数错'))
            extra = '    '.join(f'{k} {counts[k]}' for k in ('无效行','未匹配') if counts[k])
            self.stats.setText(summary + '    ' + extra)
        if self._last is None or self._last['已校验'] != counts['已校验']:
            self._last = counts
            self.frames.setUpdatesEnabled(False)
            self.frames.setRowCount(len(latest))
            for row, (frame, name, v) in enumerate(reversed(latest)):
                values = [f'{frame.timestamp:.6f}', f'{frame.channel} / {frame.direction}', name, v.status,
                          pair(v.actual_crc, v.expected_crc), pair(v.actual_rc, v.expected_rc),
                          v.reason or ('计数基准' if v.status == FIRST else '—'), frame_id(frame),
                          frame.data.hex(' ').upper()]
                for col, value in enumerate(values):
                    cell(self.frames, row, col, value)
            self.frames.setUpdatesEnabled(True)
        self._last = counts
        if finished and self.timer.isActive():
            self.timer.stop()
            self.owner.active_table.crc_update(None)
            self._buttons()
            if j.error:
                result = '读取失败，结果可能不完整  ' + j.error
            elif j.stop_event.is_set():
                result = '已停止，保留已读取的结果'
            elif not counts['已校验']:
                result = '无匹配报文，请核对日志格式、通道、方向、ID 和帧格式'
            else:
                result = '示例已完成，含 1 次 CRC 不匹配、1 次重复、1 次跳变' if self.demo and j.path == DEMO/'example.asc' else '检查完成'
            if counts['无效行']:
                result += f"  ·  {counts['无效行']} 条无效记录，结果不完整"
            self.info.setText(f'{result}    ·    {j.report}' if j.report.exists() else result)
            self.owner._on_log(f'CRC {result}    {self.stats.full}    {j.report if j.report.exists() else ""}')

    def _stop(self):
        if self.job:
            self.job.stop()
            self.info.setText('正在停止读取…')

    def shutdown(self):
        self.timer.stop()
        if self.job and self.job.is_alive():
            self.job.stop()
            self.job.join(timeout=1)
        self.owner.active_table.crc_update(None)

    def closeEvent(self, event):
        if self.timer.isActive():
            self.owner._on_log('CRC 校验仍在后台进行，再次打开“CRC 校验”可停止。')
        event.accept()
