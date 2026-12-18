"""2.3 execution copies, workbook round trips and two-signal operation. No real CANoe."""
from pathlib import Path
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace as Obj
import time

import pytest
from PyQt6.QtWidgets import QFileDialog, QMessageBox
from tests.test_ui21 import app, win, process
from tests.test_manual22 import req, DBC, until, fake_service, add, connect, gui_until
from app.core.case_library import CaseLibrary
from app.core.case_edits import export_batch, change_steps
from app.core.case_plan import make_plan
from app.core.manual_queue import manual_steps
from app.core.canoe_client import RealCanoeClient
from app.core.fault_service import FaultService
from app.ui.dialogs.case_library import LibraryDialog

SAMPLE=(Path(__file__).resolve().parents[1] / "示例工程")/"configs"/"cases"/"05_批量选择示例.csv"


def signature(steps):
    return [(s.target,s.req.value,s.start_ms,s.duration_ms,s.req.parallel_group) for s in steps]


def test_edit_switch_export_and_reopen(win,tmp_path,monkeypatch):
    path=tmp_path/"原表.csv"
    original=SAMPLE.read_bytes()
    path.write_bytes(original)
    entries,_=win._library.add([path])
    win._load_entries(entries)
    t=win.active_table
    t.case_pick.activated.emit(3)
    win.fault_config.apply_case(req(1,1500,"IgnitionStatus"))
    win.fault_config._add_btn.click()
    assert not win._queued and len(t.steps)==3 and t.steps[1].start_ms==0
    assert t.steps[1].req.signal_name=="IgnitionStatus"
    win._focus_step(0)
    win.fault_config._value_edit.setText("120")
    t.edit_step.click()
    assert t.steps[0].req.value=="120"
    t.case_pick.activated.emit(0)
    win.fault_config.apply_case(req(30,100))
    t.time_box.setValue(875)
    t.add_step.click()
    assert t.steps[1].start_ms==875 and t.steps[1].req.value=="30"
    t.drop_step.click()
    assert len(t.steps)==2
    win._clear_plan()
    win._load_entries(entries)
    assert win._batch[3][1][0].req.value=="120"
    assert not any("120" in r for r in entries[3].rows)
    new=tmp_path/"新用例表.xlsx"
    def pick(dlg):
        assert len(dlg.checked())==4
        dlg.table.item(1,0).setCheckState(dlg.table.item(1,0).checkState().__class__.Unchecked)
        dlg.accept_checked()
        return 1
    monkeypatch.setattr(LibraryDialog,"exec",pick)
    monkeypatch.setattr(QFileDialog,"getSaveFileName",lambda *a,**kw:(str(new),""))
    t.export_batch.click()
    assert path.read_bytes()==original and new.exists()
    reload,errors=CaseLibrary().add([new])
    assert not errors and [e.case_id for e in reload]==["BCM-A","BCM-C","BCM-D"]
    for (_,before,_),(_,after,_) in zip([win._batch[i] for i in (0,2,3)],win._prepare_entries(reload),strict=True):
        assert signature(before)==signature(after)
    before=new.read_bytes()
    with pytest.raises(FileExistsError):
        export_batch(new,win._batch)
    assert new.read_bytes()==before
    with pytest.raises(ValueError):
        win._check_output(path)


def test_conflict_rejected_unchanged_and_adjacent_update():
    rows=make_plan([["信号","值","持续时间"],["车速",200,"到结束"]],DBC)
    with pytest.raises(ValueError,match="同一时刻"):
        change_steps(rows,DBC,None,req(65),0)
    later,_=change_steps(rows,DBC,None,req(50),10000)
    assert rows[0].duration_ms is None and later[0].duration_ms==10000
    assert later[1].req.value=="50"


