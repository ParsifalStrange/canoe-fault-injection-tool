"""Regression tests for case persistence, validation and timed recovery."""
import json
import threading
from dataclasses import replace

import pytest
from openpyxl import load_workbook

from app.core.canoe_client import FakeCanoeClient
from app.core.case_manager import CaseManager
from app.core.fault_service import FaultService
from app.core.models import FaultRequest, TriggerMode, FaultType, ValueKind
from app.core.validators import ensure_required, check_signal_value
from app.core.dbc_model import DbcModel
from app.core.protection import read_rules
from app.core.tx_protection import read_profile
from app.ui.tx_controller import SAMPLE


def timed(**changes):
    return replace(FaultRequest(message_name='EngineStatus', signal_name='Velocity',
                   value='0', trigger_mode=TriggerMode.TIMED, duration_ms=1000), **changes)


@pytest.mark.parametrize("duration", [-1, 0, 2147483648])
def test_invalid_duration_rejected_before_dispatch(duration):
    with pytest.raises(ValueError):
        ensure_required(timed(duration_ms=duration))


@pytest.mark.parametrize("duration", [1, 2147483647])
def test_duration_limits(duration):
    ensure_required(timed(duration_ms=duration))


def test_count_zero_never_means_unlimited():
    with pytest.raises(ValueError):
        ensure_required(timed(fault_type=FaultType.CHECKSUM_DISTURB, signal_name=None, disturbance_count=0))


def test_case_roundtrip(tmp_path):
    manager=CaseManager()
    req=timed(start_ms=750,parallel_group='sync1',dry_run=True,note='=1+2')
    path=tmp_path/'case.yaml'
    manager.save(req,path)
    assert manager.load(path)==req


@pytest.mark.parametrize('suffix,method',[('yaml','save'),('csv','export_csv'),('xlsx','export_excel')])
def test_existing_destination_untouched(tmp_path,suffix,method):
    path=tmp_path/('existing.'+suffix)
    path.write_bytes(b'keep')
    with pytest.raises(FileExistsError):
        getattr(CaseManager(),method)(timed() if suffix=='yaml' else [timed()],path)
    assert path.read_bytes()==b'keep'


def test_excel_round_trip_and_serialization_count(tmp_path,monkeypatch):
    manager=CaseManager()
    rows=[timed(note='=1+2',start_ms=100*i,parallel_group='sync1') for i in range(5)]
    original=manager._to_row
    calls=[]
    def counted(request):
        calls.append(request)
        return original(request)
    monkeypatch.setattr(manager,'_to_row',counted)
    path=tmp_path/'export.xlsx'
    manager.export_excel(rows,path,manual=True)
    book=load_workbook(path,read_only=True,data_only=True)
    try:
        assert book.active['A2'].value=='=1+2'
    finally:
        book.close()
    assert manager.import_excel(path)==rows
    assert len(calls)==len(rows)


def test_invalid_manual_count_does_not_become_infinite():
    manager=CaseManager()
    data=manager._to_row(timed(fault_type=FaultType.CHECKSUM_DISTURB,signal_name=None))
    data.update(manual_order=1,disturbance_count="3x")
    with pytest.raises(ValueError):
        manager.read_manual_queue([list(data),list(data.values())])


def test_updates_do_not_spawn_sleeping_threads(monkeypatch):
    client=FakeCanoeClient()
    client.connect('sim.cfg')
    client.start_measurement()
    service=FaultService(client)
    service.start_worker()
    calls=[]
    original=threading.Thread.start
    def record(thread):
        calls.append(thread.name)
        return original(thread)
    monkeypatch.setattr(threading.Thread,'start',record)
    try:
        for i in range(8):
            service.submit(timed(value=str(i),duration_ms=60000))
            service._queue.join()
        assert len(service.list_active())==1
        assert not calls
        assert len(service._deadlines) == 1
        service.submit(timed(trigger_mode=TriggerMode.MANUAL, duration_ms=None))
        service._queue.join()
        assert len(service.list_active()) == 1
        assert not service._deadlines
        service.submit(timed(duration_ms=60000))
        service._queue.join()
        assert service._deadlines
        service.recover_all()
        service._queue.join()
        assert not service._deadlines and not service.list_active()
    finally:
        service.stop_worker()
        service._worker.join(2)

@pytest.mark.parametrize("value,kind",[("NaN",ValueKind.PHYSICAL),("inf",ValueKind.PHYSICAL),("0.5",ValueKind.RAW)])
def test_bad_numbers_never_reach_execution(value,kind):
    m=DbcModel(str(SAMPLE/'testTFS.dbc'))
    with pytest.raises(ValueError):
        check_signal_value(m,"EngineStatus","Velocity",value,kind)
    assert "警告" in check_signal_value(m,"EngineStatus","Velocity",210,ValueKind.PHYSICAL)


@pytest.mark.parametrize("reader",[read_rules,read_profile])
def test_malformed_rule_container_cannot_clear_rules(tmp_path,reader):
    m=DbcModel(str(SAMPLE/'testTFS.dbc'))
    p=tmp_path/'rule.json'
    p.write_text(json.dumps(dict(schema=1,dbc_sha256=m.digest,rules={})))
    with pytest.raises(ValueError):
        reader(p,m)
