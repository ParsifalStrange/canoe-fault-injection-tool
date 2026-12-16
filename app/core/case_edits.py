"""Session copies and new workbooks. Source files and parsed rows stay read-only."""
from dataclasses import replace
from io import BytesIO
from itertools import groupby
from pathlib import Path
import re

from .case_plan import Step, normalize_steps, millis, parse_signal_value
from .models import TriggerMode, FaultType
from .validators import ensure_required
from .manual_queue import manual_steps
from .case_manager import CaseManager, _FIELDS


def copy_steps(steps):
    return [Step(replace(s.req,fault_id=""),s.start_ms,s.duration_ms,s.source,s.label) for s in steps]


def duration_input(text):
    """Table values display seconds. A time without a unit also means seconds."""
    if text.strip() in ("至下次更新","保持"):
        return None
    return millis(text) or None


def timed_request(req,ms):
    return replace(req, duration_ms=ms,
                   trigger_mode=TriggerMode.TIMED if ms else TriggerMode.MANUAL)


def start_input(text):
    ms=millis(text)
    if ms is None:
        raise ValueError("计划开始必须是非负时间，例如 0、2.5s 或 500ms")
    return ms


def value_request(req,text,dbc):
    value=text.strip()
    if req.fault_type==FaultType.SIGNAL_OVERRIDE:
        sig=dbc.get_signal(req.message_name,req.signal_name) if dbc else None
        if sig is None:
            raise ValueError("当前 DBC 未找到所选信号")
        value=parse_signal_value(sig,req.signal_name,value,req.value_kind)
    elif req.fault_type==FaultType.MESSAGE_DROP:
        raise ValueError("暂停发送没有输入值")
    result=replace(req,value=value,fault_id="")
    ensure_required(result)
    return result


def _set_length(row,ms):
    row.duration_ms=ms
    row.req=timed_request(row.req,ms)


def _shift_following(steps,rows,index):
    edited=rows[index]
    prior=steps[index]
    shifted=edited
    for old,row in zip(steps[index+1:],rows[index+1:]):
        if row.target!=edited.target:
            continue
        if shifted.end_ms is None:
            raise ValueError(f"该信号在 {old.start_ms} ms 还有赋值。需要保持到结束时，请先移除后续同信号步骤")
        if prior.end_ms!=old.start_ms and shifted.end_ms<=old.start_ms:
            break
        if shifted.end_ms>2147483647:
            raise ValueError("修改后后续开始时间超过 2147483647 毫秒")
        row.start_ms=shifted.end_ms
        prior,shifted=old,row
    rows.sort(key=lambda s:s.start_ms)
    return rows,rows.index(edited)


def reschedule(steps,index,start,request=None):
    """Change a boundary on one signal. Only linked or overlapping intervals move."""
    if not 0<=start<=2147483647:
        raise ValueError("计划开始超出可用范围")
    rows=copy_steps(steps)
    item=rows[index]
    for prev in reversed(rows[:index]):
        if prev.target!=item.target:
            continue
        if start<=prev.start_ms:
            raise ValueError("开始时间须晚于同一信号的上一段。要换序，请上下拖动行")
        if prev.end_ms is None or prev.end_ms==item.start_ms or prev.end_ms>start:
            _set_length(prev,start-prev.start_ms)
        break
    item.start_ms=start
    if request is not None:
        item.req=request
        item.duration_ms=request.duration_ms if request.trigger_mode==TriggerMode.TIMED else None
    return _shift_following(steps,rows,index)


def calculate_starts(steps):
    """Explicitly compact all gaps, keeping simultaneous steps together."""
    rows=copy_steps(steps)
    groups=[list(g) for _,g in groupby(rows,key=lambda r:r.start_ms)]
    cursor=0
    for i,group in enumerate(groups):
        if cursor>2147483647:
            raise ValueError("自动计算的开始时间超过 2147483647 毫秒")
        span=max((s.duration_ms or 0 for s in group),default=0)
        if not span and i+1<len(groups):
            # Indefinite holds have no natural length. Keep the original interval.
            span=groups[i+1][0].start_ms-group[0].start_ms
        for s in group:
            s.start_ms=cursor
        cursor+=span
    return rows


def move_group(steps,old,new):
    """Reorder whole simultaneous sets. The gap to the next set travels with its set."""
    rows=copy_steps(steps)
    picked=rows[old]
    groups=[list(g) for _,g in groupby(rows,key=lambda r:r.start_ms)]
    positions={g[0].start_ms:i for i,g in enumerate(groups)}
    a,b=positions[picked.start_ms],positions[rows[new].start_ms]
    if a==b:
        return rows,old
    origin=rows[0].start_ms
    spans=[y[0].start_ms-x[0].start_ms for x,y in zip(groups,groups[1:])]
    spans.append(max((r.duration_ms or 0 for r in groups[-1]),default=0))
    # A terminal hold has no length. Exchange its open end with the incoming
    # last group for matching targets, without creating an artificial delay.
    if not spans[-1] and max(a,b)==len(groups)-1:
        incoming=a if b==len(groups)-1 else len(groups)-2
        span=spans[incoming]
        held={r.target for r in groups[-1]}
        for row in groups[incoming]:
            if row.target in held:
                _set_length(row,None)
        spans[-1]=span
    groups.insert(b,groups.pop(a))
    spans.insert(b,spans.pop(a))
    ordered=[]
    for group,span in zip(groups,spans):
        if origin>2147483647:
            raise ValueError("调整后开始时间超过 2147483647 毫秒")
        for row in group:
            row.start_ms=origin
            ordered.append(row)
        origin+=span
    normalize_steps(ordered)
    return ordered,ordered.index(picked)


