"""Duration cell editing and execution tests with a simulated bus."""
from pathlib import Path
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QLineEdit, QMessageBox
from PyQt6.QtTest import QTest
import pytest
from tests.test_ui21 import app,win,process,CASES
from tests.test_manual22 import connect,gui_until,req,add
from app.core.case_edits import export_batch,retime,duration_input
from app.core.case_library import CaseLibrary
from app.core.models import TriggerMode


def open_cell(win,i,by_key=False):
    t=win.active_table._table
    t.setCurrentCell(i,5)
    t.scrollToItem(t.item(i,5))
    process()
    if by_key:
        QTest.keyClick(t,Qt.Key.Key_F2)
    else:
        p=t.visualItemRect(t.item(i,5)).center()
        QTest.mouseClick(t.viewport(),Qt.MouseButton.LeftButton,pos=p)
        QTest.mouseDClick(t.viewport(),Qt.MouseButton.LeftButton,pos=p)
    process()
    return next(e for e in t.findChildren(QLineEdit,"durationCell") if e.isVisible())


def edit(win,index,value,by_key=False,key=Qt.Key.Key_Return):
    e=open_cell(win,index,by_key)
    QTest.keyClicks(e,value)
    QTest.keyClick(e,key)
    process()


def times(win):
    return [(s.start_ms,s.duration_ms) for s in win.active_table.steps]


def test_double_click_lengthen_shorten_f2_save_reload(win,tmp_path):
    path=CASES/"01_车速分段.csv"
    before=path.read_bytes()
    win._import_path(str(path))
    edit(win,0,"15")
    assert times(win)==[(0,15000),(15000,1000),(16000,None)]
    assert win.fault_config._duration_edit.text()=="15000"
    edit(win,1,"500ms",True)
    edit(win,0,"2.5s")
    assert times(win)==[(0,2500),(2500,500),(3000,None)]
    edit(win,2,"1")
    assert times(win)[2]==(3000,1000)
    edit(win,2,"0",True)
    assert times(win)[2]==(3000,None)
    assert [s.req.value for s in win.active_table.steps]==["200","50","0"]
    out=tmp_path/"test.xlsx"
    export_batch(out,win._batch)
    entries,errors=CaseLibrary().add([out])
    assert not errors
    expected=times(win)
    win._load_entries(entries)
    assert times(win)==expected and path.read_bytes()==before


def test_right_form_same_timing(win):
    win._import_path(str(CASES/"01_车速分段.csv"))
    win.fault_config._duration_edit.setText("12700")
    win.active_table.edit_step.click()
    assert times(win)==[(0,12700),(12700,1000),(13700,None)]


def test_cancel_bad_hold_no_partial_changes(win,monkeypatch):
    win._import_path(str(CASES/"01_车速分段.csv"))
    expected=times(win)
    edit(win,0,"60",key=Qt.Key.Key_Escape)
    assert not win._drafts and times(win)==expected
    errors=[]
    monkeypatch.setattr(QMessageBox,"warning",lambda *a:errors.append(a[-1]))
    for text in ("-1","0","2.0001","nonsense","2147483647ms"):
        edit(win,0,text)
        assert not win._drafts and times(win)==expected
    assert len(errors)==5


def test_other_signals_and_case_switch(win):
    cases,_=win._library.add([CASES/"06_双信号同步.csv"])
    win._load_entries(cases)
    edit(win,1,"4.25")
    assert times(win)==[(0,6000),(0,4250),(4250,3000)]
    win._switch_preview(1)
    assert times(win)==[(0,5000),(0,2000),(2000,3000)]
    win._switch_preview(0)
    assert times(win)==[(0,6000),(0,4250),(4250,3000)]
    assert [s.req.signal_name for s in win.active_table.steps]==["IgnitionStatus","Velocity","Velocity"]


def test_queue_group_duration(win):
    add(win,req(50,900))
    add(win,req(1,650,"IgnitionStatus"))
    win.active_table.join_btn.click()
    add(win,req(30))
    edit(win,0,"350ms")
    assert times(win)==[(0,350),(0,650),(650,None)]
    edit(win,1,"2")
    assert times(win)==[(0,350),(0,2000),(2000,None)]
    assert win._queued[1].trigger_mode==TriggerMode.TIMED
    assert win._queued[0].parallel_group==win._queued[1].parallel_group!=""
    edit(win,1,"0")
    assert times(win)==[(0,350),(0,None),(350,None)]
    assert win._queued[1].trigger_mode==TriggerMode.MANUAL


def test_editable_plan_cells_and_run_uses_new_timing(win):
    win._import_path(str(CASES/"01_车速分段.csv"))
    connect(win)
    t=win.active_table
    table=t._table
    editable=Qt.ItemFlag.ItemIsEditable
    assert [i for i in range(table.columnCount()) if table.item(0,i).flags() & editable]==[3,4,5]
    for i in range(3):
        edit(win,i,"250ms")
    t.run_btn.click()
    assert t.busy and all(not (table.item(0,i).flags() & editable) for i in (3,4,5))
    gui_until(lambda:not t.busy)
    assert all(s.status=="已完成" for s in t.steps)
    assert 225<=t.steps[1].actual_ms<450 and 475<=t.steps[2].actual_ms<700
    assert not win._client.active_faults


def test_units():
    for v in ("2.5","2500ms","2.5秒","2500毫秒","2.5 s"):
        assert duration_input(v)==2500
    assert duration_input("到结束") is None
