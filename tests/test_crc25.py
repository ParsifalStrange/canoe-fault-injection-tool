"""CRC/RC v2.5 acceptance tests. Only fixtures and local log files are used."""
import csv
import time
import zlib
from dataclasses import replace
from pathlib import Path
import pytest
from app.core.crc_trace import Asc, Scan
from app.core.protection import (ALGORITHMS, CUSTOM, BAD, FIRST, OK, Rule, Checker,
                                 candidates, compile_rules, read_rules, store_rules)
from app.core.dbc_model import DbcModel
from app.core.models import FaultRequest, FaultStatus, FaultType
from app.core.fault_service import FaultService, FaultError
from app.core.canoe_client import FakeCanoeClient
from tests.test_ui21 import app, win, process

ROOT = (Path(__file__).resolve().parents[1] / "示例工程")
DEMO = ROOT/'configs'/'crc_demo'
DBC = ROOT/'sample_dbc'/'CRC_Demo.dbc'
EXAMPLE = DEMO/'example.asc'
R = Rule('BenchStatus', crc_field='Status_CRC', algorithm='CRC-8/SAE-J1850',counter='RollingCounter')
ONE = bytes.fromhex('0E 00 00 20 0A 00 00 4E')
LINE = b'0.000000 1 321 Rx d 8 0E 00 00 20 0A 00 00 4E\n'


@pytest.fixture
def model():
    return DbcModel(str(DBC))


@pytest.mark.parametrize('algorithm,expected', [
    ('CRC-8/SAE-J1850',0x4B),('CRC-8/AUTOSAR',0xDF),('CRC-8/SMBUS',0xF4),
    ('CRC-8/MAXIM-DOW',0xA1),('CRC-16/IBM-3740 (CCITT-FALSE)',0x29B1),
    ('CRC-16/ARC',0xBB3D),('CRC-16/MODBUS',0x4B37),('CRC-16/XMODEM',0x31C3),
    ('CRC-32/AUTOSAR',0x1697D06A),('CRC-32/ISO-HDLC',0xCBF43926),('CRC-32/ISCSI',0xE3069283),
])
def test_catalog(algorithm,expected):
    assert ALGORITHMS[algorithm].calc(b'123456789') == expected


def test_detection(model):
    assert candidates(model.messages[0]) == (['Status_CRC'],['RollingCounter'],[])
    assert candidates(model.messages[1]) == (['DetailCRC'],['AliveCounter'],[])
    other=DbcModel(str(ROOT/'canoe_project'/'simcan1'/'testTFS.dbc'))
    assert not any(any(candidates(m)) for m in other.messages)


def test_custom(model):
    check=Checker(model.messages[0],replace(R,algorithm=CUSTOM,poly='1D',init='0xff',xorout='FF'))
    v=check.check(ONE)
    assert v.status==FIRST and v.crc_state==OK and v.actual_crc==v.expected_crc=='0x4E'
    assert check.check(ONE).rc_state=='重复'
    corrupt=ONE[:-1]+b'\0'
    v=check.check(corrupt)
    assert v.status==BAD and v.crc_state=='不匹配' and v.rc_state=='重复'
    assert '长度' in check.check(ONE[:-1]).reason and check.check(ONE).status==FIRST


@pytest.mark.parametrize('change',[
    dict(channel=0),dict(channel=True),dict(algorithm=''),dict(algorithm='CRC-16/ARC'),
    dict(crc_field='unknown'),dict(counter='Status_CRC'),dict(coverage='2,2'),
    dict(coverage='1-8'),dict(coverage='7'),dict(minimum=15),dict(maximum=16),
    dict(prefix='f'),dict(algorithm=CUSTOM,poly='100',init='0',xorout='0'),
    dict(crc_field='',counter=''),dict(crc_field='RollingCounter',counter=''),
    dict(algorithm=CUSTOM,poly='0',init='0',xorout='0'),dict(minimum=-1),dict(suffix='xyz')])
def test_invalid_configuration(model,change):
    with pytest.raises(ValueError):
        compile_rules(model,[replace(R,**change)])


def test_counter_only(model):
    check=Checker(model.messages[0],Rule('BenchStatus',counter='RollingCounter',minimum=2,maximum=14))
    results=[check.check(bytes([b])+bytes(7)) for b in (13,14,2,2,4,15,3)]
    assert [v.rc_state for v in results]==[FIRST,OK,OK,'重复','跳变','越界',FIRST]
    assert all(v.crc_state=='未启用' for v in results)
    assert results[2].expected_rc=='2'


