"""CaseManager 测试（T-10：保存/加载用例恢复配置）。"""
from __future__ import annotations

import os
import tempfile

from app.core.case_manager import CaseManager
from app.core.models import FaultRequest, FaultType, TriggerMode


def test_save_load_roundtrip() -> None:
    cm = CaseManager()
    req = FaultRequest(
        fault_type=FaultType.SIGNAL_OVERRIDE,
        message_name="EngineData",
        signal_name="EngineSpeed",
        value="8000",
        trigger_mode=TriggerMode.TIMED,
        duration_ms=2000,
        note="验证超范围响应",
    )
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "case.yaml")
        cm.save(req, path)
        loaded = cm.load(path)

    assert loaded.fault_type == FaultType.SIGNAL_OVERRIDE
    assert loaded.message_name == "EngineData"
    assert loaded.signal_name == "EngineSpeed"
    assert loaded.value == "8000"
    assert loaded.trigger_mode == TriggerMode.TIMED
    assert loaded.duration_ms == 2000


def test_csv_roundtrip() -> None:
    cm = CaseManager()
    reqs = [
        FaultRequest(
            fault_type=FaultType.SIGNAL_OVERRIDE,
            bus="CAN1",
            message_name="EngineData",
            signal_name="EngineSpeed",
            value="8000",
            trigger_mode=TriggerMode.TIMED,
            duration_ms=2000,
            note="超范围",
        ),
        FaultRequest(
            fault_type=FaultType.MESSAGE_DROP,
            bus="CAN2",
            message_name="VehicleSpeed",
            disturbance_mode=0,
            disturbance_count=-1,
            note="暂停发送",
        ),
    ]
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "cases.csv")
        cm.export_csv(reqs, path)
        loaded = cm.import_csv(path)

    assert len(loaded) == 2
    assert loaded[0].fault_type == FaultType.SIGNAL_OVERRIDE
    assert loaded[0].bus == "CAN1"
    assert loaded[0].signal_name == "EngineSpeed"
    assert loaded[0].duration_ms == 2000
    assert loaded[1].fault_type == FaultType.MESSAGE_DROP
    assert loaded[1].bus == "CAN2"
    assert loaded[1].disturbance_count == -1