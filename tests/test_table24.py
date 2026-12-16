"""2.4 table edit, keyboard, drag, round-trip and execution coverage."""
from dataclasses import replace
import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QLineEdit,QMessageBox
from PyQt6.QtTest import QTest

from tests.test_ui21 import app,win,process,CASES
from tests.test_manual22 import req,add,connect,gui_until,DBC,fake_service,until
from app.core.case_edits import export_batch,value_request,reschedule
from app.core.case_library import CaseLibrary
from app.core.case_plan import make_plan
from app.core.models import ValueKind
from app.core.manual_queue import manual_steps

SPEED=CASES/"01_车速分段.csv"
SYNC=CASES/"06_双信号同步.csv"


def cell(win,row,column,value,*,f2=False,cancel=False):
    t=win.active_table._table
    t.setCurrentCell(row,column)
    t.scrollToItem(t.item(row,column))
    process()
    if f2:
        QTest.keyClick(t,Qt.Key.Key_F2)
    else:
        p=t.visualItemRect(t.item(row,column)).center()
        QTest.mouseClick(t.viewport(),Qt.MouseButton.LeftButton,pos=p)
        QTest.mouseDClick(t.viewport(),Qt.MouseButton.LeftButton,pos=p)
    process()
    name={3:"valueCell",4:"startCell",5:"durationCell"}[column]
    editor=next(e for e in t.findChildren(QLineEdit,name) if e.isVisible())
    assert editor.selectedText()==editor.text()
    QTest.keyClicks(editor,value)
    QTest.keyClick(editor,Qt.Key.Key_Escape if cancel else Qt.Key.Key_Return)
    process()


def drag(win,old,new,shift=False):
    t=win.active_table._table
    t.scrollToTop()
    process()
    p,q=[t.visualItemRect(t.item(i,2)).center() for i in [old,new]]
    assert t.viewport().rect().contains(p) and t.viewport().rect().contains(q)
    mod=Qt.KeyboardModifier.ShiftModifier if shift else Qt.KeyboardModifier.NoModifier
    QTest.mousePress(t.viewport(),Qt.MouseButton.LeftButton,mod,pos=p)
    QTest.mouseMove(t.viewport(),q,delay=20)
    QTest.mouseRelease(t.viewport(),Qt.MouseButton.LeftButton,mod,pos=q)
    process()


def snapshot(rows):
    return [(s.req.value,s.start_ms,s.duration_ms) for s in rows]


def test_edit_value_start_drag_reverse_and_export(win,tmp_path):
    original=SPEED.read_bytes()
    win._import_path(str(SPEED))
    t=win.active_table
    cell(win,0,3,"210")
    assert win.fault_config._value_edit.text()=="210"
    cell(win,1,4,"12.5",f2=True)
    assert t.time_box.value()==12500
    assert snapshot(t.steps)==[("210",0,12500),("50",12500,1000),("0",13500,None)]
    drag(win,1,0)
    expected=[("50",0,1000),("210",1000,12500),("0",13500,None)]
    assert snapshot(t.steps)==expected
    drag(win,0,1)
    assert snapshot(t.steps)==[("210",0,12500),("50",12500,1000),("0",13500,None)]
    win._undo_table()
    assert snapshot(t.steps)==expected
    out=tmp_path/"速度.xlsx"
    export_batch(out,win._batch)
    cases,err=CaseLibrary().add([out])
    assert not err
    win._load_entries(cases)
    assert snapshot(t.steps)==expected
    assert SPEED.read_bytes()==original


