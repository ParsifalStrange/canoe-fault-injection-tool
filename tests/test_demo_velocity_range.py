"""Exercise automatic DBC overrange handling without CANoe."""
from pathlib import Path

import pytest

from app.core.canoe_client import FakeCanoeClient
from app.core.dbc_model import DbcModel
from app.core.fault_service import FaultError, FaultService
from app.core.models import FaultRequest


class DemoClient(FakeCanoeClient):
    supports_demo_velocity = True
    supports_demo_overrange = True

    def __init__(self):
        super().__init__()
        self.velocity = 0

    def set_demo_velocity(self, value: int) -> int:
        previous, self.velocity = self.velocity, value
        return previous


@pytest.fixture
def demo():
    client = DemoClient()
    client.connect("mock.cfg")
    client.start_measurement()
    dbc = (Path(__file__).resolve().parents[1] / "示例工程") / "sample_dbc" / "testTFS.dbc"
    service = FaultService(client, DbcModel(str(dbc)))
    service.start_worker()
    try:
        yield service, client
    finally:
        service.stop_worker()


def velocity_request(value):
    return FaultRequest(message_name="EngineStatus", signal_name="Velocity", value=str(value))


@pytest.mark.parametrize("speed", [200, 201, 210, 255])
def test_demo_accepts_encodable_values_without_opt_in_and_restores(demo, speed):
    service, client = demo
    fault_id = service.submit(velocity_request(speed))
    service._queue.join()
    assert client.velocity == speed
    assert [fault.fault_id for fault in service.list_active()] == [fault_id]
    service.stop(fault_id)
    service._queue.join()
    assert client.velocity == 0
    assert service.list_active() == []


@pytest.mark.parametrize("value", [-1, 256, "210.5", "NaN", "Infinity"])
def test_demo_rejects_unencodable_values_before_execution(demo, value):
    service, client = demo
    with pytest.raises(FaultError):
        service.submit(velocity_request(value))
    assert client.velocity == 0


def test_demo_reports_when_active_copy_still_has_its_old_limit(demo):
    service, client = demo
    client.supports_demo_overrange = False
    with pytest.raises(FaultError, match="重新连接"):
        service.submit(velocity_request(210))
    assert client.velocity == 0
