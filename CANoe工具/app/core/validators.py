"""故障指令校验辅助函数。"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from math import isfinite

from .models import FaultRequest, FaultType, TriggerMode, ValueKind


def ensure_required(req: FaultRequest) -> None:
    """校验故障类型所需字段是否齐全，缺失时抛 ValueError。"""
    ft = req.fault_type

    if ft == FaultType.SIGNAL_OVERRIDE:
        if not req.message_name or not req.signal_name:
            raise ValueError("信号篡改需要选择报文和信号")
        if req.value is None or str(req.value).strip() == "":
            raise ValueError("信号篡改需要填写故障值")
    elif ft == FaultType.CYCLE_TIME_CHANGE:
        if not req.message_name:
            raise ValueError("周期修改需要选择报文")
        _require_int(req.value, "新周期(ms)")
    elif ft == FaultType.MESSAGE_DROP:
        if not req.message_name:
            raise ValueError("暂停发送需要选择报文")
    elif ft in (FaultType.CHECKSUM_DISTURB, FaultType.COUNTER_DISTURB):
        if not req.message_name:
            raise ValueError("该故障类型需要选择报文")
        count = req.disturbance_count
        if type(count) is not int or not (count == -1 or 1 <= count <= 1_000_000):
            raise ValueError("干扰次数须为 1 至 1000000，或 -1 表示无限")

    if req.trigger_mode == TriggerMode.TIMED:
        if type(req.duration_ms) is not int or not 1 <= req.duration_ms <= 2147483647:
            raise ValueError("定时时长须为 1 至 2147483647 毫秒")


def check_signal_value(
    dbc_model,
    message_name: str,
    signal_name: str,
    value,
    value_kind: ValueKind,
) -> str | None:
    """根据 DBC 定义检查信号故障值。

    - 物理值按 DBC min/max 检查；原始值按推导的 raw_min/raw_max 检查。
    - 值无法转为数值且信号定义了范围 -> 抛 ValueError
    - 值超出范围 -> 返回告警字符串（不阻断，故障注入常为超范围值）
    - 否则返回 None
    """
    info = dbc_model.get_signal_info(message_name, signal_name) if dbc_model else None
    if info is None:
        return None

    try:
        v = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"信号 {signal_name} 的值必须是数值") from None
    if not v.is_finite() or not isfinite(float(v)):
        raise ValueError(f"信号 {signal_name} 需要有限数值")
    if value_kind == ValueKind.RAW:
        if v != v.to_integral_value():
            raise ValueError("数值无效，原始值须为整数")
        lo, hi = info.raw_min, info.raw_max
        label = "原始值"
    else:
        v = float(v)
        lo, hi = info.min_value, info.max_value
        label = "物理值"

    if lo is None or hi is None:
        return None

    if v < lo or v > hi:
        return f"警告：{label} {value} 超出信号 {signal_name} 范围 [{lo}, {hi}]"
    return None


def _require_int(value, label: str) -> None:
    if value is None or str(value).strip() == "":
        raise ValueError(f"{label} 不能为空")
    try:
        int(str(value).strip())
    except ValueError:
        raise ValueError(f"{label} 必须是整数") from None