# Build the flat 8192-byte MIFARE DESFire slot image that the ChameleonMini firmware loads
# (magic 0xDF05 at offset 0). The layout mirrors Application/DESFireCard/Store.c exactly, so a
# captured card can be written into a slot with UPLOAD and emulated, like a MIFARE Classic dump.
#
# All multi-byte values are little-endian; AVR packs structs with one-byte alignment, so there is
# no padding. Heap blocks are numbered from 1; block N lives at HEAP_ADDR + (N-1)*BLOCK_SIZE and
# its allocation bit is bit (N-1) of the map at MAP_ADDR. parse() replays the firmware's load and
# sanity checks (CardLoad, AppRead, FileLoad, KeyRead) so a built image can be verified offline.
import struct

MEMORY_SIZE = 0x2000
MAGIC = 0xDF05
APP_ADDR, APP_SIZE = 0x0080, 32
MAP_ADDR, HEAP_ADDR, BLOCK_SIZE = 0x0420, 0x0440, 32
HEAP_BLOCKS = (MEMORY_SIZE - HEAP_ADDR) // BLOCK_SIZE  # 222
APP_COUNT, KEY_COUNT, FILE_COUNT = 29, 14, 32
UID_OFFSET = 14

KEY_TYPE_MASK, KEY_TYPE_DES, KEY_TYPE_3K3DES, KEY_TYPE_AES = 0xC0, 0x00, 0x40, 0x80
APP_ISO_IDS = 0x20
FILE_STANDARD, FILE_BACKUP, FILE_VALUE, FILE_LINEAR, FILE_CYCLIC = range(5)

DEFAULT_ATS = bytes((0x06, 0x75, 0x00, 0x81, 0x02, 0x80))


def key_size(keys): # bytes per key for an app's key-type nibble (same as Store.c KeySize)
    return 24 if (keys & KEY_TYPE_MASK) == KEY_TYPE_3K3DES else 16


def blocks_for(byte_count): # Store.c BlocksFor: 0xFF if it cannot fit, else the ceil in blocks
    if byte_count > HEAP_BLOCKS * BLOCK_SIZE:
        return 0xFF
    return (byte_count + BLOCK_SIZE - 1) // BLOCK_SIZE


def key_blocks(keys): # Store.c KeyBlocks: a version byte in front of every key
    return blocks_for((keys & 0x0F) * (key_size(keys) + 1))


def folded_version(key, version): # Store.c KeyWrite: a DES/3DES version lives in the key's low bits
    for b in key[:8]:
        version = ((version << 1) | (b & 1)) & 0xFF
    return version


class Image:
    def __init__(self):
        self.mem = bytearray(MEMORY_SIZE)
        self.used = bytearray(HEAP_BLOCKS)  # index i is block i+1
        self.charged = 0

    def take(self, count, charge=True): # first of `count` free blocks in a row, 1-based; mark and zero them
        if count < 1 or count > HEAP_BLOCKS:
            raise ValueError('bad block count %d' % count)
        run = 0
        for i in range(HEAP_BLOCKS):
            run = 0 if self.used[i] else run + 1
            if run == count:
                first = i + 1 - count
                for j in range(first, first + count):
                    self.used[j] = 1
                if charge:
                    self.charged += count
                return first + 1  # 1-based block number
        raise ValueError('no room for %d blocks' % count)

    def block_addr(self, block): # 1-based, like Store.c BlockAddress
        return HEAP_ADDR + (block - 1) * BLOCK_SIZE

    def put(self, addr, data):
        self.mem[addr:addr + len(data)] = data

    def write_keys(self, key_block, keys, values): # versions in front, then the keys (Store.c KeyWrite)
        n, size = keys & 0x0F, key_size(keys)
        base = self.block_addr(key_block)
        for no in range(n):
            key = (values[no] if no < len(values) and values[no] is not None else bytes(size))
            if len(key) == 8: # a single DES key is stored as 2K3DES, both halves the same
                key = key * 2
            key = (key + bytes(size))[:size]
            if (keys & KEY_TYPE_MASK) == KEY_TYPE_AES:
                version = 0
            else:
                version = folded_version(key, 0)
            self.put(base + no, bytes((version,)))
            self.put(base + n + no * size, key)

    def write_app(self, no, app):
        self.put(APP_ADDR + no * APP_SIZE, app)


