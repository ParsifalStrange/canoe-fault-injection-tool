from pathlib import Path
from types import SimpleNamespace
import time
import pytest

from app.core.case_plan import make_plan,read_file
from app.core.canoe_client import DEMO_CFG,FakeCanoeClient,RealCanoeClient
from app.core.dbc_model import DbcModel
from app.core.fault_service import FaultService,FaultError
from app.core.models import FaultRequest,FaultStatus
from app.core.project_workspace import stage_project


@pytest.fixture
def dbc():
    return DbcModel(str(DEMO_CFG.with_name("testTFS.dbc")))


def wait(check,timeout=3):
    until=time.monotonic()+timeout
    while not check():
        assert time.monotonic()<until
        time.sleep(.005)


def test_text_exact_user_example(dbc):
    for text in ["时速为200，持续10秒然后时速降为50，持续1秒，然后再速度为零持续续到结束",
                 "车速=200 km/h，持续10秒；降至50，保持1秒；然后降为0，直到结束"]:
        steps=make_plan([["测试步骤"],[text]],dbc)
        assert [(s.req.value,s.start_ms,s.duration_ms) for s in steps]==[
            ("200",0,10000),("50",10000,1000),("0",11000,None)]
        assert all(s.req.signal_name=="Velocity" for s in steps)


def test_wide_multiple_cases_and_expected(dbc):
    rows=[["CaseId","Step","车速","Igintion","ExpectedSpeed","LimitMs","持续时间(ms)"],
          ["FW-1",1,30,0,200,100,500],["FW-2",1,0,1,88,100,900],
          ["FW-2",2,210,1,66,44,"到结束"]]
    steps=make_plan(rows,dbc,lambda prompt,opts:opts[-1])
    assert [s.req.value for s in steps]==["0","1","210","1"]
    assert [s.start_ms for s in steps]==[0,0,900,900]
    assert {s.req.signal_name for s in steps}=={"Velocity","IgnitionStatus"}


def test_zero_xlsx_and_enums(tmp_path,dbc):
    from openpyxl import Workbook
    file=tmp_path/"v.xlsx"
    wb=Workbook()
    wb.active.append(["信号名","输入值","时间(s)"])
    wb.active.append(["CAN1.EngineStatus.Velocity",0,0])
    wb.active.append(["IgnitionStatus","Engine On",0])
    wb.active.append(["Velocity",80,2.5])
    wb.save(file)
    steps=make_plan(read_file(file),dbc)
    assert [s.req.value for s in steps]==["0","1","80"]
    assert [s.duration_ms for s in steps]==[2500,None,None]


def test_legacy_and_missing_time(dbc):
    rows=[["signal_name","value","duration_ms","trigger_mode","fault_type","dry_run"],
          ["Velocity",120,10,"manual","signal_override","False"],["Velocity",0,10,"manual","signal_override",False]]
    with pytest.raises(ValueError,match="缺少持续时间"):
        make_plan(rows,dbc)
    steps=make_plan(rows,dbc,default_ms=375)
    assert [s.duration_ms for s in steps]==[375,None]
    rows[2][-1]="True"
    with pytest.raises(ValueError,match="dry_run"):
        make_plan(rows,dbc,default_ms=375)


@pytest.mark.parametrize("rows,reason",[
    ([["信号","值"],["不存在",0]],"未匹配"),
    ([["信号","输入"],["速度","NaN"]],"输入值"),
    ([["信号","值","持续时间"],["速度",0,-1]],"时间"),
    ([["信号","值","开始时间"],["速度",0,0],["车速",1,0]],"重复"),
    ([["测试步骤"],["车速为200，持续1秒，执行其他操作"]],"无法识别"),
])
def test_block_bad_cases(dbc,rows,reason):
    with pytest.raises(ValueError,match=reason):
        make_plan(rows,dbc)


def test_same_signal_different_messages(tmp_path):
    p=tmp_path/"duplicate.dbc"
    p.write_text('VERSION ""\nNS_ :\nBS_:\nBU_: A B\nBO_ 1 First: 1 A\n SG_ Speed : 0|8@1+ (1,0) [0|255] "" B\nBO_ 2 Second: 1 A\n SG_ Speed : 0|8@1+ (1,0) [0|255] "" B\n',encoding="ascii")
    dbc=DbcModel(str(p))
    rows=[["变量","值"],["车速",50]]
    with pytest.raises(ValueError,match="多个"):
        make_plan(rows,dbc)
    assert make_plan(rows,dbc,lambda title,opts:opts[1])[0].req.message_name=="Second"
    assert make_plan([["报文","变量","值"],["First","车速",50]],dbc)[0].req.message_name=="First"


class SpeedDemo(FakeCanoeClient):
    supports_demo_velocity=True
    supports_demo_overrange=True
    def __init__(self):
        super().__init__()
        self.speeds=[35]
    def set_demo_velocity(self,value):
        self.speeds.append(value)
        return self.speeds[-2]


