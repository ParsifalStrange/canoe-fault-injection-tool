"""Session copies and new workbooks. Source files and parsed rows stay read-only."""
from dataclasses import replace
from io import BytesIO
from pathlib import Path
import re

from .case_plan import Step, normalize_steps
from .manual_queue import manual_steps
from .case_manager import CaseManager, _FIELDS


def copy_steps(steps):
    return [Step(replace(s.req,fault_id=""),s.start_ms,s.duration_ms,s.source,s.label) for s in steps]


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
