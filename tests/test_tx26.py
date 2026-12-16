"""Sender protection checked using synthetic DBCs, simulation fixtures and local ASC only."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as Obj
import binascii

import pytest
from app.core.canoe_client import RealCanoeClient, CanoeError
from app.core.crc_trace import Scan, Asc
from app.core.dbc_model import DbcModel
from app.core.fault_service import FaultError
from app.core.models import FaultRequest
from app.core.protection import ALGORITHMS, Rule, Checker, BAD, FIRST, OK
from app.core.tx_protection import (compile_tx,read_profile,save_profile,write_raw,VirtualPublisher)
from app.core.tx_simulation import WorkspaceTx, locate, prepare_workspace
from app.ui.tx_controller import SAMPLE, TxController
from tests.test_ui21 import win,app,process


@pytest.fixture
def fixture():
    m=DbcModel(str(SAMPLE/'testTFS.dbc'))
    return m,read_profile(SAMPLE/'rules.json',m)


def db(tmp_path,signals,length=8):
    file=tmp_path/'custom.dbc'
    file.write_text(f'VERSION ""\nBS_:\nBU_: A B\nBO_ 500 Flow: {length} A\n'+
                    ''.join(f' SG_ {s} (1,0) [0|255] "" B\n' for s in signals),encoding='ascii')
    return DbcModel(str(file))


def test_reference_helper(win, fixture):
    from app.ui.dialogs.tx_dialog import TxDialog
    from app.ui.dialogs.crc_rule import RuleDialog
    m, rules = fixture
    parent = TxDialog(win.tx)
    d = RuleDialog(next(msg for msg in m.messages if msg.name == 'BenchStatus'), rules[0], parent)
    d.algorithm.setCurrentIndex(0)
    d.prefix.clear()
    d.data_id.setText('01A5')
    d.convert_id.click()
    assert d.algorithm.currentText() == 'CRC-8/SAE-J1850 ZERO'
    assert d.prefix.text() == 'A5 01' and not d.data_id.text()
    parent.deleteLater()


def test_tx_transitions_and_independent_crc(fixture):
    m,rules=fixture
    frames=compile_tx(m,rules)
    a,b=frames.values()
    old=bytes.fromhex('A4 50 00 99 20 30 7F 22')
    for count in (14,15,0,1):
        x=a.send_virtual(old)
        assert old[0]==0xa4 and x[0]==0xa0+count and x[1:7]==old[1:7]
        r=0
        for val in bytes.fromhex('A5 01')+x[:-1]:
            r^=val
            for _ in range(8):
                r=((r<<1)^(0x1d if r&128 else 0))&255
        assert x[7]==r
    for count in (13,14,0,1):
        x=b.send_virtual(old)
        assert x[3]==count*16+9
        assert int.from_bytes(x[:2],'big')==binascii.crc_hqx(bytes.fromhex('1234')+x[2:],65535)
    assert a.failed==b.failed==0
    assert a.count==b.count==4
    with pytest.raises(ValueError):
        a.send_virtual(bytes(7))
    assert a.next_values=={'RollingCounter':2}
    assert compile_tx(m,rules)['BenchStatus'].send_virtual(old)[0]==0xAE


@pytest.mark.parametrize('name',list(ALGORITHMS))
def test_different_layouts_all_presets(tmp_path,name):
    cls=ALGORITHMS[name]
    width=cls.width()
    m=db(tmp_path,['Seq : 2|7@0+',f'Protection : 39|{width}@0+'])
    r=Rule('Flow',channel=3,crc_field='Protection',counter='Seq',algorithm=name,coverage='0-7',
           prefix='00 AB',suffix='02',zero_crc=True,minimum=7,maximum=40,initial_counter='40')
    stream=compile_tx(m,[r])['Flow']
    for val in (40,7,8):
        raw=stream.send_virtual(bytes([0xA7]*8))
        assert raw[0]&0xf8==0xa0 and raw[1]&15==7
        assert m.messages[0].decode(raw,scaling=False)['Seq']==val
        content=bytearray(raw)
        n=width//8
        content[4:4+n]=bytes(n)
        expected=cls.calc(b'\x00\xab'+content+b'\x02')
        assert int.from_bytes(raw[4:4+n],'big')==expected
        assert stream.last_checks[0].status!=BAD


@pytest.mark.parametrize('order,start',[(0,5),(0,7),(0,12),(1,3),(1,8),(1,15)])
def test_raw_deposit_matches_cantools(tmp_path,order,start):
    model=db(tmp_path,[f'Number : {start}|11@{order}+'])
    msg=model.messages[0]
    for v in (0,1,256,1023,2047):
        data=bytearray(8)
        write_raw(data,msg.signals[0],v)
        assert bytes(data)==msg.encode(dict(Number=v),scaling=False,strict=False)


def test_multi_block_fd(tmp_path):
    model=db(tmp_path,['CRC_A : 0|8@1+','RC_A : 9|4@1+','CRC_B : 64|8@1+','RC_B : 72|4@1+'],16)
    a=Rule('Flow',crc_field='CRC_A',algorithm='CRC-8/SMBUS',counter='RC_A',coverage='0-7')
    b=Rule('Flow',crc_field='CRC_B',algorithm='CRC-8/SAE-J1850 ZERO',counter='RC_B',coverage='8-15',maximum=14)
    profile=tmp_path/'multi.json'
    save_profile(profile,model,[a,b])
    assert read_profile(profile,model)==[a,b]
    pub=VirtualPublisher(model,[a,b],tmp_path/'fd.asc')
    for i in range(18):
        pub.tick(i*100,[])
    pub.close()
    rows=pub.path.read_bytes().splitlines()
    assert len(rows)==20
    frame=Asc().parse(rows[-1])
    assert frame.data[1]==2 and frame.data[9]==2
    assert pub.messages['Flow'].failed==0
    with pytest.raises(ValueError,match='覆盖'):
        compile_tx(model,[replace(a,coverage='*'),b])
    with pytest.raises(ValueError,match='重复'):
        compile_tx(model,[a,a])


def test_legacy_config_and_invalid_seed(tmp_path,fixture):
    m,rules=fixture
    demo=DbcModel(str(SAMPLE.parents[1]/'sample_dbc/CRC_Demo.dbc'))
    old=read_profile(SAMPLE.parents[1]/'configs/crc_demo/rules.json',demo)
    assert compile_tx(demo,old)['BenchStatus'].next_values['RollingCounter']==0
    with pytest.raises(ValueError,match='匹配'):
        read_profile(SAMPLE/'rules.json',demo)
    with pytest.raises(ValueError,match='计数'):
        compile_tx(m,[replace(rules[0],initial_counter='16')])
    with pytest.raises(ValueError):
        compile_tx(m,[replace(rules[0],initial_counter='xyz')])
    with pytest.raises(ValueError):
        compile_tx(m,[replace(rules[0],crc_field='Missing')])
    with pytest.raises(FileExistsError):
        save_profile(SAMPLE/'rules.json',m,rules)


def test_offline_recheck(tmp_path,fixture):
    model,rules=fixture
    p=VirtualPublisher(model,rules,tmp_path/'frames.asc')
    for n in range(23):
        active=[dict(fault_type='signal_override',bus='CAN1',message='BenchStatus',
                     signal='SampleValue',value=80 if n<10 else 30,raw=False)]
        p.tick(n*100,active)
    p.close()
    job=Scan(model,rules,p.path,tmp_path)
    job.run()
    assert not job.error and job.counts=={'已校验':46,FIRST:2,OK:44}
    assert job.recent[0][0].data[1]==80 and job.recent[20][0].data[1]==30


def test_counter_only_and_crc_only(fixture):
    m,(a,b)=fixture
    a=replace(a,crc_field='',algorithm='')
    b=replace(b,counter='')
    x,y=compile_tx(m,[a,b]).values()
    data=b'\xfa'*8
    assert x.send_virtual(data)==bytes([254])+data[1:]
    assert y.send_virtual(data)[2:]==data[2:]
    assert y.last_checks[0].status==OK


def test_adaptation_guards_and_restore(tmp_path,fixture):
    m,rules=fixture
    ws=tmp_path/'run-fixture'
    ws.mkdir()
    cfg=ws/'Local.cfg'
    cfg.touch()
    src=ws/'Demo.can'
    raw=(SAMPLE/'engine.can').read_bytes()
    src.write_bytes(raw)
    streams=compile_tx(m,rules)
    work=WorkspaceTx(cfg,tmp_path)
    with pytest.raises(ValueError):
        work.prepare(streams,{1:[SAMPLE/'engine.can']})
    with pytest.raises(ValueError):
        work.prepare(streams,{1:[src,src]})
    with pytest.raises(ValueError):
        work.prepare(streams,{2:[src]})
    assert src.read_bytes()==raw
    work.prepare(streams,{1:[src]})
    work.install()
    changed=src.read_bytes()
    assert changed.count(b'output(')==raw.count(b'output(')
    assert b'FB26Tx0(); output(benchA);' in changed
    assert b'FB26Tx1(); output(benchB);' in changed
    assert (SAMPLE/'engine.can').read_bytes()==raw
    work.restore()
    assert src.read_bytes()==raw
    with pytest.raises(ValueError):
        WorkspaceTx(SAMPLE/'Configuration2.cfg',tmp_path)


def test_only_unique_active_direct_outputs(fixture):
    m,rs=fixture
    a=compile_tx(m,rs)['BenchStatus']
    raw=b'variables {message BenchStatus aa;}\non start { //output(aa);\n write("output(aa);"); /* output(aa); */ \n}'
    assert not locate(raw,a)
    assert len(locate(raw+b'on timer t{output(aa);}',a))==1
    with pytest.raises(ValueError,match='已有工程赋值'):
        locate(raw+b'on timer t{aa.Status_CRC=3;output(aa);}',a)
    with pytest.raises(ValueError):
        locate(raw+b'on timer t{aa.CAN=3;output(aa);}',a)


class Collection(list):
    @property
    def Count(self):
        return len(self)
    def __call__(self,i):
        return self[i-1]


def test_simulated_com_start_stop_and_rollback(tmp_path,monkeypatch,fixture,win):
    from app.core import project_workspace
    monkeypatch.setattr(project_workspace,'project_runtime_root',lambda:tmp_path)
    m,rules=fixture
    t=win.tx
    client=RealCanoeClient()
    folder=tmp_path/'run-26'
    folder.mkdir()
    project=folder/'project.cfg'
    project.touch()
    source=folder/'fixture.can'
    data=(SAMPLE/'engine.can').read_bytes()
    source.write_bytes(data)
    database=Obj(FullName=m.path,Channel=1)
    node=Obj(FullName=str(source),Active=True)
    bus=Obj(Nodes=Collection([node]),Databases=Collection([database]))
    setup=Obj(Buses=Collection([bus]))
    config=Obj(SimulationSetup=setup,OnlineSetup=Obj(WorkingMode=1),FullName=str(project))
    measurement=Obj(Running=False)
    measurement.Start=lambda:setattr(measurement,'Running',True)
    measurement.Stop=lambda:setattr(measurement,'Running',False)
    result=Obj(Result=0,NodeName='Fixture',SourceFile='fixture.can',ErrorMessage='mock compile error')
    def compiled():
        assert b'FB26Tx0' in source.read_bytes()
    client._app=Obj(Configuration=config,Measurement=measurement,CAPL=Obj(Compile=compiled,CompileResult=result))
    client._cfg_path=str(project)
    client._connected=True
    win._dbc_model=t.model=m
    t.rules=rules
    t.armed=True
    t.start(client)
    assert t.busy and measurement.Running
    client.stop_measurement()
    t.stop()
    assert source.read_bytes()==data and not t.busy
    result.Result=1
    with pytest.raises(CanoeError,match='mock compile error'):
        t.start(client)
    assert not measurement.Running and source.read_bytes()==data and not t.busy
    config.OnlineSetup.WorkingMode=9
    with pytest.raises(CanoeError,match='Simulated Bus'):
        t.start(client)
    assert source.read_bytes()==data
    config.OnlineSetup.WorkingMode=1
    database.Channel=2
    with pytest.raises(CanoeError,match='DBC'):
        t.start(client)
    assert source.read_bytes()==data


def test_gui_independent_preview_and_start(win,tmp_path,monkeypatch):
    from app.ui import tx_controller as tc
    from app.ui.dialogs import tx_dialog as td
    from app.ui.dialogs.crc_monitor import Monitor
    from PyQt6.QtCore import Qt
    monkeypatch.setattr(td,'ROOT',tmp_path)
    monkeypatch.setattr(tc,'ROOT',tmp_path)
    t=win.tx
    d=t.dialog=td.TxDialog(t)
    d.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.tx_action.trigger()
    m=win._dbc_model
    d.demo.click()
    assert d.frames.rowCount()==16 and win._dbc_model is m and not t.armed
    view=win._crc=Monitor(win)
    view.logs=tmp_path
    view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    d.read.click()
    view.job.join(3)
    view._poll()
    assert view.job.counts=={'已校验':16,FIRST:2,OK:14} and view.tx_view
    view.hide()
    d.sample.click()
    assert len(t.rules)==2 and len(win.active_table.steps)==3
    d.arm.click()
    win.connection_panel._connect_btn.click()
    win.connection_panel._start_btn.click()
    assert t.busy and t.publisher is not None and not d.arm.isEnabled()
    with pytest.raises(FaultError,match='自动更新'):
        win._service.submit(FaultRequest(message_name='BenchStatus',signal_name='Status_CRC',value='0'))
    win.active_table.run_btn.click()
    process(380)
    assert t.publisher.messages['BenchStatus'].last[1]==80
    win.active_table.end_btn.click()
    process(350)
    win.connection_panel._stop_btn.click()
    process(100)
    assert not t.busy and t.last.path.exists()
