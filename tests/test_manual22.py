"""Manual ordering, observed lock feedback, recovery and stop races (offline)."""
from pathlib import Path
from types import SimpleNamespace as Obj
import threading
import time

import pytest
from PyQt6.QtCore import Qt,QPoint
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QMessageBox

from tests.test_ui21 import app,win,process
from app.core.canoe_client import RealCanoeClient,CanoeError,FakeCanoeClient,DEMO_CFG
from app.core.dbc_model import DbcModel
from app.core.manual_queue import manual_steps
from app.core.fault_service import FaultService,_Command
from app.core.models import FaultRequest,TriggerMode,FaultStatus

DBC=DbcModel(str(DEMO_CFG.with_name("testTFS.dbc")))


def req(value,ms=None,sig="Velocity",msg="EngineStatus"):
    return FaultRequest(message_name=msg,signal_name=sig,value=str(value),
                        duration_ms=ms,trigger_mode=TriggerMode.TIMED if ms else TriggerMode.IMMEDIATE)


def until(condition,timeout=3):
    deadline=time.monotonic()+timeout
    while not condition():
        assert time.monotonic()<deadline
        time.sleep(.005)


def gui_until(condition,timeout=3):
    deadline=time.monotonic()+timeout
    while not condition():
        assert time.monotonic()<deadline
        process(10)


def fake_service(client=None):
    c=client or FakeCanoeClient()
    c.connect("mock")
    c.start_measurement()
    service=FaultService(c,DBC)
    service.start_worker()
    return service,c


def connect(win):
    panel=win.connection_panel
    panel._mode_combo.setCurrentIndex(panel._mode_combo.findData("fake"))
    panel._connect_btn.click()
    panel._start_btn.click()
    process()


def add(win,r):
    win.fault_config.apply_case(r)
    win.fault_config._add_btn.click()
    process(5)


def test_drag_update_delete_and_start_once(win,monkeypatch):
    win.resize(1160,800)
    win._reset_layout()
    process()
    t=win.active_table
    table=t._table
    add(win,req(1,sig="IgnitionStatus"))
    add(win,req(50,250))
    add(win,req(200,250))
    add(win,req(0))
    assert [s.start_ms for s in t.steps]==[0,0,250,500]
    a=table.visualItemRect(table.item(2,2)).center()
    b=table.visualItemRect(table.item(1,2)).topLeft()+QPoint(5,2)
    QTest.mousePress(table.viewport(),Qt.MouseButton.LeftButton,pos=a)
    QTest.mouseMove(table.viewport(),b,delay=30)
    QTest.mouseRelease(table.viewport(),Qt.MouseButton.LeftButton,pos=b)
    process()
    assert [s.req.value for s in t.steps]==["1","200","50","0"]
    win.fault_config._value_edit.setText("210")
    t.update_btn.click()
    process()
    assert [s.req.value for s in t.steps]==["1","210","50","0"]
    add(win,req(11))
    t.remove_btn.click()
    process()
    assert len(t.steps)==4
    connect(win)
    assert not win._client.active_faults
    confirmations=[]
    def confirm(*args):
        confirmations.append(1)
        return QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox,"question",confirm)
    t.run_btn.click()
    assert table.queue_size==0 and not t.update_btn.isEnabled()
    gui_until(lambda:t.steps[-1].status=="保持中")
    assert len(confirmations)==1
    assert len({s.fid for s in t.steps[1:]})==1
    assert [v for v in win._client.history if "FI::Value=" in v]==[
        "write_sysvar:FI::Value=1","write_sysvar:FI::Value=210",
        "write_sysvar:FI::Value=50","write_sysvar:FI::Value=0"]
    assert not any("Command=stop" in v for v in win._client.history)
    assert len(win._client.active_faults)==2
    t.end_btn.click()
    gui_until(lambda:not t.busy)
    assert not win._client.active_faults
    assert table.queue_size==4 and t.steps[-1].status=="已结束"
    assert "结束并恢复" in win.tech_log_view.toPlainText()


def test_queue_keys_and_case_return(win):
    win._load_rows([["变量","值"],["速度",123]],"source")
    add(win,req(18,120))
    add(win,req(42,310))
    t=win.active_table
    QTest.keyClick(t._table,Qt.Key.Key_Up,Qt.KeyboardModifier.AltModifier)
    process()
    assert [s.req.value for s in t.steps]==["42","18"]
    assert [s.start_ms for s in t.steps]==[0,310]
    QTest.keyClick(t._table,Qt.Key.Key_Delete)
    process()
    assert [r.value for r in win._queued]==["18"]
    t.clear_btn.click()
    assert not t.manual_mode and t.steps[0].req.value=="123"


@pytest.mark.parametrize("extension",["csv","xlsx"])
def test_manual_round_trip(win,tmp_path,extension):
    for value in [40,10,0]:
        add(win,req(value))
    path=tmp_path/("order."+extension)
    export=win._case_manager.export_csv if extension=="csv" else win._case_manager.export_excel
    export(win._requests_to_export(),str(path),manual=True)
    win._clear_plan()
    win._import_path(str(path))
    assert win.active_table.manual_mode
    assert [r.value for r in win._queued]==["40","10","0"]


def test_invalid_manual_queue():
    with pytest.raises(ValueError,match="时长"):
        manual_steps([req(12,-2)],DBC)
    dry=req(3)
    dry.dry_run=True
    with pytest.raises(ValueError,match="预演"):
        manual_steps([dry],DBC)
    with pytest.raises(ValueError,match="数值"):
        manual_steps([req("nan")],DBC)


