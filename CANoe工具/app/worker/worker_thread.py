"""Worker 线程：QThread 子类 + 事件循环，持有 CanoeClient 与 FaultService。

线程模型（对应开发大纲 3.2 / 4.1）：

- 采用「QThread 子类 + 独立 Worker QObject + moveToThread」的标准模式：
  槽函数运行在 Worker 线程的事件循环中，queued connection 得以派发，
  满足 COM STA 消息循环要求；
- 所有 COM 调用仅在 Worker 线程执行：UI 只 emit 请求信号，不直接触碰
  ``CanoeClient``；
- 状态通过 ``state_changed`` / ``log`` / ``connected`` 等信号回传 UI。

注意：``FaultService`` 内部仍会启动后台消费线程串行执行命令队列，
因此 Worker 线程只负责「持有对象 + 事件循环 + 槽派发」，COM 阻塞
不会卡住 UI 主线程。
"""
from __future__ import annotations

from PyQt6.QtCore import QObject, QThread, pyqtSignal, pyqtSlot

from app.core.canoe_client import CanoeError, create_client
from app.core.dbc_model import DbcModel
from app.core.fault_service import FaultError, FaultService
from app.core.models import FaultRequest


class _Worker(QObject):
    """运行在 Worker 线程中的槽对象（moveToThread 后槽函数在 Worker 线程派发）。"""

    connected = pyqtSignal(str)           # version
    connect_failed = pyqtSignal(str)      # 错误信息
    log = pyqtSignal(str)                 # 技术日志
    state_changed = pyqtSignal(object)    # ServiceState
    injected = pyqtSignal(str)            # fault_id
    replay_result = pyqtSignal(str, str)  # old_fault_id, new_fault_id
    error = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self._client = None
        self._service: FaultService | None = None
        self._dbc_model: DbcModel | None = None
        self._connected = False

    def set_dbc_model(self, dbc: DbcModel | None) -> None:
        self._dbc_model = dbc
        if self._service is not None:
            self._service.set_dbc_model(dbc)

    def is_connected(self) -> bool:
        return self._connected

    def stop_worker(self) -> None:
        if self._service is not None:
            self._service.stop_worker()

    @pyqtSlot(str, str)
    def connect_canoe(self, cfg_path: str, mode: str) -> None:
        try:
            client = create_client(mode)
            client.connect(cfg_path)
            self._client = client
            self._service = FaultService(client, self._dbc_model, self.log.emit)
            self._service.set_state_callback(self.state_changed.emit)
            self._service.start_worker()
            self._connected = True
            self.connected.emit(client.get_canoe_version())
        except CanoeError as exc:
            self._connected = False
            self.connect_failed.emit(str(exc))

    @pyqtSlot(object)
    def submit(self, req: FaultRequest) -> None:
        if self._service is None:
            self.error.emit("请先连接 CANoe")
            return
        try:
            self.injected.emit(self._service.submit(req))
        except FaultError as exc:
            self.error.emit(str(exc))

    @pyqtSlot(str)
    def stop(self, fault_id: str) -> None:
        if self._service is not None:
            self._service.stop(fault_id)

    @pyqtSlot(str)
    def replay(self, fault_id: str) -> None:
        if self._service is None:
            self.error.emit("请先连接 CANoe")
            return
        try:
            new_id = self._service.replay(fault_id)
            self.replay_result.emit(fault_id, new_id)
        except FaultError as exc:
            self.error.emit(str(exc))

    @pyqtSlot()
    def recover_all(self) -> None:
        if self._service is not None:
            self._service.recover_all()

    @pyqtSlot()
    def start_measurement(self) -> None:
        if self._client is not None:
            try:
                self._client.start_measurement()
            except CanoeError as exc:
                self.log.emit(f"启动测量失败：{exc}")

    @pyqtSlot()
    def stop_measurement(self) -> None:
        if self._client is not None:
            try:
                self._client.stop_measurement()
            except CanoeError as exc:
                self.log.emit(f"停止测量失败：{exc}")
                return
        if self._service is not None:
            self._service.reset()


class WorkerThread(QThread):
    """持有 Worker 线程：把 UI 的请求信号转派给 Worker 线程中的槽函数。"""

    # 请求信号（UI 在主线程 emit，经 queued connection 派发到 Worker 线程）
    request_connect = pyqtSignal(str, str)
    request_submit = pyqtSignal(object)
    request_stop = pyqtSignal(str)
    request_replay = pyqtSignal(str)
    request_recover_all = pyqtSignal()
    request_start_measurement = pyqtSignal()
    request_stop_measurement = pyqtSignal()

    # 状态信号（Worker -> UI）
    connected = pyqtSignal(str)
    connect_failed = pyqtSignal(str)
    log = pyqtSignal(str)
    state_changed = pyqtSignal(object)
    injected = pyqtSignal(str)
    replay_result = pyqtSignal(str, str)
    error = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._worker = _Worker()
        self._worker.moveToThread(self)

        # 请求信号 -> Worker 槽（AutoConnection：emit 时因跨线程自动 queued）
        self.request_connect.connect(self._worker.connect_canoe)
        self.request_submit.connect(self._worker.submit)
        self.request_stop.connect(self._worker.stop)
        self.request_replay.connect(self._worker.replay)
        self.request_recover_all.connect(self._worker.recover_all)
        self.request_start_measurement.connect(self._worker.start_measurement)
        self.request_stop_measurement.connect(self._worker.stop_measurement)

        # Worker 信号 -> 转发给 UI
        self._worker.connected.connect(self.connected)
        self._worker.connect_failed.connect(self.connect_failed)
        self._worker.log.connect(self.log)
        self._worker.state_changed.connect(self.state_changed)
        self._worker.injected.connect(self.injected)
        self._worker.replay_result.connect(self.replay_result)
        self._worker.error.connect(self.error)

    def run(self) -> None:
        # 进入 QThread 事件循环；此后 queued slot 在本线程被派发。
        self.exec()

    def set_dbc_model(self, dbc: DbcModel | None) -> None:
        self._worker.set_dbc_model(dbc)

    def is_connected(self) -> bool:
        return self._worker.is_connected()

    def shutdown(self) -> None:
        """停止服务消费线程并退出事件循环，等待线程结束。"""
        self._worker.stop_worker()
        self.quit()
        self.wait(2000)