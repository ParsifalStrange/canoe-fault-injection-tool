"""FaultService 单元测试，使用 FakeCanoeClient 隔离 CANoe 依赖。

FaultService 采用「同步校验 + 异步串行执行」模型：
- submit/inject 入队前做校验，失败抛 FaultError；
- 实际执行在 Worker 线程，测试通过 sleep 等待队列排空后断言。
"""
from __future__ import annotations

import os
import time

import pytest

from app.core.canoe_client import FakeCanoeClient
from app.core.dbc_model import DbcModel
from app.core.fault_service import FaultError, FaultService
from app.core.models import FaultRequest, FaultType, TriggerMode

_DBC = os.path.join(os.path.dirname(__file__), "..", "示例工程", "sample_dbc", "demo.dbc")


def make_service() -> tuple[FaultService, FakeCanoeClient]:
    client = FakeCanoeClient()
    client.connect("sim.cfg")
    client.start_measurement()
    service = FaultService(client)
    service.start_worker()
    return service, client


def drain() -> None:
    """等待 Worker 串行处理完队列。"""
    time.sleep(0.2)


# T-01：CANoe 未在测量中时注入应报错（同步校验）
def test_inject_requires_measurement() -> None:
    client = FakeCanoeClient()
    client.connect("sim.cfg")  # 未启动测量
    service = FaultService(client)
    with pytest.raises(FaultError):
        service.inject(FaultRequest(fault_type=FaultType.MESSAGE_DROP, message_name="EngineData"))


# T-03：注入写入 FI::Command 且 Ack 返回 ok
def test_inject_writes_command_and_acks_ok() -> None:
    service, client = make_service()
    fid = service.inject(FaultRequest(
        fault_type=FaultType.SIGNAL_OVERRIDE,
        message_name="EngineData", signal_name="EngineSpeed", value="3000"))
    drain()
    assert fid
    assert client.read_sysvar("FI::Command") == "inject"
    assert client.read_sysvar("FI::Ack") == f"ok:{fid}"
    assert any(f.fault_id == fid for f in service.list_active())


# T-04：注入后手动停止，活动表移除
def test_stop_removes_active() -> None:
    service, client = make_service()
    fid = service.inject(FaultRequest(fault_type=FaultType.MESSAGE_DROP, message_name="EngineData"))
    drain()
    assert len(service.list_active()) == 1
    service.stop(fid)
    drain()
    assert service.list_active() == []


# T-05：TIMED 故障定时自动恢复
def test_timed_fault_auto_recover() -> None:
    service, client = make_service()
    service.inject(FaultRequest(
        fault_type=FaultType.MESSAGE_DROP, message_name="EngineData",
        trigger_mode=TriggerMode.TIMED, duration_ms=200))
    # The old 200 ms sleep sampled exactly at the expiration boundary.
    service._queue.join()
    assert len(service.list_active()) == 1
    deadline=time.monotonic()+1.0
    while service.list_active() and time.monotonic()<deadline:
        time.sleep(.005)
    assert service.list_active() == []


# T-07：重复注入相同 fault_id 被拒绝（同步校验）
def test_duplicate_fault_id_rejected() -> None:
    service, client = make_service()
    service.inject(FaultRequest(
        fault_id="dup", fault_type=FaultType.MESSAGE_DROP, message_name="EngineData"))
    drain()
    with pytest.raises(FaultError):
        service.inject(FaultRequest(
            fault_id="dup", fault_type=FaultType.MESSAGE_DROP, message_name="EngineData"))


# T-08：CAPL 返回 err，故障不加入活动表
def test_capl_error_not_added() -> None:
    service, client = make_service()
    client.set_inject_failure("boom")
    service.inject(FaultRequest(fault_type=FaultType.MESSAGE_DROP, message_name="EngineData"))
    drain()
    assert service.list_active() == []


# T-09：recover_all 后活动表为空
def test_recover_all() -> None:
    service, client = make_service()
    service.inject(FaultRequest(fault_type=FaultType.MESSAGE_DROP, message_name="EngineData"))
    service.inject(FaultRequest(fault_type=FaultType.CYCLE_TIME_CHANGE, message_name="EngineData", value="100"))
    drain()
    service.recover_all()
    drain()
    assert service.list_active() == []
    assert client.read_sysvar("FI::ActiveList") == ""


# 校验：信号篡改缺少故障值（同步校验）
def test_signal_override_requires_value() -> None:
    service, client = make_service()
    with pytest.raises(FaultError):
        service.inject(FaultRequest(
            fault_type=FaultType.SIGNAL_OVERRIDE,
            message_name="EngineData", signal_name="EngineSpeed"))


# 断连检测：断连后 watchdog 将活动故障标记为 unknown
def test_disconnect_marks_active_unknown() -> None:
    service, client = make_service()
    service.inject(FaultRequest(fault_type=FaultType.MESSAGE_DROP, message_name="EngineData"))
    drain()
    assert service.list_active()[0].status.value == "ok"
    client.disconnect()
    time.sleep(1.5)
    assert service.list_active()[0].status.value == "unknown"


# Ack 超时：CAPL 不回 Ack，指令降级为 timeout，不加入活动表
def test_ack_timeout_degrades_to_unknown() -> None:
    service, client = make_service()
    client.set_no_ack(True)
    service.inject(FaultRequest(
        fault_type=FaultType.MESSAGE_DROP, message_name="EngineData",
        trigger_mode=TriggerMode.TIMED, duration_ms=100))
    time.sleep(0.9)  # 超时下限 500ms，留足轮询时间
    assert service.list_active() == []
    assert "超时" in service.snapshot().last_message


