"""NFC Forum Type 4 mapping for immutable input and explicit committed writes."""
import argparse
import os
import stat
from lib.cards import ndef

AID = bytes.fromhex('D2760000850101')
CC_FILE, NDEF_FILE = bytes.fromhex('E103'), bytes.fromhex('E104')
MAX_MESSAGE, MAX_READ = 32765, 240

def read_file(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, 'rb') as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError('NDEF input must be a regular file')
        data = file.read(MAX_MESSAGE + 1)
    if len(data) > MAX_MESSAGE:
        raise ValueError('NDEF input is too large')
    return data

def options(arguments):
    class Record(argparse.Action):
        def __call__(self, parser, namespace, value, option_string=None):
            namespace.records = [*namespace.records, (option_string, value)]
    parser = argparse.ArgumentParser(prog='dkit cards emulate', description='A bounded Type 4 tag; Type A hardware qualification is recorded separately.')
    parser.set_defaults(records=[])
    for name in ('url', 'text', 'vcard'):
        parser.add_argument('--' + name, action=Record, metavar='FILE' if name == 'vcard' else 'VALUE')
    parser.add_argument('--ndef', metavar='FILE', help='one complete NDEF message')
    parser.add_argument('--duration', type=float, default=120, help='seconds, default 120, maximum 1800')
    parser.add_argument('--writable', action='store_true', help='accept and privately save validated NDEF updates')
    result = parser.parse_args(arguments)
    if not 0 < result.duration <= 1800:
        parser.error('duration must be positive and at most 1800 seconds')
    if bool(result.ndef) == bool(result.records):
        parser.error('choose --ndef FILE or one or more --url/--text/--vcard records')
    if result.ndef:
        result.message = validate(read_file(result.ndef))
    else:
        records = []
        for kind, value in result.records:
            if kind == '--url':
                if ':' not in value or any(char.isspace() for char in value):
                    parser.error('URL must have a scheme and no whitespace')
                records.append(ndef.link(value))
            elif kind == '--text':
                records.append(ndef.text(value))
            else:
                records.append(vcard(read_file(value)))
        result.message = message(records)
    return result

def validate(message):
    message = bytes(message)
    if not message or len(message) > MAX_MESSAGE:
        raise ValueError('NDEF message must have 1..%d bytes' % MAX_MESSAGE)
    offset, count, ended = 0, 0, False
    while offset < len(message):
        if len(message) - offset < 3:
            raise ValueError('truncated NDEF header')
        flags, type_size = message[offset:offset + 2]
        if bool(flags & 0x80) != (count == 0) or ended or flags & 0x20 or flags & 7 in (6, 7):
            raise ValueError('unsupported or inconsistent NDEF record flags')
        width = 1 if flags & 0x10 else 4
        offset += 2
        if offset + width + bool(flags & 8) > len(message):
            raise ValueError('truncated NDEF length')
        size = int.from_bytes(message[offset:offset + width], 'big')
        offset += width
        id_size = message[offset] if flags & 8 else 0
        offset += bool(flags & 8)
        if offset + type_size + id_size + size > len(message):
            raise ValueError('truncated NDEF payload')
        if flags & 7 == 0 and (type_size or id_size or size) or flags & 7 == 5 and type_size:
            raise ValueError('invalid NDEF type or empty record')
        offset += type_size + id_size + size
        count += 1
        ended = bool(flags & 0x40)
    if not ended:
        raise ValueError('NDEF message has no final record')
    return message

def message(records):
    records = list(records)
    if not 1 <= len(records) <= 32:
        raise ValueError('choose 1..32 NDEF records')
    output = []
    for index, record in enumerate(records):
        part = bytearray(ndef.message(*record))
        part[0] = (part[0] & ~0xC0) | (0x80 if index == 0 else 0) | (0x40 if index == len(records) - 1 else 0)
        output.append(part)
    return validate(b''.join(output))

def vcard(data):
    text = bytes(data).decode('utf-8')
    lines = text.strip().splitlines()
    if len(lines) < 3 or lines[0].upper() != 'BEGIN:VCARD' or lines[-1].upper() != 'END:VCARD':
        raise ValueError('vCard must contain BEGIN:VCARD and END:VCARD')
    return 2, b'text/vcard', bytes(data)

