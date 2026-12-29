# mfdread.py with made-up cards: rights in all sectors, SAK, UID, Ultralight and NTAG, the
# list of saved cards, and damaged files
import os, random, subprocess, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.dont_write_bytecode = True
from lib.cards import carddump as m, origins

k = bad = 0
def ok(what, good):
    global k, bad
    k += 1
    if not good:
        bad += 1
        print('FAILED', what)
def row(lines, start): # the line of a block or page
    return next(l for l in lines if l.startswith(start))

def trailer(*codes): # key A, access bits and key B
    c = [sum(int(code[j]) << i for i, code in enumerate(codes)) for j in range(3)]
    n = [x ^ 15 for x in c]
    return bytes.fromhex('A0A1A2A3A4A5') + bytes([n[1] << 4 | n[0], c[0] << 4 | n[2], c[2] << 4 | c[1], 0x69]) + bytes.fromhex('B0B1B2B3B4B5')
def classic(size, block0, codes=('000', '100', '110', '001')):
    d = bytearray(size)
    for first, blocks in m.sectors(d):
        end = (first + len(blocks)) * 16
        d[end - 16:end] = trailer(*codes)
    d[:16] = bytes.fromhex(block0)
    return d

ok('factory access bits', trailer('000', '000', '000', '001')[6:9] == b'\xff\x07\x80')
ALL = ['%d%d%d' % (a, b, c) for a in (0, 1) for b in (0, 1) for c in (0, 1)]
for a in ALL:
    for b in ALL:
        ok('access %s %s' % (a, b), m.access(trailer(a, b, b, a)) == [a, b, b, a])
