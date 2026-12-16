"""Passive trace reader. No CANoe connection, bus or transmit interface."""
from __future__ import annotations

import csv
import os
import re
import threading
import time
from collections import Counter, deque
from datetime import datetime
from pathlib import Path

from .protection import Frame, compile_rules, OK, BAD, FIRST, store_rules


class Asc:
    def __init__(self):
        self.base = 16

    def parse(self, line):
        parts = line.strip().split()
        if not parts:
            return
        if parts[0].lower() == b'base' and len(parts) > 1:
            self.base = 10 if parts[1].lower() == b'dec' else 16
            return
        if len(parts) < 3 or not re.fullmatch(rb'[+-]?\d+(?:\.\d+)?', parts[0]):
            return
        fd = parts[1].upper() == b'CANFD'
        if not fd and not parts[1].isdigit():
            return
        if fd:
            channel, direction, key = parts[2:5]
            if key.lower() in (b'errorframe', b'status'):
                return
            start = 5 if parts[5] in (b'0', b'1') else 6  # optional symbolic name
            dlc = int(parts[start+2], self.base)
            length = int(parts[start+3], 10)
            byte0 = start + 4
            if not 0 <= dlc <= 15 or length != (0,1,2,3,4,5,6,7,8,12,16,20,24,32,48,64)[dlc]:
                raise ValueError('CAN FD DLC 与数据长度不符')
        else:
            if parts[2].lower() in (b'errorframe', b'status') or len(parts) < 4:
                return
            channel, key, direction = parts[1:4]
            if direction.lower() not in (b'rx', b'tx') or parts[4].lower() != b'd':
                return
            length = int(parts[5], self.base)
            byte0 = 6
            if not 0 <= length <= 8:
                raise ValueError('经典 CAN 长度错误')
        if direction.lower() not in (b'rx', b'tx'):
            return
        ext = key.lower().endswith(b'x')
        ident = int(key[:-1] if ext else key, self.base)
        if not 0 <= ident <= (0x1FFFFFFF if ext else 0x7FF) or int(channel) < 1:
            raise ValueError('ID 或通道异常')
        data = bytes(int(b, self.base) for b in parts[byte0:byte0+length])
        if len(data) != length:
            raise ValueError('记录缺少数据')
        return Frame(float(parts[0]), int(channel), ident, ext, data, direction.decode().title())


def asc_records(path, live, stop, ready):
    parser = Asc()
    with path.open('rb') as source:
        if live:
            header = source.read(8192)
            for line in header.splitlines():
                if line.strip().lower().startswith(b'base '):
                    parser.parse(line)
            source.seek(0, os.SEEK_END)
            if source.tell():
                source.seek(-1, os.SEEK_END)
                discard = source.read(1) != b'\n'
            else:
                discard = False
        ready.set()
        pending = b''
        while not stop.is_set():
            line = source.readline(1024*1024)
            if not line:
                if not live:
                    break
                stop.wait(.1)
                meta = path.stat()
                if meta.st_size < source.tell() or not os.path.samestat(meta, os.fstat(source.fileno())):
                    raise ValueError('ASC 已截断或替换，请重新选择正在记录的文件')
                continue
            if live and not line.endswith(b'\n'):
                pending += line
                if len(pending) > 1024*1024:
                    raise ValueError('ASC 单行过长，请检查文件格式')
                continue
            line, pending = pending + line, b''
            if live and discard:
                discard = False
                continue
            if line.strip().lower().startswith(b'begin triggerblock'):
                yield 'reset'
                continue
            try:
                frame = parser.parse(line)
            except (ValueError, IndexError, OverflowError):
                yield 'malformed'
                continue
            if frame is not None:
                yield frame


def blf_records(path, stop):
    from can import BLFReader
    with BLFReader(str(path)) as reader:
        for msg in reader:
            if stop.is_set():
                break
            if msg.is_remote_frame or msg.is_error_frame:
                continue
            if msg.channel is None or len(msg.data) != msg.dlc:
                yield 'malformed'
            else:
                yield Frame(msg.timestamp, int(msg.channel)+1, msg.arbitration_id,
                            msg.is_extended_id, bytes(msg.data), 'Rx' if msg.is_rx else 'Tx')


