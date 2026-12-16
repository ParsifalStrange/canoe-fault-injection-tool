"""One activity table for scheduled steps, confirmed changes and manual faults."""
from __future__ import annotations

import time
from PyQt6.QtCore import QTimer, Qt, pyqtSignal, QEvent
from app.ui.layout import ShortLabel
from app.ui.panels.queue_table import QueueTable
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QSizePolicy,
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
        self.manual_mode = False
        self.case_label=""
        self.multiple=False
        layout = QVBoxLayout(self)
        self.setProperty("card",True)
        self.setMinimumHeight(105)
        self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Ignored)
        layout.setContentsMargins(10,6,10,6)
        layout.setSpacing(5)
        self._all_columns=False
        self._sizing=False
        self._manual_target_width=None
        toolbar = QHBoxLayout()
        title = QLabel("活动故障")
        toolbar.setSpacing(5)
        title.setProperty("title",True)
        toolbar.addWidget(title)
        self.info = ShortLabel()
        self.info.setProperty("muted",True)
        toolbar.addWidget(self.info,1)
        for attr,title in (("import_btn","批量导入"),("paste_btn","粘贴步骤"),("next_btn","下一用例"),("update_btn","更新选中"),("remove_btn","移除选中"),("run_btn","开始用例"),
                           ("end_btn","结束并恢复"),("clear_btn","清空计划")):
            btn = QPushButton(title)
            setattr(self,attr,btn)
            toolbar.addWidget(btn)
        self.run_btn.setProperty("primary",True)
        self.next_btn.setToolTip("当前用例到达保持阶段后，恢复本条并进入下一条")
        self.import_btn.setToolTip("从 CSV、XLSX 或 TXT 识别输入并匹配 DBC")
        self.end_btn.setToolTip("停止当前用例并恢复该用例接管的输入")
        layout.addLayout(toolbar)
        self.update_btn.setToolTip("用右侧配置替换选中的手动队列项")
        self.remove_btn.setToolTip("从队列删除所选行（Delete）")
        self._table = QueueTable(0,len(_COLUMNS))
        t = self._table
        t.setHorizontalHeaderLabels(_COLUMNS)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.verticalHeader().hide()
        t.setShowGrid(False)
        t.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Ignored)
        t.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        t.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        t.verticalHeader().setDefaultSectionSize(31)
        t.setAlternatingRowColors(True)
        t.setWordWrap(False)
        t.setMinimumHeight(35)
        t.horizontalHeader().setMinimumSectionSize(42)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        t.horizontalHeader().sectionResized.connect(self._remember_resize)
        t.viewport().installEventFilter(self)
        self.reset_columns()
        t.cellClicked.connect(self._inspect)
        layout.addWidget(t)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._countdowns)
        self._timer.start(100)
        self.set_plan([])

    def reset_columns(self):
        self._manual_target_width=None
        self._sizing=True
        for i,w in enumerate((103,62,238,78,85,84,91,74,70,112)):
            self._table.setColumnWidth(i,w)
        self._sizing=False
        self._fit_columns()

    def _remember_resize(self,index,old,new):
        if not self._sizing and index==2 and new:
            self._manual_target_width=new

    def eventFilter(self,obj,event):
        if event.type()==QEvent.Type.Resize and obj is self._table.viewport():
            self._fit_columns()
        return super().eventFilter(obj,event)

    def show_all_columns(self,enabled):
        self._all_columns=enabled
        self._fit_columns()

    def _fit_columns(self):
        if self._sizing:
            return
        self._sizing=True
        try:
            t=self._table
            w=t.viewport().width()
            hidden=set()
            if not self._all_columns:
                if w<1010:
                    hidden.update((6,8))
                if w<870:
                    hidden.add(9)
                if w<758:
                    hidden.add(1)
                if w<660:
                    hidden.add(0)
                if self._manual:
                    hidden.discard(9)
                    if w<775:
                        hidden.add(4)
            for i in range(t.columnCount()):
                if t.isColumnHidden(i)!=(i in hidden):
                    t.setColumnHidden(i,i in hidden)
            other=sum(t.columnWidth(i) for i in range(t.columnCount()) if i!=2)
            target_width=self._manual_target_width or max(182,w-other)
            if t.columnWidth(2)!=target_width:
                t.setColumnWidth(2,target_width)
        finally:
            self._sizing=False

    def _inspect(self,row,col):
        if 0 <= row < len(self.steps):
            self.inspect_requested.emit(self.steps[row])

    def set_plan(self,steps,running=False,origin=None,active=None,*,manual=False):
        self.manual_mode=manual
        self._table.configure(len(steps) if manual and not running else 0)
        self.update_btn.setVisible(manual)
        self.remove_btn.setVisible(manual)
        self.update_btn.setEnabled(not running)
        self.remove_btn.setEnabled(not running)
        self.import_btn.setVisible(not manual)
        self.paste_btn.setVisible(not manual and not self.multiple)
        self.next_btn.setVisible(not manual and self.multiple)
        self.run_btn.setText("执行队列" if manual else "开始用例")
        self.clear_btn.setText("清空队列" if manual else "清空计划")
        self._table.horizontalHeaderItem(4).setText("预计开始" if manual else "计划开始")
        self._table.horizontalHeaderItem(4).setToolTip("按各行定时时长累加，实际还包括读回和恢复耗时" if manual else "自用例开始计时")
        self.steps = list(steps)
        self.busy = running
        self.origin = origin
        self.run_btn.setEnabled(bool(steps) and not running)
        self.end_btn.setEnabled(running)
        self.clear_btn.setEnabled(bool(steps) and not running)
        self.import_btn.setEnabled(not running)
        self.paste_btn.setEnabled(not running)
        self._update_info()
        self.refresh(self._active if active is None else active)

    def batch_label(self,label,multiple=False,can_next=False):
        self.case_label=label
        self.multiple=multiple
        self.next_btn.setVisible(multiple and not self.manual_mode)
        self.next_btn.setEnabled(can_next)
        self.paste_btn.setVisible(not self.manual_mode and not multiple)
        self._update_info()

    def _update_info(self):
        if self.steps:
            text=f"{len(self.steps)} 条"
            if self.busy:
                text+=" · 保持中" if all(s.status in ("保持中","已完成") for s in self.steps) else " · 执行中"
            elif self.manual_mode and self.width()>725:
                text+=" · 拖动行调整顺序"
            elif self.width()>750:
                text+=" · 点击行定位信号"
        else:
            text="手动注入或导入用例" if self.width()>750 else ""
        if self.case_label and not self.manual_mode:
            text=self.case_label+"  ·  "+text.split(" · ")[0]
        self.info.setText(text)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._update_info()

    def _row(self,row,values,tip):
        for i,v in enumerate(values):
            item = QTableWidgetItem(str(v))
            item.setToolTip(tip+"\n"+"   ·   ".join(str(value) for value in values[3:9]))
            if i==7:
                item.setForeground(QColor(_COLORS.get(v,"#6b747e")))
            if values[7] in ("执行中","保持中"):
                item.setBackground(QColor("#deefe6"))
                item.setForeground(QColor("#105739"))
            self._table.setItem(row,i,item)

    def refresh(self,active_faults):
        selected=self._table.currentRow()
        self._active = list(active_faults)
        owned = {s.fid for s in self.steps if s.fid} if self.busy else set()
        self._manual = [a for a in self._active if a.fault_id not in owned]
        t = self._table
        t.setUpdatesEnabled(False)
        self._fit_columns()
        t.setRowCount(0)
        t.setRowCount(len(self.steps)+len(self._manual))
        focus = None
        later=set()
        replaced=set()
        if self.manual_mode:
            for i in reversed(range(len(self.steps))):
                if self.steps[i].target in later:
                    replaced.add(i)
                later.add(self.steps[i].target)
        for i,s in enumerate(self.steps):
            req = s.req
            target = f"{req.message_name}.{req.signal_name}" if req.signal_name else f"{req.message_name} / {FAULT_TYPE_LABELS[req.fault_type]}"
            val = str(req.value or "")+(" (原始)" if req.value_kind==ValueKind.RAW else "")
            values = [f"{i+1:02d}  {s.label}",req.bus,target,val,seconds(s.start_ms),
                      seconds(s.duration_ms) if s.duration_ms is not None else "到结束",
                      "—" if s.actual_ms is None else seconds(s.actual_ms),s.status,"—","查看信号"]
            if self.manual_mode:
                values[0]=f"≡   {i+1:02d}" if not self.busy else f"{i+1:02d}"
                if not s.duration_ms and i in replaced:
                    values[5]="至下次更新"
                values[9]="拖动排序" if not self.busy else "查看信号"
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
        self._fit_columns()
        self._countdowns()
        if self.manual_mode and not self.busy and 0<=selected<len(self.steps):
            t.setCurrentCell(selected,2)
        if focus is not None:
            t.scrollToItem(t.item(focus,2))
        t.setUpdatesEnabled(True)

    def _countdowns(self):
        if self.busy and self.origin is not None:
            now=(time.monotonic()-self.origin)*1000
            for i,s in enumerate(self.steps):
                if s.status=="执行中":
                    end=(s.confirmed_ms+s.duration_ms if s.confirmed_ms is not None else s.end_ms)
                    self._table.item(i,8).setText(f"{max(0,end-now)/1000:.1f} s")
                elif s.status=="保持中":
                    self._table.item(i,8).setText("到结束")
        for i,f in enumerate(self._manual,len(self.steps)):
            remaining=f.remaining_ms()
            if remaining is not None:
                self._table.item(i,8).setText(f"{remaining/1000:.1f} s")

    def selected_fault_id(self):
        i=self._table.currentRow()-len(self.steps)
        return self._manual[i].fault_id if 0<=i<len(self._manual) else None
