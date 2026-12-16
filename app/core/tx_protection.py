"""Application-layer protection for simulated publishers. No hardware transport."""
from __future__ import annotations

import json
import os
import threading
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from .protection import Checker, Rule, BAD, ALGORITHMS, CUSTOM


def raw_bits(signal):
    """Yield (byte, bit, significance) in Intel or Motorola DBC sawtooth order."""
    pos = signal.start
    little = signal.byte_order == 'little_endian'
    for offset in range(signal.length):
        yield pos // 8, pos % 8, offset if little else signal.length - 1 - offset
        pos = pos + 1 if little else (pos + 15 if pos % 8 == 0 else pos - 1)


def write_raw(data, signal, value):
    if not 0 <= value < 1 << signal.length:
        raise ValueError(f'{signal.name} 的原始值超过位宽')
    for index, bit, source in raw_bits(signal):
        data[index] = (data[index] & ~(1 << bit)) | (((value >> source) & 1) << bit)


def parameters(check):
    r = check.rule
    if r.algorithm == CUSTOM:
        return int(r.poly,16), int(r.init,16), int(r.xorout,16), r.refin, r.refout
    alg = ALGORITHMS[r.algorithm]
    return alg.poly(), alg.initvalue(), alg.xor_output(), alg.reflect_input(), alg.reflect_output()


class TxMessage:
    def __init__(self, message, rules):
        self.msg = message
        self.blocks = [Checker(message, r) for r in rules]
        self.channel = rules[0].channel
        self.fields = set()
        self.next_values = {}
        self.count = 0
        self.last = b''
        self.last_checks = []
        self.failed = 0
        if message.is_container or not 1 <= message.length <= 64:
            raise ValueError('暂不支持容器或长度不在 1–64 字节的报文')
        if message.length not in (*range(1,9),12,16,20,24,32,48,64):
            raise ValueError('请检查报文长度与 CAN FD DLC 是否一致')
        for c in self.blocks:
            r = c.rule
            if r.channel != self.channel:
                raise ValueError('同一报文的分块必须使用相同通道')
            for field in filter(None,(r.crc_field,r.counter)):
                if field in self.fields:
                    raise ValueError(f'{field} 被多个分块重复写入')
                self.fields.add(field)
                sig = message.get_signal_by_name(field)
                if sig.is_multiplexer:
                    raise ValueError('保护字段不能为复用选择器')
            if r.counter:
                if message.get_signal_by_name(r.counter).length > 32:
                    raise ValueError('发送计数器最多支持 32 位')
                self.next_values[r.counter] = c.initial
            if r.crc_field:
                if len(c.prefix)+len(c.suffix)>256:
                    raise ValueError('前后缀总长度超过 256 字节')
                for other in self.blocks:
                    if other is c or not other.rule.crc_field:
                        continue
                    sig = message.get_signal_by_name(other.rule.crc_field)
                    if any(i in c.indexes for i,_,_ in raw_bits(sig)):
                        raise ValueError('当前分块覆盖了其他 CRC 字段，请按保护块设置覆盖范围')

    def send_virtual(self, payload, lab=None):
        if len(payload)!=self.msg.length:
            raise ValueError(f'{self.msg.name} 的帧长与 DBC 不符')
        frame = bytearray(payload)
        next_values = {}
        for c in self.blocks:
            r = c.rule
            if r.counter:
                n = self.next_values[r.counter]
                if lab is not None:
                    n = lab.sample(self.msg.name,2,n)
                write_raw(frame,self.msg.get_signal_by_name(r.counter),n)
                next_values[r.counter] = r.minimum if n == c.maximum else n + 1
        for c in self.blocks:
            if c.rule.crc_field:
                crc = c.calculate(frame)
                if lab is not None:
                    crc = lab.sample(self.msg.name,1,crc)
                write_raw(frame,self.msg.get_signal_by_name(c.rule.crc_field),crc)
        raw = bytes(frame)
        self.last_checks = [c.check(raw) for c in self.blocks]
        self.failed += int(any(v.status==BAD for v in self.last_checks))
        self.last = raw
        self.next_values = next_values
        self.count += 1
        return raw

    def virtual_payload(self, active):
        """Construct the offline simulation's application data from the current inputs."""
        msg = self.msg
        values = {s.name:(s.raw_initial if s.raw_initial is not None else 0) for s in msg.signals}
        for item in active:
            if (item['fault_type']!='signal_override' or item['message']!=msg.name or
                    item['bus'].strip().upper()!=f'CAN{self.channel}'):
                continue
            sig = msg.get_signal_by_name(item['signal'])
            value = float(item['value'])
            raw = value if item['raw'] else sig.conversion.numeric_scaled_to_raw(value)
            if not sig.is_float:
                raw = int(raw)
                low = -(1 << (sig.length-1)) if sig.is_signed else 0
                if not low <= raw < low + (1 << sig.length):
                    raise ValueError(f'{msg.name}.{sig.name} 超出可编码范围')
            values[sig.name]=raw
        return msg.encode(values,scaling=False,strict=False)


