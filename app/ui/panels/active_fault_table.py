"""One activity table for scheduled steps, confirmed changes and manual faults."""
from __future__ import annotations

import time
from PyQt6.QtCore import QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
from app.core.models import FAULT_TYPE_LABELS, TriggerMode, ValueKind

_COLUMNS = ["步骤 / ID","总线","报文 · 信号","输入值","计划开始","持续时间","实际下发","状态","剩余","操作"]
_COLORS = {"执行中":"#007548","保持中":"#007548","已完成":"#206092","待执行":"#657383",
           "失败":"#ba2020","恢复失败":"#ba2020","已中止":"#ba2020","写入中":"#a55d03","ok":"#007548"}


def seconds(ms):
    return f"{ms/1000:.3f}".rstrip("0").rstrip(".")+" s"


class ActiveFaultTable(QWidget):
    stop_requested = pyqtSignal(str)
    replay_requested = pyqtSignal(str)
    inspect_requested = pyqtSignal(object)

    def __init__(self,parent=None):
        super().__init__(parent)
        self._active = []
        self._manual = []
        self.steps = []
        self.origin = None
        self.busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4,2,4,2)
        toolbar = QHBoxLayout()
        title = QLabel("活动故障")
        title.setStyleSheet("font-weight: bold;")
        toolbar.addWidget(title)
        self.info = QLabel()
        self.info.setMinimumWidth(20)
        toolbar.addWidget(self.info,1)
        for attr,title in (("import_btn","导入用例"),("paste_btn","粘贴步骤"),("run_btn","开始用例"),
                           ("end_btn","结束并恢复"),("clear_btn","清空计划")):
            btn = QPushButton(title)
            setattr(self,attr,btn)
            toolbar.addWidget(btn)
        self.run_btn.setStyleSheet("QPushButton:enabled{background:#116ca6;color:white;border-radius:3px;padding:5px 13px;}")
        layout.addLayout(toolbar)
        self._table = QTableWidget(0,len(_COLUMNS))
        t = self._table
        t.setHorizontalHeaderLabels(_COLUMNS)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(28)
        t.setAlternatingRowColors(True)
        t.setWordWrap(False)
        t.setMinimumHeight(35)
        for i,width in enumerate([116,66,260,88,94,100,100,90,86,126]):
            t.setColumnWidth(i,width)
        t.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeMode.Stretch)
        t.cellClicked.connect(self._inspect)
        layout.addWidget(t)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._countdowns)
        self._timer.start(100)
        self.set_plan([])

    def _inspect(self,row,col):
        if 0 <= row < len(self.steps):
            self.inspect_requested.emit(self.steps[row])

    def set_plan(self,steps,running=False,origin=None,active=None):
        self.steps = list(steps)
        self.busy = running
        self.origin = origin
        self.run_btn.setEnabled(bool(steps) and not running)
        self.end_btn.setEnabled(running)
        self.clear_btn.setEnabled(bool(steps) and not running)
        self.import_btn.setEnabled(not running)
        self.paste_btn.setEnabled(not running)
        self.info.setText((f"{len(steps)} 条 · "+("执行中" if running else "点击行查看 DBC 信号")) if steps else "手动注入或导入用例")
        self.refresh(self._active if active is None else active)

    def _row(self,row,values,tip):
        for i,v in enumerate(values):
            item = QTableWidgetItem(str(v))
            item.setToolTip(tip)
            if i==7:
                item.setForeground(QColor(_COLORS.get(v,"#6b747e")))
            if values[7] in ("执行中","保持中"):
                item.setBackground(QColor("#deefe6"))
                item.setForeground(QColor("#105739"))
            self._table.setItem(row,i,item)

    def refresh(self,active_faults):
        self._active = list(active_faults)
        owned = {s.fid for s in self.steps if s.fid} if self.busy else set()
        self._manual = [a for a in self._active if a.fault_id not in owned]
        t = self._table
        t.setUpdatesEnabled(False)
        t.setRowCount(0)
        t.setRowCount(len(self.steps)+len(self._manual))
        focus = None
        for i,s in enumerate(self.steps):
            req = s.req
            target = f"{req.message_name}.{req.signal_name}" if req.signal_name else f"{req.message_name} / {FAULT_TYPE_LABELS[req.fault_type]}"
            val = str(req.value or "")+(" (原始)" if req.value_kind==ValueKind.RAW else "")
            values = [f"{i+1:02d}  {s.label}",req.bus,target,val,seconds(s.start_ms),
                      seconds(s.duration_ms) if s.duration_ms is not None else "到结束",
                      "—" if s.actual_ms is None else seconds(s.actual_ms),s.status,"—","查看信号"]
            self._row(i,values,f"{s.source}   {s.label} → {req.bus}.{target}\n{s.detail or s.fid}".strip())
            if s.status in ("执行中","保持中","写入中","失败"):
                focus = i
        for i,f in enumerate(self._manual,len(self.steps)):
            target = f"{f.message_name}.{f.signal_name}" if f.signal_name else f.message_name
            label = FAULT_TYPE_LABELS[f.fault_type]
            values = [f.fault_id,f.bus,target,f.value,"手动",seconds(f.duration_ms) if f.trigger_mode==TriggerMode.TIMED and f.duration_ms else "手动",
                      f.started_at.strftime("%H:%M:%S"),f.status.value,"—"]
            self._row(i,values,f"{label}  {target}\n{f.note}")
            buttons=QWidget()
            bar=QHBoxLayout(buttons)
            bar.setContentsMargins(0,0,0,0)
            for title,signal in [("重放",self.replay_requested),("停止",self.stop_requested)]:
                btn = QPushButton(title)
                btn.clicked.connect(lambda checked,fid=f.fault_id,sig=signal:sig.emit(fid))
                bar.addWidget(btn)
            t.setCellWidget(i,9,buttons)
        self._countdowns()
        if focus is not None:
            t.scrollToItem(t.item(focus,0))
        t.setUpdatesEnabled(True)

    def _countdowns(self):
        if self.busy and self.origin is not None:
            now=(time.monotonic()-self.origin)*1000
            for i,s in enumerate(self.steps):
                if s.status=="执行中":
                    self._table.item(i,8).setText(f"{max(0,s.end_ms-now)/1000:.1f} s")
                elif s.status=="保持中":
                    self._table.item(i,8).setText("到结束")
        for i,f in enumerate(self._manual,len(self.steps)):
            remaining=f.remaining_ms()
            if remaining is not None:
                self._table.item(i,8).setText(f"{remaining/1000:.1f} s")

    def selected_fault_id(self):
        i=self._table.currentRow()-len(self.steps)
        return self._manual[i].fault_id if 0<=i<len(self._manual) else None
