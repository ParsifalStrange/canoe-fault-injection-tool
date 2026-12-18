"""Configure normal simulation TX protection independently of receive-only checks."""
from pathlib import Path
from datetime import datetime

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import (QDialog, QHBoxLayout, QVBoxLayout, QLabel, QPushButton,
    QFileDialog, QCheckBox, QLineEdit, QMessageBox, QSplitter, QWidget)

from app.core.dbc_model import DbcModel
from app.core.protection import candidates
from app.core.tx_protection import compile_tx, read_profile, save_profile, VirtualPublisher
from ..tx_controller import ROOT, SAMPLE
from ..layout import ShortLabel
from .crc_monitor import table,cell
from .crc_rule import RuleDialog


class TxDialog(QDialog):
    is_tx=True

    def __init__(self,controller):
        super().__init__(controller.win)
        self.tx=controller
        self.setWindowTitle('发送端 CRC 与 Counter   ·   Simulated Bus')
        screen=self.screen().availableGeometry()
        self.resize(min(1080,screen.width()-42),min(640,screen.height()-66))
        self.setMinimumSize(585,415)
        self.rows=[]
        self.preview=None
        box=QVBoxLayout(self)
        box.setContentsMargins(12,10,12,10)
        box.setSpacing(7)

        def btn(bar,name,callback,primary=False):
            b=QPushButton(name)
            b.setAutoDefault(False)
            b.setProperty('primary',primary)
            b.clicked.connect(lambda:self._run(callback))
            bar.addWidget(b)
            return b

        header=QHBoxLayout()
        self.title=ShortLabel()
        self.title.setProperty('title',True)
        header.addWidget(self.title,1)
        self.lab=btn(header,'手动干扰示例',self._lab,True)
        self.lab.setToolTip('载入 TxBench，准备一次 CRC 异常。不会自动连接或发送。')
        self.sample=btn(header,'载入示例用例',self._sample)
        self.demo=btn(header,'离线自测',self._demo,True)
        self.demo.setToolTip('在独立的虚拟发送端生成 16 帧并逐帧复核，不连接 CANoe，不替换当前用例')
        available = all((SAMPLE / name).is_file() for name in ('testTFS.dbc', 'rules.json'))
        self.demo.setVisible(available)
        self.lab.setVisible(available and (SAMPLE / 'Configuration2.cfg').is_file())
        self.sample.setVisible(not self.lab.isHidden() and (SAMPLE / 'TX_demo.csv').is_file())
        box.addLayout(header)
        row=QHBoxLayout()
        self.search=QLineEdit()
        self.search.setPlaceholderText('查找报文、ID、字段')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        row.addWidget(self.search,1)
        self.edit=btn(row,'配置规则',self._edit,True)
        self.add=btn(row,'新增分块',lambda:self._edit(True))
        self.remove=btn(row,'移除',self._remove)
        self.load=btn(row,'导入',self._import)
        self.save=btn(row,'导出',self._export)
        box.addLayout(row)
        self.grid=table(['报文','CAN ID','状态','通道','CRC 字段','计数器','算法','字节范围','前缀 / 后缀'],
                        [151,85,86,56,128,124,190,92,145])
        self.grid.setWordWrap(False)
        self.grid.itemSelectionChanged.connect(self._buttons)
        self.grid.cellDoubleClicked.connect(lambda *_:self._run(self._edit))
        split=QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(7)
        split.setStyleSheet('QSplitter::handle {background:#ccdbea; border-radius:3px;}')
        split.addWidget(self.grid)
        area=QWidget()
        lower=QVBoxLayout(area)
        lower.setContentsMargins(0,2,0,0)
        actions=QHBoxLayout()
        self.arm=QCheckBox('下次测量启用发送规则')
        self.arm.toggled.connect(self._arm)
        actions.addWidget(self.arm)
        actions.addStretch()
        self.sync=btn(actions,'采用接收规则',self._sync)
        self.inspect=btn(actions,'预览 4 帧',self._preview)
        self.read=btn(actions,'接收复核',self._read)
        self.read.setToolTip('用当前发送规则在 CRC 校验窗口复核离线生成的 ASC，或选择 CANoe 日志')
        lower.addLayout(actions)
        self.status=QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setStyleSheet('background:#e7f0ff;color:#184e96;padding:6px 9px;border-radius:5px;')
        lower.addWidget(self.status)
        self.caption=ShortLabel()
        self.caption.setProperty('title',True)
        lower.addWidget(self.caption)
        self.frames=table(['报文','帧序号','计数值','CRC','复核','原始数据（十六进制）'],[158,75,90,135,90,270])
        self.frames.setWordWrap(False)
        lower.addWidget(self.frames)
        split.addWidget(area)
        split.setSizes([240,295])
        box.addWidget(split,1)
        tip=QLabel('先更新计数器，再按覆盖字节计算 CRC。仅在虚拟发送端或 CANoe 仿真副本的现有发送点生效。')
        tip.setWordWrap(True)
        tip.setProperty('muted',True)
        box.addWidget(tip)
        self.timer=QTimer(self)
        self.timer.timeout.connect(self._live)
        self.timer.start(250)

    def _run(self,func):
        try:
            func()
        except Exception as exc:
            self.tx.win._on_log(f'发送端设置失败，{exc}')
            QMessageBox.warning(self,'发送端 CRC',str(exc))

    def _arm(self,selected):
        if self.tx.busy:
            return
        self.tx.armed=selected and bool(self.tx.rules)
        self.tx.status=('已就绪。请回主窗口连接并启动测量。修改规则后需重新启用。' if self.tx.armed
                        else '已关闭发送保护。下次启动测量将沿用工程原有行为。')
        self.tx._notify()

    def reload(self):
        t=self.tx
        self.preview=None
        self.frames.setRowCount(0)
        self.caption.setText('帧预览   ·   离线可逐帧检查，CANoe 测量请用原始日志复核')
        self.status.setText(t.status)
        self.arm.blockSignals(True)
        self.arm.setChecked(t.armed)
        self.arm.blockSignals(False)
        self.grid.setRowCount(0)
        self.rows=[]
        model=t.model
        self.title.setText((Path(model.path).name if model else '请在主窗口加载 DBC')+
                           f'    {len(set(r.message for r in t.rules))} 条报文  ·  {len(t.rules)} 个保护块')
        if model:
            for m in model.messages:
                hits=candidates(m)
                items=[(i,r) for i,r in enumerate(t.rules) if r.message==m.name]
                for i,r in items or [(None,None)]:
                    self.rows.append((m,i,r,hits))
            self.rows.sort(key=lambda x:(x[2] is None,not any(x[3]),x[0].frame_id))
        self.grid.setRowCount(len(self.rows))
        self.grid.setUpdatesEnabled(False)
        for row,(m,i,r,hits) in enumerate(self.rows):
            values=[m.name,f'0x{m.frame_id:X}'+('x' if m.is_extended_frame else ''),
                    ('运行中' if t.busy and t.timer.isActive() else '已配置') if r else ('待配置' if any(hits) else '未识别'),
                    f'CAN{r.channel}' if r else '—',
                    (r.crc_field or '—') if r else ', '.join(hits[0]) or '—',
                    (r.counter or '—') if r else ', '.join(hits[1]) or '—',
                    (r.algorithm or '仅计数器') if r else '双击配置',
                    r.coverage if r and r.crc_field else '—',
                    f'{r.prefix or "—"} / {r.suffix or "—"}' if r else '—']
            for col,val in enumerate(values):
                cell(self.grid,row,col,val)
        self.grid.setUpdatesEnabled(True)
        self._filter()
        if not t.rules and self.rows and not any(any(x[3]) for x in self.rows) and '无法' not in t.status:
            self.status.setText('未识别到保护字段。可手动指定，或点击“离线自测”使用独立示例。')
        if t.last:
            self._show(list(t.last.messages.values()),'离线模拟最近一帧  ·  '+str(t.last.path))
        if t.workspace:
            self.caption.setText('   |   '.join(t.workspace.summary))

    def _filter(self):
        query=self.search.text().casefold().strip()
        first=None
        for row,(m,*_) in enumerate(self.rows):
            match=(not query or query in f'{m.name} 0x{m.frame_id:X} {m.frame_id}'.casefold()
                   or any(query in s.name.casefold() for s in m.signals))
            self.grid.setRowHidden(row,not match)
            if match and first is None:
                first=row
        if first is not None:
            self.grid.setCurrentCell(first,0)
        self._buttons()

    def _selection(self):
        i=self.grid.currentRow()
        if i>=0 and i<len(self.rows) and not self.grid.isRowHidden(i):
            return self.rows[i]
        return None

    def _buttons(self):
        if not hasattr(self,'arm'):
            return
        item=self._selection()
        ready=not self.tx.busy
        existing=bool(item and item[2])
        self.arm.setEnabled(ready and bool(self.tx.rules))
        self.edit.setEnabled(bool(item) and ready)
        self.add.setEnabled(existing and ready)
        self.remove.setEnabled(existing and ready)
        self.load.setEnabled(ready and bool(self.tx.model))
        self.save.setEnabled(bool(self.tx.rules))
        self.sync.setEnabled(ready and bool(self.tx.model))
        self.inspect.setEnabled(existing and ready)
        self.lab.setEnabled(ready)
        self.sample.setEnabled(ready)
        self.demo.setEnabled(ready)
        self.read.setEnabled(bool(self.tx.rules))

    def _edit(self,additional=False):
        if not self.edit.isEnabled():
            return
        m,i,r,_=self._selection()
        origin=self.tx.model
        d=RuleDialog(m,None if additional else r,self)
        d.setWindowTitle('发送端保护规则 · '+m.name)
        if d.exec():
            if origin is not self.tx.model:
                raise ValueError('DBC 已切换，请重新选择')
            rules=list(self.tx.rules)
            if additional or i is None:
                rules.append(d.rule)
            else:
                rules[i]=d.rule
            self.tx.save(rules)
            self.grid.setCurrentCell(next(n for n,x in enumerate(self.rows) if x[2]==d.rule),0)

    def _remove(self):
        m,i,r,_=self._selection()
        if QMessageBox.question(self,'移除发送规则',f'仅移除 {m.name} 的选中分块？')==QMessageBox.StandardButton.Yes:
            self.tx.save([v for n,v in enumerate(self.tx.rules) if n!=i])

    def _sync(self):
        rx=ROOT/'configs'/'crc'/(self.tx.model.digest+'.json')
        if not rx.is_file():
            raise ValueError('当前 DBC 还没有保存的接收规则，请先在“CRC 校验”配置，或直接在本窗口配置发送规则')
        rules=read_profile(rx,self.tx.model)
        if not rules:
            raise ValueError('当前 DBC 没有接收规则')
        if not self.tx.rules or QMessageBox.question(self,'采用接收规则',f'使用 {len(rules)} 条接收规则替换发送规则？')==QMessageBox.StandardButton.Yes:
            self.tx.save(rules)

    def _import(self):
        path,_=QFileDialog.getOpenFileName(self,'导入同一 DBC 的 CRC / TX 规则','','规则 (*.json)')
        if path:
            rules=read_profile(path,self.tx.model)
            if self.tx.rules and QMessageBox.question(self,'导入规则',f'用 {len(rules)} 条规则替换发送设置？')!=QMessageBox.StandardButton.Yes:
                return
            self.tx.save(rules)

    def _export(self):
        path,_=QFileDialog.getSaveFileName(self,'另存为新文件','TX_rules.json','规则 (*.json)')
        if path:
            save_profile(path,self.tx.model,self.tx.rules)

    def _lab(self):
        from app.core.models import FaultRequest,FaultType
        from app.core.bench_fixture import matches
        w=self.tx.win
        if w._client or w.active_table.steps or w._queued:
            raise ValueError('请在未连接且没有计划的窗口中准备手动示例')
        w.connection_panel._cfg_edit.setText(str(SAMPLE/'Configuration2.cfg'))
        w.connection_panel._mode_combo.setCurrentIndex(0)
        w._on_load_dbc(str(SAMPLE/'testTFS.dbc'))
        if not self.tx.model:
            return
        if not matches(self.tx.model,self.tx.rules):
            self.tx.rules=read_profile(SAMPLE/'rules.json',self.tx.model)
            self.tx._notify()
        self.arm.setChecked(True)
        req=FaultRequest(message_name='BenchStatus',fault_type=FaultType.CHECKSUM_DISTURB,
                         disturbance_mode=3,disturbance_count=1,value='1')
        w.injection_tree.reveal(req)
        w.fault_config.apply_case(req)
        w.fault_config._confirm_check.setChecked(True)
        w._on_log('已准备 TxBench 手动示例，默认离线。可切换真实 CANoe 的 Simulated Bus。连接并启动测量后，点击单条注入。')
        self.hide()

    def _sample(self):
        w=self.tx.win
        if w._client or w.active_table.steps or w._queued:
            raise ValueError('当前已有连接或计划。可直接使用“离线自测”，或在无连接、无计划的新窗口载入示例。')
        w.connection_panel._cfg_edit.setText(str(SAMPLE/'Configuration2.cfg'))
        w.connection_panel._mode_combo.setCurrentIndex(0)
        w._on_load_dbc(str(SAMPLE/'testTFS.dbc'))
        entries,errors=w._library.add([SAMPLE/'TX_demo.csv'])
        if errors:
            raise ValueError(str(errors))
        w._library_action.setText(f'用例库 ({len(w._library.entries)})')
        w._load_entries(entries)
        self.search.clear()
        self.status.setText('已载入 TX-01，默认离线。核对规则并勾选启用，回主窗口点击连接、启动测量、开始用例。')
        w._on_log(self.status.text())

    def _demo(self):
        model=DbcModel(str(SAMPLE/'testTFS.dbc'))
        rules=read_profile(SAMPLE/'rules.json',model)
        self._simulate(model,rules,8,True)

    def _preview(self):
        m=self._selection()[0]
        self._simulate(self.tx.model,[r for r in self.tx.rules if r.message==m.name],4,False)

    def _simulate(self,model,rules,cycles,demo):
        path=ROOT/'logs'/'tx'/datetime.now().strftime('%Y%m%d_%H%M%S_%f_preview.asc')
        pub=VirtualPublisher(model,rules,path)
        rows=[]
        try:
            save_profile(path.with_suffix('.json'),model,rules)
            for i in range(cycles):
                for name,tx in pub.messages.items():
                    if demo:
                        sig,value=(('SampleValue',80 if i<4 else 30) if name=='BenchStatus' else ('DetailValue',1))
                        active=[dict(fault_type='signal_override',bus='CAN1',message=name,signal=sig,value=value,raw=False)]
                    else:
                        active=[]
                    tx.send_virtual(tx.virtual_payload(active))
                    from app.core.tx_protection import asc_line
                    pub.f.write(asc_line(tx,i*(tx.msg.cycle_time or 100)/1000))
                    rows.append(self._row(tx))
        finally:
            pub.close()
        self.preview=(model,rules,path)
        failures=sum(t.failed for t in pub.messages.values())
        self._fill(rows)
        label='独立自测' if demo else '初始值预览'
        self.caption.setText(f'{label}   ·   {len(rows)} 帧   ·   异常 {failures}   ·   {path.name}')
        self.status.setText(f'{label}已完成。首帧建立计数基准，数据仅写入本机 ASC。点击“接收复核”检查刚生成的文件。')
        self.read.setEnabled(True)
        self.tx.win._on_log(f'发送端{label} {len(rows)} 帧，异常 {failures}。{path}')

    def _read(self):
        w=self.tx.win
        if w._crc and w._crc.timer.isActive():
            raise ValueError('接收端正在读取其他日志，请先停止读取')
        if self.preview:
            model,rules,path=self.preview
        else:
            model,rules,path=self.tx.model,self.tx.rules,self.tx.last.path if self.tx.last else None
        if len({r.message for r in rules})!=len(rules):
            raise ValueError('接收端每条报文支持一个分块。多分块可查看下方逐块复核，或分别配置接收规则。')
        w._open_crc()
        view=w._crc
        view._set_model(model,tx_rules=rules)
        view.info.setText('本次只读使用发送规则。请打开 ASC 或 BLF，或跟踪 CANoe 正在追加的 ASC。')
        view.direction.setCurrentIndex(0)
        if path:
            view.begin(path)

    @staticmethod
    def _row(tx):
        join=lambda attr:' / '.join(getattr(v,attr) or '—' for v in tx.last_checks)
        state='异常' if any(v.status=='异常' for v in tx.last_checks) else ('首帧' if any(v.status=='首帧' for v in tx.last_checks) else '通过')
        return [tx.msg.name,tx.count,join('actual_rc'),join('actual_crc'),state,tx.last.hex(' ').upper()]

    def _fill(self,rows):
        self.frames.setRowCount(len(rows))
        for i,values in enumerate(rows):
            for col,value in enumerate(values):
                cell(self.frames,i,col,value)

    def _show(self,streams,text):
        self.caption.setText(text)
        self._fill([self._row(s) for s in streams if s.count])

    def _live(self):
        if self.isVisible() and self.tx.publisher:
            self._show(list(self.tx.publisher.messages.values()),'离线模拟  ·  最近一帧  ·  '+self.tx.publisher.path.name)