def compile_tx(model, rules):
    grouped = defaultdict(list)
    index = defaultdict(list)
    for m in model.messages:
        index[m.name].append(m)
    for r in rules:
        if type(r.message) is not str or len(index[r.message])!=1:
            raise ValueError(f'报文不存在或同名 {r.message}')
        grouped[r.message].append(r)
    result, ids = {},set()
    for name, items in grouped.items():
        msg = index[name][0]
        try:
            tx = TxMessage(msg,items)
        except (ValueError,KeyError,TypeError) as exc:
            raise ValueError(f'{name}  {exc}') from exc
        key = tx.channel, msg.frame_id, msg.is_extended_frame
        if key in ids:
            raise ValueError(f'{name} 的通道、ID 和格式与其他规则冲突')
        result[name]=tx
        ids.add(key)
    return result


def save_profile(path,model,rules,*,replace=False):
    rules=list(rules)
    compile_tx(model,rules)
    doc=dict(schema=1,dbc_sha256=model.digest,rules=[asdict(r) for r in rules])
    content=json.dumps(doc,indent=2,ensure_ascii=False)+'\n'
    path=Path(path)
    path.parent.mkdir(exist_ok=True,parents=True)
    if not replace:
        with path.open('x',encoding='utf-8') as f:
            f.write(content)
        return
    with NamedTemporaryFile('w',dir=path.parent,delete=False,encoding='utf-8') as f:
        f.write(content)
    try:
        os.replace(f.name,path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def read_profile(path,model):
    doc=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if not isinstance(doc,dict) or doc.get('schema')!=1 or doc.get('dbc_sha256')!=model.digest:
        raise ValueError('DBC 内容或规则格式不匹配，请按当前 DBC 重新选择规则')
    try:
        rules=[Rule(**item) for item in doc['rules']]
    except (KeyError,TypeError) as exc:
        raise ValueError('规则文件格式不正确') from exc
    compile_tx(model,rules)
    return rules


def asc_line(tx,timestamp):
    msg=tx.msg
    ident=f'{msg.frame_id:X}'+('x' if msg.is_extended_frame else '')
    data=tx.last.hex(' ').upper()
    n=msg.length
    if msg.is_fd or n>8:
        dlc=(0,1,2,3,4,5,6,7,8,12,16,20,24,32,48,64).index(n)
        return f'{timestamp:.6f} CANFD {tx.channel} Tx {ident} 0 0 {dlc:X} {n} {data}\n'
    return f'{timestamp:.6f} {tx.channel} {ident} Tx d {n} {data}\n'


class VirtualPublisher:
    """The offline client publishes only into a local ASC stream."""
    def __init__(self,model,rules,path):
        self.lab=None
        self.messages=compile_tx(model,rules)
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.lock=threading.Lock()
        self.f=self.path.open('x',encoding='ascii')
        self.f.write('base hex timestamps absolute\nno internal events logged\n')
        self.due={k:0 for k in self.messages}

    def tick(self,ms,active):
        with self.lock:
            if self.f.closed:
                return
            for name,tx in self.messages.items():
                if self.due[name]>ms:
                    continue
                if self.lab is None:
                    tx.send_virtual(tx.virtual_payload(active))
                    self.f.write(asc_line(tx,ms/1000))
                else:
                    with self.lab.lock:
                        tx.send_virtual(tx.virtual_payload(active),self.lab)
                        self.f.write(asc_line(tx,ms/1000))
                        self.lab.emitted(name)
                self.due[name]=ms+max(1,tx.msg.cycle_time or 100)
            self.f.flush()

    def close(self):
        with self.lock:
            self.f.close()