def test_start_moves_adjacent_steps_and_preserves_gaps():
    rows=make_plan([["变量","输入值","开始时间(ms)","持续时间(ms)"],
        ["速度",10,0,1000],["速度",20,1000,600],["速度",0,2800,1000]],DBC)
    adjusted,_=reschedule(rows,1,750)
    assert snapshot(adjusted)==[("10",0,750),("20",750,600),("0",2800,1000)]
    adjusted,_=reschedule(rows,0,500)
    assert snapshot(adjusted)==[("10",500,1000),("20",1500,600),("0",2800,1000)]
    adjusted,_=reschedule(rows,1,2600)
    assert snapshot(adjusted)==[("10",0,2600),("20",2600,600),("0",3200,1000)]
    assert [s.start_ms for s in rows]==[0,1000,2800]
    with pytest.raises(ValueError):
        reschedule(rows,1,0)
    with pytest.raises(ValueError):
        reschedule(rows,0,2147483647)


def test_drag_terminal_hold_and_focus(win):
    win._import_path(str(SPEED))
    t=win.active_table
    drag(win,2,0)
    assert snapshot(t.steps)==[("0",0,1000),("200",1000,10000),("50",11000,None)]
    assert t._table.currentRow()==0
    assert win.fault_config._value_edit.text()=="0"
    win._undo_table()
    drag(win,0,2)
    assert snapshot(t.steps)==[("50",0,1000),("0",1000,10000),("200",11000,None)]
    assert t._table.currentRow()==2


def test_sync_group_and_individual_shift(win):
    entries,_=win._library.add([SYNC])
    win._load_entries(entries)
    t=win.active_table
    original=snapshot(t.steps)
    drag(win,2,0)
    assert snapshot(t.steps)==[("30",0,3000),("1",3000,6000),("80",3000,3000)]
    win._undo_table()
    assert snapshot(t.steps)==original
    drag(win,2,0,shift=True)
    assert snapshot(t.steps)==[("1",0,6000),("30",0,3000),("80",3000,3000)]
    win._undo_table()
    drag(win,0,2,shift=True)
    assert [s.start_ms for s in t.steps]==[0,3000,3000]
    assert next(s for s in t.steps if s.req.signal_name=="IgnitionStatus").start_ms==3000
    win._switch_preview(1)
    assert [s.start_ms for s in t.steps]==[0,0,2000]
    win._switch_preview(0)
    assert [s.start_ms for s in t.steps]==[0,3000,3000]


def test_keyboard_skips_whole_sync_group(win):
    entries,_=win._library.add([SYNC])
    win._load_entries(entries)
    t=win.active_table
    t._table.setCurrentCell(0,2)
    QTest.keyClick(t._table,Qt.Key.Key_Down,Qt.KeyboardModifier.AltModifier)
    process()
    assert [s.req.value for s in t.steps]==["30","1","80"]


def test_compact_explicit_gaps_and_reset_manual(win):
    win._load_rows([["变量","值","开始时间(ms)","持续时间(ms)"],
                    ["速度",100,200,500],["点火",1,200,1500],["速度",20,8000,1000]],"时序")
    win._calculate_starts()
    assert snapshot(win.active_table.steps)==[("100",0,500),("1",0,1500),("20",1500,1000)]
    win._undo_table()
    assert [s.start_ms for s in win.active_table.steps]==[200,200,8000]
    win._clear_plan()
    add(win,req(30,400))
    add(win,req(60,500))
    cell(win,1,4,"1.2s")
    assert win.active_table.steps[1].start_ms==1200
    win._calculate_starts()
    assert win.active_table.steps[1].start_ms==400 and win._queued[1].start_ms is None


def test_invalid_cell_keeps_original_and_no_draft(win,monkeypatch):
    win._import_path(str(SPEED))
    old=snapshot(win.active_table.steps)
    errors=[]
    monkeypatch.setattr(QMessageBox,"warning",lambda *args:errors.append(args[-1]))
    cell(win,0,3,"330",cancel=True)
    for col,value in [(3,"bad"),(3,"nan"),(4,"-1"),(4,"end"),(4,"1.0001"),(4,"0")]:
        cell(win,1,col,value)
    assert len(errors)==6
    assert not win._drafts and snapshot(win.active_table.steps)==old


