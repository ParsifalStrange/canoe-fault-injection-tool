from types import SimpleNamespace

import pytest

from app.core.canoe_client import CanoeError, RealCanoeClient
from app.core.fault_service import FaultService, _Command
from app.core.models import FaultRequest


def make_client(cfg, online=True):
    signal = SimpleNamespace(IsOnline=online, Value=0.0)
    client = RealCanoeClient()
    client._cfg_path = str(cfg)
    client._connected = True
    client._app = SimpleNamespace(
        Configuration=SimpleNamespace(FullName=str(cfg), OnlineSetup=SimpleNamespace(WorkingMode=2)),
        Measurement=SimpleNamespace(Running=True),
        Bus=SimpleNamespace(GetSignal=lambda *args: signal),
    )
    client._simulation_nodes = lambda: []
    return client, signal


def request(value):
    return FaultRequest(message_name="Fixture", signal_name="Position", value=str(value))


def test_com_override_updates_and_restores_without_ack(tmp_path):
    client, signal = make_client(tmp_path / "fixture.cfg")
    service = FaultService(client)
    service._execute(_Command("inject", request(1), "first"))
    service._execute(_Command("inject", request(2), "second"))
    assert signal.Value == 2
    assert [fault.fault_id for fault in service.list_active()] == ["first"]
    service._execute(_Command("stop", fault_id="first"))
    assert signal.Value == 0


def test_offline_signal_fails_before_write(tmp_path):
    client, signal = make_client(tmp_path / "fixture.cfg", online=False)
    with pytest.raises(CanoeError, match="Fixture.Position"):
        client.apply_verified_signal(request(1), "1")
    assert signal.Value == 0


def test_discover_direct_capl_assignment(tmp_path):
    client, _ = make_client(tmp_path / "fixture.cfg")
    file = tmp_path / "sender.can"
    file.write_text("""
variables { message Fixture frame; }
on start {
  frame.Position = @sysvar::Controls::PositionRequest;
  output(frame);
}
""", encoding="ascii")
    client._simulation_nodes = lambda: [[SimpleNamespace(FullName=str(file), Active=True)]]
    assert client._signal_input_binding(1, "Fixture", "Position") == ("Controls", "PositionRequest")


def test_fi_unverified_controller_is_rejected(tmp_path):
    client, _ = make_client(tmp_path / "fixture.cfg")
    with pytest.raises(CanoeError, match="FI::Ready"):
        client.check_fi_ready()
