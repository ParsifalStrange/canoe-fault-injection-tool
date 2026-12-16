"""用例的 YAML 保存与加载（含 schema_version），以及 CSV/Excel 导入导出。"""
from __future__ import annotations

import csv
from pathlib import Path

import yaml

from .models import FaultRequest, FaultType, TriggerMode, ValueKind

SCHEMA_VERSION = 1

# CSV/Excel 列顺序（首列 name 兼作备注/用例名）
_FIELDS = [
    "name", "fault_type", "bus", "message_name", "signal_name",
    "value", "value_kind", "trigger_mode", "duration_ms",
    "disturbance_mode", "disturbance_count", "dry_run", "note", "start_ms",
]


class CaseManager:
    def save(self, req: FaultRequest, path: str) -> None:
        data = {
            "schema_version": SCHEMA_VERSION,
            "name": req.note or "未命名用例",
            "start_ms": req.start_ms if req.start_ms is not None else "",
            "fault_type": req.fault_type.value,
            "bus": req.bus,
            "message_name": req.message_name,
            "signal_name": req.signal_name,
            "value": req.value,
            "value_kind": req.value_kind.value,
            "trigger_mode": req.trigger_mode.value,
            "duration_ms": req.duration_ms,
            "disturbance_mode": req.disturbance_mode,
            "disturbance_count": req.disturbance_count,
            "dry_run": req.dry_run,
            "note": req.note,
        }
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)

    # ---- CSV 导入导出 ----
    def export_csv(self, reqs: list[FaultRequest], path: str, *, manual=False) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=_FIELDS+(["manual_order","parallel_group"] if manual else []))
            writer.writeheader()
            for i,req in enumerate(reqs,1):
                row=self._to_row(req)
                if manual:
                    row["manual_order"]=i
                    row["parallel_group"]=req.parallel_group
                writer.writerow(row)

    def import_csv(self, path: str) -> list[FaultRequest]:
        reqs: list[FaultRequest] = []
        with open(path, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if not row or not any((v or "").strip() for v in row.values()):
                    continue
                reqs.append(self._from_row(row))
        return reqs

    # ---- Excel 导入导出（可选依赖 openpyxl）----
    def export_excel(self, reqs: list[FaultRequest], path: str, *, manual=False) -> None:
        try:
            from openpyxl import Workbook
        except ImportError as exc:
            raise ValueError("未安装 openpyxl，无法导出 Excel") from exc
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        ws = wb.active
        ws.title = "故障用例"
        ws.append(_FIELDS+(["manual_order","parallel_group"] if manual else []))
        for i,req in enumerate(reqs,1):
            ws.append([self._to_row(req)[k] for k in _FIELDS]+([i,req.parallel_group] if manual else []))
        wb.save(path)

    def import_excel(self, path: str) -> list[FaultRequest]:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise ValueError("未安装 openpyxl，无法导入 Excel") from exc
        wb = load_workbook(path, read_only=True)
        ws = wb.active
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if not header:
            return []
        reqs: list[FaultRequest] = []
        for values in rows:
            if not values or not any(v not in (None, "") for v in values):
                continue
            row = dict(zip(header, values))
            reqs.append(self._from_row(row))
        return reqs

    def read_manual_queue(self,rows):
        if not rows or "manual_order" not in rows[0]:
            return None
        header=rows[0]
        if not set(_FIELDS).issubset(header):
            raise ValueError("队列文件缺少导出字段")
        numbered={}
        for i,values in enumerate(rows[1:],2):
            if not any(v not in ("",None) for v in values):
                continue
            row=dict(zip(header,values))
            try:
                number=int(str(row.get("manual_order")))
                if number<1 or number in numbered:
                    raise ValueError("顺序必须为不重复的正整数")
                if str(row.get("dry_run")).strip().lower() not in {"false","0","否","no"}:
                    raise ValueError("预演行或未明确执行模式")
                if row.get("start_ms") not in (None,""):
                    row["start_ms"]=int(str(row["start_ms"]).strip())
                numbered[number]=self._from_row(row)
            except (TypeError,ValueError) as exc:
                raise ValueError(f"队列第 {i} 行无效：{exc}") from exc
        if not numbered:
            raise ValueError("导入的队列为空")
        return [numbered[k] for k in sorted(numbered)]

    # ---- 行转换 ----
    @staticmethod
    def _to_row(req: FaultRequest) -> dict:
        return {
            "name": req.note or "未命名用例",
            "start_ms": req.start_ms if req.start_ms is not None else "",
            "fault_type": req.fault_type.value,
            "bus": req.bus,
            "message_name": req.message_name or "",
            "signal_name": req.signal_name or "",
            "value": req.value or "",
            "value_kind": req.value_kind.value,
            "trigger_mode": req.trigger_mode.value,
            "duration_ms": req.duration_ms or "",
            "disturbance_mode": req.disturbance_mode,
            "disturbance_count": req.disturbance_count,
            "dry_run": req.dry_run,
            "note": req.note or "",
        }

    @staticmethod
    def _from_row(row: dict) -> FaultRequest:
        def _int(value, default=None):
            try:
                return int(value)
            except (TypeError, ValueError):
                return default

        duration = _int(row.get("duration_ms"))
        return FaultRequest(
            fault_type=FaultType(row.get("fault_type") or "signal_override"),
            bus=row.get("bus") or "CAN1",
            message_name=row.get("message_name") or None,
            signal_name=row.get("signal_name") or None,
            value=None if row.get("value") in (None, "") else str(row["value"]),
            value_kind=ValueKind(row.get("value_kind") or "physical"),
            trigger_mode=TriggerMode(row.get("trigger_mode") or "immediate"),
            duration_ms=duration,
            start_ms=_int(row.get("start_ms")),
            parallel_group=str(row.get("parallel_group") or ""),
            disturbance_mode=_int(row.get("disturbance_mode"), 0),
            disturbance_count=_int(row.get("disturbance_count"), -1),
            dry_run=str(row.get("dry_run")).strip().casefold() in {"true", "1", "yes", "是"},
            note=row.get("note") or row.get("name") or "",
        )

    def load(self, path: str) -> FaultRequest:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        version = data.get("schema_version")
        if version is not None and version != SCHEMA_VERSION:
            raise ValueError(
                f"用例 schema_version 不兼容：{version}（期望 {SCHEMA_VERSION}）"
            )

        value = data.get("value")
        return FaultRequest(
            fault_type=FaultType(data.get("fault_type", "signal_override")),
            bus=data.get("bus", "CAN1"),
            message_name=data.get("message_name"),
            signal_name=data.get("signal_name"),
            value=str(value) if value is not None else None,
            value_kind=ValueKind(data.get("value_kind", "physical")),
            trigger_mode=TriggerMode(data.get("trigger_mode", "immediate")),
            duration_ms=data.get("duration_ms"),
            disturbance_mode=data.get("disturbance_mode", 0),
            disturbance_count=data.get("disturbance_count", -1),
            dry_run=bool(data.get("dry_run", False)),
            note=data.get("note") or data.get("name") or "",
        )