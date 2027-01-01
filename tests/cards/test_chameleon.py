# Tests the auto mode of chameleon.py against a simulated MIFARE Classic card, without a device.
import glob, os, random, re, sys, tempfile, types

fake = types.ModuleType('serial'); fake.Serial = object; fake.SerialException = Exception
fake.tools = types.ModuleType('serial.tools'); lp = types.ModuleType('serial.tools.list_ports'); lp.comports = lambda: []
fake.tools.list_ports = lp
sys.modules['serial'] = fake; sys.modules['serial.tools'] = fake.tools; sys.modules['serial.tools.list_ports'] = lp

random.seed(1)
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tools', 'apps', 'cards', 'chameleon.py')
sys.path.insert(0, os.path.join(os.path.dirname(SRC), '..', '..')); sys.dont_write_bytecode = True
code = open(SRC, encoding='utf-8').read()
code = code[:code.index('def cli():')]  # drop the part that opens the serial port
OUT = tempfile.mkdtemp(); os.environ['OUT'] = OUT
ns = {'__name__': 'cham', '__file__': SRC}
exec(compile(code, SRC, 'exec'), ns)
Failed = ns['Failed']

class _Proxy(ns['Device']):  # slot_manager and frame drive whatever command/send/receive/port/OUT the test injects
    @property
    def port(self): return ns.get('port')
    @port.setter
    def port(self, value): pass
    @property
    def OUT(self): return ns.get('OUT')
    @OUT.setter
    def OUT(self, value): pass
    def command(self, t): return ns['command'](t)
    def send(self, t, d): return ns['send'](t, d)
    def receive(self, t): return ns['receive'](t)
ns['device'] = _Proxy()

def images():
    return glob.glob(OUT + '/auto/captures/*/artifacts/*.bin')

# a simulated Mini (5 sectors), 1K (16 sectors) or 4K (40 sectors) card
def make_card(sectors):
    last_first = 4 * (sectors - 1) if sectors - 1 < 32 else 128 + 16 * (sectors - 33)
    size = (last_first + (4 if sectors - 1 < 32 else 16)) * 16
    mem = bytearray(size)
    keys = {}
    for s in range(sectors):
        first = 4 * s if s < 32 else 128 + 16 * (s - 32)
        cnt = 4 if s < 32 else 16
        kA = bytes(random.randrange(256) for _ in range(6)); kB = bytes(random.randrange(256) for _ in range(6))
        keys[s] = (kA, kB)
        for b in range(cnt - 1):
            mem[(first + b) * 16:(first + b) * 16 + 16] = bytes(random.randrange(256) for _ in range(16))
        acc = bytes((0xFF, 0x07, 0x80, random.randrange(256)))
        mem[(first + cnt - 1) * 16:(first + cnt - 1) * 16 + 16] = kA + acc + kB
    return bytes(mem), keys

