"""主窗口：组装各面板并编排交互。"""
from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from datetime import datetime

from PyQt6.QtCore import QObject, Qt, pyqtSignal, QSettings, QTimer
from PyQt6.QtGui import QIcon
from app.ui.layout import PaneSplitter, THEME, ICON, H, V
from PyQt6.QtWidgets import (
    QInputDialog,
    QFileDialog,
    QMainWindow,
    QMessageBox,
    QSizePolicy,
    QTabWidget,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app import __version__
from app.core.canoe_client import CanoeError, create_client
from app.core.case_manager import CaseManager
from app.core.dbc_model import DbcModel
from app.core.fault_service import FaultError, FaultService
from app.core.models import FAULT_TYPE_LABELS, FaultRequest, FaultType
from app.core.case_plan import read_file, make_plan
from app.core.models import TriggerMode
from app.core.canoe_client import DEMO_CFG
from app.ui.panels.active_fault_table import ActiveFaultTable
from app.ui.panels.connection_panel import ConnectionPanel
from app.ui.panels.fault_config_panel import FaultConfigPanel
from app.ui.panels.injection_tree import InjectionTree
from app.utils.logger import QtLogBridge


class StateBridge(QObject):
    """线程安全的状态桥：FaultService 后台线程 emit 后投递到 UI 线程。"""

    state_changed = pyqtSignal(object)  # ServiceState


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"CANoe 故障注入工具 v{__version__}")
        self.setWindowIcon(QIcon(ICON))
        self.setStyleSheet(THEME)
        self._layout_settings=QSettings("FaultBench","Layout21")
        self.setMinimumSize(580,400)
        screen=self.screen().availableGeometry()
        self.resize(min(1220,screen.width()-40),min(800,screen.height()-66))

        self._client = None
        self._service: FaultService | None = None
        self._dbc_model: DbcModel | None = None
        self._case_manager = CaseManager()
        self._last_logged_msg: str | None = None

        self._log_bridge = QtLogBridge()
        self._log_bridge.message.connect(self._on_log)
        self._log_bridge.technical.connect(self._on_technical_log)

        self._state_bridge = StateBridge()
        self._state_bridge.state_changed.connect(self._on_service_state)

        self._run = None
        self._stop_after = False
        self._close_after = False
        self._connected_cfg = None
        self._build_ui()
        self._connect_signals()
        self._project_dbc(str(DEMO_CFG))
        self._on_log("默认使用真实 CANoe。可先导入用例核对信号，连接并启动测量后点击“开始用例”。")

    # ---- UI 构建 ----
    def _build_ui(self) -> None:
        central=QWidget()
        central.setObjectName("workspace")
        self.setCentralWidget(central)
        layout=QVBoxLayout(central)
        layout.setContentsMargins(8,7,8,7)
        layout.setSpacing(7)
        self.connection_panel=ConnectionPanel()
        layout.addWidget(self.connection_panel)
        self.body_splitter=PaneSplitter(V,"bodySplitter",[445,345,210])
        self.top_splitter=PaneSplitter(H,"topSplitter",[350,650])
        self.injection_tree=InjectionTree()
        self.fault_config=FaultConfigPanel()
        self.top_splitter.addWidget(self.injection_tree)
        self.top_splitter.addWidget(self.fault_config)
        self.body_splitter.addWidget(self.top_splitter)
        self.active_table=ActiveFaultTable()
        self.body_splitter.addWidget(self.active_table)
        self.log_tabs=QTabWidget()
        self.log_tabs.setMinimumHeight(32)
        self._log_size=QPushButton("展开日志")
        self._log_size.setProperty("plain",True)
        self._log_size.setToolTip("展开或收起日志，也可拖动上方分隔条")
        self._log_size.clicked.connect(self._toggle_log)
        self.log_tabs.tabBarClicked.connect(self._expand_log_tab)
        self.log_tabs.setCornerWidget(self._log_size)
        self.log_tabs.installEventFilter(self)
        self.log_tabs.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Ignored)
        self.log_view=QTextEdit()
        self.tech_log_view=QTextEdit()
        for view,title in ((self.log_view,"操作日志"),(self.tech_log_view,"技术日志")):
            view.setReadOnly(True)
            view.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Ignored)
            self.log_tabs.addTab(view,title)
        self.body_splitter.addWidget(self.log_tabs)
        layout.addWidget(self.body_splitter,1)
        for pane in (self.connection_panel,self.injection_tree,self.fault_config,self.active_table):
            pane.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self._build_menu()
        self._arranged=False
        self._compact=False

    def _expand_log_tab(self,index):
        if self.log_tabs.height()<47:
            self._toggle_log()

    def _toggle_log(self):
        if self.log_tabs.height()<47:
            available=self.body_splitter.height()-2*self.body_splitter.handleWidth()
            height=max(74,round(available*.23))
            upper=round((available-height)*.55)
            self.body_splitter.setSizes([upper,available-height-upper,height])
        else:
            self._fold_log()

    def _fold_log(self):
        space=self.body_splitter.height()-2*self.body_splitter.handleWidth()-32
        self.body_splitter.setSizes([round(space*.58),round(space*.42),32])

    def eventFilter(self,obj,event):
        if obj is getattr(self,"log_tabs",None) and event.type()==event.Type.Resize:
            self._log_size.setText("展开日志" if obj.height()<47 else "收起日志")
            self._log_size.setToolTip(obj.tabToolTip(0) if obj.height()<47 else "收起日志，也可拖动上方分隔条")
        return super().eventFilter(obj,event)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if getattr(self,"_arranged",False):
            small=self.height()<500
            if small!=self._compact:
                self._compact=small
                if small:
                    self._normal_sizes=self.body_splitter.sizes()
                    self._fold_log()
                elif getattr(self,"_normal_sizes",None):
                    self.body_splitter.setSizes(self._normal_sizes)
                else:
                    self.body_splitter.reset_ratio()

    def showEvent(self,event):
        super().showEvent(event)
        if not self._arranged:
            self._arranged=True
            self._restore_layout()
            if self.height()<500:
                self._compact=True
                self._fold_log()

    def _restore_layout(self):
        for split in (self.top_splitter,self.body_splitter):
            state=self._layout_settings.value(split.objectName())
            if not state or not split.restoreState(state):
                split.reset_ratio()
            split.setChildrenCollapsible(False)
            split.setHandleWidth(12)

    def _reset_layout(self):
        self._show_log.setChecked(True)
        self._all_columns.setChecked(False)
        self.top_splitter.reset_ratio()
        self.body_splitter.reset_ratio()
        if self.height()<500:
            self._normal_sizes=self.body_splitter.ratio
            self._fold_log()
        self.active_table.reset_columns()
        self.fault_config.scroll.verticalScrollBar().setValue(0)

    def _save_layout(self):
        for split in (self.top_splitter,self.body_splitter):
            if split is self.body_splitter and (self.log_tabs.isHidden() or self._compact):
                continue
            self._layout_settings.setValue(split.objectName(),split.saveState())
        self._layout_settings.sync()

    def _connect_signals(self) -> None:
        self.connection_panel.connect_clicked.connect(self._on_connect)
        self.connection_panel.project_selected.connect(self._project_dbc)
        self.connection_panel.start_clicked.connect(self._on_start)
        self.connection_panel.stop_clicked.connect(self._on_stop)

        self.injection_tree.dbc_loaded.connect(self._on_load_dbc)
        self.injection_tree.item_selected.connect(self._on_item_selected)

        self.fault_config.inject_requested.connect(self._on_inject)
        self.fault_config.stop_requested.connect(self._on_stop_selected)
        self.fault_config.recover_all_requested.connect(self._on_recover_all)
        self.fault_config.save_case_requested.connect(self._on_save_case)
        self.fault_config.load_case_requested.connect(self._on_load_case)

        self.active_table.import_btn.clicked.connect(self._on_import_cases)
        self.active_table.paste_btn.clicked.connect(self._paste)
        self.active_table.run_btn.clicked.connect(self._start_plan)
        self.active_table.end_btn.clicked.connect(self._end_plan)
        self.active_table.clear_btn.clicked.connect(self._clear_plan)
        self.active_table.inspect_requested.connect(self._inspect_step)
        self.active_table.stop_requested.connect(self._on_stop_fault)
        self.active_table.replay_requested.connect(self._on_replay_fault)

    def _build_menu(self) -> None:
        case_menu = self.menuBar().addMenu("用例")
        case_menu.addAction("导出 CSV…", self._on_export_cases_csv)
        case_menu.addAction("导出 Excel…", self._on_export_cases_excel)
        case_menu.addAction("导入 CSV / Excel / TXT…", self._on_import_cases)
        case_menu.addAction("粘贴用例步骤…", self._paste)

        view_menu=self.menuBar().addMenu("视图")
        self._show_log=view_menu.addAction("显示日志")
        self._show_log.setCheckable(True)
        self._show_log.setChecked(True)
        self._show_log.setShortcut("F6")
        self._show_log.toggled.connect(self.log_tabs.setVisible)
        self._all_columns=view_menu.addAction("显示活动故障全部列")
        self._all_columns.setCheckable(True)
        self._all_columns.toggled.connect(self.active_table.show_all_columns)
        reset=view_menu.addAction("恢复默认布局")
        reset.setShortcut("Ctrl+Shift+R")
        reset.triggered.connect(self._reset_layout)
        log_menu = self.menuBar().addMenu("日志")
        log_menu.addAction("导出日志…", self._on_export_log)

    # ---- 连接 / 测量 ----
    def _on_connect(self, cfg_path: str, mode: str) -> None:
        if self._service and (self._service.plan_running or self._service.list_active()):
            self._on_log("请先结束用例并恢复活动故障，再切换工程")
            return
        try:
            client = create_client(mode)
            client.connect(cfg_path)
            service = FaultService(client, self._dbc_model, self._log_technical_threadsafe)
            service.set_state_callback(self._state_bridge.state_changed.emit)
            service.start_worker()
        except CanoeError as exc:
            self._connected_cfg=None
            self._on_log(f"连接失败：{exc}")
            self.connection_panel.set_status("● 连接失败", "red")
            QMessageBox.warning(self, "连接失败", str(exc))
            return

        if self._service:
            self._service.stop_worker()
        self._client = client
        self._service = service
        self._connected_cfg = (cfg_path,mode)
        if mode=="real":
            self._project_dbc(cfg_path)
        version = self._client.get_canoe_version()
        self.connection_panel.set_status("● 已连接", "green")
        self._on_log(f"连接成功（{version}），工程：{cfg_path or '(模拟)'}")
        working_cfg = getattr(client, "working_cfg_path", "")
        if working_cfg:
            self._on_log(f"CANoe 已打开工作副本：{working_cfg}")

    def _project_dbc(self, cfg_path):
        if self._service and self._service.plan_running:
            return
        cfg=Path(cfg_path)
        if not cfg.is_file():
            return
        choices=list(cfg.parent.glob("*.dbc"))
        if len(choices)>1:
            data=cfg.read_bytes().lower()
            choices=[p for p in choices if p.name.lower().encode("utf-8") in data or
                     p.name.lower().encode("gb18030") in data]
        if len(choices)==1:
            if not self._dbc_model or Path(self._dbc_model.path).resolve()!=choices[0].resolve():
                self._on_load_dbc(str(choices[0]))
        elif not self._dbc_model or Path(self._dbc_model.path).parent.resolve()!=cfg.parent.resolve():
            self._clear_plan()
            self._dbc_model=None
            self.injection_tree.load_model(None)
            if self._service:
                self._service.set_dbc_model(None)
            self._on_log("未找到唯一 DBC，请在左侧加载对应的 DBC 文件")

    def _on_start(self) -> None:
        if not self._client:
            self._on_log("请先连接 CANoe")
            return
        if not self._matches_connection():
            return
        try:
            self._client.start_measurement()
            self.connection_panel.set_status("● 测量中","green")
            self._on_log("测量已启动")
        except CanoeError as exc:
            self._on_log(f"启动测量失败：{exc}")

    def _on_stop(self) -> None:
        if not self._client:
            return
        try:
            if self._service and self._service.plan_running:
                self._stop_after=True
                self._end_plan()
                return
            self._client.stop_measurement()
        except CanoeError as exc:
            self._on_log(f"停止测量失败：{exc}")
            return
        if self._service:
            self._service.reset()
        self.active_table.refresh([])
        self.connection_panel.set_status("● 已连接","green")
        self._on_log("测量已停止，活动故障表已清空")

    # ---- DBC / 注入点 ----
    def _on_load_dbc(self, path: str) -> None:
        if self._service and self._service.plan_running:
            self._on_log("请先结束用例，再切换 DBC")
            return
        try:
            self._dbc_model = DbcModel(path)
        except Exception as exc:
            self._on_log(f"DBC 加载失败：{exc}")
            QMessageBox.warning(self, "DBC 加载失败", str(exc))
            return
        if self.active_table.steps:
            self._clear_plan()
            self._on_log("DBC 已切换，请重新导入用例以匹配当前信号")
        self.injection_tree.load_model(self._dbc_model)
        self.fault_config.set_target("","")
        if self._service:
            self._service.set_dbc_model(self._dbc_model)
        buses = [g["bus"] for g in self._dbc_model.build_bus_tree()]
        self.fault_config.set_available_buses(buses)
        self._on_log(f"DBC 加载成功：{path}，报文数 {self._dbc_model.message_count}")

    def _on_item_selected(self, message_name: str, signal_name: str, bus: str) -> None:
        self.fault_config.set_target(message_name, signal_name, bus)

    # ---- 故障注入 ----
    def _on_inject(self, req: FaultRequest) -> None:
        if not self._service:
            self._on_log("请先连接 CANoe")
            return
        if not self._matches_connection():
            return
        if not self._confirm_without_dbc([req]):
            return
        if self.fault_config.confirm_enabled():
            if not self._confirm_inject(req):
                return
        try:
            fid = self._service.inject(req)
            self._on_log(f"已提交故障注入请求：{fid}，等待执行确认")
            self.injection_tree.record_recent(
                req.message_name or "", req.signal_name or "", req.bus or "CAN1"
            )
        except FaultError as exc:
            self._on_log(f"注入失败：{exc}")
            QMessageBox.warning(self, "注入失败", str(exc))

    def _confirm_inject(self, req: FaultRequest) -> bool:
        target = req.message_name or ""
        if req.signal_name:
            target = f"{target} / {req.signal_name}"
        msg = (
            f"故障类型：{FAULT_TYPE_LABELS.get(req.fault_type, req.fault_type.value)}\n"
            f"目标：{target}\n"
            f"故障值：{req.value or '-'}\n"
            f"触发方式：{req.trigger_mode.value}"
        )
        return (
            QMessageBox.question(self, "确认注入", msg)
            == QMessageBox.StandardButton.Yes
        )

    def _confirm_without_dbc(self, reqs: list[FaultRequest]) -> bool:
        """存在信号篡改用例且未加载 DBC 时，提醒将跳过校验与范围告警。"""
        if self._dbc_model is not None:
            return True
        if not any(r.fault_type == FaultType.SIGNAL_OVERRIDE for r in reqs):
            return True
        return (
            QMessageBox.question(
                self,
                "未加载 DBC",
                "检测到信号篡改用例，但当前未加载 DBC 文件。\n"
                "将跳过信号存在性校验与范围告警，若信号名有误可能静默失败。\n\n"
                "是否继续注入？",
            )
            == QMessageBox.StandardButton.Yes
        )

    def _on_stop_selected(self) -> None:
        fid = self.active_table.selected_fault_id()
        if not fid:
            self._on_log("请先在活动故障表中选择要停止的故障")
            return
        self._on_stop_fault(fid)

    def _on_stop_fault(self, fault_id: str) -> None:
        if not self._service:
            return
        try:
            self._service.stop(fault_id)
            self._on_log(f"已提交停止请求：{fault_id}")
        except FaultError as exc:
            self._on_log(str(exc))

    def _on_replay_fault(self, fault_id: str) -> None:
        if not self._service:
            return
        try:
            new_id = self._service.replay(fault_id)
            self._on_log(f"已重放故障 {fault_id} → 新故障 ID {new_id}")
        except FaultError as exc:
            self._on_log(str(exc))

    def _on_recover_all(self) -> None:
        if not self._service:
            return
        if not self._client or not self._client.is_connected():
            self._on_log("未连接，全部恢复已禁用")
            return
        try:
            self._service.recover_all()
            self._on_log("已提交全部恢复请求")
        except FaultError as exc:
            self._on_log(str(exc))

    # ---- 用例 ----
    def _on_save_case(self, req: FaultRequest) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "保存用例", "configs/cases/", "YAML (*.yaml *.yml)"
        )
        if not path:
            return
        try:
            self._case_manager.save(req, path)
            self._on_log(f"用例已保存：{path}")
        except Exception as exc:
            self._on_log(f"保存用例失败：{exc}")

    def _on_load_case(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "加载用例", "configs/cases/", "用例文件 (*.csv *.xlsx *.txt *.yaml *.yml)"
        )
        if not path:
            return
        try:
            if Path(path).suffix.casefold() not in (".yaml",".yml"):
                self._import_path(path)
                return
            req = self._case_manager.load(path)
        except Exception as exc:
            self._on_log(f"加载用例失败：{exc}")
            return
        self.fault_config.apply_case(req)
        self._on_log(f"用例已加载：{path}")

    def _on_export_cases_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出用例 CSV", "configs/cases/", "CSV (*.csv)"
        )
        if not path:
            return
        try:
            reqs = self._requests_to_export()
            self._case_manager.export_csv(reqs, path)
            self._on_log(f"用例已导出（共 {len(reqs)} 条）：{path}")
        except Exception as exc:
            self._on_log(f"导出用例失败：{exc}")

    def _on_export_cases_excel(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出用例 Excel", "configs/cases/", "Excel (*.xlsx)"
        )
        if not path:
            return
        try:
            reqs = self._requests_to_export()
            self._case_manager.export_excel(reqs, path)
            self._on_log(f"用例已导出（共 {len(reqs)} 条）：{path}")
        except Exception as exc:
            self._on_log(f"导出用例失败：{exc}")

    def _requests_to_export(self) -> list[FaultRequest]:
        """导出用例：优先导出本次会话已注入的全部用例；无历史时退回当前表单。"""
        if self.active_table.steps:
            return [replace(s.req,duration_ms=s.duration_ms,
                            trigger_mode=TriggerMode.TIMED if s.duration_ms else TriggerMode.MANUAL,
                            start_ms=s.start_ms) for s in self.active_table.steps]
        if self._service:
            reqs = self._service.list_requests()
            if reqs:
                return reqs
        return [self.fault_config.build_request()]

    def _on_import_cases(self):
        path,_ = QFileDialog.getOpenFileName(self,"导入用例","configs/cases/","用例文件 (*.csv *.xlsx *.txt)")
        if path:
            self._import_path(path)

    def _import_path(self,path):
        try:
            self._load_rows(read_file(path,self._choose),Path(path).name)
        except Exception as exc:
            self._import_error(exc)

    def _paste(self):
        text,ok = QInputDialog.getMultiLineText(self,"粘贴用例步骤",
                    "例如  车速为200，持续10秒，然后车速降为50，持续1秒，然后车速为零持续到结束")
        if ok and text.strip():
            try:
                self._load_rows([["测试步骤"],[text]],"粘贴的用例")
            except Exception as exc:
                self._import_error(exc)

    def _choose(self,label,options):
        picked,ok=QInputDialog.getItem(self,"用例识别",label,options,0,False)
        return picked if ok else None

    def _import_error(self,exc):
        self._on_log(f"导入未完成：{exc}")
        if "已取消" not in str(exc):
            QMessageBox.warning(self,"导入未完成",str(exc))

    def _load_rows(self, rows, name):
        if self._service and self._service.plan_running:
            raise ValueError("请先结束正在执行的用例")
        if self._dbc_model is None:
            raise ValueError("请先在左侧加载 DBC")
        mappings={}
        def choose(label,options):
            k=(label,tuple(options))
            if k not in mappings:
                mappings[k]=self._choose(label,options)
            return mappings[k]
        try:
            steps=make_plan(rows,self._dbc_model,choose)
        except ValueError as exc:
            if "缺少持续时间" not in str(exc):
                raise
            ms,ok=QInputDialog.getInt(self,"补充缺失的时间",
                       "未指定持续时间的中间步骤使用多少毫秒？末步未指定时保持到结束。",1000,1,2147483647)
            if not ok:
                return
            steps=make_plan(rows,self._dbc_model,choose,ms)
        self._run=None
        self.active_table.set_plan(steps)
        self._inspect_step(steps[0])
        self._on_log(f"已导入 {name} {steps[0].req.related_case_id or ''}，共 {len(steps)} 条，"
                     f"{len({s.target for s in steps})} 个目标。请核对活动故障后点击“开始用例”。")

    def _inspect_step(self,s):
        self.injection_tree.reveal(s.req)
        self.fault_config.apply_case(replace(s.req,duration_ms=s.duration_ms,
            trigger_mode=TriggerMode.TIMED if s.duration_ms else TriggerMode.MANUAL))

    def _matches_connection(self):
        selected=(self.connection_panel.cfg_path(),self.connection_panel._mode_combo.currentData())
        if selected!=self._connected_cfg:
            self._on_log("模式或工程已更改，请重新连接后再执行")
            return False
        return True

    def _start_plan(self):
        if not self._service or not self._client.is_measurement_running():
            self._on_log("请先连接并启动测量，再开始用例")
            return
        if not self._matches_connection():
            return
        try:
            self._run=self._service.start_plan(self.active_table.steps)
            self.active_table.set_plan(self._run.steps,True)
            self._on_log(f"开始执行 {len(self._run.steps)} 条计划，按相对开始时间下发")
        except (ValueError,FaultError) as exc:
            self._on_log(f"无法开始：{exc}")
            QMessageBox.warning(self,"无法开始用例",str(exc))

    def _end_plan(self):
        if self._service and self._service.plan_running:
            self._service.cancel_plan()
            self._on_log("正在结束用例并恢复初始输入")

    def _clear_plan(self):
        if self._service and self._service.plan_running:
            return
        self._run=None
        self.active_table.set_plan([])

    def closeEvent(self,event):
        if self._service and self._service.plan_running:
            self._close_after=True
            self._end_plan()
            event.ignore()
            return
        if self._service:
            self._service.stop_worker()
        self._save_layout()
        event.accept()

    def _on_export_log(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出日志", "logs/", "文本 (*.txt)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("=== 操作日志 ===\n")
                f.write(self.log_view.toPlainText())
                f.write("\n=== 技术日志 ===\n")
                f.write(self.tech_log_view.toPlainText())
            self._on_log(f"日志已导出：{path}")
        except Exception as exc:
            self._on_log(f"导出日志失败：{exc}")

    # ---- 服务状态回调（后台线程 -> UI 线程）----
    def _on_service_state(self, state) -> None:
        if self._run is not None and state.plan is self._run:
            self.active_table.set_plan(state.rows,state.plan_running,state.plan_origin,state.active)
            if not state.plan_running:
                self._run=None
                if self._stop_after:
                    self._stop_after=False
                    if state.active:
                        self._on_log("还有活动故障未恢复，请核对后再停止测量")
                    else:
                        self._on_stop()
                if self._close_after:
                    self._close_after=False
                    if state.active:
                        self._on_log("还有活动故障未恢复，窗口保持打开")
                    else:
                        self.close()
        else:
            self.active_table.refresh(state.active)
        if state.last_message and state.last_message != self._last_logged_msg:
            self._last_logged_msg = state.last_message
            self._on_log(state.last_message)

    # ---- 日志 ----
    def _log_technical_threadsafe(self, msg: str) -> None:
        """FaultService 技术日志（系统变量 / Ack / 错误细节）→ 技术日志视图。"""
        self._log_bridge.technical.emit(msg)

    def _on_technical_log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.tech_log_view.append(f"[{ts}] {msg}")

    def _on_log(self, msg: str) -> None:
        if any(term in msg for term in ("失败","中止","无法","未连接","请先","未确认","未完成","已更改")):
            self._show_log.setChecked(True)
            self.log_tabs.setCurrentIndex(0)
            if self.log_tabs.height()<47:
                self._toggle_log()
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_view.append(f"[{ts}] {msg}")
        self.log_tabs.setTabToolTip(0,msg)
        if self.log_tabs.height()<47:
            self._log_size.setToolTip(msg)
        logging.getLogger("fi_panel").info(msg)