def _file_struct(f, data_block, blocks):
    head = struct.pack('<BBBB', f.get('next', 0), f['no'], f['type'], f.get('mode', 0))
    head += bytes((f.get('access', (0, 0))[0], f.get('access', (0, 0))[1]))
    head += bytes(f.get('isoid', (0, 0))[:2]) if f.get('isoid') else bytes(2)
    head += struct.pack('<BBB', data_block, blocks, 0)  # Data, Blocks, Pending
    t = f['type']
    if t in (FILE_STANDARD, FILE_BACKUP):
        tail = struct.pack('<H', f.get('size', len(f.get('data', b''))))
    elif t == FILE_VALUE:
        v = value_fields(f)
        tail = struct.pack('<iiB', v['lower'], v['upper'], v['limited'])
    else:
        r = f.get('record', {})
        tail = struct.pack('<HHHH', r.get('size', 1), r.get('max', 1), r.get('count', 0), r.get('first', 0))
    return head + (tail + bytes(9))[:9]  # the union is nine bytes


def value_fields(file):
    """The descriptor bounds and mutable ValueType data are distinct."""
    value = file.get('value')
    if not isinstance(value, dict) or set(value) != {'lower', 'upper', 'current', 'credit', 'limited'}:
        raise ValueError('incomplete value-file fields')
    if any(type(value[key]) is not int or not -(1 << 31) <= value[key] < (1 << 31)
           for key in ('lower', 'upper', 'current', 'credit')):
        raise ValueError('invalid signed value-file field')
    if not value['lower'] <= value['current'] <= value['upper'] or type(value['limited']) is not int or not 0 <= value['limited'] <= 3:
        raise ValueError('invalid value-file bounds or flags')
    return value


def _file_blocks(f): # data blocks a file needs (not counting its descriptor block)
    t = f['type']
    if t == FILE_STANDARD:
        return max(1, blocks_for(f.get('size', len(f.get('data', b'')))))
    if t == FILE_BACKUP:
        return max(2, 2 * blocks_for(f.get('size', len(f.get('data', b'')))))
    if t == FILE_VALUE:
        return 1
    r = f.get('record', {})
    return max(1, blocks_for(r.get('size', 1) * r.get('max', 1)))


