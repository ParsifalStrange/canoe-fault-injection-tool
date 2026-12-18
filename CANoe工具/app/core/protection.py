"""DBC-based passive application-layer CRC and rolling-counter validation."""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from crccheck import crc

ALGORITHMS = {
    'CRC-8/SAE-J1850': crc.Crc8SaeJ1850, 'CRC-8/AUTOSAR': crc.Crc8Autosar,
    'CRC-8/SAE-J1850 ZERO': crc.Crc8GsmA,
    'CRC-8/SMBUS': crc.Crc8Smbus, 'CRC-8/MAXIM-DOW': crc.Crc8MaximDow,
    'CRC-16/IBM-3740 (CCITT-FALSE)': crc.Crc16Ibm3740, 'CRC-16/ARC': crc.Crc16Arc,
    'CRC-16/MODBUS': crc.Crc16Modbus, 'CRC-16/XMODEM': crc.Crc16Xmodem,
    'CRC-32/AUTOSAR': crc.Crc32Autosar, 'CRC-32/ISO-HDLC': crc.Crc32IsoHdlc,
    'CRC-32/ISCSI': crc.Crc32Iscsi,
}
CUSTOM = '自定义'
OK, FIRST, BAD = '通过', '首帧', '异常'


@dataclass(frozen=True)
class Rule:
    message: str
    channel: int = 1
    crc_field: str = ''
    algorithm: str = ''
    coverage: str = '*'
    zero_crc: bool = False
    prefix: str = ''
    suffix: str = ''
    counter: str = ''
    minimum: int = 0
    maximum: int | None = None
    poly: str = ''
    init: str = ''
    xorout: str = ''
    refin: bool = False
    refout: bool = False
    initial_counter: str = ''


@dataclass(frozen=True)
class Frame:
    timestamp: float
    channel: int
    identifier: int
    extended: bool
    data: bytes
    direction: str = 'Rx'


@dataclass(frozen=True)
class Verdict:
    status: str
    crc_state: str = '未启用'
    actual_crc: str = ''
    expected_crc: str = ''
    rc_state: str = '未启用'
    actual_rc: str = ''
    expected_rc: str = ''
    reason: str = ''


def candidates(message):
    checks, counters, hints = [], [], []
    for sig in message.signals:
        name = re.sub('[^a-z0-9]', '', sig.name.lower())
        if re.search(r'crc|checksum|chksum|csum|chksm|cksum|cksm', name):
            checks.append(sig.name)
        elif (re.search(r'counter|alive|rollingcnt|rollcnt|alvcnt|cnt\d*$|cntr\d*$', name)
              or re.search(r'(^|_)(rc|cnt|ac)\d*(_|$)', sig.name, re.I)):
            counters.append(sig.name)
        elif re.search(r'dataid|e2e', name) or re.search(r'(^|_)ete(_|$)', sig.name, re.I):
            hints.append(sig.name)
    return checks, counters, hints


def byte_indexes(text, length):
    if text.strip() == '*':
        return list(range(length))
    result = []
    for part in text.replace('，', ',').split(','):
        match = re.fullmatch(r'\s*(\d+)(?:\s*-\s*(\d+))?\s*', part)
        if not match:
            raise ValueError('覆盖范围请填 * 或 0-3,6 等从 0 起的字节编号')
        lo, hi = int(match[1]), int(match[2] or match[1])
        if not 0 <= lo <= hi < length:
            raise ValueError(f'字节编号应按范围递增，且在 0 至 {length-1} 之间')
        result.extend(range(lo, hi + 1))
    if len(result) != len(set(result)):
        raise ValueError('覆盖范围含重复字节')
    return result


def _algorithm(rule, width):
    if rule.algorithm == CUSTOM:
        try:
            values = [int(v, 16) for v in (rule.poly, rule.init, rule.xorout)]
        except ValueError as exc:
            raise ValueError('多项式、初值和结果异或值均应填十六进制数') from exc
        poly, init, xorout = values
        if not poly or not all(0 <= v < (1 << width) for v in values):
            raise ValueError(f'自定义参数须符合 {width} 位宽，多项式不能为零且省略最高项')
        return crc.Crc(width, poly, init, rule.refin, rule.refout, xorout).calc
    alg = ALGORITHMS.get(rule.algorithm)
    if alg is None or alg.width() != width:
        raise ValueError(f'请按通信规范选择与 {width} 位字段一致的 CRC 算法')
    return alg.calc


