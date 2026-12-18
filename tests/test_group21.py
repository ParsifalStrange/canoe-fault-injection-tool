"""Timeline readback and rollback tests with simulated COM signals."""
from types import SimpleNamespace as Obj
from contextlib import nullcontext
from pathlib import Path
import time

import pytest

from app.core.case_plan import read_file,make_plan
from app.core.canoe_client import RealCanoeClient,CanoeError
from app.core.dbc_model import DbcModel
from app.core.fault_service import FaultService

ROOT=(Path(__file__).resolve().parents[1] / "示例工程")


class Signal:
    IsOnline=True

    def __init__(self):
        self.trace=[11.0]
        self.times=[]
        self.reject=False

    @property
    def Value(self):
        return self.trace[-1]

    @Value.setter
    def Value(self,value):
        if self.reject and value!=self.trace[0]:
            raise RuntimeError("simulated write failed")
        self.trace.append(value)
        self.times.append(time.monotonic())


@pytest.fixture
def simulated(tmp_path):
    model=DbcModel(str(ROOT/"sample_dbc"/"demo.dbc"))
    steps=make_plan(read_file(ROOT/"configs"/"cases"/"04_发动机多信号_离线.csv"),model)
    signals={s.req.signal_name:Signal() for s in steps}
    c=RealCanoeClient()
    c._cfg_path=str(tmp_path/"offline.cfg")
    c._connected=True
    c.worker_context_factory=lambda:nullcontext
    c._simulation_nodes=lambda:[]
    c._app=Obj(Configuration=Obj(FullName=c._cfg_path,OnlineSetup=Obj(WorkingMode=2)),
               Measurement=Obj(Running=True),Bus=Obj(GetSignal=lambda ch,m,k:signals[k]))
    return c,model,steps,signals


def test_three_signals_share_observation_window(simulated):
    c,model,steps,signals=simulated
    service=FaultService(c,model)
    service.start_worker()
    try:
        run=service.start_plan(steps)
        end=time.monotonic()+6
        while not run.done and time.monotonic()<end:
            time.sleep(.01)
        assert run.done and not run.error and not service.list_active()
        for name,signal in signals.items():
            assert signal.trace[1:-1]==[float(s.req.value) for s in steps if s.req.signal_name==name]
            assert signal.trace[0]==signal.trace[-1]
        for writes in zip(*(sig.times for sig in signals.values())):
            assert max(writes)-min(writes)<.14
    finally:
        service.stop_worker()


def test_failed_group_write_rolls_back(simulated):
    client,_,steps,signals=simulated
    signals["EngineTemp"].reject=True
    with pytest.raises(CanoeError,match="simulated write failed"):
        client.write_verified_group([(s.req,s.req.value,None) for s in steps[:3]])
    assert all(v.Value==11 for v in signals.values())
    assert len(signals["ThrottlePos"].trace)==1


def test_offline_member_blocks_whole_group_before_write(simulated):
    client,_,steps,signals=simulated
    signals["ThrottlePos"].IsOnline=False
    with pytest.raises(CanoeError,match="ThrottlePos"):
        client.write_verified_group([(s.req,s.req.value,None) for s in steps[:3]])
    assert all(v.trace==[11] for v in signals.values())
