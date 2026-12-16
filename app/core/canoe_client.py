"""CANoe 适配层：屏蔽真实 CANoe(win32com) 与模拟客户端的差异。

真实客户端仅在用户显式选择“真实 CANoe”时才延迟导入 win32com，
因此无 CANoe 环境下程序依然可以正常运行（走 FakeCanoeClient）。
"""
from __future__ import annotations

import hashlib
import math
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass
import re
import shutil
import threading
from contextlib import contextmanager, nullcontext
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from .models import FaultRequest, ValueKind
from .project_workspace import prepare_demo_velocity_range, project_runtime_root, stage_project

# 故障注入所依赖的 CANoe 系统变量命名空间与变量规格。
# 与 canoe_project/FaultInjection.can 头部注释保持一致。
FI_NAMESPACE = "FI"
# 故障注入 CAPL 节点名称与库文件。
FI_NODE_NAME = "FaultInjection"
FI_ADAPTER_FILENAME = "FaultInjectionAdapter.can"
LEGACY_CAPL_GBK_HASH = "d4ecebb13371ba9dab18652b9021f30163c2a5285749a082d2b80df8401a6c1c"
LEGACY_CAPL_HASH = "7a445c5ab817e5d0b7075be1310fb04bf2fc0a34347c8d854c2ba68942fe3a93"
FI_COMMAND_HANDLER = re.compile(
    rb"^[ \t]*on[ \t]+sysvar(?:_update)?[ \t]+(?:sysvar::)?FI::Command\b",
    re.IGNORECASE | re.MULTILINE,
)
MEASUREMENT_STATUS_TIMEOUT_S = 5.0
MEASUREMENT_STATUS_POLL_S = 0.05
DEMO_CFG = Path(__file__).resolve().parents[2] / "canoe_project" / "simcan1" / "Configuration2.cfg"
SIMULATED_BUS_MODES = (1, 2)
DEMO_PROVENANCE = "demo-source.txt"
# 变量名 -> 初始值。真实 CANoe 的 Variables.Add(name, value) 第二个参数是“初始值”，
# 变量类型由该值推断：空字符串 "" 得字符串变量，0 得整数变量（真机已验证）。
FI_SYSVARS: dict[str, Any] = {
    "Command": "",
    "FaultId": "",
    "FaultType": "",
    "Bus": "",
    "Message": "",
    "Signal": "",
    "Value": "",
    "DisturbanceMode": 0,
    "DisturbanceCount": 0,
    "Ack": "",
    "ActiveList": "",
}


class CanoeError(RuntimeError):
    """CANoe 连接/操作异常的统一封装。"""


class CanoeClient(ABC):
    """面向本项目的 CANoe 接口抽象。UI 与 FaultService 只依赖此接口。"""

    @abstractmethod
    def connect(self, cfg_path: str) -> None: ...

    @abstractmethod
    def disconnect(self) -> None: ...

    @abstractmethod
    def start_measurement(self) -> None: ...

    @abstractmethod
    def stop_measurement(self) -> None: ...

    @abstractmethod
    def is_measurement_running(self) -> bool: ...

    @abstractmethod
    def is_connected(self) -> bool: ...

    @abstractmethod
    def write_sysvar(self, path: str, value: Any) -> None: ...

    @abstractmethod
    def read_sysvar(self, path: str) -> Any: ...

    @abstractmethod
    def get_signal_value(self, bus: str, signal_path: str) -> Any: ...

    @abstractmethod
    def get_canoe_version(self) -> str: ...

    def worker_context_factory(self):
        return nullcontext

    def check_fi_ready(self) -> None:
        """Fake clients have a local FI endpoint."""

    @property
    def supports_demo_velocity(self) -> bool:
        return False

    @property
    def supports_demo_overrange(self) -> bool:
        return False

    def set_demo_velocity(self, value: int) -> int:
        raise CanoeError("当前客户端不支持示例车速控件")


@dataclass
class _SignalWrite:
    name: str
    target: Any
    attribute: str
    owner: Any
    write_attr: str
    expected: Any
    binding: tuple | None
    raw: bool
    previous: Any