def test_hold_survives_other_timed_and_can_cancel():
    service,client=fake_service()
    try:
        plan=service.start_plan(manual_steps([req(1,sig="IgnitionStatus"),req(5,100)],DBC),manual=True)
        until(lambda:plan.steps[-1].status=="已完成")
        assert len(client.active_faults)==1
        assert next(iter(client.active_faults.values()))["signal"]=="IgnitionStatus"
        service.cancel_plan("测试手动结束")
        until(lambda:plan.done)
        assert not client.active_faults and plan.stop_reason=="测试手动结束"
    finally:
        service.stop_worker()


def test_duration_begins_after_confirmation_and_no_interim_restore():
    class Delayed(FakeCanoeClient):
        supports_demo_velocity=True
        def __init__(self):
            super().__init__()
            self.writes=[]
            self.value=9
        def set_demo_velocity(self,value):
            self.writes.append((value,time.monotonic()))
            previous=self.value
            time.sleep(.09)
            self.value=value
            return previous
    service,c=fake_service(Delayed())
    try:
        plan=service.start_plan(manual_steps([req(60,100),req(75,110)],DBC),manual=True)
        until(lambda:plan.done)
        assert not plan.error
        assert [v for v,ts in c.writes]==[60,75,9]
        assert c.writes[1][1]-c.writes[0][1]>=.185
        assert plan.stop_reason=="计划执行完毕"
    finally:
        service.stop_worker()


def test_cancel_before_next_write():
    service,c=fake_service()
    try:
        plan=service.start_plan(manual_steps([req(1,500),req(2)],DBC),manual=True)
        until(lambda:plan.steps[0].status=="执行中")
        service.cancel_plan()
        until(lambda:plan.done)
        assert not c.active_faults
        assert plan.steps[1].status=="已取消"
        assert not any("FI::Value=2" in x for x in c.history)
    finally:
        service.stop_worker()


def lock_fixture(tmp_path):
    c=RealCanoeClient()
    c._cfg_path=str(tmp_path/"demo.cfg")
    c._connected=c._demo_velocity=True
    values={"LockRequest":1,"LockState":0,"IgnitionStatus":1,"Velocity":30}
    class Signal:
        IsOnline=True
        def __init__(self,name):self.name=name
        @property
        def Value(self):return values[self.name]
    class Lock:
        MinValue=0
        MaxValue=1
        @property
        def Value(self):return values["LockRequest"]
        @Value.setter
        def Value(self,v):
            values["LockRequest"]=v
            values["LockState"]=0 if values["IgnitionStatus"] and values["Velocity"]>15 else v
    c._app=Obj(Configuration=Obj(FullName=c._cfg_path,OnlineSetup=Obj(WorkingMode=2)),
        Measurement=Obj(Running=True),Bus=Obj(GetSignal=lambda ch,msg,name:Signal(name)),
        System=Obj(Namespaces=lambda name:Obj(Variables=lambda _:Lock())))
    return c,values


def test_restore_lock_request_not_derived_output(tmp_path):
    c,values=lock_fixture(tmp_path)
    srv=FaultService(c,DBC)
    srv._execute(_Command("inject",req(0,None,"LockState","LockingState"),"lock"))
    assert values["LockRequest"]==0
    srv._execute(_Command("stop",fault_id="lock"))
    assert values["LockRequest"]==1 and values["LockState"]==0
    assert not srv.list_active() and "LockRequest" in srv.snapshot().last_message


def test_lock_rule_reports_real_context_and_does_not_fake_success(tmp_path):
    c,values=lock_fixture(tmp_path)
    r=req(1,None,"LockState","LockingState")
    values["LockRequest"]=0
    with pytest.raises(CanoeError,match="自动上锁"):
        c.apply_verified_signal(r,"1")
    assert values["LockRequest"]==0
    values["Velocity"]=15
    c.apply_verified_signal(r,"1")
    assert values["LockState"]==1


def test_stop_waits_for_inflight_recovery_and_deduplicates(win,monkeypatch):
    connect(win)
    svc=win._service
    fid=svc.submit(req(70))
    gui_until(lambda:len(svc.list_active())==1)
    entered=threading.Event()
    release=threading.Event()
    original=svc._execute_recover_all
    calls=[]
    def slow():
        calls.append(1)
        entered.set()
        release.wait(2)
        original()
    monkeypatch.setattr(svc,"_execute_recover_all",slow)
    win._on_recover_all()
    gui_until(entered.is_set)
    win._on_stop()
    win._on_recover_all()
    assert not svc.stop(fid)
    assert win._client.is_measurement_running()
    assert svc.list_active()
    release.set()
    gui_until(lambda:not win._client.is_measurement_running())
    assert not svc.list_active() and calls==[1]


def test_failure_preserves_table_and_measurement(win):
    connect(win)
    svc=win._service
    svc.submit(req(50))
    gui_until(lambda:len(svc.list_active())==1)
    win._client.set_write_failure("simulated failure")
    win._on_stop()
    gui_until(lambda:not win._stop_after)
    assert win._client.is_measurement_running()
    assert svc.list_active()[0].status==FaultStatus.ERROR
    win._client.set_write_failure(None)
    win._on_stop()
    gui_until(lambda:not win._client.is_measurement_running())
    assert not svc.list_active()