@pytest.fixture
def service(dbc):
    client=SpeedDemo()
    client.connect("fake")
    client.start_measurement()
    f=FaultService(client,dbc)
    f.start_worker()
    yield f
    f.stop_worker()
    f._worker.join(2)


def test_replacement_no_ack_no_interim_restore(service,dbc):
    service._client.set_no_ack()
    steps=make_plan([["变量","值","时长ms"],["速度",200,130],["车速",50,90],["时速",0,"end"]],dbc)
    run=service.start_plan(steps)
    wait(lambda:run.steps[-1].status=="保持中")
    assert len({s.fid for s in run.steps})==1
    assert service._client.speeds==[35,200,50,0]
    assert len(service.list_active())==1
    service.cancel_plan()
    wait(lambda:run.done)
    assert service._client.speeds==[35,200,50,0,35]
    assert service.list_active()==[]


def test_finite_stop_and_gap(service,dbc):
    run=service.start_plan(make_plan([["开始ms","车速","时长ms"],[0,50,100],[200,100,100]],dbc))
    wait(lambda: run.done)
    assert service._client.speeds==[35,50,35,100,35]


def test_cancel_before_start(service,dbc):
    run=service.start_plan(make_plan([["开始ms","车速"],[400,90]],dbc))
    service.cancel_plan()
    wait(lambda: run.done)
    assert service._client.speeds==[35]
    assert run.steps[0].status=="已取消"


def test_stale_ack_does_not_confirm(service):
    replies=iter(["ok:wrong","err:old:unknown","ok:correct"])
    service._client.read_sysvar=lambda path:next(replies)
    assert service._wait_ack("correct",500)=="ok:correct"
    assert service._parse_ack("ok:other","correct")[0]!=FaultStatus.OK


def test_rollback_after_rejection(service,dbc):
    service._client.set_inject_failure("denied")
    run=service.start_plan(make_plan([["开始ms","车速","LockRequest"],[0,20,1],[500,30,0]],dbc))
    wait(lambda:run.done)
    assert "denied" in run.error
    assert service._client.speeds==[35,20,35]
    assert service.list_active()==[]


def test_drift_monitor(service,dbc):
    service._client.verify_held=lambda reqs:["lost"]
    run=service.start_plan(make_plan([["车速"],[120]],dbc))
    wait(lambda:run.done)
    assert "读回不符" in run.error
    assert service._client.speeds==[35,120,35]


def test_stage_bundled_example(tmp_path):
    original=DEMO_CFG.read_bytes()
    w=stage_project(DEMO_CFG,runtime_root=tmp_path)
    assert b"E:\\Desktop\\canoe_tool\\" not in w.read_bytes()
    assert DEMO_CFG.read_bytes()==original


def test_thread_local_bus_proxy():
    c=RealCanoeClient()
    c._app=object()
    c._command_proxy.app=SimpleNamespace(Configuration=SimpleNamespace(
        SimulationSetup=SimpleNamespace(Buses=SimpleNamespace(Count=0))))
    assert c._simulation_nodes()==[]


def test_latched_publisher_commit(tmp_path):
    source=tmp_path/"fixture.can"
    source.write_text('message Cmd x; x.A=sysGetVariableInt("Test","A"); x.B=sysGetVariableInt("Test","B"); x.Sequence=n; output(x); n=sysGetVariableInt("Test","CaseApply");',encoding="ascii")
    sigs={name:SimpleNamespace(IsOnline=True,Value=0) for name in ["A","B","Sequence"]}
    data={name:SimpleNamespace(Value=0,MinValue=0,MaxValue=255) for name in ["A","B"]}
    commits=[]
    class Controller:
        MaxValue=65535
        @property
        def Value(self):
            return sigs["Sequence"].Value
        @Value.setter
        def Value(self,n):
            sigs["Sequence"].Value=n
            for k in ["A","B"]:
                sigs[k].Value=data[k].Value
            commits.append((n,sigs["A"].Value,sigs["B"].Value))
    data["CaseApply"]=Controller()
    c=RealCanoeClient()
    c._connected=True
    c._cfg_path=str(tmp_path/"test.cfg")
    c._app=SimpleNamespace(Configuration=SimpleNamespace(FullName=c._cfg_path,OnlineSetup=SimpleNamespace(WorkingMode=2)),
        Measurement=SimpleNamespace(Running=True),Bus=SimpleNamespace(GetSignal=lambda ch,m,k:sigs[k]),
        System=SimpleNamespace(Namespaces=lambda name:SimpleNamespace(Variables=lambda k:data[k])))
    c._simulation_nodes=lambda:[[SimpleNamespace(FullName=str(source),Active=True)]]
    reqs=[FaultRequest(message_name="Cmd",signal_name=k,value=str(i+1)) for i,k in enumerate(["A","B"])]
    saved=c.write_latched([(req,req.value,None) for req in reqs])
    c.write_latched([(req,None,baseline) for req,baseline in zip(reqs,saved)])
    assert commits==[(1,1,2),(2,0,0)]