class RealCanoeClient(CanoeClient):
    """基于 win32com 的真实 CANoe 客户端（需 CANoe 已安装并运行）。

    说明：所有 COM 调用均为同步调用，真实项目中建议放入 QThread；
    本类仅作最小可用封装，异常统一转为 CanoeError。
    """

    uses_verified_signal_override = True
    group_demo_inputs = True

    def __init__(self) -> None:
        self._app = None
        self._version = ""
        self._connected = False
        self._cfg_path = ""
        self._command_proxy = threading.local()
        self._latches = {}
        self._binding_cache = {}
        self._demo_velocity = False
        self._demo_overrange = False

    @property
    def working_cfg_path(self) -> str:
        return self._cfg_path

    def connect(self, cfg_path: str) -> None:
        self._latches.clear()
        self._binding_cache.clear()
        try:
            import win32com.client
        except ImportError as exc:
            raise CanoeError("未安装 pywin32，无法连接真实 CANoe") from exc

        if not cfg_path.strip():
            raise CanoeError("请选择 CANoe 工程（.cfg）")
        try:
            app = win32com.client.DispatchEx("CANoe.Application")
            original = Path(cfg_path)
            demo=self._is_bundled_demo(original)
            working = self._reusable_demo_workspace(app, original)
            reused = working is not None
            if working is None:
                if bool(app.Measurement.Running):
                    raise CanoeError("当前 CANoe 正在测量。停止测量后再连接工程副本。")
                if bool(app.Configuration.Modified):
                    raise CanoeError("当前 CANoe 工程有未保存的改动。请先在 CANoe 中处理这些改动，再重新连接。")
                working = stage_project(original)
                if demo:
                    prepare_demo_velocity_range(working)
                app.Open(str(working), False, False)
                if Path(str(app.Configuration.FullName)).resolve() != working.resolve():
                    raise CanoeError("CANoe 未打开预期的工程副本")
                result = app.Configuration.OpenConfigurationResult
                if int(result.Result) != 0:
                    raise CanoeError(f"CANoe 打开工程副本失败，结果码：{result.Result}")
            self._app = app
            self._cfg_path = str(working)
            if not reused and int(app.Configuration.OnlineSetup.WorkingMode) in SIMULATED_BUS_MODES:
                self._quarantine_legacy_placeholder()
            self._demo_velocity = (
                demo
                and int(app.Configuration.OnlineSetup.WorkingMode) in SIMULATED_BUS_MODES
            )
            if self._demo_velocity:
                velocity = app.System.Namespaces("testNS").Variables("Velocity")
                self._demo_overrange = int(velocity.MaxValue) == 255
            if self._demo_velocity and not reused:
                metadata = working.parent / ".canoe_tool" / DEMO_PROVENANCE
                metadata.parent.mkdir(exist_ok=True)
                metadata.write_text(str(original.resolve()), encoding="utf-8")
            try:
                version = app.Version
                self._version = f"{version.major}.{version.minor}.{version.Build}"
            except Exception:
                self._version = "unknown"
            self._connected = True
        except CanoeError:
            self.disconnect()
            raise
        except Exception as exc:
            self.disconnect()
            raise CanoeError(f"连接 CANoe 工程副本失败：{exc}") from exc

    @staticmethod
    def _is_bundled_demo(original: Path) -> bool:
        # Users may choose an identical project from an earlier installation.
        if original.name!=DEMO_CFG.name:
            return False
        if original.resolve()==DEMO_CFG.resolve():
            return True
        files=[DEMO_CFG,*DEMO_CFG.parent.glob("*.can"),*DEMO_CFG.parent.glob("*.dbc")]
        return all((original.parent/f.name).is_file() and
                   (original.parent/f.name).read_bytes()==f.read_bytes() for f in files)

    @staticmethod
    def _reusable_demo_workspace(app: Any, original: Path) -> Path | None:
        if not RealCanoeClient._is_bundled_demo(original):
            return None
        working = Path(str(app.Configuration.FullName)).resolve()
        if (
            working.parent.parent != project_runtime_root().resolve()
            or not working.parent.name.startswith("run-")
            or working.name != original.name
        ):
            return None
        marker = working.parent / ".canoe_tool" / DEMO_PROVENANCE
        if not marker.is_file():
            return None
        source = Path(marker.read_text(encoding="utf-8").strip()).resolve()
        if source != original.resolve():
            # Only an identical bundled example may resume an older tool's live workspace.
            files = [original, *original.parent.glob("*.can"), *original.parent.glob("*.dbc")]
            if source.name != original.name or not all(
                (source.parent / p.name).is_file() and (source.parent / p.name).read_bytes() == p.read_bytes()
                for p in files
            ):
                return None
            if not all((working.parent / p.name).is_file() and
                       (working.parent / p.name).read_bytes() == p.read_bytes()
                       for p in files if p.suffix == ".can"):
                return None
        if int(app.Configuration.OnlineSetup.WorkingMode) not in SIMULATED_BUS_MODES:
            return None
        velocity = app.System.Namespaces("testNS").Variables("Velocity")
        if int(velocity.MaxValue) != 255:
            return None
        return working

    def _quarantine_legacy_placeholder(self) -> None:
        workspace = Path(self._cfg_path).parent
        for nodes in self._simulation_nodes():
            for node in nodes:
                source = self._node_source(node)
                if source is None or source.suffix.casefold() != ".can" or not source.is_file():
                    continue
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                if digest not in {LEGACY_CAPL_HASH, LEGACY_CAPL_GBK_HASH}:
                    continue
                placeholder = workspace / ".canoe_tool" / "LegacyPlaceholder.can"
                placeholder.parent.mkdir(exist_ok=True)
                placeholder.write_text("on start { }\n", encoding="ascii")
                node.FullName = str(placeholder)
                node.Active = False

    def check_fi_ready(self) -> None:
        self._ensure_connected()
        app = self._thread_app()
        if int(app.Configuration.OnlineSetup.WorkingMode) not in SIMULATED_BUS_MODES or not app.Measurement.Running:
            raise CanoeError("故障注入需要已启动测量的 Simulated Bus 工程")
        try:
            variables = app.System.Namespaces("FI").Variables
            if variables("Ready").Value != 1:
                raise ValueError("FI::Ready 未置位")
            for name, initial in FI_SYSVARS.items():
                if type(variables(name).Value) is not type(initial):
                    raise ValueError(f"FI::{name} 的类型不符合接口")
        except Exception as exc:
            raise CanoeError(
                "该工程未提供已就绪的 FI 执行接口，当前故障类型未提交。"
                "需由工程处理器在测量启动后发布 FI::Ready=1。"
            ) from exc

    def _ensure_fi_environment(self) -> None:
        """确保当前工程存在 FI 命名空间、系统变量及 CAPL 节点，缺失则自动创建。

        幂等：逐项检查，已存在则跳过；缺失时创建命名空间、各变量，并挂载节点。
        若 CANoe 版本不支持通过 COM 创建，抛出带明确指引的 CanoeError。
        """
        if self._app is None:
            return

        if not self._namespace_exists(FI_NAMESPACE):
            try:
                self._app.System.Namespaces.Add(FI_NAMESPACE)
            except Exception as exc:
                raise CanoeError(
                    f"当前工程缺少故障注入环境（{FI_NAMESPACE} 系统变量命名空间），"
                    f"自动创建失败：{exc}。请改用带 FI 系统变量的模板工程，"
                    "或在 CANoe 中手动创建 FI 命名空间。"
                ) from exc

        try:
            variables = self._app.System.Namespaces(FI_NAMESPACE).Variables
        except Exception as exc:
            raise CanoeError(
                f"创建 {FI_NAMESPACE} 命名空间后无法访问其变量集合：{exc}"
            ) from exc

        for name, initial in FI_SYSVARS.items():
            if self._variable_exists(variables, name):
                actual = variables(name).Value
                if type(actual) is not type(initial):
                    raise CanoeError(f"工程变量 {FI_NAMESPACE}::{name} 的类型不符合接口约定")
                continue
            try:
                # Variables.Add 的第二个参数是初始值，类型由该值推断：
                # 空串 "" 得字符串变量，0 得整数变量（真机已验证）。
                variables.Add(name, initial)
            except Exception as exc:
                raise CanoeError(
                    f"自动创建系统变量 {FI_NAMESPACE}::{name} 失败：{exc}"
                ) from exc

        # 补齐故障注入 CAPL 节点，保证 FI::Command 有执行载体。
        self._ensure_fi_node()

        # 标记工程已修改，便于用户关闭时决定是否保存（下次连接仍会幂等补齐）
        try:
            self._app.Configuration.Modified = True
        except Exception:
            pass

    def _variable_exists(self, variables: Any, name: str) -> bool:
        """判断变量集合中是否存在指定变量。"""
        try:
            for var in variables:
                try:
                    if str(var.Name) == name:
                        return True
                except Exception:
                    continue
        except Exception:
            pass
        return False

    def _simulation_nodes(self) -> list[Any]:
        buses = self._thread_app().Configuration.SimulationSetup.Buses
        return [buses(index).Nodes for index in range(1, int(buses.Count) + 1)]

    def _node_source(self, node: Any) -> Path | None:
        value = str(node.FullName or "")
        if not value:
            return None
        workspace = Path(self._cfg_path).parent.resolve()
        source = (workspace / value).resolve()
        if not source.is_relative_to(workspace):
            raise CanoeError(f"节点 {node.Name} 的源文件在工程副本外：{source}")
        return source

    def _ensure_fi_node(self) -> None:
        """在工程副本中复用现有 FI 节点，或为缺失/旧版节点接入工具适配器。

        格式无关：通过读取每个 CAN 通道下 .can 节点的源码来识别故障注入执行体，
        而不是依据节点名或 XML 结构。这样即使用户的脚本叫别的名字（例如工程自带的
        ``FaultInjection.can``），只要它内含 ``on sysvar FI::Command`` 处理器就会被复用，
        不会误建重复节点而触发“多个 FI::Command 处理器”。
        """
        collections = self._simulation_nodes()
        if not collections:
            raise CanoeError("工程副本没有仿真总线，无法挂载诊断适配器。")

        matches: list[tuple[Any, bool]] = []
        for nodes in collections:
            for node in nodes:
                source = self._node_source(node)
                if not source or source.suffix.casefold() != ".can" or not source.is_file():
                    continue
                try:
                    contents = source.read_bytes()
                except OSError:
                    continue
                legacy = hashlib.sha256(contents).hexdigest() == LEGACY_CAPL_HASH
                if legacy or FI_COMMAND_HANDLER.search(contents):
                    matches.append((node, legacy))

        # 优先复用真正的故障注入实现（命中处理器且非上一版占位脚本）。
        current = next((n for n, lg in matches if not lg), None)
        if current is not None:
            if not current.Active:
                raise CanoeError("工程的 FI 节点未启用，请在工作副本中确认节点配置。")
            # 若同时残留旧占位脚本（哈希命中 LEGACY_CAPL_HASH），把它升级为本工具
            # 适配器，避免 CANoe 里存在多个 FI::Command 处理器导致重复执行。
            for node, legacy in matches:
                if legacy:
                    self._mount_adapter_onto(node)
            return

        # 没有可用的真实实现（缺失，或仅剩上一版占位脚本）：写入适配器并挂载。
        # 有占位节点则原地升级（避免重复节点），否则在首条总线新建节点。
        legacy_node = next((n for n, lg in matches if lg), None)
        self._mount_adapter_onto(legacy_node if legacy_node is not None
                                 else collections[0].Add(FI_NODE_NAME))

    def _mount_adapter_onto(self, node: Any) -> None:
        """把随包的最新适配器脚本复制到工作副本并挂到指定节点上（原地升级）。"""
        asset = Path(__file__).with_name("assets") / FI_ADAPTER_FILENAME
        adapter_dir = Path(self._cfg_path).parent / ".canoe_tool"
        adapter_dir.mkdir(exist_ok=True)
        target = adapter_dir / FI_ADAPTER_FILENAME
        shutil.copyfile(asset, target)
        node.FullName = str(target)
        node.Active = True

    def _namespace_exists(self, ns: str) -> bool:
        """判断命名空间是否存在（访问不到即视为不存在）。"""
        if self._app is None:
            return False
        try:
            self._thread_app().System.Namespaces(ns)
            return True
        except Exception:
            return False

    def _sysvar_hint(self, ns: str) -> str:
        """针对系统变量缺失给出可执行的提示。"""
        if ns == FI_NAMESPACE and not self._namespace_exists(ns):
            return "（工程缺少 FI 系统变量命名空间，请重新连接以自动补齐，或改用模板工程）"
        return ""

    def disconnect(self) -> None:
        self._connected = False
        self._app = None
        self._cfg_path = ""
        self._demo_velocity = False
        self._demo_overrange = False

    def read_write_window(self):
        self._ensure_connected()
        return str(self._thread_app().UI.Write.Text or "")

    def _thread_app(self):
        return getattr(self._command_proxy, "app", self._app)

    def worker_context_factory(self):
        """Marshal the owner thread's COM interface before starting the command thread."""
        import pythoncom
        from win32com.client import Dispatch

        self._ensure_connected()
        try:
            stream = pythoncom.CoMarshalInterThreadInterfaceInStream(
                pythoncom.IID_IDispatch, self._app._oleobj_
            )
        except Exception as exc:
            raise CanoeError(f"无法准备 CANoe 后台 COM 接口：{exc}") from exc

        @contextmanager
        def worker_context():
            pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
            try:
                self._command_proxy.app = Dispatch(
                    pythoncom.CoGetInterfaceAndReleaseStream(stream, pythoncom.IID_IDispatch)
                )
                yield
            finally:
                self._command_proxy.__dict__.pop("app", None)
                pythoncom.CoUninitialize()

        return worker_context

    @property
    def supports_demo_velocity(self) -> bool:
        return self._demo_velocity

    @property
    def supports_demo_overrange(self) -> bool:
        return self._demo_velocity and self._demo_overrange

    def _signal_input_binding(self, channel: int, message: str, signal: str):
        target=channel,message,signal
        if target not in self._binding_cache:
            self._binding_cache[target]=self._discover_input(channel,message,signal)
        return self._binding_cache[target]

    def _discover_input(self, channel: int, message: str, signal: str):
        if self._demo_velocity and channel == 1:
            controls = {
                ("EngineStatus", "Velocity"): "Velocity",
                ("EngineStatus", "IgnitionStatus"): "IgnitionStart",
                ("LockingRq", "LockRequest"): "LockRq",
                ("LockingState", "LockState"): "LockRq",
                ("WindowRq", "WindowRequest"): "WindowRequest",
            }
            if (name := controls.get((message, signal))) is not None:
                return "testNS", name
        # Recognize only direct, untransformed assignments with a single sysvar source.
        if channel != 1 or len(self._simulation_nodes()) != 1:
            return None
        candidates = []
        declaration = re.compile(r"\bmessage\s+" + re.escape(message) + r"\s+(\w+)\s*;")
        for node in self._simulation_nodes()[0]:
            source = self._node_source(node)
            if not node.Active or source is None or source.suffix.casefold() != ".can" or not source.is_file():
                continue
            code = re.sub(r"/\*.*?\*/|//[^\n]*", "", source.read_bytes().decode("latin1"), flags=re.S)
            for symbol in declaration.findall(code):
                assignment = re.compile(r"\b" + re.escape(symbol) + r"\." + re.escape(signal) + r"\s*=(?!=)\s*([^;]+);")
                values = assignment.findall(code)
                if not values or not re.search(r"\boutput\s*\(\s*" + re.escape(symbol) + r"\s*\)", code):
                    continue
                binding = re.fullmatch(r"@(?:sysvar::)?([A-Za-z_]\w*)::([A-Za-z_]\w*)", values[0].strip())
                if not binding:
                    binding = re.fullmatch(
                        r'sysGetVariable(?:Int|Float)\s*\(\s*"(\w+)"\s*,\s*"(\w+)"\s*\)', values[0].strip()
                    )
                if not binding or any(value.strip() != values[0].strip() for value in values):
                    return None
                candidates.append(binding.groups())
        return candidates[0] if len(candidates) == 1 else None

    def latch_for(self, req):
        """Recognize a simulation publisher with a CaseApply/Sequence commit handshake."""
        if self._demo_velocity or req.bus.casefold() != "can1":
            return None
        msg = req.message_name
        if msg in self._latches:
            return self._latches[msg]
        found = []
        buses = self._simulation_nodes()
        if len(buses)==1:
            for node in buses[0]:
                source = self._node_source(node)
                if not node.Active or not source or source.suffix.lower()!=".can" or not source.is_file():
                    continue
                code = re.sub(r"/\*.*?\*/|//[^\n]*","",source.read_bytes().decode("latin1"),flags=re.S)
                names = re.findall(r'sysGetVariableInt\s*\(\s*"(\w+)"\s*,\s*"CaseApply"\s*\)',code)
                if len(names)!=1:
                    continue
                for frame in re.findall(r"\bmessage\s+"+re.escape(msg)+r"\s+(\w+)\s*;",code):
                    if re.search(r"\b"+frame+r"\.Sequence\s*=",code) and re.search(r"\boutput\s*\(\s*"+frame+r"\s*\)",code):
                        found.append(names[0])
        self._latches[msg] = found[0] if len(found)==1 else None
        return self._latches[msg]

    def write_latched(self, updates):
        """Set a complete group of inputs, commit once, and read the frame sequence and values."""
        self._ensure_connected()
        app = self._thread_app()
        if int(app.Configuration.OnlineSetup.WorkingMode) not in SIMULATED_BUS_MODES or not app.Measurement.Running:
            raise CanoeError("组合输入仅支持正在测量的 Simulated Bus")
        req0 = updates[0][0]
        namespace = self.latch_for(req0)
        if not namespace:
            raise CanoeError("没有识别到组合提交接口")
        variables = app.System.Namespaces(namespace).Variables
        control = variables("CaseApply")
        sequence = app.Bus.GetSignal(1,req0.message_name,"Sequence")
        owners, original, targets, values = [],[],[],[]
        for req, value, restore in updates:
            binding = self._signal_input_binding(1,req.message_name,req.signal_name)
            if not binding or binding[0]!=namespace or req.message_name!=req0.message_name:
                raise CanoeError(f"未找到 {req.message_name}.{req.signal_name} 的直接工程输入")
            if req.value_kind==ValueKind.RAW:
                raise CanoeError("组合输入需要使用物理值")
            owner = variables(binding[1])
            previous = owner.Value
            expected = Decimal(str(restore[2] if restore else value))
            if not expected.is_finite() or not owner.MinValue<=expected<=owner.MaxValue or expected!=int(expected):
                raise CanoeError(f"{req.signal_name} 无法由工程整数输入表示：{expected}")
            if any(item[0]==binding for item in original):
                raise CanoeError("多个输入共用同一系统变量，未提交")
            original.append((binding,False,previous))
            targets.append(app.Bus.GetSignal(1,req.message_name,req.signal_name))
            owners.append(owner)
            values.append(int(expected))

        def commit(numbers):
            self._ensure_connected()
            if not app.Measurement.Running or int(app.Configuration.OnlineSetup.WorkingMode) not in SIMULATED_BUS_MODES:
                raise CanoeError("测量状态已变化")
            for owner,num in zip(owners,numbers):
                owner.Value=num
            token = (int(control.Value)+1) % (min(int(control.MaxValue),65535)+1)
            control.Value=token
            deadline = time.monotonic()+1.8
            while time.monotonic()<deadline:
                if not app.Measurement.Running:
                    raise CanoeError("组合输入读回期间测量已停止")
                if (sequence.IsOnline and sequence.Value==token and
                        all(t.IsOnline and t.Value==n for t,n in zip(targets,numbers))):
                    return
                time.sleep(.015)
            raise CanoeError(f"{req0.message_name} 未读回序号 {token} 及全部目标值")
        try:
            commit(values)
        except Exception as exc:
            try:
                commit([item[2] for item in original])
            except Exception as rollback:
                raise CanoeError(f"{exc}，回退未确认：{rollback}") from exc
            raise CanoeError(f"{exc}，已回退至上一次输入") from exc
        return original

    def _demo_lock_reason(self,app,req):
        if not (self._demo_velocity and req.bus.casefold()=="can1" and
                (req.message_name,req.signal_name)==("LockingState","LockState")):
            return ""
        try:
            ignition=app.Bus.GetSignal(1,"EngineStatus","IgnitionStatus")
            speed=app.Bus.GetSignal(1,"EngineStatus","Velocity")
            if ignition.IsOnline and speed.IsOnline and ignition.Value==1 and speed.Value>15:
                return (f"点火状态为 1，车速为 {speed.Value:g}，示例工程在车速大于 15 时自动上锁。"
                        "如需测试解锁请求，请选择 LockingRq.LockRequest，并单独观察 LockState")
        except Exception:
            pass
        return ""

    def _prepare_signal_write(self, app, req, value, restore, occupied, changing_engine=False):
        target_name = f"{req.bus or 'CAN1'} / {req.message_name}.{req.signal_name}"
        match = re.fullmatch(r"CAN\s*([1-9][0-9]*)", (req.bus or "CAN1").strip(), re.I)
        if not match:
            raise CanoeError(f"无法识别 CAN 通道：{req.bus}")
        try:
            channel = int(match[1])
            target = app.Bus.GetSignal(channel, req.message_name, req.signal_name)
            if restore is None:
                binding = self._signal_input_binding(channel, req.message_name, req.signal_name)
                if binding is not None and binding in occupied:
                    raise CanoeError(f"{target_name} 与另一活动故障共用工程控制输入")
                raw = req.value_kind == ValueKind.RAW
                if raw and binding:
                    raise CanoeError(f"{target_name} 通过工程系统变量控制，请使用物理值")
                number = Decimal(str(value))
                if not number.is_finite() or (raw and number != number.to_integral_value()):
                    raise ValueError("非有限值或原始值不是整数")
                expected = int(number) if raw else float(number)
                if not math.isfinite(expected) or (raw and not -(1 << 63) <= expected < 1 << 64):
                    raise ValueError("数值超出 CANoe 表达范围")
                if expected==1 and not changing_engine:
                    reason=self._demo_lock_reason(app,req)
                    if reason:
                        raise CanoeError(f"{target_name} 无法保持解锁。{reason}")
            else:
                binding, raw, expected = restore
                # LockState is a derived output, not the saved control input.
                # Validate the original LockRq against the transmitted request.
                if (self._demo_velocity and channel==1 and binding==("testNS","LockRq")
                        and (req.message_name,req.signal_name)==("LockingState","LockState")):
                    target=app.Bus.GetSignal(channel,"LockingRq","LockRequest")
                    target_name="CAN1 / LockingRq.LockRequest（恢复控制输入）"

            attribute = "RawValue" if raw else "Value"
            if binding:
                owner = app.System.Namespaces(binding[0]).Variables(binding[1])
                available = owner.Value
                if type(available) is int:
                    if expected != int(expected) or not owner.MinValue <= expected <= owner.MaxValue:
                        raise CanoeError(f"{target_name} 超出系统变量 {binding[0]}::{binding[1]} 的整数范围")
                    expected = int(expected)
                write_attr = "Value"
            else:
                if not target.IsOnline:
                    raise CanoeError(f"{target_name} 尚未上总线，且未发现可用的 CAPL 发送输入")
                owner = target
                write_attr = attribute
                available = getattr(owner, write_attr)

            return _SignalWrite(target_name,target,attribute,owner,write_attr,expected,binding,raw,available)
        except CanoeError:
            raise
        except (InvalidOperation, TypeError, ValueError, OverflowError) as exc:
            raise CanoeError(f"{target_name} 的输入值无效：{exc}") from exc
        except Exception as exc:
            raise CanoeError(f"{target_name} 无法通过当前工程写入或读回：{exc}") from exc

    def apply_verified_signal(self, req: FaultRequest, value: Any, *, restore=None, occupied=()):
        self._ensure_connected()
        if self.latch_for(req):
            return self.write_latched([(req,value,restore)])[0]
        return self.write_verified_group([(req,value,restore)],occupied=occupied)[0]

    def write_verified_group(self,updates,*,occupied=()):
        """Stage one timestamp, then sample all its targets during a shared stability interval."""
        self._ensure_connected()
        app=self._thread_app()
        def ready():
            return (int(app.Configuration.OnlineSetup.WorkingMode) in SIMULATED_BUS_MODES
                    and app.Measurement.Running)
        if not ready():
            raise CanoeError("信号覆盖需要已启动测量的 Simulated Bus 工程")
        occupied=set(occupied)
        pending=[]
        changing_engine=any(r.message_name=="EngineStatus" and r.signal_name in ("Velocity","IgnitionStatus")
                            and r.bus.casefold()=="can1" for r,_,_ in updates)
        for req,value,restore in updates:
            item=self._prepare_signal_write(app,req,value,restore,occupied,changing_engine)
            if item.binding:
                if item.binding in occupied:
                    raise CanoeError(f"{item.name} 与另一活动故障共用工程控制输入")
                occupied.add(item.binding)
            pending.append(item)
        self._ensure_connected()
        if not ready():
            raise CanoeError("下发前工程或测量状态发生变化")
        written=[]
        try:
            for item in pending:
                written.append(item)
                setattr(item.owner,item.write_attr,item.expected)
            matched_at=None
            deadline=time.monotonic()+1.8
            reason="未读到稳定信号"
            while time.monotonic()<deadline:
                if not ready():
                    raise CanoeError("读回期间工程或测量状态发生变化")
                differences=[]
                for item in pending:
                    seen=getattr(item.target,item.attribute)
                    matches=(seen==item.expected if item.raw else
                             math.isclose(seen,item.expected,rel_tol=1e-9,abs_tol=1e-9))
                    if item.binding is not None and item.owner.Value!=item.expected:
                        differences.append(f"{item.name} 控制输入 {item.binding[1]} 未保持 {item.expected}")
                    if not item.target.IsOnline or not matches:
                        differences.append(f"{item.name} 预期 {item.expected}，读回 {seen}，在线 {bool(item.target.IsOnline)}")
                now=time.monotonic()
                if differences:
                    matched_at=None
                    reason="；".join(differences)
                elif matched_at is None:
                    matched_at=now
                elif now-matched_at>=0.15:
                    self._ensure_connected()
                    return [(item.binding,item.raw,item.previous) for item in pending]
                time.sleep(MEASUREMENT_STATUS_POLL_S)
            raise CanoeError("连续读回未通过："+reason)
        except Exception as exc:
            failed=[]
            try:
                self._ensure_connected()
                if not ready():
                    raise CanoeError("测量已停止或模式已改变")
                for item in reversed(written):
                    try:
                        setattr(item.owner,item.write_attr,item.previous)
                    except Exception as rollback:
                        failed.append(f"{item.name} {rollback}")
            except Exception as rollback:
                failed.append(str(rollback))
            if failed:
                raise CanoeError(f"{exc}，回退未确认："+"；".join(failed)) from exc
            raise CanoeError(f"写入或读回失败：{exc}。已尝试回退本次输入") from exc

    def verify_held(self, reqs):
        self._ensure_connected()
        app = self._thread_app()
        if int(app.Configuration.OnlineSetup.WorkingMode) not in SIMULATED_BUS_MODES or not app.Measurement.Running:
            raise CanoeError("当前工程或测量状态已变化")
        mismatches = []
        for req in reqs:
            channel = int(re.fullmatch(r"CAN\s*([1-9][0-9]*)", req.bus.strip(),re.I)[1])
            target = app.Bus.GetSignal(channel,req.message_name,req.signal_name)
            raw = req.value_kind == ValueKind.RAW
            current = target.RawValue if raw else target.Value
            expected = Decimal(str(req.value))
            equal = current==expected if raw else math.isclose(current,float(expected),rel_tol=1e-9,abs_tol=1e-9)
            if not target.IsOnline or not equal:
                reason=self._demo_lock_reason(app,req)
                mismatches.append(f"{req.bus}.{req.message_name}.{req.signal_name} 预期 {req.value}，读回 {current}，在线 {bool(target.IsOnline)} {reason}")
        return mismatches

    def set_demo_velocity(self, value: int) -> int:
        return self._set_demo_engine_input("Velocity", "Velocity", value, 255)

    def set_demo_ignition(self, value: int) -> int:
        return self._set_demo_engine_input("IgnitionStart", "IgnitionStatus", value, 1)

    def _set_demo_engine_input(self, name: str, signal_name: str, value: int, encoded_max: int) -> int:
        self._ensure_connected()
        try:
            app = self._thread_app()
            if not self._demo_velocity or int(app.Configuration.OnlineSetup.WorkingMode) not in SIMULATED_BUS_MODES:
                raise CanoeError("示例输入仅在 CANoe 的 Simulated Bus 模式下可用")
            if not app.Measurement.Running:
                raise CanoeError("CANoe 测量尚未启动")
            variable = app.System.Namespaces("testNS").Variables(name)
            if not 0 <= value <= min(encoded_max, int(variable.MaxValue)):
                raise CanoeError(f"{signal_name} 超出当前仿真副本的输入范围")
            signal = app.Bus.GetSignal(1, "EngineStatus", signal_name)
            previous = int(variable.Value)
            variable.Value = value
            deadline = time.monotonic() + 2.0
            try:
                while int(variable.Value) != value or not signal.IsOnline or float(signal.Value) != value:
                    if not app.Measurement.Running:
                        raise CanoeError("读回期间测量已停止")
                    if time.monotonic() >= deadline:
                        raise CanoeError(f"未读回 EngineStatus.{signal_name}={value}，当前值 {signal.Value}，在线 {bool(signal.IsOnline)}")
                    time.sleep(MEASUREMENT_STATUS_POLL_S)
                return previous
            except Exception:
                self._ensure_connected()
                if app.Measurement.Running and int(app.Configuration.OnlineSetup.WorkingMode) in SIMULATED_BUS_MODES:
                    variable.Value = previous
                raise
        except CanoeError:
            raise
        except Exception as exc:
            raise CanoeError(f"更新示例仿真信号 {signal_name} 失败：{exc}") from exc

    def start_measurement(self) -> None:
        self._ensure_connected()
        try:
            self._latches.clear()
            self._binding_cache.clear()
            if int(self._app.Configuration.OnlineSetup.WorkingMode) not in SIMULATED_BUS_MODES:
                raise CanoeError("请在 CANoe 中选择 Simulated Bus 仿真总线后再启动测量")
            measurement = self._app.Measurement
            if measurement.Running:
                return
            if int(self._app.Configuration.OnlineSetup.WorkingMode) in SIMULATED_BUS_MODES:
                self._quarantine_legacy_placeholder()
            for nodes in self._simulation_nodes():
                for node in nodes:
                    self._node_source(node)
            capl = self._app.CAPL
            compile_error = None
            try:
                capl.Compile()
            except Exception as exc:
                info = getattr(exc, "excepinfo", None)
                if not info or info[1] != "CAPL::Compile":
                    raise
                compile_error = exc
            result = capl.CompileResult
            if int(result.Result) != 0:
                location = f"{result.NodeName} ({result.SourceFile})"
                raise CanoeError(f"CAPL 编译失败：{location}\n{result.ErrorMessage}") from compile_error
            if compile_error is not None:
                raise compile_error
            self._ensure_connected()
            measurement.Start()
            self._wait_for_measurement_state(measurement, running=True)
        except CanoeError:
            raise
        except Exception as exc:
            raise CanoeError(f"CANoe 启动流程出错：{exc}") from exc

    def stop_measurement(self) -> None:
        self._ensure_connected()
        try:
            measurement = self._app.Measurement
            if not measurement.Running:
                return
            measurement.Stop()
            self._wait_for_measurement_state(measurement, running=False)
        except CanoeError:
            raise
        except Exception as exc:
            raise CanoeError(f"CANoe 停止流程出错：{exc}") from exc

    @staticmethod
    def _wait_for_measurement_state(measurement: Any, *, running: bool) -> None:
        deadline = time.monotonic() + MEASUREMENT_STATUS_TIMEOUT_S
        while bool(measurement.Running) != running:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                action = "启动" if running else "停止"
                raise CanoeError(f"CANoe 未在规定时间内确认测量已{action}，请检查 CANoe Write 窗口")
            time.sleep(min(MEASUREMENT_STATUS_POLL_S, remaining))

    def is_measurement_running(self) -> bool:
        if not self._connected or self._app is None:
            return False
        try:
            return bool(self._thread_app().Measurement.Running)
        except Exception:
            return False

    def is_connected(self) -> bool:
        return self._connected and self._app is not None

    def write_sysvar(self, path: str, value: Any) -> None:
        self._ensure_connected()
        ns, name = self._split_path(path)
        try:
            self._thread_app().System.Namespaces(ns).Variables(name).Value = value
        except Exception as exc:
            raise CanoeError(f"写系统变量 {path} 失败：{exc}{self._sysvar_hint(ns)}") from exc

    def read_sysvar(self, path: str) -> Any:
        self._ensure_connected()
        ns, name = self._split_path(path)
        try:
            return self._thread_app().System.Namespaces(ns).Variables(name).Value
        except Exception as exc:
            raise CanoeError(f"读系统变量 {path} 失败：{exc}{self._sysvar_hint(ns)}") from exc

    def get_signal_value(self, bus: str, signal_path: str) -> Any:
        self._ensure_connected()
        try:
            return self._thread_app().GetSignalValue(bus, signal_path)
        except Exception as exc:
            raise CanoeError(f"读取信号值失败：{exc}") from exc

    def get_canoe_version(self) -> str:
        return self._version

    def _ensure_connected(self) -> None:
        if not self._connected or self._app is None:
            raise CanoeError("CANoe 未连接")
        try:
            current = Path(str(self._thread_app().Configuration.FullName)).resolve()
        except Exception as exc:
            raise CanoeError(f"无法核对 CANoe 当前工程：{exc}") from exc
        if current != Path(self._cfg_path).resolve():
            raise CanoeError("CANoe 已切换到其他工程，请通过工具重新连接工作副本。")

    @staticmethod
    def _split_path(path: str) -> tuple[str, str]:
        # 支持 "FI::Command" 与 "FI.Command" 两种写法
        if "::" in path:
            ns, name = path.split("::", 1)
        elif "." in path:
            ns, name = path.split(".", 1)
        else:
            ns, name = "FI", path
        return ns, name