def test_value_units_choices_and_raw():
    assert value_request(req(8),"-25",DBC).value=="-25"
    assert value_request(req(8),"250 km/h",DBC).value=="250"
    assert value_request(req(0,None,"IgnitionStatus"),"Engine On",DBC).value=="1"
    raw=replace(req(1),value_kind=ValueKind.RAW)
    assert value_request(raw,"0x10",DBC).value=="16"
    with pytest.raises(ValueError):
        value_request(raw,"1.25",DBC)


@pytest.mark.parametrize("ext",["xlsx","csv"])
def test_manual_edits_group_anchor_and_reimport(win,tmp_path,ext):
    add(win,req(1,300,"IgnitionStatus"))
    add(win,req(30,600))
    win.active_table.join_btn.click()
    add(win,req(0))
    cell(win,1,3,"75",f2=True)
    cell(win,0,4,"700ms")
    before=snapshot(win.active_table.steps)
    assert before==[("1",700,300),("75",700,600),("0",1300,None)]
    assert (win._queued[0].parallel_group==win._queued[1].parallel_group!="")
    path=tmp_path/("manual."+ext)
    export=win._case_manager.export_csv if ext=="csv" else win._case_manager.export_excel
    export(win._requests_to_export(),str(path),manual=True)
    win._clear_plan()
    win._import_path(str(path))
    assert snapshot(win.active_table.steps)==before
    cell(win,1,4,"auto")
    assert [s.start_ms for s in win.active_table.steps]==[0,0,600]


def test_single_shift_in_queue_keeps_time_slots(win):
    add(win,req(10,500))
    add(win,req(20,1000))
    add(win,req(1,800,"IgnitionStatus"))
    drag(win,0,1,shift=True)
    assert snapshot(win.active_table.steps)==[("20",0,500),("10",500,1000),("1",1500,800)]
    drag(win,2,0,shift=True)
    assert snapshot(win.active_table.steps)==[("20",0,500),("1",0,800),("10",800,1000)]
    assert win._queued[0].parallel_group==win._queued[1].parallel_group!=""
    win._undo_table()
    assert snapshot(win.active_table.steps)==[("20",0,500),("10",500,1000),("1",1500,800)]


def test_queue_wait_and_cancel():
    service,c=fake_service()
    try:
        anchors=[replace(req(35,160),start_ms=200),replace(req(72),start_ms=800)]
        run=service.start_plan(manual_steps(anchors,DBC),manual=True)
        until(lambda:run.steps[0].fid)
        assert run.steps[0].actual_ms>=195
        until(lambda:run.steps[0].status=="已完成")
        assert not c.active_faults
        until(lambda:run.steps[1].fid)
        assert run.steps[1].actual_ms>=795
        service.cancel_plan()
        until(lambda:run.done)
        run=service.start_plan(manual_steps([replace(req(9),start_ms=5000)],DBC),manual=True)
        until(lambda:run.origin is not None)
        service.cancel_plan()
        until(lambda:run.done)
        assert not run.error and not run.steps[0].fid and not c.active_faults
    finally:
        service.stop_worker()


def test_simulated_execution_respects_drag_and_new_times(win):
    win._import_path(str(SPEED))
    t=win.active_table
    cell(win,0,3,"210")
    cell(win,1,4,"0.38")
    cell(win,1,5,"280ms")
    cell(win,2,5,"240ms")
    drag(win,1,0)
    cell(win,0,4,"0.13")
    assert snapshot(t.steps)==[("50",130,280),("210",410,380),("0",790,240)]
    connect(win)
    t.run_btn.click()
    assert t.busy and not t._table.queue_size
    gui_until(lambda:not t.busy)
    assert [v for v in win._client.history if "FI::Value=" in v]==[
        "write_sysvar:FI::Value=50","write_sysvar:FI::Value=210","write_sysvar:FI::Value=0"]
    assert all(s.start_ms-1<=s.actual_ms<s.start_ms+160 for s in t.steps)
    assert not win._client.active_faults
