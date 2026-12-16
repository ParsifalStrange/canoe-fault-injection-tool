"""Read tabular or text cases into DBC-bound timed input records. No CANoe side effects."""
from __future__ import annotations

import csv
import io
import math
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import FaultRequest, FaultType, ValueKind


def clean(value):
    return "" if value is None else unicodedata.normalize("NFKC", str(value)).strip()


def key(value):
    return re.sub(r"[\s_()\[\]（）:/.-]+", "", clean(value).casefold())


_FIELDS = {
    "case": "caseid testcaseid caseno 用例编号 测试用例编号 用例id 用例号 用例名称 测试用例名称",
    "step": "step stepid stepno 步骤序号 步骤号 序号 步骤编号",
    "bus": "bus busname channel 总线 总线名 通道 总线通道",
    "msg": "messagename message msg msgname frame 报文 报文名 报文名称 报文id messageid frameid",
    "var": "variable variablename signal signalname var 变量 变量名 变量名称 输入变量 测试变量 信号 信号名 信号名称 输入信号 注入信号",
    "val": "value targetvalue injectvalue inputvalue faultvalue setvalue signalvalue 设定值 设置值 输入值 目标值 数值 值 故障值 注入值 信号值 变量值",
    "duration": "duration holdtime hold 持续时间 保持时间 时长 持续 持续时长 保持时长 注入时长",
    "start": "time t start starttime offset timestamp 时间 开始 开始时间 起始时间 开始时刻 时间点 相对时间 注入时间",
    "text": "input inputs description steps 测试步骤 步骤 操作步骤 步骤描述 输入 输入条件 测试输入 用例描述 测试描述 操作描述",
    "kind": "valuekind 值类型 数值类型",
    "type": "faulttype 故障类型",
    "dry": "dryrun 试运行",
    "mode": "triggermode 触发方式",
    "distmode": "disturbancemode",
    "distcount": "disturbancecount",
    "note": "note notes name title action source limitms unit comment verdict requirement requirementid result 标题 说明 备注 操作 测试目的 单位 用例标题 来源 测试项 前置条件 测试结果 需求编号 通过条件",
}
_FIELDS = {v: k for k, words in _FIELDS.items() for v in words.split()}
_ALIASES = [set(group.split()) for group in (
    "速度 时速 车速 车辆速度 车辆时速 speed velocity vspeed vehspeed vehiclespeed vehiclespd vehspd carspeed",
    "点火 点火状态 点火开关 ignition igintion ignitionstatus ignitionstart ignstatus ign",
    "车窗位置 车窗状态 windowposition windowstate",
    "车窗请求 windowrequest windowrq",
    "锁状态 门锁状态 lockstate", "锁请求 门锁请求 lockrequest lockrq",
)]
_END = {"到结束", "至结束", "至用例结束", "直到结束", "直到用例结束", "持续到结束", "保持到结束", "用例结束", "结束", "永久", "手动", "hold", "end", "untilend", "manual", "无限"}
_UNITS = {"ms":1, "毫秒":1, "s":1000, "sec":1000, "秒":1000, "min":60000, "分钟":60000, "分":60000}


def column(title):
    k = key(title)
    if k.startswith(("expected", "actual", "预期", "期望", "判定", "实测")):
        return "note", None
    for suffix, factor in _UNITS.items():
        if k.endswith(suffix) and _FIELDS.get(k[:-len(suffix)]) in ("start", "duration"):
            return _FIELDS[k[:-len(suffix)]], factor
    if k in _FIELDS:
        return _FIELDS[k], 1000
    return "signal", None


def millis(text, unit=1000):
    s = clean(text).casefold().replace(" ", "")
    if s and not s.startswith("-") and key(s) in _END:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|sec|min|秒|毫秒|分钟|分)?", s)
    if not m:
        raise ValueError(f"无法识别时间「{text}」，请用 10秒、500ms 或 到结束")
    n = Decimal(m[1]) * _UNITS.get(m[2], unit)
    if n != int(n) or n > 2147483647:
        raise ValueError(f"时间必须为整数毫秒且不大于 2147483647 ms：{text}")
    return int(n)


def read_file(path, choose=None):
    p = Path(path)
    if p.suffix.casefold() == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        try:
            names = [s.title for s in wb if s.sheet_state == "visible"]
            sheet = wb[select("选择工作表", names, choose)]
            return [list(r) for r in sheet.iter_rows(values_only=True)]
        finally:
            wb.close()
    try:
        text = p.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = p.read_text(encoding="gb18030")
    if p.suffix.casefold() == ".txt":
        return [["测试步骤"], [text]]
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
    except csv.Error:
        dialect = "excel"
    return list(csv.reader(io.StringIO(text), dialect))