def align_signal(steps,old,new):
    """Shift-drag changes one assignment, retaining all other timestamps."""
    rows=copy_steps(steps)
    picked=rows[old]
    when=rows[new].start_ms
    existing=next((s for s in rows if s.start_ms==when and s.target==picked.target),None)
    if existing is not None:
        if existing is not picked:
            picked.req,existing.req=(timed_request(existing.req,picked.duration_ms),
                                     timed_request(picked.req,existing.duration_ms))
            picked.source,existing.source=existing.source,picked.source
            picked.label,existing.label=existing.label,picked.label
        return rows,rows.index(existing)
    picked.start_ms=when
    normalize_steps(rows)
    return rows,rows.index(picked)


def retime(steps,index,ms):
    """Resize one interval. Keep adjacent updates on the same signal contiguous."""
    if ms is not None and not 1<=ms<=2147483647:
        raise ValueError("时长必须为 1 至 2147483647 毫秒，或填写到结束")
    rows=copy_steps(steps)
    _set_length(rows[index],ms)
    return _shift_following(steps,rows,index)


def change_steps(steps,dbc,index,request=None,start=0):
    """Return a complete validated replacement and focus row, or leave everything untouched."""
    rows=copy_steps(steps)
    if index is not None and not 0<=index<len(rows):
        raise ValueError("请先选中一条用例步骤")
    if request is None:
        if index is None or len(rows)<=1:
            raise ValueError("用例至少保留一项，请用更新选中替换最后一项")
        del rows[index]
        return rows,min(index,len(rows)-1)
    if not 0<=start<=2147483647:
        raise ValueError("开始时间须为非负整数毫秒")
    case_id=rows[0].req.related_case_id
    req=replace(request,related_case_id=case_id,parallel_group="")
    item=manual_steps([req],dbc)[0]
    item.start_ms=start
    item.source="编辑副本"
    item.label=item.req.signal_name or item.req.fault_type.value
    if index is not None and item.target==rows[index].target and item.start_ms!=rows[index].start_ms:
        return reschedule(steps,index,start,req)
    if (index is not None and item.target==rows[index].target and item.start_ms==rows[index].start_ms
            and item.duration_ms!=rows[index].duration_ms):
        rows,focus=retime(steps,index,item.duration_ms)
        rows[focus]=item
        return rows,focus
    if index is None:
        rows.append(item)
    else:
        rows[index]=item
    normalize_steps(rows)
    return rows,rows.index(item)


def sheet_data(entry,steps,manual):
    case=entry.case_id or entry.sheet or entry.path.stem
    if manual:
        yield ["用例编号","标题",*_FIELDS,"manual_order","parallel_group"]
        for i,s in enumerate(steps,1):
            row=CaseManager._to_row(s.req)
            yield [case,entry.title,*(row[k] for k in _FIELDS),i,s.req.parallel_group]
        return
    yield ["用例编号","标题","步骤号","开始时间(ms)","持续时间(ms)","总线","报文名","信号名","输入值",
           "值类型","故障类型","disturbance_mode","disturbance_count","备注","来源"]
    for i,s in enumerate(steps,1):
        r=s.req
        yield [case,entry.title,i,s.start_ms,s.duration_ms or "到结束",r.bus,r.message_name,r.signal_name,
               r.value,r.value_kind.value,r.fault_type.value,r.disturbance_mode,r.disturbance_count,
               r.note,entry.label]


def export_batch(filename,prepared):
    """One sheet per case, including duplicate IDs from different sources."""
    import openpyxl
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    path=Path(filename)
    if path.suffix.lower()!=".xlsx" or not prepared:
        raise ValueError("请选择用例并指定新的 .xlsx 文件")
    if path.exists():
        raise FileExistsError("文件已存在，请更换文件名。原文件不会被覆盖")
    book=openpyxl.Workbook()
    book.remove(book.active)
    for number,(entry,steps,manual) in enumerate(prepared,1):
        name=re.sub(r"[\\/*?:\[\]\x00-\x1f]","_",entry.case_id or entry.sheet or entry.path.stem)
        ws=book.create_sheet(f"{number:02d} {name}"[:31].rstrip("' "))
        ws.freeze_panes="D2"
        ws.sheet_view.showGridLines=False
        ws.sheet_properties.pageSetUpPr.fitToPage=True
        ws.sheet_properties.tabColor="0B8376" if number%2 else "285588"
        widths=[]
        for n,row in enumerate(sheet_data(entry,steps,manual),1):
            ws.append(row)
            if n==1:
                widths=[12]*len(row)
                ws.row_dimensions[1].height=25
            for i,value in enumerate(row,1):
                cell=ws.cell(n,i)
                if isinstance(value,str):
                    cell.data_type="s"
                if n==1:
                    cell.fill=PatternFill("solid",fgColor="173B60")
                    cell.font=Font(name="Microsoft YaHei",color="FFFFFF",bold=True,size=10)
                    cell.alignment=Alignment(vertical="center")
                elif n%2==0:
                    cell.fill=PatternFill("solid",fgColor="EAF4FA")
                widths[i-1]=min(48,max(widths[i-1],3+sum(2 if ord(c)>127 else 1 for c in str(value or ""))))
        for i,width in enumerate(widths,1):
            ws.column_dimensions[get_column_letter(i)].width=width
        ws.auto_filter.ref=ws.dimensions
    data=BytesIO()
    book.save(data)
    with path.open("xb") as out:
        out.write(data.getbuffer())
