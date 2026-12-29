# NDEF, the data of NFC tags: links, texts, Wi-Fi networks. Reads and builds it.
from dataclasses import dataclass
from typing import NamedTuple, Optional

PREFIXES = ('', 'http://www.', 'https://www.', 'http://', 'https://', 'tel:', 'mailto:', 'ftp://anonymous:anonymous@', 'ftp://ftp.',
            'ftps://', 'sftp://', 'smb://', 'nfs://', 'ftp://', 'dav://', 'news:', 'telnet://', 'imap:', 'rtsp://', 'urn:', 'pop:',
            'sip:', 'sips:', 'tftp:', 'btspp://', 'btl2cap://', 'btgoep://', 'tcpobex://', 'irdaobex://', 'file://', 'urn:epc:id:',
            'urn:epc:tag:', 'urn:epc:pat:', 'urn:epc:raw:', 'urn:epc:', 'urn:nfc:')
WIFI = b'application/vnd.wfa.wsc'
SAFETY = {1: 'open', 2: 'WPA', 8: 'WPA2 for companies', 0x10: 'WPA with login', 0x20: 'WPA2', 0x22: 'WPA and WPA2'}

def clean(text): # a tag must not send commands to the terminal
    return ''.join(c if c.isprintable() else ' ' if c in '\r\n\t' else '.' for c in text)

@dataclass(frozen=True)
class Problem: # why NFC data is not complete, and where
    code: str
    offset: int
    text: str

    def __str__(self):
        return '%s, at byte %d' % (self.text, self.offset)

class Field(NamedTuple): # the NDEF field of a tag. message is None if there is none, b'' if it is empty
    start: int
    message: Optional[bytes]
    problem: Optional[Problem]

def find(area, whole=True): # the first NDEF field in the pages after the header. whole: no page is missing
    i = 0
    while i < len(area):
        start, tag = i, area[i]
        i += 1
        if tag == 0:
            continue
        if tag == 0xFE:
            return Field(start, None, None)
        head = area[i:i + (3 if area[i:i + 1] == b'\xff' else 1)]
        if not head or len(head) == 1 and head[0] == 255 or len(head) == 2:
            return Field(start if tag == 3 else len(area), None, Problem('invalid_length', i, 'the length of a field is cut off'))
        size = head[0] if len(head) == 1 else int.from_bytes(head[1:], 'big')
        i += len(head)
        if i + size > len(area):
            text = 'the %s field has %d bytes, only %d are there' % ('NFC data' if tag == 3 else 'first', size, len(area) - i)
            return Field(start, area[i:], Problem('incomplete_field', len(area), text)) if tag == 3 else Field(
                len(area), None, Problem('invalid_length', i, text))
        if tag == 3:
            return Field(start, area[i:i + size], None)
        i += size
    return Field(len(area), None, None if whole else Problem('incomplete_field', len(area), 'the rest of the tag was not read'))

def records(message): # ([(kind of the type 0-7, type, id, data)], the first problem or None)
    out, i, parts, problem = [], 0, None, None
    while i < len(message):
        start, flags, short = i, message[i], message[i] & 0x10
        i += 3 if short else 6
        if i + bool(flags & 8) > len(message):
            return out, problem or Problem('truncated_record', start, 'a record is cut off in its header')
        type_size = message[start + 1]
        size = message[start + 2] if short else int.from_bytes(message[start + 2:start + 6], 'big')
        id_size = 0
        if flags & 8:
            id_size = message[i]
            i += 1
        if i + type_size + id_size + size > len(message):
            return out, problem or Problem('truncated_record', start, 'a record needs %d bytes, only %d are there' % (
                type_size + id_size + size, len(message) - i))
        kind, name = message[i:i + type_size], message[i + type_size:i + type_size + id_size]
        i += type_size + id_size
        data = message[i:i + size]
        i += size
        if (flags & 7 == 6) != bool(parts): # a piece without a beginning, or a beginning without the next piece
            problem = problem or Problem('missing_fragment', start, 'a piece of a record is missing')
            parts = None
        if flags & 7 != 6:
            parts = [flags & 7, kind, name, data]
        elif parts: # one more piece of the record before
            parts[3] += data
        if parts and not flags & 0x20: # no more pieces follow
            out.append(tuple(parts))
            parts = None
        if flags & 0x40:
            if parts:
                problem = problem or Problem('missing_fragment', i, 'the last piece of a record is missing')
            return out, problem
    if message:
        problem = problem or Problem('missing_fragment' if parts else 'missing_end', len(message), 'the data ends before its last record')
    return out, problem