def select(label, options, choose):
    if not options:
        raise ValueError(f"{label}：没有可选项")
    if len(options) == 1:
        return options[0]
    if not choose:
        raise ValueError(f"{label}：有多个候选项，请指定 " + "、".join(options[:6]))
    picked = choose(label, options)
    if picked not in options:
        raise ValueError("已取消导入")
    return picked


@dataclass
class Step:
    req: FaultRequest
    start_ms: int
    duration_ms: int | None
    source: str
    label: str = ""
    status: str = "待执行"
    actual_ms: int | None = None
    fid: str = ""
    detail: str = ""
    confirmed_ms: int | None = None

    @property
    def target(self):
        return self.req.bus.casefold(), self.req.message_name, self.req.signal_name, self.req.fault_type

    @property
    def end_ms(self):
        return None if self.duration_ms is None else self.start_ms + self.duration_ms


class Resolver:
    def __init__(self, dbc, choose):
        self.dbc, self.choose, self.cache = dbc, choose, {}
        self.targets = []
        self.ids = {}
        self.comments = {}
        for msg in dbc.build_tree():
            bus, name = msg["bus"], msg["message_name"]
            self.ids[bus, name] = msg["message_id"]
            for entry in msg["signals"]:
                t = (bus, name, entry["name"])
                self.targets.append(t)
                self.comments[t] = key(getattr(dbc.get_signal(name, t[2]), "comment", ""))

    def find(self, var, bus="", msg="", peers=()):
        if not var.strip():
            raise ValueError("缺少变量名称")
        parts = re.split(r"::|[./\\]", re.sub(r"\s*[\[(](?:km/h|kph|%|°C|rpm)[\])]$", "", var, flags=re.I))
        if len(parts) > 3:
            raise ValueError(f"信号路径格式错误：{var}")
        if len(parts) == 3:
            if bus and key(bus) != key(parts[0]):
                raise ValueError(f"总线与路径冲突：{var}")
            bus = parts[0]
        if len(parts) >= 2:
            if msg and key(msg) != key(parts[-2]):
                raise ValueError(f"报文与路径冲突：{var}")
            msg = parts[-2]
        k = key(parts[-1])
        if not k:
            raise ValueError("变量名不能为空")
        cachekey = bus, msg, var
        if cachekey in self.cache:
            return self.cache[cachekey]
        scoped = [t for t in self.targets if (not bus or key(t[0]) == key(bus))
                  and (not msg or key(t[1]) == key(msg) or
                       msg.lower() in (str(self.ids[t[:2]]), hex(self.ids[t[:2]])))]
        options = [t for t in scoped if t[2] == parts[-1]]
        if not options:
            options = [t for t in scoped if key(t[2]) == k]
        if not options:
            aliases = next((g for g in _ALIASES if k in g), {k})
            options = [t for t in scoped if key(t[2]) in aliases or self.comments[t] in aliases]
        if not options and k in _ALIASES[0]:
            # Keep prefixed vehicle-speed names distinct from wheel/engine speeds.
            options = [t for t in scoped if re.search(
                r"(?:^|_)(?:veh(?:icle)?_?(?:speed|spd)|v_?speed)$",t[2],re.I)]
        if len(options) > 1 and peers:
            # A wide input row can uniquely identify a shared command frame.
            common = [t for t in options if peers <= {key(o[2]) for o in scoped if o[:2] == t[:2]}]
            if len(common) == 1:
                options = common
        if not options and (not self.choose or not scoped):
            raise ValueError(f"DBC 未匹配到 {bus} {msg} {var}，请核对信号、报文及总线")
        items = {".".join(t):t for t in (options or scoped)}
        if options:
            picked = select(f"「{var}」有同名信号，请指定目标", list(items), self.choose)
        else:
            picked = self.choose(f"「{var}」未匹配，请手动映射到 DBC 信号", ["（取消导入）", *items])
            if picked not in items:
                raise ValueError(f"已取消，未映射「{var}」")
        self.cache[cachekey] = items[picked]
        return items[picked]

    def value(self, target, text, kind):
        sig = self.dbc.get_signal(*target[1:])
        return parse_signal_value(sig,target[2],text,kind)


