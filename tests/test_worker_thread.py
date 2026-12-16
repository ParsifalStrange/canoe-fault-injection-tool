"""WorkerThread 测试：验证 QThread + 事件循环 + 槽派发模式（对应大纲 3.2）。"""
from __future__ import annotations

import time

from PyQt6.QtCore import QCoreApplication

from app.core.models import FaultRequest, FaultType
from app.worker.worker_thread import WorkerThread


def _app() -> QCoreApplication:
    return QCoreApplication.instance() or QCoreApplication([])


def _wait_until(predicate, app: QCoreApplication, timeout_ms: int = 3000) -> bool:
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_worker_thread_connect_via_queued_dispatch() -> None:
    """request_connect 经 queued connection 派发到 Worker 线程事件循环执行。"""
    app = _app()
    thread = WorkerThread()
    events: dict[str, object] = {}
    thread.connected.connect(lambda v: events.__setitem__("connected", v))
    thread.connect_failed.connect(lambda m: events.__setitem__("connect_failed", m))

    thread.start()
    try:
        thread.request_connect.emit("", "fake")
        assert _wait_until(
            lambda: "connected" in events or "connect_failed" in events, app
        )
        assert "connected" in events, events
        assert thread.is_connected()
    finally:
        thread.shutdown()
        assert not thread.isRunning()


def test_worker_thread_submit_and_stop() -> None:
    """submit 入队返回 fault_id，stop 清除活动表（Fake 客户端端到端）。"""
    app = _app()
    thread = WorkerThread()
    events: dict[str, object] = {}
    thread.connected.connect(lambda v: events.__setitem__("connected", v))
    thread.injected.connect(lambda fid: events.__setitem__("injected", fid))
    thread.error.connect(lambda m: events.__setitem__("error", m))
    states: list[object] = []
    thread.state_changed.connect(states.append)

    thread.start()
    try:
        thread.request_connect.emit("", "fake")
        assert _wait_until(lambda: "connected" in events, app)

        thread.request_start_measurement.emit()
        assert _wait_until(lambda: thread.is_connected(), app)

        req = FaultRequest(
            fault_type=FaultType.SIGNAL_OVERRIDE,
            message_name="EngineData",
            signal_name="EngineSpeed",
            value="8000",
        )
        thread.request_submit.emit(req)

        assert _wait_until(lambda: "injected" in events or "error" in events, app)
        assert "injected" in events, events
        assert "error" not in events, events

        fid = str(events["injected"])
        thread.request_stop.emit(fid)

        # 等待后台消费线程处理 stop，活动表状态回传
        assert _wait_until(lambda: bool(states), app)
    finally:
        thread.shutdown()
        assert not thread.isRunning()