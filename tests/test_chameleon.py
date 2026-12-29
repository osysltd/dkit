# Tests the auto mode of chameleon.py against a simulated MIFARE Classic card, without a device.
import os, random, re, sys, tempfile, types

fake = types.ModuleType('serial'); fake.Serial = object; fake.SerialException = Exception
fake.tools = types.ModuleType('serial.tools'); lp = types.ModuleType('serial.tools.list_ports'); lp.comports = lambda: []
fake.tools.list_ports = lp
sys.modules['serial'] = fake; sys.modules['serial.tools'] = fake.tools; sys.modules['serial.tools.list_ports'] = lp

random.seed(1)
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'tools', 'apps', 'chameleon.py')
sys.path.insert(0, os.path.join(os.path.dirname(SRC), '..', 'lib')); sys.dont_write_bytecode = True
code = open(SRC, encoding='utf-8').read()
code = code[:code.index('if len(sys.argv) > 1:')]  # drop the part that opens the serial port
OUT = tempfile.mkdtemp(); os.environ['OUT'] = OUT
ns = {'__name__': 'cham'}
exec(compile(code, SRC, 'exec'), ns)
Failed = ns['Failed']

# a simulated 1K (16 sectors) and 4K (40 sectors) card
def make_card(sectors):
    size = 1024 if sectors <= 16 else 4096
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
    state = {'setting': '0', 'config': 'ISO14443A_READER', 'uploaded': {}}
    def block_of(block):
        return next(s for s in keys if (sector_first(s) <= block < sector_first(s) + (4 if s < 32 else 16)))
    def sector_first(s):
        return 4 * s if s < 32 else 128 + 16 * (s - 32)
    def command(text):
        t = text.strip()
        if t == 'CONFIG=?': return 'NONE,ISO14443A_READER,MF_CLASSIC_1K,MF_CLASSIC_4K,MF_DETECTION_1K'
        if t == 'SETTING?': return state['setting']
        if t.startswith('SETTING='): state['setting'] = t[8:]; return None
        if t == 'CONFIG?': return state['config']
        if t.startswith('CONFIG='): state['config'] = t[7:]; return None
        if t == 'MEMSIZE?': return str(1024 if '1K' in state['config'] else 4096 if '4K' in state['config'] else 0)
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
    return command, send, mem, keys, state

bad = 0
def ok(name, cond, extra=''):
    global bad
    if not cond: bad += 1; print('FAIL', name, extra)

for sectors in (16, 40):
    command, send, mem, keys, state = sim(sectors)
    ns['command'] = command; ns['send'] = send
    msgs = []
    dump, found, unread = ns['read_classic']('AABBCCDD', sectors, [k for kp in keys.values() for k in kp], msgs.append)
    ok('%d: all keys found' % sectors, len(found) == sectors * 2, len(found))
    ok('%d: nothing unread' % sectors, unread == 0, unread)
    ok('%d: dump equals the card' % sectors, dump == mem, 'first diff %r' % next((i for i in range(len(mem)) if dump[i] != mem[i]), -1))

# ring slot: cycles over the slots that are not the reader, overwrites the oldest
command, send, *_ = sim(16)
ns['command'] = command; ns['send'] = send
got = [ns['ring_slot']([1, 2, 3, 4], '1') for _ in range(7)]
ok('ring cycles and skips the reader', got == [2, 3, 4, 2, 3, 4, 2], got)

# handle_card writes a bin, fills a slot and reconstructs a cloneable card
command, send, mem, keys, state = sim(16)
ns['command'] = command; ns['send'] = send
ns['ring_slot'] = lambda every, reader: 2  # a fixed slot for the test
lines = []
ns['handle_card']('AABBCCDD', '08', [k for kp in keys.values() for k in kp], [1, 2, 3], '0', lines.append)
ok('a bin was saved', any(f.endswith('.bin') for f in os.listdir(OUT + '/auto')))
ok('the slot holds the full card', state['uploaded'].get('2') == mem, 'slot 2')
ok('an unknown card is only logged', (lambda l: (ns['handle_card']('11223344', '00', [], [1, 2], '0', l.append), 'only logged' in ' '.join(l))[1])([]))

print('%d checks failed' % bad if bad else 'all checks passed')
sys.exit(1 if bad else 0)