# dry-run：只产出指令文本，不写 CANoe 系统变量
def test_dry_run_does_not_write() -> None:
    service, client = make_service()
    service.inject(FaultRequest(
        fault_type=FaultType.MESSAGE_DROP, message_name="EngineData", dry_run=True))
    drain()
    assert service.list_active() == []
    assert "dry-run" in service.snapshot().last_message
    assert client.read_sysvar("FI::Command") == ""


# 哨兵：残留的旧 ok Ack 不应被误判为新指令的应答
def test_ack_sentinel_avoids_stale_ack() -> None:
    service, client = make_service()
    fid1 = service.inject(FaultRequest(
        fault_type=FaultType.MESSAGE_DROP, message_name="EngineData"))
    drain()
    # 手动把 Ack 残留为上一次的 ok:fid1（模拟旧值未清理）
    client.write_sysvar("FI::Ack", f"ok:{fid1}")
    client.set_no_ack(True)  # 第二条指令不回 Ack
    fid2 = service.inject(FaultRequest(
        fault_type=FaultType.CYCLE_TIME_CHANGE, message_name="EngineData",
        value="100", duration_ms=100))
    drain()
    # 第二条指令因超时不应加入活动表，且不应被旧 ok 误判为成功
    time.sleep(0.9)
    assert fid2 != fid1
    assert [f.fault_id for f in service.list_active()] == [fid1]
    assert "超时" in service.snapshot().last_message


# 重放：replay 复用已注入请求并生成新 fault_id
def test_replay_generates_new_id() -> None:
    service, client = make_service()
    fid1 = service.inject(FaultRequest(
        fault_type=FaultType.MESSAGE_DROP, message_name="EngineData"))
    drain()
    fid2 = service.replay(fid1)
    drain()
    assert fid2 and fid2 != fid1
    ids = {f.fault_id for f in service.list_active()}
    assert fid1 in ids and fid2 in ids


# 批量注入：batch_submit 一次提交多条
def test_batch_submit() -> None:
    service, client = make_service()
    fids = service.batch_submit([
        FaultRequest(fault_type=FaultType.MESSAGE_DROP, message_name="EngineData"),
        FaultRequest(fault_type=FaultType.CYCLE_TIME_CHANGE, message_name="EngineData", value="100"),
    ])
    drain()
    assert len(fids) == 2
    assert len(service.list_active()) == 2


# 阶段 0 结论（方案 A）：物理值直传，不转原始值
def test_signal_override_passes_physical_value_through() -> None:
    client = FakeCanoeClient()
    client.connect("sim.cfg")
    client.start_measurement()
    service = FaultService(client, DbcModel(_DBC))
    service.start_worker()

    # ThrottlePos factor=0.5，物理值 50 对应原始值 100；方案 A 应直传 50
    fid = service.inject(FaultRequest(
        fault_type=FaultType.SIGNAL_OVERRIDE,
        message_name="EngineData", signal_name="ThrottlePos", value="50"))
    drain()
    assert client.read_sysvar("FI::Value") == "50"
    assert client.read_sysvar("FI::Ack") == f"ok:{fid}"
    assert any(f.fault_id == fid for f in service.list_active())


# list_requests：导出用例应包含本次会话全部已注入请求（按执行顺序）
def test_list_requests_returns_all_injected_in_order() -> None:
    service, client = make_service()
    service.inject(FaultRequest(
        fault_type=FaultType.SIGNAL_OVERRIDE,
        message_name="EngineData", signal_name="EngineSpeed", value="3000", note="case-A"))
    service.inject(FaultRequest(
        fault_type=FaultType.MESSAGE_DROP, message_name="VehicleSpeed", note="case-B"))
    drain()
    reqs = service.list_requests()
    assert len(reqs) == 2
    assert [r.note for r in reqs] == ["case-A", "case-B"]
    assert reqs[0].signal_name == "EngineSpeed"
    assert reqs[1].message_name == "VehicleSpeed"


# recover_all 失败：活动表保留并标记 error
def test_recover_all_failure_marks_error() -> None:
    service, client = make_service()
    service.inject(FaultRequest(fault_type=FaultType.MESSAGE_DROP, message_name="EngineData"))
    drain()
    client.set_write_failure(True)
    service.recover_all()
    drain()
    faults = service.list_active()
    assert faults and all(f.status.value == "error" for f in faults)

def test_new_signal_value_reuses_fault_and_ignores_earlier_timeout() -> None:
    from app.core.fault_service import _Command

    client = FakeCanoeClient()
    client.connect("sim.cfg")
    client.start_measurement()
    service = FaultService(client)

    def request(value: str) -> FaultRequest:
        return FaultRequest(fault_type=FaultType.SIGNAL_OVERRIDE,
                            message_name="EngineStatus", signal_name="IgnitionStatus", value=value)

    service._execute(_Command("inject", request("0"), "first"))
    previous = service.list_active()[0]
    service._execute(_Command("inject", request("1"), "second"))
    service._execute(_Command("stop", fault_id="first", expected_active=previous))

    assert [(fault.fault_id, fault.value) for fault in service.list_active()] == [("first", "1")]
    assert client.read_sysvar("FI::ActiveList") == "first"
    assert client.read_sysvar("FI::Command") == "inject"