def build(card):
    """Return the 8192-byte slot image for a captured DESFire card.

    card: {
      'version': 28 bytes of GetVersion (UID at [14:21]); 'atqa': 2 bytes; 'ats': the ATS with its
      length byte first; 'generation': 0/1/2; 'capacity': blocks (optional, else from the size byte);
      'picc': {'settings','keys','keytype','keyvalues'}; 'apps': [ {'aid','settings','keys','keytype',
      'iso_ids','isoid','name','keyvalues','files':[ {'no','type','mode','access','isoid','data'|'value'|'record'} ]} ] }
    Value fields are explicit: lower/upper descriptor bounds, current/credit data and limited flags.
    """
    img = Image()

    def make_app(no, spec, charge):
        keys = (spec.get('keys', 1) & 0x0F) | (spec.get('keytype', KEY_TYPE_DES) & KEY_TYPE_MASK)
        if spec.get('iso_ids'):
            keys |= APP_ISO_IDS
        key_block = img.take(key_blocks(keys), charge)
        img.write_keys(key_block, keys, spec.get('keyvalues', []))
        first_file = 0
        files = spec.get('files', [])
        descs = [img.take(1, False) for _ in files]  # firmware descriptors use uncharged heap
        for i, f in enumerate(files):
            nblocks = _file_blocks(f)
            data_block = img.take(nblocks, charge)
            f = dict(f, next=descs[i + 1] if i + 1 < len(descs) else 0)
            img.put(img.block_addr(descs[i]), _file_struct(f, data_block, nblocks))
            payload = f.get('data', b'')
            if f['type'] == FILE_VALUE:
                v = value_fields(f)
                payload = struct.pack('<iiiii', v['current'], v['credit'], v['current'], v['credit'], 0)
            img.put(img.block_addr(data_block), payload[:nblocks * BLOCK_SIZE])
        if descs:
            first_file = descs[0]
        name = spec.get('name', b'')
        app = struct.pack('<B', 1)  # Used
        app += bytes(spec.get('aid', (0, 0, 0))[:3]) if no else bytes(3)
        app += struct.pack('<BBBB', spec.get('settings', 0x0F), keys, key_block, first_file)
        app += bytes(spec.get('isoid', (0, 0))[:2]) if spec.get('isoid') else bytes(2)
        app += struct.pack('<B', len(name) if spec.get('iso_ids') and name else 0xFF)
        app += (bytes(name) + bytes(16))[:16]
        img.write_app(no, app)

    make_app(0, card.get('picc', {'keys': 1}), charge=False)  # the PICC master key is not charged
    for i, app in enumerate(card.get('apps', [])[:APP_COUNT - 1], start=1):
        make_app(i, app, charge=True)

    version = (bytes(card.get('version', b'')) + bytes(28))[:28]
    size_byte = version[5] if len(card.get('version', b'')) >= 6 else 0x18
    capacity = card.get('capacity') or (71 if size_byte == 0x16 else 152)
    if img.charged > capacity:
        raise ValueError('application data exceeds the declared card capacity')
    ats = bytes(card.get('ats') or DEFAULT_ATS)
    if not ats or not 1 <= ats[0] <= 20:
        ats = DEFAULT_ATS
    head = struct.pack('<H', MAGIC) + version
    head += (bytes(card.get('atqa', b'\x03\x44')) + bytes(2))[:2]
    head += (ats + bytes(20))[:20]
    head += struct.pack('<BBBB', card.get('config', 0), card.get('generation', 1) & 3, capacity, img.charged)
    head += bytes(25)  # DefaultKey: a blank key and version
    img.put(0, head)
    img.mem[MAP_ADDR:MAP_ADDR + (HEAP_BLOCKS + 7) // 8] = _pack_map(img.used)
    return bytes(img.mem)


def _pack_map(used):
    out = bytearray((HEAP_BLOCKS + 7) // 8)
    for i in range(HEAP_BLOCKS):
        if used[i]:
            out[i // 8] |= 1 << (i % 8)
    return bytes(out)


# ---- parse: replay the firmware's load and sanity checks, for round-trip verification ----

def parse(image):
    if len(image) < MEMORY_SIZE or struct.unpack_from('<H', image, 0)[0] != MAGIC:
        return None
    ats_len = image[32]
    card = {
        'version': bytes(image[2:30]),
        'uid': bytes(image[2 + UID_OFFSET:2 + UID_OFFSET + 7]),
        'atqa': bytes(image[30:32]),
        'ats': bytes(image[32:32 + (ats_len if 1 <= ats_len <= 20 else 1)]),
        'generation': min(image[53], 2),
        'capacity': image[54],
        'charged': image[55],
        'apps': [],
    }

    def block_addr(b):
        b = b if 1 <= b <= HEAP_BLOCKS else 1
        return HEAP_ADDR + (b - 1) * BLOCK_SIZE

    for no in range(APP_COUNT):
        off = APP_ADDR + no * APP_SIZE
        used, aid = image[off], bytes(image[off + 1:off + 4])
        settings, keys, key_block, first_file = image[off + 4:off + 8]
        isoid = bytes(image[off + 8:off + 10])
        name_len = image[off + 10]
        if not used:
            continue
        n = keys & 0x0F
        if n == 0 or n > KEY_COUNT or key_block > HEAP_BLOCKS + 1 - key_blocks(keys):
            keys, key_block, n = (keys & 0xF0) | 1, 1, 1
        size = key_size(keys)
        kbase = block_addr(key_block)
        keyvers = [image[kbase + i] for i in range(n)]
        keyvals = [bytes(image[kbase + n + i * size:kbase + n + (i + 1) * size]) for i in range(n)]
        files, block = [], first_file
        seen = set()
        while 1 <= block <= HEAP_BLOCKS and block not in seen:
            seen.add(block)
            fo = block_addr(block)
            nxt, fno, ftype, mode = image[fo:fo + 4]
            access = bytes(image[fo + 4:fo + 6])
            fisoid = bytes(image[fo + 6:fo + 8])
            data_block, fblocks, pending = image[fo + 8:fo + 11]
            rec = dict(zip(('size', 'max', 'count', 'first'), struct.unpack_from('<HHHH', image, fo + 11)))
            size_std = struct.unpack_from('<H', image, fo + 11)[0]
            f = {'no': fno, 'type': ftype, 'mode': mode, 'access': tuple(access), 'isoid': fisoid}
            if ftype in (FILE_STANDARD, FILE_BACKUP):
                f['size'] = size_std
                f['data'] = bytes(image[block_addr(data_block):block_addr(data_block) + size_std])
            elif ftype == FILE_VALUE:
                f['value'] = dict(zip(('lower', 'upper', 'limited'), struct.unpack_from('<iiB', image, fo + 11)))
                f['value'].update(zip(('current', 'credit'), struct.unpack_from('<ii', image, block_addr(data_block))))
            else:
                f['record'] = rec
            files.append(f)
            block = nxt
        app = {'used': 1, 'aid': aid, 'settings': settings, 'keys': n,
               'keytype': keys & KEY_TYPE_MASK, 'iso_ids': bool(keys & APP_ISO_IDS),
               'isoid': isoid, 'name_len': name_len, 'key_versions': keyvers, 'keyvalues': keyvals, 'files': files}
        if no == 0:
            card['picc'] = app
        else:
            card['apps'].append(app)
    return card
