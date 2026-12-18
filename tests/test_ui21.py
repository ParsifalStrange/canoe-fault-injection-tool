"""UI and scenario checks on an isolated Qt window and an offline client."""
from pathlib import Path
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PyQt6.QtCore import Qt, QSettings, QPoint
from PyQt6.QtWidgets import QApplication, QMessageBox
from PyQt6.QtTest import QTest
from app.ui.main_window import MainWindow
from app.core.case_plan import read_file, make_plan
from app.core.dbc_model import DbcModel
from app.core.models import FaultType, TriggerMode

ROOT=(Path(__file__).resolve().parents[1] / "示例工程")
CASES=ROOT/"configs"/"cases"


@pytest.fixture(scope="module")
def app():
    qt=QApplication.instance() or QApplication([])
    qt.setQuitOnLastWindowClosed(False)
    yield qt


def process(ms=30):
    for _ in range(4):
        QApplication.processEvents()
    QTest.qWait(ms)


@pytest.fixture
def win(app,tmp_path,monkeypatch):
    errors=[]
    monkeypatch.setattr(QMessageBox,"warning",lambda *args:errors.append(str(args[1:])))
    window=MainWindow()
    window._layout_settings=QSettings(str(tmp_path/"window.ini"),QSettings.Format.IniFormat)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    process()
    yield window
    if window._service and window._service.plan_running:
        window._service.cancel_plan()
        process(200)
    window.close()
    process()
    assert not errors


@pytest.mark.parametrize("width,height",[(580,400),(640,420),(800,550),(1024,640),(1180,760)])
def test_layout_and_controls(win,width,height):
    win.resize(width,height)
    process()
    win._reset_layout()
    win._import_path(str(CASES/"03_点火门锁车窗.csv"))
    process()
    assert len(win.active_table.steps)==15
    config=win.fault_config
    bar=win.connection_panel
    table=win.active_table
    for widget in (config._inject_btn,config._stop_btn,config._recover_btn,
                   bar._cfg_edit,bar._start_btn,bar._connect_btn,bar._stop_btn,bar._mode_combo,
                   table.run_btn,table.end_btn,table.import_btn,table.clear_btn,
                   win.injection_tree._load_btn,win._log_size):
        assert widget.isVisible() and widget.width()>10
        assert win.rect().contains(widget.mapTo(win,widget.rect().bottomRight()))
        assert win.rect().contains(widget.mapTo(win,widget.rect().topLeft()))
    assert config.scroll.horizontalScrollBar().maximum()==0
    for i in (2,3,4,5,7):
        assert not table._table.isColumnHidden(i)
    win._all_columns.setChecked(True)
    process()
    assert all(not table._table.isColumnHidden(i) for i in range(10))
    if width<700:
        assert table._table.horizontalScrollBar().maximum()>0
    win._reset_layout()
    if height<500:
        assert win.log_tabs.height()<47
        win._log_size.click()
        process()
        assert win.log_tabs.height()>=47
        win._log_size.click()
        process()
        assert win.log_tabs.height()<47
    win._show_log.setChecked(False)
    process()
    assert win.log_tabs.isHidden()
    win._reset_layout()
    process()
    assert win.log_tabs.isVisible()


def test_handles_resize_persist_and_reset(win):
    win.resize(1150,760)
    process()
    win._reset_layout()
    process()
    for split,i,dx,dy in [(win.top_splitter,1,68,0),(win.body_splitter,1,0,38),
                          (win.body_splitter,2,0,-35)]:
        before=split.sizes()
        handle=split.handle(i)
        assert handle.isVisible()
        pos=handle.rect().center()
        QTest.mousePress(handle,Qt.MouseButton.LeftButton,pos=pos)
        QTest.mouseMove(handle,pos+QPoint(dx,dy),delay=20)
        QTest.mouseRelease(handle,Qt.MouseButton.LeftButton,pos=pos)
        process()
        assert split.sizes()!=before, (before,split.sizes())
    saved=win.top_splitter.sizes(),win.body_splitter.sizes()
    win._save_layout()
    win._reset_layout()
    process()
    assert win.top_splitter.sizes()!=saved[0]
    win._restore_layout()
    process()
    assert (win.top_splitter.sizes(),win.body_splitter.sizes())==saved
    QTest.mouseDClick(win.top_splitter.handle(1),Qt.MouseButton.LeftButton)
    process()
    assert win.top_splitter.sizes()!=saved[0]


def test_change_fault_type_and_trigger(win):
    cfg=win.fault_config
    cfg.set_target("EngineStatus","","CAN1")
    cfg._type_combo.setCurrentIndex(cfg._type_combo.findData(FaultType.COUNTER_DISTURB))
    process()
    assert cfg._mode_combo.isVisible() and cfg._count_spin.isVisible()
    assert cfg.build_request().fault_type==FaultType.COUNTER_DISTURB
    cfg.set_target("WindowRq","WindowRequest","CAN1")
    cfg._value_edit.setText("0")
    cfg._trigger_combo.setCurrentIndex(cfg._trigger_combo.findData(TriggerMode.TIMED))
    cfg._duration_edit.setText("450")
    process()
    req=cfg.build_request()
    assert req.fault_type==FaultType.SIGNAL_OVERRIDE and not cfg._mode_combo.isVisible()
    assert req.duration_ms==450 and req.value=="0"
    cfg._trigger_combo.setCurrentIndex(0)
    assert cfg.build_request().duration_ms is None


@pytest.mark.parametrize("filename,database,signals,hold",[
    ("03_点火门锁车窗.csv","canoe_project/simcan1/testTFS.dbc",
     {"IgnitionStatus","LockRequest","WindowRequest"},True),
    ("04_发动机多信号_离线.csv","sample_dbc/demo.dbc",
     {"EngineSpeed","EngineTemp","ThrottlePos"},False)])
def test_new_cases_in_gui(win,filename,database,signals,hold):
    expected=make_plan(read_file(CASES/filename),DbcModel(str(ROOT/database)))
    win.resize(800,550)
    cp=win.connection_panel
    cp._mode_combo.setCurrentIndex(cp._mode_combo.findData("fake"))
    cp._connect_btn.click()
    cp._start_btn.click()
    win._on_load_dbc(str(ROOT/database))
    win._import_path(str(CASES/filename))
    process()
    table=win.active_table
    assert len(table.steps)==len(expected)
    assert {s.req.signal_name for s in table.steps}==signals
    assert not win._client.active_faults
    table.run_btn.click()
    plan=win._run
    assert plan is not None
    identifiers={}
    for when in sorted({s.start_ms for s in expected}):
        expected_vals={s.req.signal_name:s.req.value for s in expected if s.start_ms==when}
        deadline=time.monotonic()+2.5
        while time.monotonic()<deadline:
            process(12)
            selected=[s for s in table.steps if s.start_ms==when]
            if all(s.status in ("保持中","执行中") for s in selected):
                break
        assert {v["signal"]:v["value"] for v in win._client.active_faults.values()}==expected_vals
        for step in selected:
            assert step.actual_ms is not None and abs(step.actual_ms-when)<250
            assert identifiers.setdefault(step.req.signal_name,step.fid)==step.fid
    if hold:
        process(150)
        assert len(win._client.active_faults)==3
        assert not any("Command=stop" in x for x in win._client.history)
        table.end_btn.click()
    deadline=time.monotonic()+2
    while win._run is not None and time.monotonic()<deadline:
        process()
    assert plan.done and not plan.error and not win._client.active_faults
    assert not win._service.list_active()
    assert table._table.rowCount()==len(expected)
