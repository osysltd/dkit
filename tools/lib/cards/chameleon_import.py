"""Validate declared native slot formats before any Chameleon write."""
import hashlib
import json
import os
import re
import struct
from lib.cards import capture, carddump, desfire_image as df, emv_image as emv, origins


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def desfire(data, config):
    need(len(data) == df.MEMORY_SIZE and struct.unpack_from('<H', data)[0] == df.MAGIC, 'invalid DESFire native image header')
    expected = {'MF_DESFIRE': 0, 'MF_DESFIRE_2KEV1': 1, 'MF_DESFIRE_4KEV1': 1, 'MF_DESFIRE_4KEV2': 2}
    need(data[53] == expected[config] and 1 <= data[32] <= 20, 'DESFire generation or ATS does not match the selected format')
    need(0 < data[54] <= df.HEAP_BLOCKS and data[55] <= data[54], 'invalid DESFire native capacity')
    allocated = {n + 1 for n in range(df.HEAP_BLOCKS) if data[df.MAP_ADDR + n // 8] >> (n % 8) & 1}
    used, aids, picc_keys, descriptors = set(), set(), 0, 0

    def claim(first, count):
        blocks = set(range(first, first + count))
        need(1 <= first and count > 0 and first + count <= df.HEAP_BLOCKS + 1, 'DESFire allocation outside the image')
        need(blocks <= allocated and not blocks & used, 'DESFire allocation is missing or overlaps another object')
        used.update(blocks)
        return df.HEAP_ADDR + (first - 1) * df.BLOCK_SIZE

    need(data[df.APP_ADDR] == 1, 'DESFire master application is missing')
    for number in range(df.APP_COUNT):
        offset = df.APP_ADDR + number * df.APP_SIZE
        active = data[offset]
        need(active in (0, 1), 'invalid DESFire application flag')
        if not active:
            continue
        aid = data[offset + 1:offset + 4]
        need(aid not in aids and (aid == bytes(3)) == (number == 0), 'invalid or duplicate DESFire application identifier')
        aids.add(aid)
        keys, key_block, file_block = data[offset + 5:offset + 8]
        need(1 <= keys & 15 <= df.KEY_COUNT and keys & 0xC0 != 0xC0 and not keys & 0x10, 'invalid DESFire key layout')
        blocks = df.key_blocks(keys)
        claim(key_block, blocks)
        if number == 0:
            picc_keys = blocks
        name_length = data[offset + 10]
        need(name_length == 255 or name_length <= 16, 'invalid DESFire application name length')
        files = set()
        while file_block:
            address = claim(file_block, 1)
            descriptors += 1
            next_block, identifier, kind, mode = data[address:address + 4]
            first, count, pending = data[address + 8:address + 11]
            need(identifier < df.FILE_COUNT and identifier not in files and len(files) < df.FILE_COUNT,
                 'invalid or duplicate DESFire file identifier')
            need(kind in range(5) and mode in (0, 1, 3), 'unsupported DESFire file layout')
            need(pending == 0, 'pending DESFire transactions must be resolved on the source device before import')
            files.add(identifier)
            if kind in (df.FILE_STANDARD, df.FILE_BACKUP):
                length = struct.unpack_from('<H', data, address + 11)[0]
                required = max(1 if kind == df.FILE_STANDARD else 2, df.blocks_for(length) * (2 if kind == df.FILE_BACKUP else 1))
            elif kind == df.FILE_VALUE:
                required = 1
            else:
                size, maximum, records, start = struct.unpack_from('<HHHH', data, address + 11)
                need(size > 0 and maximum > 0 and records <= maximum and start < maximum, 'invalid DESFire record bounds')
                required = max(1, df.blocks_for(size * maximum))
            need(required <= count, 'DESFire file storage is shorter than its declared length')
            claim(first, count)
            file_block = next_block
    need(used == allocated and len(used) - picc_keys - descriptors == data[55], 'DESFire allocation map or usage counter is inconsistent')


def emv_read_phase(data):
    need(len(data) == emv.MEMORY_SIZE and struct.unpack_from('<H', data)[0] == emv.MAGIC, 'invalid EMV read-phase image header')
    need(1 <= data[11] <= 20 and data[12] == data[11], 'invalid EMV activation parameters')
    position = emv.PPSE_OFFSET
    def take(count):
        nonlocal position
        need(count >= 0 and position + count <= len(data), 'truncated EMV read-phase image')
        value = data[position:position + count]
        position += count
        return value
    def field():
        length = struct.unpack('<H', take(2))[0]
        need(length <= emv.FIELD_MAX, 'EMV response exceeds the native format limit')
        return take(length)
    field()
    count = take(1)[0]
    need(count <= emv.APP_COUNT, 'too many EMV applications')
    applications = set()
    for _ in range(count):
        length = take(1)[0]
        need(1 <= length <= emv.AID_MAX, 'invalid EMV application identifier length')
        aid = take(length)
        need(aid not in applications, 'duplicate EMV application identifier')
        applications.add(aid)
        field()
        field()
        records, seen = take(1)[0], set()
        need(records <= emv.RECORD_COUNT, 'too many EMV records')
        for _ in range(records):
            sfi, number = take(2)
            need(1 <= sfi <= 30 and number > 0 and (sfi, number) not in seen, 'invalid or duplicate EMV record')
            seen.add((sfi, number))
            field()


def validate(data, config, kinds=None):
    need(isinstance(data, (bytes, bytearray, memoryview)) and isinstance(config, str), 'native data and configuration must be explicit')
    data = bytes(data)
    classic = re.fullmatch(r'MF_CLASSIC_(MINI_4B|1K(?:_7B)?|4K(?:_7B)?)', config)
    if classic:
        required = 320 if classic[1] == 'MINI_4B' else 1024 if classic[1].startswith('1K') else 4096
        need(len(data) == required, 'Classic image does not match the selected card size')
        for first, blocks in carddump.sectors(data):
            address = (first + len(blocks) - 1) * 16
            if None in carddump.access(blocks[-1]):
                need(kinds is not None and all(kind == 'unread' for kind in kinds[address + 6:address + 9]),
                     'Classic access bytes are damaged without recorded unread provenance')
        return 'mifare_classic'
    if config.startswith('MF_ULTRALIGHT') or config in ('NTAG213', 'NTAG215', 'NTAG216'):
        sizes = {'NTAG213': 180, 'NTAG215': 540, 'NTAG216': 924}
        need(len(data) % 4 == 0 and len(data) // 4 in carddump.SIZES, 'invalid Type 2 native image size')
        need(config not in sizes or len(data) == sizes[config], 'Type 2 image does not match the selected card size')
        need(carddump.xor(data[:4]) == 0x88 and carddump.xor(data[4:9]) == 0, 'invalid Type 2 UID check bytes')
        return 'type2'
    if config in ('MF_DESFIRE', 'MF_DESFIRE_2KEV1', 'MF_DESFIRE_4KEV1', 'MF_DESFIRE_4KEV2'):
        desfire(data, config)
        return 'desfire'
    if config == 'EMV_REPLAY':
        emv_read_phase(data)
        return 'emv_read_phase'
    raise ValueError('native import format is not supported for the selected configuration')


def load(path, config, size):
    path = os.path.abspath(os.path.expanduser(path))
    with capture.private_file(path) as file:
        data = file.read(65537)
    need(type(size) is int and 0 < size <= 65536 and len(data) == size, 'image size does not match the selected slot')
    kinds, provenance = None, 'format_validated_origin_unknown'
    sidecar = origins.beside(path)
    if os.path.lexists(sidecar):
        with capture.private_file(sidecar) as file:
            raw = file.read(origins.MOST + 1)
        need(len(raw) <= origins.MOST, 'origins sidecar is too large')
        meta = json.loads(raw, object_pairs_hook=capture.pairs)
        need(isinstance(meta, dict) and set(meta) == origins.FIELDS, 'unknown origins sidecar fields')
        need(all(isinstance(part, dict) and set(part) == {'offset', 'length', 'origin'} for part in meta.get('ranges', [])),
             'unknown origins range fields')
        kinds = origins.check(meta, data)
        provenance = 'origins_verified'
    manifest = os.path.join(os.path.dirname(os.path.dirname(path)), 'capture.json')
    record = None
    if os.path.basename(os.path.dirname(path)) == 'artifacts' and os.path.lexists(manifest):
        record = capture.load(manifest)
        matching = [item for item in record['artifacts'] if os.path.join(os.path.dirname(manifest), item['path']) == path]
        need(len(matching) == 1 and matching[0]['role'] == 'native_image', 'artifact is not a native slot image')
        need(matching[0]['sha256'] == hashlib.sha256(data).hexdigest(), 'native artifact changed after verification')
        provenance = 'capture_verified'
    kind = validate(data, config, kinds)
    if record:
        allowed = {'type2': ('type2', 'ntag215'), 'mifare_classic': ('mifare_classic',),
                   'desfire': ('desfire',), 'emv_read_phase': ('emv_read_phase',)}
        need(record['application']['kind'] in allowed[kind], 'capture application does not match the selected slot format')
    return data, provenance