def test_parallel_ui_queue_reorder_export_execute(win,tmp_path,monkeypatch):
    add(win,req(5,180))
    add(win,req(90,350))
    win.fault_config.apply_case(req(1,None,"IgnitionStatus"))
    t=win.active_table
    t.parallel_btn.click()
    assert [s.start_ms for s in t.steps]==[0,180,180]
    win._move_queued(2,0)
    assert [s.start_ms for s in t.steps]==[0,0,350]
    assert [s.req.value for s in t.steps]==["90","1","5"]
    before=signature(t.steps)
    path=tmp_path/"组.xlsx"
    monkeypatch.setattr(QFileDialog,"getSaveFileName",lambda *a,**kw:(str(path),""))
    t.export_batch.click()
    win._clear_plan()
    win._import_path(str(path))
    assert signature(t.steps)==before and t.manual_mode
    connect(win)
    monkeypatch.setattr(QMessageBox,"question",lambda *a:QMessageBox.StandardButton.Yes)
    t.run_btn.click()
    gui_until(lambda:len(win._client.active_faults)==2)
    gui_until(lambda:t.steps[-1].status=="已完成")
    assert len(win._client.active_faults)==1 and t.steps[1].status=="保持中"
    assert t.steps[0].fid==t.steps[2].fid
    t.end_btn.click()
    gui_until(lambda:not t.busy)
    assert not win._client.active_faults


@pytest.mark.parametrize("ext",["csv","xlsx"])
def test_queue_preserves_groups(tmp_path,win,ext):
    requests=[replace(r,parallel_group="A") for r in [req(25,500),req(1,250,"IgnitionStatus")]]
    win._show_queued(requests,0)
    path=tmp_path/("group."+ext)
    fn=win._case_manager.export_excel if ext=="xlsx" else win._case_manager.export_csv
    fn(win._requests_to_export(),str(path),manual=True)
    win._clear_plan()
    win._import_path(str(path))
    assert [s.req.parallel_group for s in win.active_table.steps]==["A","A"]
    assert [s.start_ms for s in win.active_table.steps]==[0,0]


def test_manual_mixed_timers_and_duplicate():
    a=replace(req(90,550),parallel_group="g")
    b=replace(req(1,180,"IgnitionStatus"),parallel_group="g")
    with pytest.raises(ValueError,match="同一信号"):
        manual_steps([a,a],DBC)
    service,c=fake_service()
    try:
        run=service.start_plan(manual_steps([a,b,req(40)],DBC),manual=True)
        until(lambda:len(c.active_faults)==2)
        until(lambda:run.steps[1].status=="已完成")
        assert run.steps[0].status=="执行中" and run.steps[2].status=="待执行"
        until(lambda:run.steps[-1].status=="保持中")
        assert run.steps[0].fid==run.steps[2].fid
        service.cancel_plan()
        until(lambda:run.done)
        assert not c.active_faults and not run.error
    finally:
        service.stop_worker()


def real_interface(tmp_path,fail=False):
    c=RealCanoeClient()
    c._cfg_path=str(tmp_path/"simulated.cfg")
    c._connected=c._demo_velocity=c._demo_overrange=True
    c.worker_context_factory=lambda:nullcontext
    writes=[]
    class Channel:
        MinValue=0
        MaxValue=255
        IsOnline=True
        def __init__(self,name,v):
            self.name=name
            self.v=v
        @property
        def Value(self):
            return self.v
        @Value.setter
        def Value(self,v):
            if fail and self.name=="IgnitionStart" and v==1:
                raise RuntimeError("simulated rejection")
            self.v=v
            writes.append((self.name,v,time.monotonic()))
    variables={k:Channel(k,v) for k,v in {"Velocity":7,"IgnitionStart":0,"WindowRequest":0}.items()}
    def signal(bus,msg,sig):
        return variables["IgnitionStart" if sig=="IgnitionStatus" else sig]
    c._app=Obj(Configuration=Obj(FullName=c._cfg_path,OnlineSetup=Obj(WorkingMode=2)),
        Measurement=Obj(Running=True),Bus=Obj(GetSignal=signal),
        System=Obj(Namespaces=lambda n:Obj(Variables=variables.__getitem__)))
    return c,variables,writes


