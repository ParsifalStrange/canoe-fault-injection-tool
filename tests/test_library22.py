from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as Obj
import time
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFileDialog
from openpyxl import Workbook

from tests.test_ui21 import app,win,process
from tests.test_manual22 import connect,gui_until
from app.core.case_library import CaseLibrary
from app.core.canoe_client import RealCanoeClient
from app.core.write_log import WriteDelta,WriteReader,load_log_tail
from app.ui.dialogs.case_library import LibraryDialog


def sample(tmp_path):
    path=tmp_path/"A.csv"
    path.write_text("用例编号,标题,变量,值,时长ms\nA,首条,Velocity,19,175\n"
                    "B,保持,Velocity,48,到结束\nC,最后,Velocity,28,180\n",encoding="utf-8-sig")
    return path


def test_multi_file_sheet_id_and_duplicate(tmp_path):
    csv=sample(tmp_path)
    book=Workbook()
    for sheet in [book.active,book.create_sheet("B")]:
        sheet.append(["用例编号","用例名称","变量","值","持续时间"])
        sheet.append(["CASE1","测试","车速",0,1])
        sheet.append([None,"测试","车速",10,1])
        sheet.append(["CASE2","测试2","点火",1,1])
    book.create_sheet("hidden").sheet_state="hidden"
    path=tmp_path/"many.xlsx"
    book.save(path)
    lib=CaseLibrary()
    added,failures=lib.add([path,csv,csv,tmp_path/"missing.csv"])
    assert len(added)==7 and len(failures)==1
    assert [e.case_id for e in added]==["CASE1","CASE2","CASE1","CASE2","A","B","C"]
    assert len(added[0].rows)==3 and len(added[3].rows)==2
    lib.add([path])
    assert len(lib.entries)==7


def test_filter_and_pick_subset(win,tmp_path):
    lib=CaseLibrary()
    lib.add([sample(tmp_path)])
    dlg=LibraryDialog(lib,win)
    dlg.search.setText("最后")
    dlg.mark(True)
    dlg.search.clear()
    assert [e.case_id for e in dlg.checked()]==["C"]
    dlg.table.item(0,0).setCheckState(Qt.CheckState.Checked)
    dlg.accept_checked()
    assert [e.case_id for e in dlg.picked]==["A","C"]
    win._load_entries(dlg.picked)
    assert len(win._batch)==2 and not win._run
    connect(win)
    win.active_table.run_btn.click()
    gui_until(lambda:win._batch_pos==1 and not win.active_table.busy)
    assert [x for x in win._client.history if "FI::Value=" in x]==[
        "write_sysvar:FI::Value=19","write_sysvar:FI::Value=28"]
    assert not win._client.active_faults


def test_user_next_waits_for_hold_and_restores(win,tmp_path):
    added,_=win._library.add([sample(tmp_path)])
    win._load_entries(added[1:])
    connect(win)
    t=win.active_table
    t.run_btn.click()
    gui_until(t.next_btn.isEnabled)
    process(130)
    assert win._batch_pos==0
    assert list(win._client.active_faults.values())[0]["value"]=="48"
    t.next_btn.click()
    gui_until(lambda:win._batch_pos==1 and not t.busy)
    history=win._client.history
    i=history.index("write_sysvar:FI::Command=stop")
    assert i<history.index("write_sysvar:FI::Value=28")
    assert not win._client.active_faults


def test_end_stops_batch(win,tmp_path):
    entries,_=win._library.add([sample(tmp_path)])
    win._load_entries(entries[1:])
    connect(win)
    win.active_table.run_btn.click()
    gui_until(win.active_table.next_btn.isEnabled)
    win.active_table.end_btn.click()
    gui_until(lambda:not win.active_table.busy)
    process(200)
    assert not win._client.active_faults
    assert win._batch_pos==0 and not any("FI::Value=28" in x for x in win._client.history)


def test_rejected_step_does_not_start_next_case(win,tmp_path):
    entries,_=win._library.add([sample(tmp_path)])
    win._load_entries(entries)
    connect(win)
    win._client.set_inject_failure("failed")
    win.active_table.run_btn.click()
    gui_until(lambda:not win.active_table.busy)
    process(200)
    assert win._batch_pos==0 and win.active_table.steps[0].status=="失败"
    assert not win._client.active_faults


def test_write_window_deltas():
    buf=WriteDelta()
    assert buf.update("a\r\nb\r\n")=="a\nb"
    assert buf.update("a\nb")==""
    assert buf.update("a\nb\nb")=="b"
    assert buf.update("b\nb\nc")=="c"
    assert "清空" in buf.update("")
    assert buf.update("z")=="z"


def test_read_only_write_com_and_export(win,tmp_path,monkeypatch):
    c=RealCanoeClient()
    c._connected=True
    c._cfg_path=str(tmp_path/"fixture.cfg")
    source=Obj(Text="首次消息")
    c._app=Obj(Configuration=Obj(FullName=c._cfg_path),UI=Obj(Write=source))
    c.worker_context_factory=lambda:nullcontext
    r=WriteReader(c,win._log_bridge.canoe.emit,interval=.04)
    win._reader=r
    r.start()
    try:
        gui_until(lambda:"首次消息" in win.canoe_log_view.toPlainText())
        source.Text+="\nCAPL <event>"
        gui_until(lambda:"<event>" in win.canoe_log_view.toPlainText())
        process(120)
        text=win.canoe_log_view.toPlainText()
        assert text.count("首次消息")==1 and text.count("<event>")==1
        outfile=tmp_path/"export.txt"
        monkeypatch.setattr(QFileDialog,"getSaveFileName",lambda *a:(str(outfile),""))
        win._on_export_log()
        assert "=== CANoe 日志 ===" in outfile.read_text(encoding="utf-8")
        assert "<event>" in outfile.read_text(encoding="utf-8")
    finally:
        win._stop_write_reader()
        r.thread.join(1)
    assert not r.thread.is_alive()


def test_read_gbk_logs(tmp_path):
    path=tmp_path/"fixture.log"
    path.write_bytes("测量已启动".encode("gbk"))
    assert load_log_tail(path)=="测量已启动"