class FakeCanoeClient(CanoeClient):
    """模拟 CANoe 接口，用于无硬件环境下的开发、演示与自动化测试。

    它完整模拟了 CAPL 侧 `on sysvar FI::Command` 的派发逻辑：
    写 FI::Command 时同步产出 FI::Ack 与 FI::ActiveList。
    """

    def __init__(self, version: str = "CANoe 16.0 (Simulated)") -> None:
        self._version = version
        self._connected = False
        self._running = False
        self._cfg_path = ""
        self._sysvars: dict[str, Any] = {
            "FI::Command": "",
            "FI::FaultId": "",
            "FI::FaultType": "",
            "FI::Bus": "",
            "FI::Message": "",
            "FI::Signal": "",
            "FI::Value": "",
            "FI::DisturbanceMode": 0,
            "FI::DisturbanceCount": -1,
            "FI::Ack": "",
            "FI::ActiveList": "",
        }
        self._active_faults: dict[str, dict[str, Any]] = {}
        self._signal_values: dict[str, Any] = {}
        self._history: list[str] = []
        self._fail_next_inject: str | None = None
        self._no_ack = False
        self._write_failure: str | None = None

    # ---- 模拟控制辅助（测试用）----
    @property
    def active_faults(self) -> dict[str, dict[str, Any]]:
        return dict(self._active_faults)

    @property
    def history(self) -> list[str]:
        return list(self._history)

    def set_inject_failure(self, reason: str | None) -> None:
        """让下一次 inject 返回 err:<faultId>:<reason>，用于模拟 CAPL 异常。"""
        self._fail_next_inject = reason

    def set_no_ack(self, value: bool = True) -> None:
        """让 CAPL 侧不写 Ack，用于模拟 Ack 超时。"""
        self._no_ack = value

    def set_write_failure(self, message: str | None) -> None:
        """让下一次 write_sysvar 抛 CanoeError，用于模拟断连。"""
        self._write_failure = message

    def set_signal_value(self, bus: str, signal_path: str, value: Any) -> None:
        self._signal_values[f"{bus}:{signal_path}"] = value

    # ---- CanoeClient 接口实现 ----
    def connect(self, cfg_path: str) -> None:
        self._cfg_path = cfg_path or "(simulated).cfg"
        self._connected = True
        self._history.append(f"connect:{self._cfg_path}")

    def disconnect(self) -> None:
        self._connected = False
        self._running = False
        self._history.append("disconnect")

    def start_measurement(self) -> None:
        self._ensure_connected()
        self._running = True
        self._history.append("start_measurement")

    def stop_measurement(self) -> None:
        self._running = False
        self._history.append("stop_measurement")

    def is_measurement_running(self) -> bool:
        return self._connected and self._running

    def is_connected(self) -> bool:
        return self._connected

    def write_sysvar(self, path: str, value: Any) -> None:
        self._ensure_connected()
        if self._write_failure:
            message = self._write_failure
            self._write_failure = None
            raise CanoeError(message)
        self._sysvars[path] = value
        self._history.append(f"write_sysvar:{path}={value}")
        if path == "FI::Command":
            self._dispatch_command(value)

    def read_sysvar(self, path: str) -> Any:
        self._ensure_connected()
        return self._sysvars.get(path)

    def get_signal_value(self, bus: str, signal_path: str) -> Any:
        return self._signal_values.get(f"{bus}:{signal_path}", 0)

    def get_canoe_version(self) -> str:
        return self._version

    # ---- 模拟 CAPL 侧逻辑 ----
    def _dispatch_command(self, command: str) -> None:
        if command == "inject":
            self._handle_inject()
        elif command == "stop":
            self._handle_stop()
        elif command == "recover_all":
            self._handle_recover_all()

    def _set_ack(self, ack: str) -> None:
        if self._no_ack:
            return
        self._sysvars["FI::Ack"] = ack

    def _handle_inject(self) -> None:
        fault_id = str(self._sysvars.get("FI::FaultId", ""))
        fault_type = str(self._sysvars.get("FI::FaultType", ""))
        if self._fail_next_inject:
            reason = self._fail_next_inject
            self._fail_next_inject = None
            self._set_ack(f"err:{fault_id}:{reason}")
            return
        if not fault_id:
            self._set_ack("err::missing_fault_id")
            return
        previous = self._active_faults.get(fault_id)
        if previous is not None:
            same_signal = (
                fault_type == previous["fault_type"] == "signal_override"
                and str(previous["bus"]).strip().casefold()
                == str(self._sysvars.get("FI::Bus", "")).strip().casefold()
                and previous["message"] == self._sysvars.get("FI::Message", "")
                and previous["signal"] == self._sysvars.get("FI::Signal", "")
            )
            if not same_signal:
                self._set_ack(f"err:{fault_id}:duplicate_id")
                return

        self._active_faults[fault_id] = {
            "fault_type": fault_type,
            "bus": self._sysvars.get("FI::Bus", ""),
            "message": self._sysvars.get("FI::Message", ""),
            "signal": self._sysvars.get("FI::Signal", ""),
            "value": self._sysvars.get("FI::Value", ""),
            "disturbance_mode": self._sysvars.get("FI::DisturbanceMode", 0),
            "disturbance_count": self._sysvars.get("FI::DisturbanceCount", -1),
        }
        self._update_active_list()
        self._set_ack(f"ok:{fault_id}")

    def _handle_stop(self) -> None:
        fault_id = str(self._sysvars.get("FI::FaultId", ""))
        if fault_id in self._active_faults:
            del self._active_faults[fault_id]
            self._update_active_list()
            self._set_ack(f"ok:{fault_id}")
        else:
            self._set_ack(f"err:{fault_id}:unknown_fault")

    def _handle_recover_all(self) -> None:
        self._active_faults.clear()
        self._update_active_list()
        self._set_ack("ok:recover_all")

    def _update_active_list(self) -> None:
        self._sysvars["FI::ActiveList"] = ",".join(sorted(self._active_faults.keys()))

    def _ensure_connected(self) -> None:
        if not self._connected:
            raise CanoeError("CANoe 未连接")


def create_client(mode: str) -> CanoeClient:
    """根据模式创建客户端。mode: 'fake' | 'real'。"""
    if mode == "real":
        return RealCanoeClient()
    return FakeCanoeClient()