@pytest.mark.parametrize("second",["点火状态","车窗请求"])
def test_simulated_com_signals_same_and_different_messages(tmp_path,second):
    client,variables,writes=real_interface(tmp_path)
    srv=FaultService(client,DBC)
    srv.start_worker()
    try:
        steps=make_plan([["开始时间(ms)","车速",second],[0,210,1],[750,35,""]],DBC)
        run=srv.start_plan(steps)
        until(lambda:len(srv.list_active())==2)
        assert not run.error and len(writes)==2 and writes[1][2]-writes[0][2]<.1
        assert variables["Velocity"].Value==210
        until(lambda:run.steps[2].status=="保持中")
        assert run.steps[0].fid==run.steps[2].fid and variables["Velocity"].Value==35
        srv.cancel_plan()
        until(lambda:run.done)
        assert not run.error and not srv.list_active()
        assert [v.Value for v in variables.values()]==[7,0,0]
        assert [v for k,v,t in writes if k=="Velocity"]==[210,35,7]
    finally:
        srv.stop_worker()


def test_simulated_com_reject_second_rolls_back_first(tmp_path):
    client,variables,writes=real_interface(tmp_path,True)
    srv=FaultService(client,DBC)
    srv.start_worker()
    try:
        steps=make_plan([["车速","点火状态"],[90,1]],DBC)
        run=srv.start_plan(steps)
        until(lambda:run.done)
        assert "simulated rejection" in run.error
        assert not srv.list_active() and [v.Value for v in variables.values()]==[7,0,0]
    finally:
        srv.stop_worker()


def test_regroup_existing_timed_rows(win):
    add(win,req(45,1200))
    add(win,req(1,2000,"IgnitionStatus"))
    t=win.active_table
    assert [s.start_ms for s in t.steps]==[0,1200]
    t.join_btn.click()
    assert [s.start_ms for s in t.steps]==[0,0]
    assert win._queued[0].parallel_group==win._queued[1].parallel_group!=""
    t.split_btn.click()
    assert [s.start_ms for s in t.steps]==[0,1200]
    assert all(not row.parallel_group for row in win._queued)


def test_same_case_ids_keep_independent_sheets(win,tmp_path):
    a=tmp_path/"a.csv"
    b=tmp_path/"b.csv"
    for path,val in [(a,5),(b,7)]:
        path.write_text(f"用例编号,标题,变量名,输入值\nSAME,=title,车速,{val}\n",encoding="utf8")
    entries,errors=win._library.add([a,b])
    assert not errors
    output=tmp_path/"both.xlsx"
    export_batch(output,win._prepare_entries(entries))
    cases,errors=CaseLibrary().add([output])
    assert not errors and len(cases)==2 and all(c.title=="=title" for c in cases)
    assert [steps[0].req.value for _,steps,_ in win._prepare_entries(cases)]==["5","7"]


def test_binary_signal_hint(win):
    win._on_item_selected("EngineStatus","IgnitionStatus","CAN1")
    assert "1 位" in win.fault_config._value_edit.toolTip()
    win._on_item_selected("EngineStatus","Velocity","CAN1")
    assert not win.fault_config._value_edit.toolTip()


def test_sync_example_runs_two_cases(win):
    entries,errors=win._library.add([SAMPLE.with_name("06_双信号同步.csv")])
    assert len(entries)==2 and not errors
    win._load_entries(entries)
    connect(win)
    win.active_table.run_btn.click()
    gui_until(lambda:len(win._client.active_faults)==2)
    gui_until(lambda:win._batch_pos==1 and len(win._client.active_faults)==2,9)
    gui_until(lambda:not win.active_table.busy,8)
    assert not win._client.active_faults and all(s.status=="已完成" for s in win.active_table.steps)