def parse_signal_value(sig,signal_name,text,kind):
    """Use the same value rules for imports and direct edits of a known DBC signal."""
    s = clean(text)
    if not s:
        raise ValueError(f"{signal_name} 缺少输入值")
    if sig.choices:
        for raw, name in sig.choices.items():
            if key(name) == key(s):
                return str(raw if kind == ValueKind.RAW else sig.raw_to_scaled(raw, decode_choices=False))
    s = {"零":"0","关":"0","关闭":"0","off":"0","false":"0","开":"1","开启":"1","true":"1"}.get(s.casefold(), s)
    if sig.unit and s.casefold().endswith(sig.unit.casefold()):
        s = s[:-len(sig.unit)].strip()
    elif key(signal_name) in _ALIASES[0] and not sig.unit:
        s = re.sub(r"\s*(?:km/h|kph|公里/小时|码)$", "", s, flags=re.I)
    try:
        n = Decimal(int(s, 16)) if s.lower().startswith("0x") else Decimal(s)
        if not n.is_finite() or not math.isfinite(float(n)) or (kind == ValueKind.RAW and int(n) != n):
            raise ValueError
    except (ValueError, OverflowError, InvalidOperation):
        raise ValueError(f"{signal_name} 的输入值或单位无效：{text}") from None
    return str(n)


# Parse every character of a constrained description. Do not skip unmatched instructions.
_CLAUSE = re.compile(
    r"(?:然后|接着|随后|最后|再|将|把|设置|设定|令|使|并|让|当|初始|先)*\s*"
    r"(?:(?P<var>[\w.:\u4e00-\u9fff]+?)\s*)??"
    r"(?:设置为|设为|等于|变为|降为|升为|调为|降到|升到|降至|升至|调整为|改为|为|=|:)\s*"
    r"(?P<value>[-+]?\d+(?:\.\d+)?|零|开启|关闭|开|关|on|off)"
    r"\s*(?P<unit>km/h|kph|公里/小时|码|rpm|%|°C)?"
    r"(?:[\s,、]*(?:并)?(?:持续续?|保持|维持|等待|延时|for|hold)?\s*"
    r"(?P<dur>until\s*end|end|直到用例结束|至用例结束|直到结束|到结束|至结束|结束|永久|\d+(?:\.\d+)?\s*(?:毫秒|秒|分钟|分|ms|sec|s|min)))?", re.I)


def clauses(text):
    s = clean(text)
    pos, last = 0, ""
    while pos < len(s):
        skip = re.match(r"[\s,。;、→]+|->", s[pos:])
        if skip:
            pos += skip.end()
            continue
        m = _CLAUSE.match(s,pos)
        if not m or not (m["var"] or last):
            raise ValueError(f"无法识别「{s[pos:pos+35]}」，请使用“信号=值，持续10秒”或分列填写")
        last = m["var"] or last
        yield last, m["value"] + (m["unit"] or ""), m["dur"] or ""
        pos = m.end()