def frame_id(frame):
    return f'0x{frame.identifier:X}' + ('x' if frame.extended else '')


def safe_cell(value):
    # Treat untrusted DBC names as plain text if opened with a spreadsheet.
    return "'" + value if isinstance(value, str) and value.startswith(('=', '+', '-', '@')) else value


class Scan(threading.Thread):
    def __init__(self, model, rules, path, logs, live=False, direction='全部'):
        super().__init__(daemon=True, name='CRC trace')
        self.model = model
        self.checks = compile_rules(model, rules)
        self.digest = model.digest
        if not self.checks:
            raise ValueError('请先为至少一条报文配置规则')
        self.path = Path(path)
        if self.path.suffix.lower() not in (('.asc',) if live else ('.asc', '.blf')):
            raise ValueError('跟踪需要 ASC 文件，离线检查支持 ASC 和 BLF')
        self.live, self.direction = live, direction
        self.stop_event, self.ready = threading.Event(), threading.Event()
        self.lock = threading.Lock()
        self.counts = Counter()
        self.per_message = {}
        self.recent = deque(maxlen=250)
        self.errors = deque(maxlen=250)
        self.error = ''
        self.report = Path(logs) / (datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '_CRC.csv')

    def snapshot(self, errors=False):
        with self.lock:
            return self.counts.copy(), dict(self.per_message), list(self.errors if errors else self.recent)

    def stop(self):
        self.stop_event.set()

    def run(self):
        try:
            self.report.parent.mkdir(parents=True, exist_ok=True)
            store_rules(self.report.with_suffix('.json'), self.model, (c.rule for c in self.checks.values()))
            with self.report.open('x', encoding='utf-8-sig', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(['时间(s)','通道','方向','CAN ID','报文','原始字节','CRC 字段','算法',
                                 'CRC 实际','CRC 期望','CRC 结果','计数器字段','计数器实际','计数器期望',
                                 '计数器结果','判定','说明','DBC SHA256'])
                records = (blf_records(self.path, self.stop_event) if self.path.suffix.lower() == '.blf'
                           else asc_records(self.path, self.live, self.stop_event, self.ready))
                last_flush = time.monotonic()
                for frame in records:
                    if isinstance(frame, str):
                        for check in self.checks.values():
                            check.previous = None
                        if frame == 'malformed':
                            with self.lock:
                                self.counts['无效行'] += 1
                            writer.writerow(['']*15 + ['无效行','记录损坏，重新建立计数基准',self.digest])
                        continue
                    if self.direction != '全部' and frame.direction != self.direction:
                        continue
                    check = self.checks.get((frame.channel, frame.identifier, frame.extended))
                    if not check:
                        with self.lock:
                            self.counts['未匹配'] += 1
                        continue
                    rule = check.rule
                    v = check.check(frame.data)
                    now = time.monotonic()
                    writer.writerow(map(safe_cell, [f'{frame.timestamp:.6f}',frame.channel,frame.direction,
                        frame_id(frame),rule.message,frame.data.hex(' ').upper(),rule.crc_field,
                        rule.algorithm if rule.crc_field else '',v.actual_crc,v.expected_crc,v.crc_state,
                        rule.counter,v.actual_rc,v.expected_rc,v.rc_state,v.status,v.reason,self.digest]))
                    row = (frame, rule.message, v)
                    with self.lock:
                        self.counts['已校验'] += 1
                        self.counts[v.status] += 1
                        if v.crc_state == '不匹配':
                            self.counts['CRC 错'] += 1
                        if v.rc_state not in ('未启用', OK, FIRST):
                            self.counts['计数错'] += 1
                        total, failed, *_ = self.per_message.get(rule.message, (0, 0))
                        self.per_message[rule.message] = (total+1, failed+int(v.status == BAD), v, now)
                        self.recent.append(row)
                        if v.status == BAD:
                            self.errors.append(row)
                    if now - last_flush > .8:
                        f.flush()
                        last_flush = now
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
        finally:
            self.ready.set()
