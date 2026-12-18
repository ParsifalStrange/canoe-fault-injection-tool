"""Check the extracted Windows packages without opening CANoe."""
import shutil
from types import SimpleNamespace

import pytest

from app import _example_root
from app.core import bench_fixture as bench
from app.core.dbc_model import DbcModel
from app.core.fault_service import FaultError, FaultService
from app.core.models import FaultRequest, FaultType
from app.core.project_workspace import stage_project
from app.core.tx_protection import read_profile


@pytest.mark.parametrize("tool_zip, example_zip", [
    ("", ""),
    ("", "示例工程_v2.6.3"),
    ("", "CANoe-Examples-v2.6.3"),
    ("CANoe工具_v2.6.3_免安装_TxBench修复版", "示例工程_v2.6.3"),
    ("CANoe-Fault-Injection-Tool-v2.6.3-fix1-Windows-x64", "CANoe-Examples-v2.6.3"),
    ("CANoe-Source-v2.6.3-fix1", "CANoe-Examples-v2.6.3"),
])
def test_extracted_txbench(tmp_path, monkeypatch, tool_zip, example_zip):
    base = tmp_path / tool_zip
    (base / "CANoe工具").mkdir(parents=True)
    folder = tmp_path / example_zip / "示例工程"
    source = folder / "examples" / "TxBench"
    shutil.copytree(bench.SAMPLE, source)
    assert _example_root(base) == folder
    monkeypatch.setattr(bench, "SAMPLE", _example_root(base) / "examples" / "TxBench")
    model = DbcModel(str(source / "testTFS.dbc"))
    rules = read_profile(source / "rules.json", model)
    assert bench.matches(model, rules)
    assert not bench.matches(model, rules[:1])
    cfg = source / "Configuration2.cfg"
    copy = stage_project(cfg, runtime_root=tmp_path / "runs")
    assert bench.stage_fixture(cfg, copy)
    assert b"TxBenchLab" in copy.read_bytes()
    assert bench.digest(cfg) == bench.CFG


def test_no_example_package(tmp_path):
    assert not _example_root(tmp_path).exists()


@pytest.mark.parametrize("enabled, copy_ready, reason", [
    (False, False, "勾选启用"),
    (True, False, "工作副本没有 TxBench 控制变量"),
    (True, True, "数据库或发送规则"),
])
def test_txbench_diagnostics(enabled, copy_ready, reason):
    client = SimpleNamespace(is_connected=lambda: True, is_measurement_running=lambda: True,
                             bench_copy=copy_ready, tx_fields={"CRC"} if enabled else set())
    service = FaultService(client, SimpleNamespace(digest=bench.DBC))
    request = FaultRequest(message_name="BenchStatus", fault_type=FaultType.CHECKSUM_DISTURB,
                           disturbance_count=1, disturbance_mode=3, value="1")
    with pytest.raises(FaultError, match=reason):
        service._validate(request)