def test_json_roundtrip(model,tmp_path):
    path=tmp_path/'rule.json'
    store_rules(path,model,[R])
    assert read_rules(path,model)=={R.message:R}
    with pytest.raises(FileExistsError):
        store_rules(path,model,[])
    with pytest.raises(ValueError):
        store_rules(path,model,[R,R],replace=True)
    assert read_rules(path,model)=={R.message:R}
    other=DbcModel(str(ROOT/'sample_dbc'/'demo.dbc'))
    with pytest.raises(ValueError,match='指纹'):
        read_rules(path,other)
    with pytest.raises(ValueError):
        compile_rules(model,[replace(R,message='Unknown')])
    store_rules(path,model,[],replace=True)
    assert read_rules(path,model)=={}


def test_crc32_little_endian_and_zero_padding(tmp_path):
    p=tmp_path/'isolated.dbc'
    p.write_text('VERSION ""\nBS_:\nBU_: Test\nBO_ 101 Example: 8 Test\n SG_ CRC32 : 32|32@1+ (1,0) [0|4294967295] "" Test\n',encoding='ascii')
    model=DbcModel(str(p))
    r=Rule('Example',crc_field='CRC32',algorithm='CRC-32/ISO-HDLC',coverage='3,0-1,4-7',
           zero_crc=True,prefix='AB CD',suffix='FF')
    code=zlib.crc32(bytes.fromhex('AB CD 04 01 02 00 00 00 00 FF'))
    frame=bytes.fromhex('01 02 03 04')+code.to_bytes(4,'little')
    assert Checker(model.messages[0],r).check(frame).status==OK
    assert Checker(model.messages[0],replace(r,zero_crc=False)).check(frame).status==BAD
    reflected=replace(r,algorithm=CUSTOM,poly='04C11DB7',init='FFFFFFFF',xorout='FFFFFFFF',refin=True,refout=True)
    assert Checker(model.messages[0],reflected).check(frame).status==OK


def test_demo_and_csv(model,tmp_path):
    rules=read_rules(DEMO/'rules.json',model)
    job=Scan(model,rules.values(),EXAMPLE,tmp_path)
    job.run()
    counts,stats,recent=job.snapshot()
    assert not job.error and counts=={'已校验':16,'异常':3,'首帧':2,'通过':11,'计数错':2,'CRC 错':1}
    assert stats['BenchDetail'][:2]==(8,0)
    assert stats['BenchStatus'][:2]==(8,3)
    assert [v.reason for _,_,v in job.snapshot(True)[2]]==['CRC 不匹配','计数器重复','计数器跳变']
    with job.report.open(encoding='utf-8-sig') as f:
        rows=list(csv.DictReader(f))
    assert read_rules(job.report.with_suffix('.json'),model)==rules
    assert len(rows)==16 and rows[0]['CRC 期望']=='0x4E'
    assert rows[1]['CRC 实际']==rows[1]['CRC 期望']
    assert rows[6]['判定']==BAD and rows[6]['DBC SHA256']==model.digest


def test_asc_fd_extended_and_decimal():
    p=Asc()
    line=b'0.008 CANFD 2 Tx 18ABCDx Bench 1 0 9 12 00 01 02 03 04 05 06 07 08 09 0A 0B'
    f=p.parse(line)
    assert f.extended and f.identifier==0x18abcd and f.channel==2 and f.data==bytes(range(12))
    assert p.parse(line.replace(b' Bench',b''))==f
    assert p.parse(b'0.800 1 10 Rx r 8') is None
    p.parse(b'base dec timestamps absolute')
    assert p.parse(b'0.0 1 801 Rx d 8 14 0 0 32 10 0 0 78').data==ONE


def test_filters_and_reset(model,tmp_path):
    path=tmp_path/'input.asc'
    path.write_bytes(LINE+LINE.replace(b'1 321',b'2 321')+LINE.replace(b'321',b'321x')+
                     LINE.replace(b'Rx',b'Tx')+LINE[:-4]+b'\n'+LINE)
    job=Scan(model,[R],path,tmp_path,direction='Rx')
    job.run()
    assert job.counts=={'未匹配':2,'无效行':1,'已校验':2,'首帧':2}
    with pytest.raises(ValueError):
        Scan(model,[],path,tmp_path)
    with pytest.raises(ValueError):
        Scan(model,[R],tmp_path/'input.blf',tmp_path,live=True)
    job=Scan(model,[R],tmp_path/'missing.asc',tmp_path)
    job.run()
    assert job.error and not job.counts