class Checker:
    """One validated rule and one independent raw counter history per stream."""
    def __init__(self, msg, rule):
        self.message, self.rule = msg, rule
        self.previous = None
        for field, default in asdict(Rule('')).items():
            v = getattr(rule, field)
            if not (field == 'maximum' and v is None) and type(v) is not (int if field == 'maximum' else type(default)):
                raise ValueError(f'规则参数类型错误 {field}')
        if not 1 <= rule.channel <= 65535:
            raise ValueError('通道号应为 1 至 65535')
        if not rule.crc_field and not rule.counter:
            raise ValueError('请至少选择一个 CRC 或计数器字段')
        if rule.crc_field and rule.counter == rule.crc_field:
            raise ValueError('CRC 和计数器需使用不同字段')
        for field in filter(None, [rule.crc_field, rule.counter]):
            try:
                sig = msg.get_signal_by_name(field)
            except KeyError as exc:
                raise ValueError(f'{msg.name} 中找不到 {field}') from exc
            if sig.is_signed or sig.is_float or sig.multiplexer_signal is not None:
                raise ValueError(f'{field} 必须是每帧都有的无符号整数字段')
        if rule.counter:
            width = msg.get_signal_by_name(rule.counter).length
            limit = (1 << width) - 1
            self.maximum = limit if rule.maximum is None else rule.maximum
            if not 0 <= rule.minimum < self.maximum <= limit:
                raise ValueError(f'计数器上下限须在 0 至 {limit} 之间，且下限小于上限')
            try:
                self.initial = int(rule.initial_counter) if rule.initial_counter.strip() else rule.minimum
            except ValueError as exc:
                raise ValueError('首帧计数请填十进制整数') from exc
            if not rule.minimum <= self.initial <= self.maximum:
                raise ValueError('首帧计数须位于计数区间内')
        if rule.crc_field:
            sig = msg.get_signal_by_name(rule.crc_field)
            if sig.length not in (8, 16, 32) or sig.start % 8 != (7 if sig.byte_order == 'big_endian' else 0):
                raise ValueError('当前支持按字节对齐的 8、16、32 位 CRC 字段')
            self.digits = sig.length // 4
            self.calc = _algorithm(rule, sig.length)
            try:
                self.prefix, self.suffix = bytes.fromhex(rule.prefix), bytes.fromhex(rule.suffix)
            except ValueError as exc:
                raise ValueError('前缀和后缀请填写成对的十六进制字节，如 12 AB') from exc
            excluded = range(sig.start // 8, sig.start // 8 + sig.length // 8)
            self.indexes = [None if i in excluded else i for i in byte_indexes(rule.coverage, msg.length)
                            if i not in excluded or rule.zero_crc]
            if not any(i is not None for i in self.indexes):
                raise ValueError('覆盖范围至少要包含一个 CRC 字段以外的字节')

    def calculate(self, data: bytes):
        payload = bytes(0 if i is None else data[i] for i in self.indexes)
        return self.calc(self.prefix + payload + self.suffix)

    def check(self, data: bytes) -> Verdict:
        r = self.rule
        if len(data) != self.message.length:
            self.previous = None
            return Verdict(BAD, reason=f'长度 {len(data)}，DBC 规定 {self.message.length}')
        try:
            fields = self.message.decode(data, decode_choices=False, scaling=False)
        except Exception as exc:
            self.previous = None
            return Verdict(BAD, reason=f'DBC 解码失败 {exc}')
        rc_state = crc_state = '未启用'
        actual = expected = current = following = ''
        issues = []
        if r.crc_field:
            expected = f'0x{self.calculate(data):0{self.digits}X}'
            actual = f'0x{fields[r.crc_field]:0{self.digits}X}'
            crc_state = OK if actual == expected else '不匹配'
            if crc_state != OK:
                issues.append('CRC 不匹配')
        if r.counter:
            value = fields[r.counter]
            current = str(value)
            last = self.previous
            if last is not None:
                following = str(r.minimum if last == self.maximum else last + 1)
            if not r.minimum <= value <= self.maximum:
                rc_state, self.previous = '越界', None
            else:
                self.previous = value
                if last is None:
                    rc_state = FIRST
                elif str(value) == following:
                    rc_state = OK
                else:
                    rc_state = '重复' if value == last else '跳变'
            if rc_state not in (FIRST, OK):
                issues.append('计数器' + rc_state)
        state = BAD if issues else (FIRST if rc_state == FIRST else OK)
        return Verdict(state, crc_state, actual, expected, rc_state, current, following, '，'.join(issues))


def compile_rules(model, rules):
    by_stream = {}
    names = set()
    index = {}
    for msg in model.messages:
        index.setdefault(msg.name, []).append(msg)
    for rule in rules:
        if type(rule.message) is not str or len(index.get(rule.message, [])) != 1 or rule.message in names:
            raise ValueError(f'报文名重复或不在 DBC 中 {rule.message}')
        msg = index[rule.message][0]
        checker = Checker(msg, rule)
        key = (rule.channel, msg.frame_id, msg.is_extended_frame)
        if key in by_stream:
            raise ValueError(f'{msg.name} 与其他规则的通道、ID 和帧格式重复')
        names.add(rule.message)
        by_stream[key] = checker
    return by_stream


def store_rules(path, model, rules, replace=False, *, validate=compile_rules):
    rules = list(rules)
    validate(model, rules)
    content = json.dumps(dict(schema=1, dbc_sha256=model.digest, rules=[asdict(r) for r in rules]),
                         indent=2, ensure_ascii=False) + '\n'
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    if not replace:
        with path.open('x', encoding='utf-8') as f:
            f.write(content)
        return
    with NamedTemporaryFile('w', dir=path.parent, delete=False, encoding='utf-8') as tmp:
        tmp.write(content)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def load_rule_list(path, model, validate):
    doc = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if not isinstance(doc, dict) or doc.get('schema') != 1 or doc.get('dbc_sha256') != model.digest:
        raise ValueError('规则格式或 DBC 指纹不匹配，请核对数据库版本')
    if not isinstance(doc.get('rules'),list):
        raise ValueError('规则文件应包含规则列表')
    try:
        rules = [Rule(**entry) for entry in doc['rules']]
    except (KeyError, TypeError) as exc:
        raise ValueError('规则文件缺少必要字段或格式错误') from exc
    validate(model, rules)
    return rules


def read_rules(path, model):
    return {r.message: r for r in load_rule_list(path, model, compile_rules)}
