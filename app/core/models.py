"""统一数据模型：故障类型、触发方式、故障指令与活动故障。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class FaultType(str, Enum):
    """故障类型，与 CAPL 侧 FI::FaultType 字符串保持一致。"""

    SIGNAL_OVERRIDE = "signal_override"        # 信号值篡改
    CYCLE_TIME_CHANGE = "cycle_time_change"    # 周期修改
    MESSAGE_DROP = "message_drop"              # 暂停/停止发送
    CHECKSUM_DISTURB = "checksum_disturb"      # 校验和干扰
    COUNTER_DISTURB = "counter_disturb"        # 计数器干扰


class TriggerMode(str, Enum):
    IMMEDIATE = "immediate"   # 立即注入，手动停止
    TIMED = "timed"           # duration_ms 后自动停止
    MANUAL = "manual"         # 仅手动停止


class ValueKind(str, Enum):
    """故障值编码方式：物理值或原始值。"""

    PHYSICAL = "physical"
    RAW = "raw"


class FaultStatus(str, Enum):
    """故障状态机：ok / unknown / timeout / failed / error。

    - ok：ACKED，进入活动表；
    - unknown：断连或测量停止导致状态不可信；
    - timeout：CAPL 未回 Ack（不入活动表，仅记日志）；
    - failed：CAPL 返回 err（不入活动表，仅记日志）；
    - error：recover_all 失败/超时，活动表保留并标记。
    """

    OK = "ok"
    ACK_ONLY = "仅回执"
    UNKNOWN = "unknown"
    TIMEOUT = "timeout"
    FAILED = "failed"
    ERROR = "error"


@dataclass
class FaultRequest:
    """一次故障注入的完整指令，经 FaultService 单向流向 CANoe。"""

    fault_id: str = ""
    fault_type: FaultType = FaultType.SIGNAL_OVERRIDE
    bus: str = "CAN1"
    message_name: str | None = None
    signal_name: str | None = None
    value: str | None = None
    value_kind: ValueKind = ValueKind.PHYSICAL
    duration_ms: int | None = None
    trigger_mode: TriggerMode = TriggerMode.IMMEDIATE
    disturbance_mode: int = 0       # 0=固定值 1=冻结 2=随机 3=偏移
    disturbance_count: int = -1     # -1 表示无限
    dry_run: bool = False           # True 时只产出指令文本，不写 CANoe
    related_case_id: str | None = None  # 关联用例编号
    note: str = ""
    start_ms: int | None = None
    parallel_group: str = ''

    @property
    def protection_request(self):
        return self.fault_type in (FaultType.CHECKSUM_DISTURB, FaultType.COUNTER_DISTURB)

    @property
    def receipt_label(self):
        return "仅收到工程回执，尚未核验原始帧" if self.protection_request else "已确认"


@dataclass
class ActiveFault:
    """活动故障表中的一条记录。"""

    fault_id: str
    fault_type: FaultType
    bus: str = "CAN1"
    message_name: str | None = None
    signal_name: str | None = None
    value: str = ""
    value_kind: ValueKind = ValueKind.PHYSICAL
    started_at: datetime = field(default_factory=datetime.now)
    trigger_mode: TriggerMode = TriggerMode.IMMEDIATE
    duration_ms: int | None = None
    note: str = ""
    status: FaultStatus = FaultStatus.OK

    def remaining_ms(self) -> int | None:
        """定时故障的剩余时间（毫秒）；非定时故障返回 None。"""
        if self.trigger_mode != TriggerMode.TIMED or not self.duration_ms:
            return None
        elapsed = (datetime.now() - self.started_at).total_seconds() * 1000
        return max(0, int(self.duration_ms - elapsed))


@dataclass
class SignalInfo:
    name: str
    message_name: str
    unit: str | None = None
    min_value: float | None = None
    max_value: float | None = None
    factor: float | None = None
    offset: float | None = None
    raw_min: int | None = None
    raw_max: int | None = None
    receivers: list[str] = field(default_factory=list)


# UI 显示用中文标签
FAULT_TYPE_LABELS = {
    FaultType.SIGNAL_OVERRIDE: "信号篡改",
    FaultType.CYCLE_TIME_CHANGE: "周期修改",
    FaultType.MESSAGE_DROP: "暂停发送",
    FaultType.CHECKSUM_DISTURB: "校验和干扰",
    FaultType.COUNTER_DISTURB: "计数器干扰",
}

TRIGGER_MODE_LABELS = {
    TriggerMode.IMMEDIATE: "立即",
    TriggerMode.TIMED: "定时",
    TriggerMode.MANUAL: "手动",
}

VALUE_KIND_LABELS = {
    ValueKind.PHYSICAL: "物理值",
    ValueKind.RAW: "原始值",
}

FAULT_STATUS_LABELS = {
    FaultStatus.OK: "ok",
    FaultStatus.ACK_ONLY: "仅回执",
    FaultStatus.UNKNOWN: "unknown",
    FaultStatus.TIMEOUT: "timeout",
    FaultStatus.FAILED: "failed",
    FaultStatus.ERROR: "error",
}

DISTURBANCE_MODES = {
    0: "固定值",
    1: "冻结",
    2: "随机",
    3: "偏移",
}