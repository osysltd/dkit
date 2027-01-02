"""Bounded in-memory newc and legacy-LZ4 formats; no filesystem extraction."""
import ctypes
from dataclasses import dataclass
import hashlib
import re
import stat
import struct

from inputs import require

MAX_ARCHIVE = 512 << 20
MAX_ENTRIES = 100000
BLOCK = 8 << 20
MAGIC = b'\x02\x21\x4c\x18'


def identity(data):
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def path(value):
    require(isinstance(value, str) and value and '\\' not in value and
            all(character.isprintable() and not character.isspace() for character in value), 'unsafe CPIO path')
    while value.startswith('./'):
        value = value[2:]
    require(value == '.' or (not value.startswith('/') and
            all(part not in ('', '.', '..') and len(part.encode()) <= 255 for part in value.split('/'))),
            'unsafe CPIO path')
    return value


@dataclass(frozen=True)
class Member:
    name: str
    fields: tuple
    data: bytes
    raw: bytes
    lead: bytes

    @property
    def mode(self):
        return self.fields[1]

    def replace(self, data):
        require(stat.S_ISREG(self.mode) and self.fields[4] == 1, 'cannot replace linked/nonregular CPIO member')
        header = bytearray(self.lead)
        header[54:62] = ('%08x' % len(data)).encode()
        if header[:6] == b'070702':
            header[102:110] = ('%08x' % (sum(data) & 0xffffffff)).encode()
        return bytes(header) + data + b'\0' * (-len(data) % 4)


@dataclass(frozen=True)
class Archive:
    members: tuple
    trailer: bytes
    padding: bytes

    def images(self):
        return {member.name: member for member in self.members}

    def joined(self, entries):
        data = b''.join(entries) + self.trailer + self.padding
        require(len(data) <= MAX_ARCHIVE, 'rebuilt CPIO exceeds budget')
        return data


def cpio(data):
    require(type(data) is bytes and 0 < len(data) <= MAX_ARCHIVE, 'invalid CPIO archive size')
    offset, members, names, name_budget = 0, [], set(), 0
    while offset < len(data):
        begin = offset
        require(len(members) <= MAX_ENTRIES and len(data) - offset >= 110, 'truncated/excessive CPIO headers')
        header = data[offset:offset + 110]
        require(header[:6] in (b'070701', b'070702') and re.fullmatch(b'[0-9a-fA-F]{104}', header[6:]),
                'unsupported CPIO header')
        fields = tuple(int(header[6 + index * 8:14 + index * 8], 16) for index in range(13))
        size, namesize = fields[6], fields[11]
        require(1 <= namesize <= 4096 and size <= MAX_ARCHIVE, 'CPIO member exceeds budget')
        name_end = offset + 110 + namesize
        payload = (name_end + 3) & ~3
        end = payload + size
        offset = (end + 3) & ~3
        require(offset <= len(data), 'truncated CPIO member')
        rawname = data[begin + 110:name_end]
        require(rawname[-1:] == b'\0' and b'\0' not in rawname[:-1] and
                not any(data[name_end:payload]) and not any(data[end:offset]), 'invalid CPIO name/padding')
        try:
            name = rawname[:-1].decode('utf-8', 'strict')
        except UnicodeError as error:
            raise ValueError('invalid CPIO UTF-8 name') from error
        content = data[payload:end]
        if header[:6] == b'070702':
            require(sum(content) & 0xffffffff == fields[12], 'CPIO checksum differs')
        else:
            require(fields[12] == 0, 'newc checksum must be zero')
        if name == 'TRAILER!!!':
            require(size == 0 and not any(data[offset:]), 'multiple CPIO archives or nonzero trailer data')
            return Archive(tuple(members), data[begin:offset], data[offset:])
        name = path(name)
        require(name not in names and fields[4] > 0, 'duplicate CPIO member or invalid link count')
        require(stat.S_IFMT(fields[1]) in (stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK, stat.S_IFCHR,
                                         stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK), 'unknown CPIO member type')
        require(name != '.' or stat.S_ISDIR(fields[1]), 'CPIO root must be a directory')
        require(not stat.S_ISDIR(fields[1]) or not size, 'CPIO directory has payload')
        name_budget += namesize
        require(name_budget <= 16 << 20, 'CPIO names exceed budget')
        names.add(name)
        members.append(Member(name, fields, content, data[begin:offset], data[begin:payload]))
    raise ValueError('CPIO trailer missing')


class LegacyLz4:
    def __init__(self):
        self.library = ctypes.CDLL('liblz4.so.1')
        self.library.LZ4_decompress_safe.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        self.library.LZ4_decompress_safe.restype = ctypes.c_int
        self.library.LZ4_compressBound.argtypes = [ctypes.c_int]
        self.library.LZ4_compressBound.restype = ctypes.c_int
        self.library.LZ4_compress_default.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        self.library.LZ4_compress_default.restype = ctypes.c_int
        self.library.LZ4_versionString.restype = ctypes.c_char_p
        self.version = self.library.LZ4_versionString().decode('ascii')

    def decode(self, data):
        require(type(data) is bytes and data.startswith(MAGIC) and len(data) <= MAX_ARCHIVE,
                'expected bounded legacy-LZ4 stream')
        output, offset, total = [], 4, 0
        while offset < len(data):
            require(offset + 4 <= len(data), 'truncated legacy-LZ4 size')
            size = struct.unpack_from('<I', data, offset)[0]
            offset += 4
            require(0 < size <= self.library.LZ4_compressBound(BLOCK) and offset + size <= len(data),
                    'invalid legacy-LZ4 block length')
            source = ctypes.create_string_buffer(data[offset:offset + size])
            target = ctypes.create_string_buffer(BLOCK)
            length = self.library.LZ4_decompress_safe(source, target, size, BLOCK)
            require(length > 0, 'legacy-LZ4 block rejected')
            total += length
            require(total <= MAX_ARCHIVE, 'legacy-LZ4 expansion exceeds budget')
            output.append(target.raw[:length])
            offset += size
        require(output, 'empty legacy-LZ4 stream')
        return b''.join(output)

    def encode(self, data):
        require(type(data) is bytes and 0 < len(data) <= MAX_ARCHIVE, 'invalid legacy-LZ4 source size')
        output, total = [MAGIC], 4
        for offset in range(0, len(data), BLOCK):
            value = data[offset:offset + BLOCK]
            source = ctypes.create_string_buffer(value)
            capacity = self.library.LZ4_compressBound(len(value))
            target = ctypes.create_string_buffer(capacity)
            size = self.library.LZ4_compress_default(source, target, len(value), capacity)
            require(size > 0, 'legacy-LZ4 compression rejected')
            total += 4 + size
            require(total <= MAX_ARCHIVE, 'legacy-LZ4 output exceeds budget')
            output += [struct.pack('<I', size), target.raw[:size]]
        result = b''.join(output)
        require(self.decode(result) == data, 'legacy-LZ4 roundtrip differs')
        return result