def test_blf(model,tmp_path):
    import can
    path=tmp_path/'tiny.blf'
    with can.BLFWriter(str(path)) as writer:
        for ch in (0,1):
            writer.on_message_received(can.Message(timestamp=1700000000,channel=ch,arbitration_id=0x321,
                                                  is_extended_id=False,data=ONE))
    job=Scan(model,[R],path,tmp_path)
    job.run()
    assert not job.error and job.counts=={'已校验':1,FIRST:1,'未匹配':1}


def test_follow_partial_stop_and_truncate(model,tmp_path):
    path=tmp_path/'trace.asc'
    path.write_bytes(LINE)
    job=Scan(model,[R],path,tmp_path,live=True)
    job.start()
    try:
        assert job.ready.wait(2)
        with path.open('ab') as f:
            f.write(LINE[:-4])
            f.flush()
            time.sleep(.25)
            assert job.snapshot()[0]['已校验']==0 and not job.error
            f.write(LINE[-4:]+LINE)
        for _ in range(40):
            if job.snapshot()[0]['已校验']==2:
                break
            time.sleep(.05)
        assert job.counts['已校验']==2 and job.counts[BAD]==1
        path.write_bytes(b'')
        job.join(2)
        assert '截断' in job.error
    finally:
        job.stop()
        job.join(2)
    assert not job.is_alive()


@pytest.mark.parametrize('typ',[FaultType.CHECKSUM_DISTURB,FaultType.COUNTER_DISTURB])
def test_no_mock_ack(typ):
    client=FakeCanoeClient()
    client.connect('offline.cfg')
    client.start_measurement()
    service=FaultService(client)
    req=FaultRequest(fault_type=typ,message_name='BenchStatus',value='0')
    service.start_worker()
    try:
        with pytest.raises(FaultError,match='执行器'):
            service.inject(req)
    finally:
        service.stop_worker()
    assert not service.list_active()
    service._validate(replace(req,dry_run=True))
    service._register_active(req,'test','0')
    assert service.list_active()[0].status==FaultStatus.ACK_ONLY
    assert '仅收到工程回执' in req.receipt_label


def test_ui_demo_and_return(win,tmp_path):
    from PyQt6.QtCore import Qt
    from app.ui.dialogs.crc_monitor import Monitor
    origin=win._dbc_model
    m=win._crc=Monitor(win)
    m.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    m.logs=tmp_path
    m.storage=tmp_path/'rules'
    m.restore()
    win.crc_action.trigger()
    m.resize(590,405)
    assert not m.open.isEnabled()
    m.demo_btn.click()
    m.job.join(2)
    m._poll()
    assert m.demo and m.frames.rowCount()==16 and m.report.isEnabled()
    m.only_errors.setChecked(True)
    assert m.frames.rowCount()==3 and '异常 3' in m.stats.full
    assert win._dbc_model is origin and win.active_table._table.isColumnHidden(10)
    m.back.click()
    assert m.model is origin and not m.rules and not m.frames.rowCount()
    win._on_load_dbc(str(DBC))
    assert m.model is win._dbc_model and m.edit.isEnabled()
    m._commit({R.message:R})
    m.restore()
    assert m.rules=={R.message:R}
    m.search.setText('SampleValue')
    assert m._selected()==R.message
    m.close()


def test_rule_editor_and_activity(win,tmp_path):
    from PyQt6.QtCore import Qt
    from app.ui.dialogs.crc_monitor import Monitor
    from app.ui.dialogs.crc_rule import RuleDialog
    from app.core.models import ActiveFault
    win._on_load_dbc(str(DBC))
    m=win._crc=Monitor(win)
    m.storage=tmp_path/'rules'
    m.logs=tmp_path
    m.restore()
    d=RuleDialog(m.model.messages[0],None,m)
    assert d.algorithm.currentIndex()==0
    d.algorithm.setCurrentText(R.algorithm)
    d._save()
    assert d.rule==R
    m._commit({R.message:R})
    active=ActiveFault(fault_id='fixture',fault_type=FaultType.SIGNAL_OVERRIDE,message_name=R.message,signal_name='SampleValue')
    win.active_table.refresh([active])
    path=tmp_path/'stream.asc'
    path.write_bytes(b'')
    m.begin(path,True)
    assert m.job.ready.wait(2)
    with path.open('ab') as f:
        f.write(LINE+LINE)
    for _ in range(40):
        if m.job.snapshot()[0]['已校验']==2:
            break
        process(50)
    m._poll()
    table=win.active_table._table
    assert not table.isColumnHidden(10) and table.item(0,10).text()==BAD
    assert table.item(0,7).text()=='ok'
    m._stop()
    m.job.join(2)
    m._poll()
    assert table.isColumnHidden(10)
    win.active_table.refresh([])
