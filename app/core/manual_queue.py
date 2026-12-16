"""Manual snapshots run in the user's order, always on the existing STA worker."""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal, InvalidOperation
import time

from .case_plan import Step
from .models import FaultType, TriggerMode, ValueKind
from .timeline import Timeline
from .validators import ensure_required, check_signal_value


def manual_steps(requests, dbc):
    """Compile a preview without reading or writing CANoe."""
    elapsed=0
    steps=[]
    for i,original in enumerate(requests,1):
        try:
            if original.dry_run:
                raise ValueError("仅预演状态下无法加入执行队列，请取消预演或使用单条预演")
            req=replace(original, fault_id="", start_ms=None)
            ensure_required(req)
            duration=req.duration_ms if req.trigger_mode==TriggerMode.TIMED else None
            if duration is not None and not 1<=duration<=2147483647:
                raise ValueError("定时时长须为 1 至 2147483647 毫秒")
            if not dbc:
                raise ValueError("请先加载 DBC")
            if req.fault_type==FaultType.SIGNAL_OVERRIDE:
                sig=dbc.get_signal(req.message_name,req.signal_name)
                if sig is None:
                    raise ValueError(f"当前 DBC 中找不到 {req.message_name}.{req.signal_name}")
                try:
                    number=Decimal(str(req.value))
                except InvalidOperation:
                    raise ValueError("请填写数值") from None
                if not number.is_finite() or (req.value_kind==ValueKind.RAW and number!=number.to_integral_value()):
                    raise ValueError("数值无效，原始值须为整数")
                check_signal_value(dbc,req.message_name,req.signal_name,req.value,req.value_kind)
            elif not any(m["message_name"]==req.message_name for m in dbc.build_tree()):
                raise ValueError(f"当前 DBC 中找不到报文 {req.message_name}")
            steps.append(Step(req,elapsed,duration,f"手动队列第 {i} 项","手动"))
            elapsed+=duration or 0
        except ValueError as exc:
            raise ValueError(f"第 {i} 项：{exc}") from exc
    return steps


class ManualTimeline(Timeline):
    """An untimed item stays active while the next one starts immediately.
    A timed item holds for its full duration from confirmation. The next
    consecutive value of the same signal takes over without a reset.
    """
    def __init__(self,steps):
        super().__init__(steps)
        self.mode="手动队列"
        self.index=0
        self.deadline=None
        self.timed=None

    def wait(self):
        if self.cancel.is_set() or self.origin is None:
            return 0
        if self.deadline is not None:
            return min(.25,max(0,self.deadline-time.monotonic()))
        return 0 if self.index<len(self.steps) else .25

    def advance(self,service):
        if self.origin is None:
            self.origin=time.monotonic()
        try:
            if self.cancel.is_set():
                self.finish(service,cancelled=True)
                return
            self._check_live(service, self.deadline is None or self.deadline-time.monotonic()>.2)
            if self.deadline is not None and time.monotonic()<self.deadline:
                return
            step=self.steps[self.index] if self.index<len(self.steps) else None
            ended_timed=self.timed is not None
            if self.timed is not None:
                if (step is None or step.target!=self.timed.target or
                        step.req.fault_type!=FaultType.SIGNAL_OVERRIDE):
                    self.release(service,[self.timed])
                self.timed=None
                self.deadline=None
            if step is None:
                if not self.live:
                    self.finish(service)
                elif ended_timed:
                    service._emit()
                return
            previous=self.live.get(step.target)
            if previous and step.req.fault_type!=FaultType.SIGNAL_OVERRIDE:
                self.release(service,[previous])
            if self.cancel.is_set():
                self.finish(service,cancelled=True)
                return
            step.status="写入中"
            service._emit()
            step.actual_ms=self.elapsed()
            service._log(f"[{self.run_id}] 第 {self.index+1} 项 +{step.actual_ms} ms "
                         f"{step.req.bus} {step.req.message_name}.{step.req.signal_name or step.req.fault_type.value}"
                         f"={step.req.value}，时长 {step.duration_ms or '保持'}")
            fid,=service._apply_steps([step])
            step.fid=fid
            step.confirmed_ms=self.elapsed()
            if previous:
                previous.status="已完成"
            self.live[step.target]=step
            self.index+=1
            self.misses=0
            if step.duration_ms:
                self.timed=step
                self.deadline=time.monotonic()+step.duration_ms/1000
                step.status="执行中"
            else:
                step.status="保持中"
            service._log(f"[{self.run_id}] 第 {self.index} 项 +{step.confirmed_ms} ms 已确认，ID={fid}")
            if self.cancel.is_set():
                self.finish(service,cancelled=True)
            else:
                service._emit()
        except Exception as exc:
            self.finish(service,error=f"第 {min(self.index+1,len(self.steps))} 项：{exc}")
