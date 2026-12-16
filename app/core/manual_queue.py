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
    seen=set()
    current=None
    targets=set()
    anchors={}
    for r in requests:
        if r.start_ms is not None:
            if not 0<=r.start_ms<=2147483647:
                raise ValueError("开始时间必须为 0 至 2147483647 毫秒")
            if r.parallel_group:
                anchors[r.parallel_group]=max(anchors.get(r.parallel_group,0),r.start_ms)
    for i,original in enumerate(requests,1):
        try:
            if original.dry_run:
                raise ValueError("仅预演状态下无法加入执行队列，请取消预演或使用单条预演")
            req=replace(original, fault_id="")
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
            group=req.parallel_group
            if not group or group!=current:
                if group and group in seen:
                    raise ValueError("同组信号必须相邻，请整体移动")
                if group:
                    seen.add(group)
                current=group
                start=max(elapsed,anchors.get(group,req.start_ms or 0))
                if start>2147483647:
                    raise ValueError("累计开始时间超过 2147483647 毫秒")
                targets.clear()
            if group and req.fault_type!=FaultType.SIGNAL_OVERRIDE:
                raise ValueError("同步组只支持 CAN 信号")
            step=Step(req,start,duration,f"手动队列第 {i} 项","同步" if group else "手动")
            if step.target in targets:
                raise ValueError("同步组中同一信号只能有一个值，请使用更新选中")
            targets.add(step.target)
            steps.append(step)
            elapsed=max(elapsed,start+(duration or 0))
        except ValueError as exc:
            raise ValueError(f"第 {i} 项：{exc}") from exc
    return steps


def queue_start(requests,index,ms,dbc):
    """A manual start is an earliest time. Groups always wait for preceding timers."""
    rows=list(requests)
    a,b=group_range(rows,index)
    if ms is not None and a:
        previous=manual_steps(rows[:a],dbc)
        earliest=max(s.end_ms if s.end_ms is not None else s.start_ms for s in previous)
        if ms<earliest:
            raise ValueError(f"前一项预计在 {earliest} ms 完成。请先缩短时长、改变顺序或选择与上项同步")
    for i in range(a,b):
        rows[i]=replace(rows[i],start_ms=ms)
    return rows


def reorder_requests(requests,old,new):
    """Move whole manual groups, leaving explicit start constraints in their time slots."""
    blocks=[]
    i=0
    while i<len(requests):
        a,b=group_range(requests,i)
        if a<=old<b:
            src,offset=len(blocks),old-a
        if a<=new<b:
            dst=len(blocks)
        blocks.append(requests[a:b])
        i=b
    if src==dst:
        return list(requests),old
    anchors=[max((r.start_ms for r in block if r.start_ms is not None),default=None) for block in blocks]
    blocks.insert(dst,blocks.pop(src))
    rows=[]
    for j,(block,anchor) in enumerate(zip(blocks,anchors)):
        if j==dst:
            focus=len(rows)+offset
        rows.extend(replace(r,start_ms=anchor) for r in block)
    return rows,focus


def group_range(rows, index):
    group=rows[index].parallel_group
    a,b=index,index+1
    if group:
        while a and rows[a-1].parallel_group==group:
            a-=1
        while b<len(rows) and rows[b].parallel_group==group:
            b+=1
    return a,b


class ManualTimeline(Timeline):
    """Each simultaneous group holds from confirmation until its longest timer.
    Untimed members stay active. Adjacent assignments reuse the original baseline.
    """
    def __init__(self,steps):
        super().__init__(steps)
        self.mode="手动队列"
        self.index=0
        self.timers={}

    def wait(self):
        if self.cancel.is_set() or self.origin is None:
            return 0
        if any(s.req.protection_request and s.req.disturbance_count > 0 and s.detail=='TxBench' for s in self.live.values()):
            return .06
        if self.timers:
            return min(.25,max(0,min(self.timers.values())-time.monotonic()))
        if self.index<len(self.steps):
            return min(.25,max(0,self.origin+self.steps[self.index].start_ms/1000-time.monotonic()))
        return .25

    def advance(self,service):
        if self.origin is None:
            self.origin=time.monotonic()
        try:
            if self.cancel.is_set():
                self.finish(service,cancelled=True)
                return
            self._check_live(service,not self.timers or self.wait()>.2)
            now=time.monotonic()
            due=[self.live[k] for k,t in self.timers.items() if t<=now]
            for step in due:
                del self.timers[step.target]
            waiting=(self.index<len(self.steps) and now<self.origin+self.steps[self.index].start_ms/1000)
            counted = any(s.fid in getattr(service,'_lab_jobs',{}) and s.req.disturbance_count > 0 and s not in due for s in self.live.values())
            if self.timers or waiting or counted:
                if due:
                    self.release(service,due)
                    service._emit()
                return
            end=self.index
            if end<len(self.steps):
                key=self.steps[end].req.parallel_group
                end+=1
                while key and end<len(self.steps) and self.steps[end].req.parallel_group==key:
                    end+=1
            starts=self.steps[self.index:end]
            replacing={s.target for s in starts if s.req.fault_type==FaultType.SIGNAL_OVERRIDE}
            releases=[s for s in due if s.target not in replacing]
            for s in starts:
                prev=self.live.get(s.target)
                if prev and s.target not in replacing and prev not in releases:
                    releases.append(prev)
            if releases:
                self.release(service,releases)
            if not starts:
                if not self.live:
                    self.finish(service)
                elif due:
                    service._emit()
                return
            for s in starts:
                s.status="写入中"
            service._emit()
            instant=self.elapsed()
            for group in service._plan_groups(starts):
                if self.cancel.is_set():
                    self.finish(service,cancelled=True)
                    return
                for s in group:
                    s.actual_ms=instant
                ids=service._apply_steps(group)
                for s,fid in zip(group,ids,strict=True):
                    previous=self.live.get(s.target)
                    if previous:
                        previous.status="已完成"
                    s.fid=fid
                    if fid in getattr(service,'_lab_jobs',{}):
                        s.detail='TxBench'
                    s.confirmed_ms=self.elapsed()
                    self.live[s.target]=s
                    s.status="执行中" if s.duration_ms else "保持中"
                    service._log(f"[{self.run_id}] {s.source} +{instant} ms {s.req.bus} "
                                 f"{s.req.message_name}.{s.req.signal_name or s.req.fault_type.value}"
                                 f"={s.req.value}，时长 {s.duration_ms or '保持'}，"
                                 f"+{s.confirmed_ms} ms {'TxBench 已提交' if s.detail=='TxBench' else s.req.receipt_label}，ID={fid}")
            origin=time.monotonic()
            self.timers={s.target:origin+s.duration_ms/1000 for s in starts if s.duration_ms}
            self.index=end
            self.misses=0
            if self.cancel.is_set():
                self.finish(service,cancelled=True)
            else:
                service._emit()
        except Exception as exc:
            self.finish(service,error=f"第 {min(self.index+1,len(self.steps))} 项：{exc}")
