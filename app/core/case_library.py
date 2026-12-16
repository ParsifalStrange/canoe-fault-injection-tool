"""A session catalogue of isolated case data. Loading a file never submits a command."""
from dataclasses import dataclass
from pathlib import Path
from .case_plan import clean, column, key, read_file
from .case_manager import CaseManager


@dataclass
class Entry:
    path: Path
    sheet: str
    case_id: str
    title: str
    rows: list

    @property
    def identity(self):
        return self.path,self.sheet,self.case_id

    @property
    def label(self):
        return " / ".join(x for x in (self.path.name,self.sheet,self.case_id) if x)


def split_sheet(path,sheet,rows):
    if not any(any(clean(x) for x in r) for r in rows):
        return []
    data=[r for r in rows if any(clean(x) for x in r)]
    if len(data)<2:
        raise ValueError("没有可导入的数据行")
    first=next((i for i,r in enumerate(data[:20]) if any(
        column(x)[0] in ("var","val","text","step","case","duration","start") for x in r)),0)
    header=list(data[first])
    names={"title","标题","用例标题","用例名称","测试用例名称","casename","testcasename"}
    title_i=next((i for i,x in enumerate(header) if key(x) in names),None)
    ids=[i for i,x in enumerate(header) if column(x)[0]=="case"]
    id_i=next((i for i in ids if i!=title_i),ids[0] if ids else None)
    if title_i is not None and id_i!=title_i:
        header[title_i]="Title"
    if "manual_order" in header:
        id_i=None
    case_id=""
    groups={}
    for r in data[first+1:]:
        if id_i is not None and id_i<len(r) and clean(r[id_i]):
            case_id=clean(r[id_i])
        title=clean(r[title_i]) if title_i is not None and title_i<len(r) and title_i!=id_i else ""
        entry=groups.setdefault(case_id,Entry(path,sheet,case_id,title,[header]))
        if not entry.title:
            entry.title=title
        entry.rows.append(r)
    if not groups:
        raise ValueError("表头下方没有输入行")
    return list(groups.values())


class CaseLibrary:
    def __init__(self):
        self.entries={}

    def add(self,paths):
        imported=[]
        errors=[]
        for name in dict.fromkeys(paths):
            path=Path(name).resolve()
            entries=[]
            try:
                if path.suffix.lower()==".xlsx":
                    import openpyxl
                    wb=openpyxl.load_workbook(path,read_only=True,data_only=True)
                    try:
                        for sheet in wb:
                            if sheet.sheet_state!="visible":
                                continue
                            try:
                                entries.extend(split_sheet(path,sheet.title,list(sheet.values)))
                            except Exception as exc:
                                errors.append(f"{path.name} / {sheet.title}：{exc}")
                    finally:
                        wb.close()
                elif path.suffix.lower() in (".yaml",".yml"):
                    req=CaseManager().load(str(path))
                    row=CaseManager._to_row(req)
                    row["manual_order"]=1
                    entries=[Entry(path,"","",req.note,[list(row),list(row.values())])]
                else:
                    entries=split_sheet(path,"",read_file(path))
                if not entries:
                    raise ValueError("没有可用的用例")
            except Exception as exc:
                errors.append(f"{path.name}：{exc}")
                continue
            # A re-import replaces prior entries from this path without disturbing other files.
            self.entries={k:v for k,v in self.entries.items() if k[0]!=path}
            for entry in entries:
                self.entries[entry.identity]=entry
            imported.extend(entries)
        return imported,errors
