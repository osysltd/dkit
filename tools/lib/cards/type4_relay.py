"""Read-only Type 4/NDEF relay. No other AID, write or authentication is forwarded."""
from lib.cards import apdu, type4

MAX_READ, MAX_CC = 128, 512


class Tag:
    def __init__(self, source, reader_log):
        self.source, self.reader_log = source, reader_log
        self.selected = None
        self.broken = False
        self.denied = self.forwarded = 0
        self._select_application()
        self._select_file(type4.CC_FILE)
        size = int.from_bytes(self._read(0, 2), 'big')
        if not 15 <= size <= MAX_CC:
            raise ValueError('unsupported source Capability Container size')
        header = self._read(0, 7)
        source_limit = int.from_bytes(header[3:5], 'big')
        if not source_limit:
            raise ValueError('invalid source read limit')
        chunk = min(MAX_READ, source_limit)
        cc = b''.join(self._read(offset, min(chunk, size - offset)) for offset in range(0, size, chunk))
        details = type4.container(cc)
        self.file, self.capacity = details['file'], details['size']
        if self.file == type4.CC_FILE or self.file in (b'\0\0', b'\xFF\xFF'):
            raise ValueError('invalid source NDEF file identifier')
        self.max_read = min(MAX_READ, details['max_read'])
        # Advertise only this public NDEF file and the read-only relay contract.
        self.cc = b'\0\x0f\x20' + self.max_read.to_bytes(2, 'big') + bytes.fromhex('00FF0406') + self.file + self.capacity.to_bytes(2, 'big') + b'\0\xFF'
        self._select_file(self.file)
        if int.from_bytes(self._read(0, 2), 'big') > self.capacity - 2:
            raise ValueError('source NDEF length exceeds its declared file')
        self.reset()

    def _exchange(self, command):
        if self.broken:
            raise RuntimeError('source failed; start a new explicit relay session')
        try:
            response = bytes(self.source(command))
            if not 2 <= len(response) <= MAX_CC + 2:
                raise ValueError('invalid source response')
        except BaseException:
            self.broken = True
            raise
        self.forwarded += 1
        return response[:-2], int.from_bytes(response[-2:], 'big')

    def _process(self, cla, ins, p1, p2, data, le):
        def denied(status):
            self.denied += 1
            return status.to_bytes(2, 'big')
        if cla:
            return denied(0x6E00)
        if ins == 0xA4:
            self.selected = None
            if p2 not in (0, 0x0C) or le:
                return denied(0x6A86)
            if p1 == 4 and data == type4.AID:
                self._select_application()
                return b'\x90\0'
            if p1 != 0 or data not in (type4.CC_FILE, self.file):
                return denied(0x6A82)
            if data == self.file:
                self._select_file(data)
            self.selected = data
            return b'\x90\0'
        if ins != 0xB0:
            return denied(0x6D00)
        if data or not le:
            return denied(0x6700)
        if p1 & 0x80 or self.selected is None:
            return denied(0x6986)
        if le > self.max_read:
            return denied(0x6C00 | self.max_read)
        offset = (p1 << 8) | p2
        size = len(self.cc) if self.selected == type4.CC_FILE else self.capacity
        if offset >= size:
            return denied(0x6B00)
        length = min(le, size - offset)
        if self.selected == type4.CC_FILE:
            data, status = self.cc[offset:offset + length], 0x9000 if length == le else 0x6282
        else:
            data, status = self._exchange(apdu.encode(0, 0xB0, p1, p2, le=length))
            if len(data) > length or status == 0x9000 and len(data) != length:
                self.broken = True
                raise ValueError('source response does not match the requested NDEF range')
        return data + status.to_bytes(2, 'big')

    def _select_application(self):
        _, status = self._exchange(apdu.encode(0, 0xA4, 4, 0, type4.AID))
        if status != 0x9000:
            raise ValueError('source does not expose a public NDEF application')

    def _select_file(self, file):
        _, status = self._exchange(apdu.encode(0, 0xA4, 0, 0x0C, file))
        if status != 0x9000:
            raise ValueError('source NDEF file cannot be selected without authentication')

    def _read(self, offset, length):
        data, status = self._exchange(apdu.encode(0, 0xB0, offset >> 8, offset & 255, le=length))
        if status not in (0x9000, 0x6282) or len(data) != length:
            raise ValueError('source NDEF data is unavailable or incomplete')
        return data

    def reset(self):
        self.selected = None
        self._select_application()

    def process(self, cla, ins, p1, p2, data=b'', le=0):
        if any(type(value) is not int or not 0 <= value <= 255 for value in (cla, ins, p1, p2)):
            return b'', 0x6A80
        if type(le) is not int or not 0 <= le <= 256 or len(data) > 255:
            return b'', 0x6700
        command = apdu.encode(cla, ins, p1, p2, bytes(data), le)
        response = self.reader_log.exchange(command, lambda: self._process(cla, ins, p1, p2, bytes(data), le))
        return response[:-2], int.from_bytes(response[-2:], 'big')