def container(data):
    """Find a readable standard NDEF file in a complete Capability Container."""
    data = bytes(data)
    if len(data) < 15 or int.from_bytes(data[:2], 'big') != len(data) or data[2] >> 4 not in (1, 2, 3):
        raise ValueError('unsupported Type 4 Capability Container')
    max_read = int.from_bytes(data[3:5], 'big')
    if not max_read:
        raise ValueError('invalid Type 4 read limit')
    offset, found = 7, None
    while offset < len(data):
        tag = data[offset]
        offset += 1
        if tag == 0:
            continue
        if tag == 0xFE:
            break
        if offset == len(data):
            raise ValueError('truncated Capability Container length')
        size = data[offset]
        offset += 1
        if offset + size > len(data):
            raise ValueError('truncated Capability Container value')
        value = data[offset:offset + size]
        offset += size
        if tag == 4:
            if size != 6:
                raise ValueError('invalid NDEF file descriptor')
            capacity = int.from_bytes(value[2:4], 'big')
            if not 2 <= capacity <= MAX_MESSAGE + 2:
                raise ValueError('unsupported NDEF file size')
            if value[4] == 0 and found is None:
                found = {'file': value[:2], 'size': capacity, 'max_read': min(MAX_READ, max_read)}
    if found is None:
        raise ValueError('no readable standard NDEF file')
    return found

class Tag:
    """Writes use zero NLEN, bounded chunks, then commit a validated full message."""
    def __init__(self, value, commit=None, capacity=None):
        self.message = validate(value)
        if commit is not None and not callable(commit):
            raise ValueError('Type 4 write commit must be callable')
        self.commit = commit
        self.capacity = capacity if capacity is not None else (MAX_MESSAGE + 2 if commit else len(self.message) + 2)
        if type(self.capacity) is not int or not len(self.message) + 2 <= self.capacity <= MAX_MESSAGE + 2:
            raise ValueError('invalid Type 4 capacity')
        self.cc = bytes.fromhex('000F2000F000FF0406E104') + self.capacity.to_bytes(2, 'big') + bytes((0, 0 if commit else 255))
        self.commits, self.artifacts = 0, []
        self.reset()

    def reset(self):
        self.selected = self.pending = self.received = None

    def update(self, offset, data):
        if self.commit is None:
            return b'', 0x6982
        if self.selected != NDEF_FILE or not data or offset + len(data) > self.capacity:
            return b'', 0x6B00
        if offset == 0:
            if len(data) != 2:
                return b'', 0x6700
            size = int.from_bytes(data, 'big')
            if size == 0:
                self.pending = bytearray(self.capacity - 2)
                self.received = bytearray(self.capacity - 2)
                return b'', 0x9000
            if self.pending is None or size > self.capacity - 2 or not all(self.received[:size]):
                return b'', 0x6985
            try:
                value = validate(self.pending[:size])
            except ValueError:
                return b'', 0x6A80
            try:
                artifact = self.commit(value)
            except OSError:
                self.pending = self.received = None
                return b'', 0x6581
            self.message = value
            self.pending = self.received = None
            self.commits += 1
            if artifact:
                self.artifacts.append(artifact)
            return b'', 0x9000
        if offset < 2 or self.pending is None:
            return b'', 0x6985
        start = offset - 2
        self.pending[start:start + len(data)] = data
        self.received[start:start + len(data)] = bytes([1]) * len(data)
        return b'', 0x9000

    def process(self, cla, ins, p1, p2, data=b'', le=0):
        data = bytes(data)
        if any(type(value) is not int or not 0 <= value <= 255 for value in (cla, ins, p1, p2)):
            return b'', 0x6A80
        if cla:
            return b'', 0x6E00
        if len(data) > 255 or type(le) is not int or not 0 <= le <= 65536:
            return b'', 0x6700
        if ins == 0xA4:
            if p1 == 4 and p2 in (0, 0x0C):
                self.reset()
                return b'', 0x9000 if data == AID else 0x6A82
            if p1 != 0 or p2 not in (0, 0x0C):
                return b'', 0x6A86
            self.selected = data if data in (CC_FILE, NDEF_FILE) else None
            return b'', 0x9000 if self.selected else 0x6A82
        if ins == 0xD6:
            return self.update(p1 * 256 + p2, data) if not p1 & 0x80 and not le else (b'', 0x6B00)
        if ins != 0xB0:
            return b'', 0x6D00
        if data or not le:
            return b'', 0x6700
        if p1 & 0x80:
            return b'', 0x6B00
        if self.selected is None:
            return b'', 0x6986
        if le > MAX_READ:
            return b'', 0x6CF0
        content = self.cc if self.selected == CC_FILE else (
            b'\0\0' if self.pending is not None else len(self.message).to_bytes(2, 'big') + self.message)
        offset = p1 * 256 + p2
        if offset >= len(content):
            return b'', 0x6B00
        part = content[offset:offset + le]
        return part, 0x9000 if len(part) == le else 0x6282
