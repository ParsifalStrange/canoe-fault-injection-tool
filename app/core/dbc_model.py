"""DBC 解析与注入点树数据构建。"""
from __future__ import annotations

import cantools

from .models import SignalInfo


class DbcModel:
    def __init__(self, dbc_path: str) -> None:
        self._path = dbc_path
        from pathlib import Path
        from hashlib import sha256
        data = Path(dbc_path).read_bytes()
        self.digest = sha256(data).hexdigest()
        for encoding in ("utf-8-sig", "gb18030", "cp1252", "latin1"):
            try:
                data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        self._db = cantools.database.load_file(dbc_path, encoding=encoding)

    @property
    def messages(self):
        return tuple(self._db.messages)

    @property
    def path(self) -> str:
        return self._path

    @property
    def message_count(self) -> int:
        return len(self._db.messages)

    def build_tree(self) -> list[dict]:
        """返回 [{bus, message_name, message_id, receivers, signals: [{name, unit, min, max}]}]。"""
        result = []
        for msg in self._db.messages:
            signals = []
            for sig in msg.signals:
                signals.append(
                    {
                        "name": sig.name,
                        "unit": sig.unit,
                        "min": sig.minimum,
                        "max": sig.maximum,
                    }
                )
            result.append(
                {
                    "bus": self._bus_of(msg),
                    "message_name": msg.name,
                    "message_id": msg.frame_id,
                    "receivers": list(getattr(msg, "receivers", []) or []),
                    "signals": signals,
                }
            )
        return result

    def build_bus_tree(self) -> list[dict]:
        """按总线分组：返回 [{bus, messages: [build_tree 的报文节点]}]。"""
        grouped: dict[str, list[dict]] = {}
        order: list[str] = []
        for msg in self.build_tree():
            bus = msg["bus"]
            if bus not in grouped:
                grouped[bus] = []
                order.append(bus)
            grouped[bus].append(msg)
        return [{"bus": bus, "messages": grouped[bus]} for bus in order]

    def search(self, keyword: str, bus: str | None = None) -> list[SignalInfo]:
        """按关键字模糊匹配报文名/信号名，返回匹配信号的 SignalInfo 列表。

        bus 非空时仅在该总线下搜索；空关键字返回全部。
        """
        keyword = (keyword or "").strip().lower()
        results: list[SignalInfo] = []
        for msg in self._db.messages:
            if bus and self._bus_of(msg) != bus:
                continue
            for sig in msg.signals:
                if not keyword or keyword in msg.name.lower() or keyword in sig.name.lower():
                    results.append(self.get_signal_info(msg.name, sig.name) or SignalInfo(
                        name=sig.name, message_name=msg.name,
                    ))
        return results

    @staticmethod
    def _bus_of(msg) -> str:
        return getattr(msg, "bus_name", None) or getattr(msg, "bus", None) or "CAN1"

    def get_signal(self, message_name: str, signal_name: str):
        """按名称查找 cantools 信号对象，找不到返回 None。"""
        try:
            msg = self._db.get_message_by_name(message_name)
        except KeyError:
            return None
        try:
            return msg.get_signal_by_name(signal_name)
        except KeyError:
            return None

    def get_signal_info(self, message_name: str, signal_name: str) -> SignalInfo | None:
        """返回带原始值范围信息的 SignalInfo，找不到返回 None。"""
        sig = self.get_signal(message_name, signal_name)
        if sig is None:
            return None
        raw_min, raw_max = self._raw_range(sig)
        try:
            msg = self._db.get_message_by_name(message_name)
            receivers = list(getattr(msg, "receivers", []) or [])
        except KeyError:
            receivers = []
        return SignalInfo(
            name=sig.name,
            message_name=message_name,
            unit=sig.unit,
            min_value=sig.minimum,
            max_value=sig.maximum,
            factor=sig.scale,
            offset=sig.offset,
            raw_min=raw_min,
            raw_max=raw_max,
            receivers=receivers,
        )

    def physical_to_raw(self, message_name: str, signal_name: str, physical) -> int:
        """物理值 -> 原始值（cantools scaled_to_raw）。"""
        sig = self.get_signal(message_name, signal_name)
        if sig is None:
            raise ValueError(f"信号不存在：{message_name}.{signal_name}")
        return sig.scaled_to_raw(float(physical))

    def raw_to_physical(self, message_name: str, signal_name: str, raw) -> float:
        """原始值 -> 物理值（cantools raw_to_scaled）。"""
        sig = self.get_signal(message_name, signal_name)
        if sig is None:
            raise ValueError(f"信号不存在：{message_name}.{signal_name}")
        return sig.raw_to_scaled(raw)

    @staticmethod
    def _raw_range(sig) -> tuple[int | None, int | None]:
        """根据信号长度与符号位推导原始值范围。浮点信号无整数范围。"""
        if sig.is_float:
            return None, None
        length = sig.length
        if length <= 0 or length >= 63:  # 过长的位宽避免移位溢出
            return None, None
        if sig.is_signed:
            return -(1 << (length - 1)), (1 << (length - 1)) - 1
        return 0, (1 << length) - 1