def sim(sectors, uid='AABBCCDD', sak='08'):
    mem, keys = make_card(sectors)
    state = {'setting': '1', 'config': 'HF_READER', 'configs': {'1': 'HF_READER'}, 'uploaded': {}}
    def block_of(block):
        return next(s for s in keys if (sector_first(s) <= block < sector_first(s) + (4 if s < 32 else 16)))
    def sector_first(s):
        return 4 * s if s < 32 else 128 + 16 * (s - 32)
    def command(text):
        t = text.strip()
        if t == 'CONFIG=?': return 'NONE,HF_READER,ISO14443A_SNIFF,MF_CLASSIC_MINI_4B,MF_CLASSIC_1K,MF_CLASSIC_1K_7B,MF_CLASSIC_4K,MF_CLASSIC_4K_7B,MF_DETECTION_1K'
        if t == 'SETTING?': return state['setting']
        if t.startswith('SETTING='):
            if not 1 <= int(t[8:]) <= 8: raise Failed('invalid parameter')
            state['setting'] = t[8:]; state['config'] = state['configs'].get(t[8:], 'NONE'); return None
        if t == 'CONFIG?': return state['configs'].get(state['setting'], 'NONE')
        if t.startswith('CONFIG='): state['config'] = t[7:]; state['configs'][state['setting']] = t[7:]; return None
        if t == 'MEMSIZE?': return str(320 if 'MINI' in state['config'] else 1024 if '1K' in state['config'] else 4096 if '4K' in state['config'] else 0)
        if t in ('STORE', 'LEDGREEN=CODEC_RX') or t.startswith('LEDGREEN='): return None
        if t == 'LEDGREEN?': return 'POWERED'
        if t == 'VERSION?': return 'sim'
        if t == 'UID?': return uid
        if t.startswith('CHECK_KEYS'):
            arg = t.split()[1]; kind = int(arg[:2], 16); block = int(arg[2:4], 16)
            ks = [bytes.fromhex(arg[4 + 12 * i:16 + 12 * i]) for i in range((len(arg) - 4) // 12)]
            real = keys[block_of(block)][kind & 1]
            for i, k in enumerate(ks):
                if k == real: return '%s %s %d' % (uid, sak, i)
            return '%s %s NONE' % (uid, sak)
        if t.startswith('READ_MF'):
            arg = t.split()[1]; kind = int(arg[:2], 16); first = int(arg[2:4], 16); cnt = int(arg[4:6], 16); key = bytes.fromhex(arg[6:18])
            s = block_of(first)
            if key != keys[s][kind & 1]: return 'NO DATA'
            out = b''
            for b in range(first, first + cnt):
                blk = mem[b * 16:b * 16 + 16]
                if b == sector_first(s) + (4 if s < 32 else 16) - 1:  # trailer read hides key A
                    blk = b'\0' * 6 + blk[6:]
                out += blk
            return out.hex().upper()
        raise Failed('unknown command ' + t)
    def send(text, data):
        if text == 'UPLOAD': state['uploaded'][state['setting']] = bytes(data)
    ns['receive'] = lambda _: state['uploaded'].get(state['setting'], bytes(int(command('MEMSIZE?'))))
    return command, send, mem, keys, state

bad = 0
def ok(name, cond, extra=''):
    global bad
    if not cond: bad += 1; print('FAIL', name, extra)

for sectors in (5, 16, 40):
    command, send, mem, keys, state = sim(sectors)
    ns['command'] = command; ns['send'] = send
    msgs = []
    dump, kinds, found, unread = ns['read_classic']('AABBCCDD', sectors, [k for kp in keys.values() for k in kp], msgs.append)
    ok('%d: all keys found' % sectors, len(found) == sectors * 2, len(found))
    ok('%d: nothing unread' % sectors, unread == [], unread)
    ok('%d: dump size matches' % sectors, len(dump) == len(mem), '%d vs %d' % (len(dump), len(mem)))
    ok('%d: dump equals the card' % sectors, dump == mem, 'first diff %r' % next((i for i in range(len(mem)) if dump[i] != mem[i]), -1))

# unread blocks are listed, not just counted, and stay zero in the dump
command, send, mem, keys, state = sim(16)
ns['command'] = command; ns['send'] = send
half = [k for s, kp in keys.items() if s != 7 for k in kp]  # withhold both keys of sector 7
dump, kinds, found, unread = ns['read_classic']('AABBCCDD', 16, half, (lambda m: None))
ok('sector 7 blocks are unread', unread == [28, 29, 30, 31], unread)
ok('unread blocks stay zero', dump[28 * 16:31 * 16] == bytes(3 * 16), dump[28 * 16:32 * 16].hex())

# where each byte comes from goes into a file beside the card, and Card dumps shows the gaps
import json, stat
from lib.cards import carddump, origins
def spread(block): return [set(kinds[block * 16 + a:block * 16 + b]) for a, b in ((0, 6), (6, 10), (10, 16))]
ok('sector 7 has nothing from the card', all(spread(b) == [{'unread'}] * 3 for b in (28, 29, 30)) and spread(31) == [{'unread'}, {'reconstructed'}, {'unread'}], spread(31))
ok('other sectors are read, found keys are not', spread(4) == [{'read'}] * 3 and spread(7) == [{'reconstructed'}, {'read'}, {'read'}], spread(7)) # these rights show key B
full = bytes.fromhex('000000000000FF078069') + bytes(range(6)) # key B can be read with these rights
closed = bytes.fromhex('0000000000007F078869') + bytes(6)
T = ns['classic_read'].trailer_origins
ok('key B that the card shows', T(full, None, None) == ['unread'] * 6 + ['read'] * 10 and T(full, b'123456', bytes(range(6)))[10:] == ['read'] * 6 and T(full, None, b'123456')[10:] == ['reconstructed'] * 6)
ok('key B that it hides', T(closed, None, None)[10:] == ['unread'] * 6 and T(closed, None, b'123456')[10:] == ['reconstructed'] * 6)
ok('damaged access bits', T(bytes(16), None, None) == ['unread'] * 6 + ['read'] * 4 + ['unknown'] * 6)
mem_zero = bytearray(dump); mem_zero[33 * 16:34 * 16] = bytes(16) # a block that is really zero
name = os.path.join(OUT, 'sample.bin'); open(name, 'wb').write(mem_zero)
ok('saved beside it', ns['save_origins'](name, bytes(mem_zero), kinds, 'chameleon_auto') and origins.load(name, bytes(mem_zero)) == (kinds, None))
meta = json.load(open(name + '.meta.json'))
ok('its fields', set(meta) == origins.FIELDS and meta['schema_version'] == 1 and meta['byte_length'] == 1024 and sum(r['length'] for r in meta['ranges']) == 1024 and stat.S_IMODE(os.stat(name + '.meta.json').st_mode) == 0o600)
ok('no data of the card in it', not any(k.hex() in json.dumps(meta).lower() for pair in keys.values() for k in pair))
for width in (40, 80):
    L = carddump.show(bytes(mem_zero), width, False, 'sample.bin', *origins.load(name, bytes(mem_zero))); row = lambda b: next(l for l in L if l.startswith('%3d' % b))
    ok('gaps in width %d' % width, all(row(b)[3:36] == '-' + '-' * 32 and row(b).split()[-1] == '???' for b in (28, 29, 30)) and row(33)[3:36] == ' ' + '0' * 32 and row(31)[3:36] == '~' + '-' * 12 + 'FF078000' + '-' * 12 or row(31)[3:36] == '~' + '-' * 12 + 'FF078069' + '-' * 12 and row(31).endswith('???'), [row(b) for b in (28, 31, 33)])
    ok('legend', 'was not read. Blocks with such gaps: 28-31' in ' '.join(L) and 'not verified' not in ' '.join(L) and all(len(l) <= width for l in L), [l for l in L if 'not verified' in l or len(l) > width] + L[-8:])
ok('a second file is not written over', not ns['save_origins'](name, bytes(mem_zero), kinds, 'chameleon_auto') and open(name, 'rb').read() == mem_zero)

# clone_config picks the card type from SAK and UID length
ok('mini is 4B', ns['clone_config']('09', 'AABBCCDD') == 'MF_CLASSIC_MINI_4B')
ok('1K 4B', ns['clone_config']('08', 'AABBCCDD') == 'MF_CLASSIC_1K')
ok('1K 7B', ns['clone_config']('08', 'AABBCCDDEEFF00') == 'MF_CLASSIC_1K_7B')
ok('4K 4B', ns['clone_config']('18', 'AABBCCDD') == 'MF_CLASSIC_4K')
ok('4K 7B', ns['clone_config']('18', 'AABBCCDDEEFF00') == 'MF_CLASSIC_4K_7B')

# the menu only offers what the firmware can do
full = ns['build_menu']('NONE,HF_READER,ISO14443A_SNIFF,MF_CLASSIC_1K,MF_DETECTION_1K'.split(','))
texts = [t for t, _ in full]
ok('full menu has auto and logins', all(any(w in t for t in texts) for w in ('auto', 'logins')), texts)
ok('full menu has a live sniff item', any('live sniff' in t for t in texts), texts)
ok('full menu offers the device-log download', any('device log' in t for t in texts), texts)
bare = [t for t, _ in ns['build_menu'](['NONE', 'MF_CLASSIC_1K'])]
ok('a bare firmware hides reader items', not any('auto' in t or 'known keys' in t or 'logins' in t or 'sniff' in t for t in bare), bare)
ok('the device-log download is offered on any firmware', any('device log' in t for t in bare), bare)

# the live sniff stream parser: splits frames, resyncs past junk, keeps a partial tail
ps = ns['parse_sniff_stream']
f1 = bytes([0x44, 2, 0x12, 0x34, 0x26, 0x01])   # reader, tick 0x1234, 2 data bytes
f2 = bytes([0x47, 1, 0x00, 0x05, 0xAB])         # card+parity, tick 5, 1 data byte
buf, fr = ps(b'\x99\x00' + f1 + f2[:3])         # leading junk, one whole frame, part of the next
ok('sniff: one frame past junk', len(fr) == 1 and fr[0][0] == 0x44 and fr[0][1] == 0x1234 and fr[0][2] == b'\x26\x01', fr)
ok('sniff: partial frame is held', buf == f2[:3], buf.hex())
buf, fr = ps(buf + f2[3:])                       # the rest arrives
ok('sniff: held frame completes', len(fr) == 1 and fr[0][0] == 0x47 and fr[0][1] == 5 and fr[0][2] == b'\xAB' and buf == b'', (fr, buf))

# Free slots are selected without borrowing slot 1; unknown occupied slots cannot rotate.
command, send, *_, state = sim(16)
ns['command'] = command; ns['send'] = send
state['configs']['2'] = 'MF_CLASSIC_1K'
ok('a free slot is used first', ns['next_slot']([1, 2, 3, 4], '1') == 3)
state['configs'].update({'3': 'MF_CLASSIC_1K', '4': 'MF_CLASSIC_1K'})
try:
    ns['next_slot']([1, 2, 3, 4], '1')
except Failed:
    ok('full unknown slots are preserved', not state['uploaded'])
else:
    ok('full unknown slots are preserved', False)

# handle_card writes a bin, fills a slot and reconstructs a cloneable card
command, send, mem, keys, state = sim(16)
ns['command'] = command; ns['send'] = send
ns['next_slot'] = lambda every, reader: 2  # a fixed slot for the test
lines = []
ns['handle_card']('AABBCCDD', '08', [k for kp in keys.values() for k in kp], [1, 2, 3], '1', lines.append)
ok('a bin was saved', bool(images()))
saved = images()[0]; image = open(saved, 'rb').read()
ok('with its origins', image == mem and 'unread' not in origins.load(saved, image)[0] and [stat.S_IMODE(os.stat(p).st_mode) for p in (saved, saved + '.meta.json', OUT + '/auto')] == [0o600, 0o600, 0o700])
log = '\n'.join(getattr(l, 'log', l) for l in lines); ok('no UID and no key in the log', 'AABBCCDD' not in log and not any(k.hex().upper() in log for p in keys.values() for k in p) and '32 of 32 keys' in log, log)
real_save, origins.save = origins.save, lambda *a: (_ for _ in ()).throw(OSError(28, 'No space left on device'))
import contextlib, io
said = io.StringIO(); before = set(images())
with contextlib.redirect_stdout(said): ns['handle_card']('AABBCCDD', '08', [k for kp in keys.values() for k in kp], [1, 2, 3], '1', lines.append)
new = set(images()) - before; origins.save = real_save
ok('the card stays if its origins cannot be saved', len(new) == 1 and 'WARNING' in said.getvalue() and 'No space left' in said.getvalue() and open(new.pop(), 'rb').read() == mem, said.getvalue())
ok('the slot holds the full card', state['uploaded'].get('2') == mem, 'slot 2')
ok('an unknown card metadata is preserved', (lambda l: (ns['handle_card']('11223344', '10', [], [1, 2], '1', l.append), 'metadata saved' in ' '.join(l))[1])([]))

# a Mini is cloned as a 320 byte MINI_4B slot, byte for byte
command, send, mem, keys, state = sim(5, uid='11223344', sak='09')
ns['command'] = command; ns['send'] = send; ns['next_slot'] = lambda every, reader: 3
ns['handle_card']('11223344', '09', [k for kp in keys.values() for k in kp], [1, 2, 3], '1', (lambda m: None))
ok('mini slot type', state['config'] == 'HF_READER')  # restored to the reader afterwards
ok('mini slot holds the 320 byte card', state['uploaded'].get('3') == mem and len(mem) == 320, len(mem))

# a 7 byte UID card is cloned as the _7B type
command, send, mem, keys, state = sim(16, uid='AABBCCDDEEFF00', sak='08')
ns['command'] = command; ns['send'] = send
cfg = []
_real_keep = ns['keep_card']
ns['keep_card'] = lambda slot, config, dump: (cfg.append(config), _real_keep(slot, config, dump))[1]
ns['next_slot'] = lambda every, reader: 2
ns['handle_card']('AABBCCDDEEFF00', '08', [k for kp in keys.values() for k in kp], [1, 2, 3], '1', (lambda m: None))
ok('7B clone type', cfg == ['MF_CLASSIC_1K_7B'], cfg)
ns['keep_card'] = _real_keep

# a full NTAG215 is read page by page and written into a 540 byte NTAG215 slot
def ntag_sim(protect_from=None, pages=135): # protect_from: first page that NAKs (auth), None = all readable
    tag, storage = {45: ('NTAG213', 0x0F), 135: ('NTAG215', 0x11), 231: ('NTAG216', 0x13)}[pages]
    ntmem = bytes(random.randrange(256) for _ in range(pages * 4))
    state = {'setting': '1', 'config': 'HF_READER', 'configs': {'1': 'HF_READER'}, 'uploaded': {}}
    def command(text):
        t = text.strip()
        if t == 'CONFIG=?': return 'NONE,MF_ULTRALIGHT,' + tag + ',HF_READER'
        if t == 'SETTING?': return state['setting']
        if t.startswith('SETTING='):
            if not 1 <= int(t[8:]) <= 8: raise Failed('invalid parameter')
            state['setting'] = t[8:]; state['config'] = state['configs'].get(t[8:], 'NONE'); return None
        if t == 'CONFIG?': return state['configs'].get(state['setting'], 'NONE')
        if t.startswith('CONFIG='): state['config'] = t[7:]; state['configs'][state['setting']] = t[7:]; return None
        if t == 'MEMSIZE?': return str(pages * 4 if state['config'] == tag else 0)
        if t in ('STORE',) or t.startswith(('FIELD=', 'LEDGREEN=')): return None
        raise Failed('unknown command ' + t)
    def send(text, data):
        if text == 'UPLOAD': state['uploaded'][state['setting']] = bytes(data)
    def frame(data, crc=True):
        if data == b'\x60': return bytes([0x00, 0x04, 0x04, 0x02, 0x01, 0x00, storage, 0x03])
        if len(data) == 2 and data[0] == 0x30:
            if protect_from is not None and data[1] >= protect_from: return None
            return (ntmem[data[1] * 4:] + ntmem)[:16] # READ returns four pages, wrapping
        return None
    ns['receive'] = lambda _: state['uploaded'].get(state['setting'], bytes(int(command('MEMSIZE?'))))
    return command, send, frame, ntmem, state

command, send, frame, ntmem, state = ntag_sim()
ns['command'] = command; ns['send'] = send; ns['frame'] = frame
ns['select_card'] = lambda: True; ns['next_slot'] = lambda every, reader: 4
lines = []
before = set(images())
ns['handle_card']('04112233445566', '00', [], [1, 2, 3, 4], '1', lines.append)
new = [f for f in images() if f not in before]
img = open(new[0], 'rb').read()
ok('NTAG215 dump is 540 bytes equal to the card', len(new) == 1 and img == ntmem and len(img) == 540, len(img))
ok('the NTAG215 slot holds the full card', state['uploaded'].get('4') == ntmem, 'slot 4')
ok('all pages read, as NTAG215', any('135 of 135 pages' in getattr(l, 'log', l) and 'NTAG215' in getattr(l, 'log', l) for l in lines), [getattr(l, 'log', l) for l in lines])

for pages, tag in ((45, 'NTAG213'), (231, 'NTAG216')):
    command, send, frame, ntmem, state = ntag_sim(pages=pages)
    ns.update(command=command, send=send, frame=frame)
    ns['handle_card']('04112233445566', '00', [], [1, 2, 3, 4], '1', lines.append)
    ok(tag + ' reads and writes its exact layout', state['uploaded'].get('4') == ntmem and state['configs'].get('4') == tag)

# Protected tail pages remain in the phone capture as unread.
command, send, frame, ntmem, state = ntag_sim(protect_from=132) # the last READ chunk (132-134) NAKs
ns['command'] = command; ns['send'] = send; ns['frame'] = frame
lines = []
ns['handle_card']('04112233445566', '00', [], [1, 2, 3, 4], '1', lines.append)
ok('protected pages prevent a slot upload', not state['uploaded'] and state['configs'].get('4') is None)
ok('unread pages are counted', any('132 of 135 pages, 3 pages unread' in getattr(l, 'log', l) for l in lines), [getattr(l, 'log', l) for l in lines])

# marginal coupling drops frames: GET_VERSION and every READ are retried until they answer, so the clone is still complete
def ntag_sim_flaky(fail_each=2): # each distinct frame (GET_VERSION, each page READ) NAKs fail_each times, then succeeds
    ntmem = bytes(random.randrange(256) for _ in range(135 * 4))
    state = {'setting': '1', 'config': 'HF_READER', 'configs': {'1': 'HF_READER'}, 'uploaded': {}}
    tries = {}
    def command(text):
        t = text.strip()
        if t == 'CONFIG=?': return 'NONE,MF_ULTRALIGHT,NTAG215,HF_READER'
        if t == 'SETTING?': return state['setting']
        if t.startswith('SETTING='):
            if not 1 <= int(t[8:]) <= 8: raise Failed('invalid parameter')
            state['setting'] = t[8:]; state['config'] = state['configs'].get(t[8:], 'NONE'); return None
        if t == 'CONFIG?': return state['configs'].get(state['setting'], 'NONE')
        if t.startswith('CONFIG='): state['config'] = t[7:]; state['configs'][state['setting']] = t[7:]; return None
        if t == 'MEMSIZE?': return str(540 if state['config'] == 'NTAG215' else 0)
        if t in ('STORE',) or t.startswith(('FIELD=', 'LEDGREEN=')): return None
        raise Failed('unknown command ' + t)
    def send(text, data):
        if text == 'UPLOAD': state['uploaded'][state['setting']] = bytes(data)
    def frame(data, crc=True):
        key = bytes(data)
        tries[key] = tries.get(key, 0) + 1
        if tries[key] <= fail_each: return None # the dropped frame
        if data == b'\x60': return bytes([0x00, 0x04, 0x04, 0x02, 0x01, 0x00, 0x11, 0x03]) # NTAG215
        if len(data) == 2 and data[0] == 0x30: return (ntmem[data[1] * 4:] + ntmem)[:16]
        return None
    ns['receive'] = lambda _: state['uploaded'].get(state['setting'], bytes(int(command('MEMSIZE?'))))
    return command, send, frame, ntmem, state

command, send, frame, ntmem, state = ntag_sim_flaky(fail_each=2)
ns['command'] = command; ns['send'] = send; ns['frame'] = frame
ns['select_card'] = lambda: True; ns['next_slot'] = lambda every, reader: 4
lines = []
before = set(images())
ns['handle_card']('04112233445566', '00', [], [1, 2, 3, 4], '1', lines.append)
new = [f for f in images() if f not in before]
img = open(new[-1], 'rb').read() if new else b''
ok('flaky reads still clone the whole NTAG215', len(new) == 1 and img == ntmem and state['uploaded'].get('4') == ntmem, len(img))
ok('flaky NTAG215 is identified despite dropped GET_VERSION', any('135 of 135 pages' in getattr(l, 'log', l) and 'NTAG215' in getattr(l, 'log', l) for l in lines), [getattr(l, 'log', l) for l in lines])

# the other sizes: a slot of their own type, and the phone copy alone if the firmware has none
def small_sim(pages, version):
    command, send, _, _, state = ntag_sim()
    mem, types = bytes(random.randrange(256) for _ in range(pages * 4)), 'NONE,MF_ULTRALIGHT,MF_ULTRALIGHT_EV1_80B,NTAG215,HF_READER'
    def answer(text):
        if text == 'CONFIG=?': return types
        if text == 'MEMSIZE?': return str({'MF_ULTRALIGHT': 64, 'MF_ULTRALIGHT_EV1_80B': 80}.get(state['config'], 0))
        return command(text)
    def frame(data, crc=True):
        if data == b'\x60': return version
        return (mem[data[1] * 4:] + mem)[:16] if data[0] == 0x30 and data[1] < pages else None
    ns['receive'] = lambda _: state['uploaded'].get(state['setting'], bytes(int(answer('MEMSIZE?'))))
    return answer, send, frame, mem, state

for pages, version, config in ((16, None, 'MF_ULTRALIGHT'), (20, bytes.fromhex('0004030101000B03'), 'MF_ULTRALIGHT_EV1_80B'), (45, bytes.fromhex('0004040201000F03'), None)):
    command, send, frame, mem, state = small_sim(pages, version)
    ns['command'] = command; ns['send'] = send; ns['frame'] = frame
    lines, before = [], set(images())
    ns['handle_card']('04112233445566', '00', [], [1, 2, 3, 4], '1', lines.append)
    new = [f for f in images() if f not in before]
    ok('%d pages are saved' % pages, len(new) == 1 and open(new[0], 'rb').read() == mem, new)
    ok('%d pages in a slot of the right type' % pages, state['uploaded'].get('4') == (mem if config else None) and state['configs'].get('4') == config, state['configs'])
    ok('%d pages are told' % pages, any('%d of %d pages' % (pages, pages) in getattr(l, 'log', l) for l in lines), [getattr(l, 'log', l) for l in lines])

ns['select_card'] = None; ns['frame'] = None

# R05/C02: the EMV read path selects the directory exactly once (discover) and never a second
# time through read_card. The clone image reuses that single directory response.
_emv, _keys, _clone = ns['emv'], ns['emv_keys'], ns['clone_emv']
_calls = {'discover': 0, 'read_card': 0, 'apps': []}
class _EmvProbe:
    PPSE = _emv.PPSE
    select_command = staticmethod(_emv.select_command)
    masked = staticmethod(_emv.masked)
    def response(self, apdu, command):
        raise AssertionError('the EMV path selected the directory outside discover')
    def discover(self, apdu, *a, **k):
        _calls['discover'] += 1
        return {'names': [bytes.fromhex('A0000000041010')], 'coverage': 'complete', 'status': 'found',
                'source': 'directory', 'directory': 'present',
                'responses': [{'scope': 'directory', 'data': '6f0a', 'status': '9000'}]}
    def read_application(self, apdu, name, **k):
        _calls['apps'].append(name)
        return {'aid': name.hex().upper(), 'label': 'CARD', 'number': '1234', 'expiry': '', 'records': {}, 'payments': None}
    def read_card(self, apdu):
        _calls['read_card'] += 1
        return []
ns['emv'] = _EmvProbe()
ns['emv_keys'] = types.SimpleNamespace(inspect=lambda apps, out, s=None: [a.setdefault('rsa_keys', []) for a in apps], lines=lambda keys: [])
ns['clone_emv'] = lambda *a, **k: _calls.__setitem__('ppse', a[2])
present = ns['bank_card'](lambda command: b'\x90\x00', 'AABBCCDD', [1, 2, 3, 4], '1', lambda *_: None)
ns['emv'], ns['emv_keys'], ns['clone_emv'] = _emv, _keys, _clone
ok('EMV path selects the directory exactly once', _calls['discover'] == 1 and _calls['read_card'] == 0 and len(_calls['apps']) == 1, _calls)
ok('clone image reuses the single discovered directory response', _calls.get('ppse') == bytes.fromhex('6f0a'), _calls.get('ppse'))

# C05: the standalone tool takes the sole connected Chameleon but never guesses among several.
def _exit(call):
    try:
        return None, call()
    except SystemExit as e:
        return str(e), None
_P = lambda dev: types.SimpleNamespace(device=dev, vid=0x16D0, pid=0x04B2)
_argv = sys.argv
sys.argv = ['chameleon.py']
lp.comports = lambda: [_P('/dev/ttyACM0')]
ok('the sole device is chosen', _exit(ns['device_port']) == (None, '/dev/ttyACM0'))
lp.comports = lambda: [_P('/dev/ttyACM0'), _P('/dev/ttyACM1')]
_msg, _ = _exit(ns['device_port'])
ok('two devices refuse a guess', _msg is not None and '/dev/ttyACM0' in _msg and '/dev/ttyACM1' in _msg, _msg)
lp.comports = lambda: []
_msg, _ = _exit(ns['device_port'])
ok('no device explains how to connect', _msg is not None and 'No ChameleonMini' in _msg, _msg)
sys.argv = ['chameleon.py', '/dev/ttyUSB7']
ok('an explicit port is used as given', _exit(ns['device_port']) == (None, '/dev/ttyUSB7'))
sys.argv = _argv
lp.comports = lambda: []

print('%d checks failed' % bad if bad else 'all checks passed')
sys.exit(1 if bad else 0)