def make_plan(rows, dbc, choose=None, default_ms=None):
    """Compile one selected case. Durations in named columns take priority over defaults."""
    lines = [(i,[clean(x) for x in r]) for i,r in enumerate(rows,1) if any(clean(x) for x in r)]
    if not lines:
        raise ValueError("文件为空")
    header_i = next((j for j,(_,r) in enumerate(lines[:20]) if any(
        column(c)[0] in ("var","val","text","step","case","duration","start") for c in r)),0)
    headers = lines[header_i][1]
    fields = [column(h) for h in headers]
    if not any(n in ("var","val","signal","text") for n,_ in fields):
        fields=[("text",u) if key(h) in {"操作","action","说明"} else (n,u)
                for h,(n,u) in zip(headers,fields)]
    if any(n=="var" for n,_ in fields):
        fields=[("val",u) if n=="text" and key(h) in {"输入","input","测试输入"} else (n,u)
                for h,(n,u) in zip(headers,fields)]
    names = [n for n,_ in fields]
    for n in set(names) - {"note","signal"}:
        if names.count(n)>1:
            raise ValueError(f"重复字段：{headers[names.index(n)]}")
    body = []
    cid = ""
    for i, cells in lines[header_i+1:]:
        if any(cells[len(headers):]):
            raise ValueError(f"第 {i} 行多出没有表头的输入，请检查分隔符")
        cells = cells + [""] * (len(headers)-len(cells))
        record = {name:v for (name,_),v in zip(fields,cells) if name not in ("note","signal")}
        cid = record.get("case") or cid
        body.append((cid,i,record,cells))
    if not body:
        raise ValueError("表头下方没有用例数据")
    case = select("选择要执行的用例编号",list(dict.fromkeys(b[0] for b in body)),choose)
    body = [b for b in body if b[0] == case]
    if "step" in names and all(b[2].get("step","").isdigit() for b in body):
        body.sort(key=lambda b:int(b[2]["step"]))
    resolver = Resolver(dbc, choose)
    groups = []
    units = dict(fields)
    for _,i,r,cells in body:
        try:
            if r.get("dry","").casefold() not in {"","0","false","no","否"}:
                raise ValueError("含 dry_run 预演标记，未转换为可执行故障")
            ft = FaultType(r.get("type") or "signal_override")
            start = millis(r["start"], units["start"]) if r.get("start") else None
            if r.get("start") and start is None:
                raise ValueError("开始时间必须是数字")
            duration = r.get("duration","")
            if r.get("mode","").casefold() == "manual" and "type" in names:
                duration = ""  # v1 always wrote an inactive duration field in manual mode
            wide = [(h,v) for h,v,(n,_) in zip(headers,cells,fields) if n=="signal" and v]
            if ft != FaultType.SIGNAL_OVERRIDE:
                if not r.get("msg") or (r.get("bus") or "CAN1",r["msg"]) not in resolver.ids:
                    raise ValueError("报文级故障必须指定当前 DBC 中存在的报文")
                req = FaultRequest(fault_type=ft,bus=r.get("bus") or "CAN1",message_name=r["msg"],
                        value=r.get("val"),disturbance_mode=int(r.get("distmode") or 0),
                        disturbance_count=int(r.get("distcount") or -1),related_case_id=case)
                groups.append((i,r.get("step"),start,duration,[(req,ft.value)]))
                continue
            kind = ValueKind({"物理值":"physical","原始值":"raw"}.get(r.get("kind"),r.get("kind") or "physical"))
            def resolve(var, value, peers=()):
                target = resolver.find(var,r.get("bus",""),r.get("msg",""),peers)
                val = resolver.value(target,value,kind)
                return FaultRequest(bus=target[0],message_name=target[1],signal_name=target[2],
                         value=val,value_kind=kind,related_case_id=case,note=f"{case} 第{i}行"),var
            if "var" in names or "val" in names:
                if wide:
                    raise ValueError("变量/值格式有未知列：" + "、".join(h for h,v in wide))
                inputs = [resolve(r.get("var",""),r.get("val",""))]
            elif wide:
                peers = {key(h) for h,v in wide}
                inputs = [resolve(h,v,peers) for h,v in wide]
            elif r.get("text"):
                bits = list(clauses(r["text"]))
                if not bits:
                    raise ValueError("没有找到变量赋值")
                for j,(var,val,dur) in enumerate(bits):
                    groups.append((i,None,start if not j else None,dur or duration, [resolve(var,val)]))
                continue
            else:
                raise ValueError("没有输入信号，请检查表头和数据")
            groups.append((i,r.get("step"),start,duration,inputs))
        except (ValueError, TypeError) as exc:
            raise ValueError(f"第 {i} 行：{exc}") from exc
    note_index=next((i for i,h in enumerate(headers) if key(h) in ("备注","note")),None)
    if note_index is not None:
        notes={i:cells[note_index] for _,i,_,cells in body}
        for i,_,_,_,inputs in groups:
            for req,_ in inputs:
                req.note=notes[i]
    steps,cursor,prev_group,prev_time = [],0,None,0
    following = [None]*len(groups)
    for j in range(len(groups)-2,-1,-1):
        number = groups[j][1]
        following[j] = following[j+1] if number and number==groups[j+1][1] else groups[j+1]
    for j,(i,group,start,dur,inputs) in enumerate(groups):
        try:
            same = bool(group) and group==prev_group
            if start is None:
                start = prev_time if same else cursor
            if start is None:
                raise ValueError("前一行持续到结束，后续步骤需填写明确的开始时间")
            length = millis(dur,units.get("duration",1000)) if dur else None
            if length == 0:
                length = None
            next_row = following[j]
            if not dur and next_row and next_row[2] is None:
                if default_ms is None:
                    raise ValueError("缺少持续时间，请补充默认步长")
                length = default_ms
            for req,label in inputs:
                steps.append(Step(req,start,length,f"{case} 第{i}行".strip(),label))
            prev_time,prev_group = start,group
            cursor = max(cursor or 0,start+length) if length is not None else None
        except ValueError as exc:
            raise ValueError(f"第 {i} 行：{exc}") from exc
    return normalize_steps(steps)


def normalize_steps(steps):
    steps.sort(key=lambda s:s.start_ms)
    last_by_target = {}
    for step in steps:
        prev = last_by_target.get(step.target)
        if prev:
            if prev.start_ms==step.start_ms:
                raise ValueError(f"{step.source}：同一时刻重复赋值 {step.req.signal_name or step.req.message_name}")
            if prev.end_ms is None or prev.end_ms > step.start_ms:
                prev.duration_ms = step.start_ms-prev.start_ms
        last_by_target[step.target]=step
    return steps