def fields(data): # the fields of a Wi-Fi record, those inside of a network too
    i = 0
    while i + 4 <= len(data):
        tag, size = int.from_bytes(data[i:i + 2], 'big'), int.from_bytes(data[i + 2:i + 4], 'big')
        value = data[i + 4:i + 4 + size]
        i += 4 + size
        if tag == 0x100E:
            yield from fields(value)
        else:
            yield tag, value

def describe(record): # lines for the screen
    form, kind, _, data = record
    if form == 0:
        return ['Empty']
    if (form, kind) == (1, b'U') and data:
        prefix = PREFIXES[data[0]] if data[0] < len(PREFIXES) else ''
        return ['Link: ' + clean(prefix + data[1:].decode('utf-8', 'replace'))]
    if (form, kind) == (1, b'T') and data:
        at = 1 + (data[0] & 63)
        if at > len(data):
            return ['Text, damaged: its language is longer than the record']
        text = data[at:].decode('utf-16' if data[0] & 128 else 'utf-8', 'replace')
        return ['Text (%s): %s' % (clean(data[1:at].decode('latin-1')), clean(text))]
    if (form, kind) == (1, b'Sp'):
        inner, problem = records(data)
        return ['Smart poster:'] + ['  ' + line for r in inner if r[1] != b'Sp' for line in describe(r)] + (
            ['  Not complete: %s' % problem] if problem else [])
    if (form, kind) == (2, WIFI):
        found = dict(fields(data))
        text = lambda tag: clean(found.get(tag, b'').decode('utf-8', 'replace'))
        safety = int.from_bytes(found.get(0x1003, b''), 'big')
        return ['Wi-Fi: %s, %s, password: %s' % (text(0x1045), SAFETY.get(safety, 'protection %X' % safety), text(0x1027) or '-')]
    name = clean(kind.decode('latin-1'))
    if (form, kind) == (4, b'android.com:pkg'):
        return ['Android app: ' + clean(data.decode('latin-1'))]
    if form == 2 and (kind.lower().startswith(b'text/') or kind.lower().endswith((b'json', b'xml'))):
        return [name + ':'] + ['  ' + clean(line) for line in data.decode('utf-8', 'replace').splitlines()]
    if form == 3:
        return ['Link: ' + name]
    return ['%s, %d bytes: %s%s' % (name or 'Unknown', len(data), data[:32].hex().upper(), ' ...' if len(data) > 32 else '')]

def link(url):
    data = url.encode()
    n = max((i for i, p in enumerate(PREFIXES) if data.startswith(p.encode())), key=lambda i: len(PREFIXES[i]))
    return 1, b'U', bytes([n]) + data[len(PREFIXES[n]):]

def text(words, language='en'):
    return 1, b'T', bytes([len(language)]) + language.encode() + words.encode()

def wifi(name, password): # WPA2, or open without a password
    field = lambda tag, value: tag.to_bytes(2, 'big') + len(value).to_bytes(2, 'big') + value
    safe = bool(password)
    return 2, WIFI, field(0x100E, field(0x1026, b'\1') + field(0x1045, name.encode()) + field(0x1003, b'\0\x20' if safe else b'\0\1')
        + field(0x100F, b'\0\x08' if safe else b'\0\1') + field(0x1027, password.encode()) + field(0x1020, b'\xff' * 6))

def message(form, kind, data): # with one record
    short = len(data) < 256
    return bytes([0xC0 | (0x10 if short else 0) | form, len(kind)]) + len(data).to_bytes(1 if short else 4, 'big') + kind + data

def field(message): # as it stands on a tag, with the end mark
    size = len(message)
    return b'\x03' + (bytes([size]) if size < 255 else b'\xff' + size.to_bytes(2, 'big')) + message + b'\xfe'