for bit in range(24):
    t = bytearray(trailer('100', '010', '001', '011')); t[6 + bit // 8] ^= 1 << bit % 8
    ok('one wrong bit', m.access(t).count(None) == 1)
ok('all rights have words', set(m.DATA_RIGHTS) == set(m.KEY_RIGHTS) == set(ALL))

# issue 17: the big sectors of a 4K card, 5 blocks for each group
card = classic(4096, '112233444498020062636465666768FF')
L = m.show(bytes(card), 80)
ok('no ERR on a good card', not any('ERR' in l for l in L))
ok('small sector', [row(L, '%3d ' % b).split()[2] for b in range(4, 8)] == ['000', '100', '110', '001'])
for s in (32, 39):
    f = 128 + (s - 32) * 16
    ok('big sector %d' % s, [row(L, '%3d ' % (f + i)).split()[2] for i in range(16)] == ['000'] * 5 + ['100'] * 5 + ['110'] * 5 + ['001'])
broken = bytearray(card); broken[143 * 16 + 6] ^= 1 # only the first group of sector 32
E = [l for l in m.show(bytes(broken), 80) if l[:3].strip().isdigit() and l.split()[2:3] == ['ERR']]
ok('ERR only for blocks 128 to 132', [int(l[:3]) for l in E] == list(range(128, 133)))

# issue 14: the SAK in block 0 is not the one the card answers with
ok('4K', 'SAK   18, saved as 98 in block 0' in L and 'ATQA  0002' in L and L[0] == 'Card  MIFARE Classic 4K, 40 sectors')
ok('4 byte UID', 'UID   11223344, check byte 44 is right' in L)
L = m.show(bytes(classic(1024, '11223344450804006263646566676869')), 80)
ok('1K, wrong check byte', 'SAK   08' in L and 'ATQA  0004' in L and 'UID   11223344, check byte 45 is WRONG' in L)
ok('unusual SAK', 'SAK   98 in block 0, unusual: this type answers 08' in m.show(bytes(classic(1024, '11223344449802006263646566676869')), 80))
L = m.show(bytes(classic(1024, '04112233445566884400C82000000000')), 80)
ok('7 byte UID', 'UID   04112233445566' in L and 'SAK   08, saved as 88 in block 0' in L and 'ATQA  0044' in L)
seven = bytes(classic(1024, '04112233445566000000000000000000'))
ok('7 byte UID from the name', all('UID   04112233445566' in m.show(seven, 80, name=n) for n in ('chameleon-mf_classic_1k_7b-1.bin', '04112233445566-1.bin')))
ok('empty block 0', 'UID   not known, block 0 is empty' in m.show(bytes(classic(1024, '00' * 16)), 80))
for size, count in ((320, 5), (1024, 16), (2048, 32), (4096, 40)):
    L = m.show(bytes(classic(size, '112233444408040062636465666768FF')), 80)
    ok('%d bytes' % size, '%d sectors' % count in L[0] and sum(l.startswith('Sector') for l in L) == count
       and sum(l[:3].strip().isdigit() and len(l.split()[1]) == 32 for l in L) == size // 16)
ok('-1', m.show(bytes(card), 80, True)[0] == 'Card  MIFARE Classic 1K, 16 sectors')

# value blocks and text
def value(n, a): return (n.to_bytes(4, 'little', signed=True) + (~n).to_bytes(4, 'little', signed=True) + n.to_bytes(4, 'little', signed=True) + bytes([a, a ^ 255] * 2))
ok('values', all(m.value(value(n, 5)) == n for n in (0, 1, -1, 100, 2**31 - 1, -2**31)))
ok('not a value', m.value(bytes(16)) is None and m.value(value(7, 5)[:-1] + b'\0') is None)
card[4 * 16:5 * 16] = value(-250, 4)
card[5 * 16:6 * 16] = b'Hi \x1b[31m there\0\0'
for width in (40, 50, 80, 120):
    L = m.show(bytes(card), width)
    ok('value in width %d' % width, '  4  -250, address 4' in L)
    ok('text in width %d' % width, any('Hi .[31m there' in l for l in L))
    ok('fits in %d' % width, all(len(l) <= width for l in L))
    ok('nothing for the terminal in it', not any('\x1b' in l for l in L))

# issue 11: Ultralight and NTAG
def ultra(count, page3='00000000', locks='0000'):
    p = [bytes(4)] * count
    p[0] = bytes([4, 0x11, 0x22, 0x88 ^ 4 ^ 0x11 ^ 0x22]); p[1] = bytes.fromhex('33445566')
    p[2] = bytes([0x33 ^ 0x44 ^ 0x55 ^ 0x66, 0x48]) + bytes.fromhex(locks); p[3] = bytes.fromhex(page3)
    return p
def look(p, header=b'', width=80): return m.show(header + b''.join(p), width)
def header(version, count): return bytes.fromhex(version) + bytes(3) + bytes([count - 1]) + bytes(32) + bytes([1, 1, 0, 0xBD]) + bytes(8)
p = ultra(16, locks='0880'); p[5] = b'Text'
L = look(p)
ok('Ultralight', L[0] == 'Card  MIFARE Ultralight, 16 pages' and any(l.startswith('UID   04112233445566, check bytes') and l.endswith('right') for l in L))
ok('locks', 'Pages locked for good: 3, 15' in L and row(L, '  15 ').endswith('locked') and row(L, '   3 ').endswith('OTP, locked') and 'Text' in row(L, '   5 '))
p[1] = bytes(4); ok('damaged UID', any('WRONG' in l for l in look(p)))
for count, page, last, end, name in ((41, 36, 9, '34-35', 'MF0UL21'), (45, 40, 11, '38-39', 'NTAG213'), (135, 130, 7, '128-129', 'NTAG215'), (231, 226, 13, '224-225', 'NTAG216')):
    p = ultra(count, 'E1106D00'); p[page] = (1 << last).to_bytes(2, 'little') + bytes(2)
    p[count - 4] = b'\0\0\0\x10'; p[count - 3] = b'\x85\0\0\0'
    L = look(p)
    ok(name, name in L[0] and 'Pages locked for good: ' + end in L and row(L, '%4d ' % page).endswith('lock bits'))
    ok(name + ' password', 'Password: to read and write from page 16 on' in L and 'The card closes for good after 5 wrong passwords.' in L and row(L, '%4d ' % (count - 2)).endswith('password'))
    p[page] = b'\xff\xff\0\0'; ok(name + ' all locked', any(l == 'Pages locked for good: 16-%d' % (page - 1) for l in look(p)))
    p[count - 4] = b'\0\0\0\xff'; ok(name + ' no password', 'Password: not used' in look(p))
p = ultra(45, 'E1101200'); p[41] = b'\0\0\0\xff'
ok('NFC size', 'NFC   144 bytes for data' in look(p))
p = ultra(48); p[42] = b'\x30\0\0\0'; ok('Ultralight C', 'Key   not used' in look(p) and row(look(p), '  44 ').endswith('key'))
p[42] = b'\x10\0\0\0'; p[43] = b'\x01\0\0\0'; p[40] = b'\x82\x80\0\0'; L = look(p[:44])
ok('Ultralight C without key', 'Key   to write from page 16 on' in L and 'Only 44 pages are in the file, the key cannot be read.' in L and 'Pages locked for good: 16-19, 36-39, 44-47' in L)
H = header('0004030101000B03', 20); L = look(ultra(20), H)
ok('Proxmark3 header', len(H) == 56 and L[0] == 'Card  MIFARE Ultralight EV1 (MF0UL11), 20 pages' and 'Counters: 257, 0, 0' in L)
L = look(ultra(30), header('0004040201001103', 30))
ok('part of an NTAG215', L[0] == 'Card  NTAG215, 135 pages' and 'Only 30 pages are in the file.' in L and 'Password: its settings are not in the file' in L)
for count in (16, 20, 41, 44, 45, 48, 135, 231):
    for h in (b'', header('0004040201000F03', count)):
        ok('%d pages fit' % count, all(len(l) <= 40 for l in look(ultra(count), h, 40)))

# where the bytes come from: only a file that fits exactly is believed
data = bytes(classic(1024, '11223344440804006263646566676869'))
kinds = ['read'] * 1024; kinds[64:80] = ['unread'] * 16; kinds[96:112] = ['reconstructed'] * 16; kinds[128:144] = ['unknown'] * 16
import hashlib, json
def meta(**more): return {**{'schema_version': 1, 'source': 'test', 'byte_length': 1024, 'sha256': hashlib.sha256(data).hexdigest(), 'block_size': 16, 'ranges': origins.ranges(kinds)}, **more}
def wrong(x):
    try: origins.check(x, data)
    except origins.Invalid as e: return str(e)
ok('fits', origins.check(meta(), data) == kinds)
R1 = lambda *r: [{'offset': a, 'length': b, 'origin': 'read'} for a, b in r]
for what, x in (('version', meta(schema_version=2)), ('version true', meta(schema_version=True)), ('other data', meta(sha256='0' * 64)), ('length', meta(byte_length=320)), ('block size', meta(block_size=4)),
                ('overlap', meta(ranges=R1((0, 600), (500, 524)))), ('gap', meta(ranges=R1((0, 500), (600, 424)))), ('short', meta(ranges=R1((0, 1000)))), ('long', meta(ranges=R1((0, 1040)))),
                ('empty range', meta(ranges=R1((0, 0), (0, 1024)))), ('backwards', meta(ranges=R1((0, -5), (0, 1024)))), ('origin', meta(ranges=[{'offset': 0, 'length': 1024, 'origin': 'copied'}])),
                ('no ranges', meta(ranges=None)), ('text', meta(ranges=['x'])), ('list', []), ('nothing', {}), ('float', meta(ranges=[{'offset': 0.0, 'length': 1024, 'origin': 'read'}]))):
    ok('not believed: ' + what, wrong(x))
ok('a missing field', all(wrong({k: v for k, v in meta().items() if k != gone}) for gone in origins.FIELDS))
L = m.show(data, 80, False, '', kinds)
ok('marks', row(L, '  4')[3:36] == '-' * 33 and row(L, '  6')[3] == '~' and row(L, '  8')[3] == '?' and row(L, '  0')[3] == ' ' and '(not verified)' in ' '.join(L))
unread = kinds[:]; unread[:16] = ['unread'] * 16; ok('UID that was not read', 'UID   not known, block 0 was not read' in m.show(data, 80, False, '', unread))
words = bytearray(data); words[64:80] = b'left over text!!'; words[96:112] = value(77, 6); L = ' '.join(m.show(bytes(words), 80, False, '', kinds)); ok('gaps are not data', 'left over' not in L and ' 77, address' not in L)
L = m.show(data, 80); ok('an old file is shown, but not verified', row(L, '  4 ').split()[2] == '000' and any('not recorded' in l for l in L) and any('(not verified)' in l for l in L))
L = m.show(data, 80, False, '', None, 'it belongs to other data'); ok('says why', 'not used: it belongs to other data' in ' '.join(L))

# damaged files must not end in a traceback
R = random.Random(5)
for n in list(range(0, 260)) + [320, 540, 596, 924, 980, 1024, 2048, 4096]:
    for d in (R.randbytes(n), bytes(n), b'\xff' * n, bytes.fromhex('041122BF3344556644480000')[:n] + R.randbytes(max(0, n - 12))):
        try: m.show(d, 40)
        except m.Failed: pass
        k += 1

# the program itself
with tempfile.TemporaryDirectory() as T:
    def put(name, data):
        os.makedirs(os.path.dirname(os.path.join(T, name)), exist_ok=True)
        with open(os.path.join(T, name), 'wb') as f: f.write(data)
    put('chameleon-mf_classic_4k-1.bin', card); put('chameleon-sniff-1.bin', bytes(4096)); put('chameleon-ntag215-1.bin', b''.join(ultra(135)))
    put('auto/11223344-1.bin', classic(1024, '112233444408040062636465666768FF')); put('proxmark3/hf-mfu-1-dump.bin', H + b''.join(ultra(20)))
    put('proxmark3/hf-mf-1-key.bin', bytes(320)); put('auto/log-1.txt', bytes(1024)); put('other.bin', bytes(8192))
    def run(*args, text=''):
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools/apps/cards/mfdread.py'), *args], input=text, capture_output=True, text=True, env=dict(os.environ, OUT=T))
        return r.returncode, r.stdout, r.stderr
    code, out, err = run(text='1\n99\n\n')
    listed = [l for l in out.split('\n') if ' bytes, ' in l and l[:3].strip().isdigit()]
    ok('list', code == 0 and err == '' and len(listed) == 4 and not any(x in out for x in ('sniff', 'key.bin', 'other.bin')))
    ok('shown from the list', '\nCard  ' in out and 'Not shown: No such file or directory.' in out)
    A, B = os.path.join(T, 'chameleon-mf_classic_4k-1.bin'), os.path.join(T, 'other.bin')
    ok('options in any order', run('-1', '-n', A) == run('-n', '-1', A) and run('-n', '-1', A)[0] == 0)
    big = bytes(classic(4096, '112233444498020062636465666768FF')); G = os.path.join(T, 'new.bin'); put('new.bin', big); beyond = ['read'] * 2048 + ['unread'] * 2048
    origins.save(G, big, beyond, 'test'); whole, part = run(G)[1], run('-1', G)[1]
    ok('checked against the whole file, also with -1', '--------' in whole and 'not verified' not in whole and 'not verified' not in part and '--------' not in part and '1K' in part)
    os.rename(G, os.path.join(T, 'renamed.bin')); ok('renamed without its origins', 'not recorded' in run(os.path.join(T, 'renamed.bin'))[1])
    put('new.bin', big[:-1] + b'x'); ok('changed later', 'belongs to other data' in ' '.join(run(G)[1].split()))
    put('new.bin.meta.json', b'{"a":'); ok('damaged origins', 'it is damaged' in ' '.join(run(G)[1].split()) and run(G)[0] == 0)
    ok('the list does not show them', '.meta.json' not in run()[1])
    code, out, err = run(A, B)
    ok('two files, one wrong', code == 1 and 'MIFARE Classic 4K' in out and 'too big' in err)
    ok('wrong option', run('-x')[0] == 1 and 'Traceback' not in run('-x')[2])
    ok('end of input', run()[0] == 0)
print('%d checks, %d failed' % (k, bad))
sys.exit(1 if bad else 0)
