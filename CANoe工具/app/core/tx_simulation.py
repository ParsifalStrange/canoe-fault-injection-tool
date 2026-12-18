"""Adapt only active named publishers in an isolated CANoe Simulated Bus workspace.

The original publisher owns its frame and its clock. There is no additional output,
no receive handler, no interception and no hardware bus adapter.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from .tx_protection import raw_bits, parameters


def _masked(code):
    def hide(match):
        return re.sub(rb'[^\r\n]',b' ',match[0])
    return re.sub(rb'//[^\r\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',hide,code,flags=re.S)


def _vars(mask):
    matches=list(re.finditer(rb'\bvariables\s*\{',mask,re.I))
    if len(matches)!=1:
        return None
    start=matches[0].end()
    depth=1
    for t in re.finditer(rb'[{}]',mask[start:]):
        depth+=1 if t[0]==b'{' else -1
        if depth==0:
            return start,start+t.start()
    return None


def _patch_bits(symbol,signal,expr):
    # Group deposits by destination byte and preserve all unrelated bits.
    byte_map={}
    for index,bit,src in raw_bits(signal):
        byte_map.setdefault(index,[]).append((bit,src))
    out=[]
    for idx,bits in byte_map.items():
        keep=255 ^ sum(1<<bit for bit,_ in bits)
        dst=f'{symbol}.byte({idx})'
        start=min(bit for bit,_ in bits)
        source=min(src for _,src in bits)
        mask=(1<<len(bits))-1
        out.append(f'  {dst} = ({dst} & {keep}) | ((({expr} >> {source}) & {mask}) << {start});')
    return out


def emit(tx,symbol,stem):
    """Return an ASCII variables section fragment and a before-output function."""
    decl=[]
    body=[]
    locals_=['  dword v, w, k, j, b;'] if any(c.rule.crc_field for c in tx.blocks) else []
    for n,c in enumerate(tx.blocks):
        r=c.rule
        if r.counter:
            rc=f'{stem}n{n}'
            decl.append(f'  dword {rc} = 0x{c.initial:X};')
            body+=_patch_bits(symbol,tx.msg.get_signal_by_name(r.counter),rc)
    for n,c in enumerate(tx.blocks):
        r=c.rule
        if not r.crc_field:
            continue
        sig=tx.msg.get_signal_by_name(r.crc_field)
        width=sig.length
        poly,initial,xorout,refin,refout=parameters(c)
        mask=(1<<width)-1
        top=1<<(width-1)
        seq=[str(x) for x in c.prefix]+['0' if i is None else f'{symbol}.byte({i})' for i in c.indexes]+[str(x) for x in c.suffix]
        buf=f'txdata{n}'
        locals_.append(f'  byte {buf}[{len(seq)}];')
        body.extend(f'  {buf}[{i}] = {value};' for i,value in enumerate(seq))
        body += [f'  v = 0x{initial:X};',f'  for (j = 0; j < {len(seq)}; j++) {{', f'    b = {buf}[j];']
        if refin:
            body += ['    w = 0;', '    for (k = 0; k < 8; k++) { w = (w << 1) | (b & 1); b = b >> 1; }','    b = w;']
        body += [f'    v = v ^ (b << {width-8});','    for (k = 0; k < 8; k++) {',
                 f'      if ((v & 0x{top:X}) != 0) v = ((v << 1) ^ 0x{poly:X}) & 0x{mask:X};',
                 f'      else v = (v << 1) & 0x{mask:X};','    }','  }']
        if refout:
            body += ['  w = 0;', f'  for (k = 0; k < {width}; k++) {{ w = (w << 1) | (v & 1); v = v >> 1; }}','  v = w;']
        body += [f'  v = v ^ 0x{xorout:X};']
        body+=_patch_bits(symbol,sig,'v')
    for n,c in enumerate(tx.blocks):
        if c.rule.counter:
            rc=f'{stem}n{n}'
            body += [f'  if ({rc} == 0x{c.maximum:X}) {rc} = 0x{c.rule.minimum:X};',
                     f'  else {rc} = {rc} + 1;']
    function=[f'void {stem}()', '{',*locals_,*body,'}']
    return decl,function


def locate(raw,tx):
    code=_masked(raw)
    span=_vars(code)
    if not span:
        return []
    name=re.escape(tx.msg.name.encode('ascii'))
    declare=rb'\bmessage\s+'+name+rb'\s+([A-Za-z_][A-Za-z_0-9]*)\s*;'
    options=[]
    for decl in re.finditer(declare,code[span[0]:span[1]]):
        sym=decl[1]
        out=list(re.finditer(rb'\boutput\s*\(\s*'+sym+rb'\s*\)\s*;',code))
        if not out:
            continue
        if re.search(rb'\b'+sym+rb'\s*\.\s*(?:can|channel|dlc|id|fdf)\s*=(?!=)',code,re.I):
            raise ValueError(f'{tx.msg.name} 动态设置通道、ID 或帧格式，无法确定唯一布局')
        for field in tx.fields:
            if re.search(rb'\b'+sym+rb'\s*\.\s*'+re.escape(field.encode('ascii'))+
                         rb'(?:\s*\.\s*\w+)?\s*(?:[+*/^-]?=(?!=)|\+\+|--)',code,re.I):
                raise ValueError(f'{tx.msg.name}.{field} 已有工程赋值，请避免重复管理')
        options.append((sym.decode(),out))
    return options


def render(raw, bindings):
    code=_masked(raw)
    span=_vars(code)
    if not span or b'FB26Tx' in raw:
        raise ValueError('发送节点结构不明确或已有发送适配，请重新连接新副本')
    decl,func=[],[]
    patches=[]
    for i,(tx,symbol,points) in enumerate(bindings):
        stem=f'FB26Tx{i}'
        fields,fn=emit(tx,symbol,stem)
        decl.extend(fields)
        func.extend(fn)
        for point in points:
            original=raw[point.start():point.end()]
            patches.append((point.start(),point.end(),b'{ '+stem.encode()+b'(); '+original+b' }'))
    nl=b'\r\n' if b'\r\n' in raw else b'\n'
    block=lambda lines:nl+nl.join(line.encode('ascii') for line in lines)+nl
    patches += [(span[1],span[1],block(decl)),(span[1]+1,span[1]+1,block(func))]
    for a,b,text in sorted(patches,reverse=True):
        raw=raw[:a]+text+raw[b:]
    return raw


def _atomic(path,data):
    with NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write(data)
    try:
        os.replace(tmp.name,path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


class WorkspaceTx:
    def __init__(self,cfg,root):
        self.cfg=Path(cfg).resolve(strict=True)
        self.workspace=self.cfg.parent
        if self.workspace.parent!=Path(root).resolve() or not self.workspace.name.startswith('run-'):
            raise ValueError('仅允许在工具建立的仿真工作副本中启用发送规则')
        self.changes={}
        self.summary=[]

    def _inside(self,source):
        p=Path(source).resolve(strict=True)
        if not p.is_relative_to(self.workspace) or p.suffix.lower()!='.can' or p.stat().st_nlink!=1:
            raise ValueError('节点不属于独立的仿真工程工作副本')
        return p

    def prepare(self,streams,sources):
        """sources maps a channel to active node paths with matching DBC identity."""
        plans={}
        found=[]
        for name,tx in streams.items():
            hits=[]
            for node in sources.get(tx.channel,[]):
                p=self._inside(node)
                raw=p.read_bytes()
                for sym,points in locate(raw,tx):
                    hits.append((p,raw,sym,points))
            if len(hits)!=1:
                raise ValueError(f'CAN{tx.channel} / {name} 找到 {len(hits)} 个可用的 CAPL 发送变量。'
                                 '需要唯一的全局 message 声明和直接 output 调用。未启动测量。')
            p,raw,sym,points=hits[0]
            plans.setdefault(p,(raw,[]))[1].append((tx,sym,points))
            found.append(f'CAN{tx.channel} {name} → {p.name} · {len(points)} 处发送点')
        self.changes={p:(raw,render(raw,bindings)) for p,(raw,bindings) in plans.items()}
        self.summary=found

    def install(self):
        self.installed=[]
        try:
            for p,(before,after) in self.changes.items():
                if self._inside(p).read_bytes()!=before:
                    raise ValueError('发送节点内容已变化，请重新连接')
                _atomic(p,after)
                self.installed.append(p)
        except Exception:
            self.restore()
            raise

    def restore(self):
        for p in list(reversed(self.installed)):
            before,after=self.changes[p]
            if self._inside(p).read_bytes()!=after:
                raise ValueError(f'{p.name} 在运行期间被另行修改，已保留现场，请重新打开新副本')
            _atomic(p,before)
            self.installed.remove(p)


def prepare_workspace(client,model,streams):
    from .canoe_client import SIMULATED_BUS_MODES
    from .project_workspace import project_runtime_root
    client._ensure_connected()
    app=client._thread_app()
    if int(app.Configuration.OnlineSetup.WorkingMode) not in SIMULATED_BUS_MODES or app.Measurement.Running:
        raise ValueError('仅在尚未启动测量的 Simulated Bus 副本中准备发送规则')
    work=WorkspaceTx(client.working_cfg_path,project_runtime_root())
    sources={}
    channels={s.channel for s in streams.values()}
    buses=app.Configuration.SimulationSetup.Buses
    for i in range(1,int(buses.Count)+1):
        bus=buses(i)
        databases=bus.Databases
        matched=set()
        for j in range(1,int(databases.Count)+1):
            db=databases(j)
            path=(work.workspace / str(db.FullName)).resolve()
            if path.suffix.lower()!='.dbc' or not path.is_file():
                continue
            if hashlib.sha256(path.read_bytes()).hexdigest()!=model.digest:
                continue
            channel=db.Channel
            number=int(getattr(channel,'Number',channel))
            if number <= 0:
                available = bus.Channels
                if int(available.Count)==1:
                    number=int(available(1).Number)
            if number in channels:
                matched.add(number)
        if not matched:
            continue
        if len(matched)!=1:
            raise ValueError('同一网络有多个匹配通道，无法唯一定位发送节点')
        ch=matched.pop()
        if ch in sources:
            raise ValueError(f'CAN{ch} 出现多个相同数据库的网络')
        sources[ch]=[]
        for node in bus.Nodes:
            if node.Active:
                p=client._node_source(node)
                if p and p.suffix.lower()=='.can':
                    sources[ch].append(p)
    if channels-set(sources):
        raise ValueError('CANoe 中未找到与规则相符的 DBC 文件及通道，请检查数据库版本和网络分配')
    work.prepare(streams,sources)
    return work
