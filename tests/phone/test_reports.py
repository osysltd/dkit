# apps/phone/reports.py and the readers of saved files, results.py, capture.py and btreport.py, with
# made-up files: one of each accepted format and one unknown variant of each.
import contextlib, hashlib, io, json, os, re, shutil, struct, subprocess, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
T = tempfile.mkdtemp(); D = T + '/data'; os.mkdir(D, 0o700); os.environ['OUT'] = D; os.environ['COLUMNS'] = '60'
sys.path[:0] = [os.path.join(ROOT, 'tools', 'apps', 'phone'), os.path.join(ROOT, 'tools')]
sys.dont_write_bytecode = True
import reports
from lib import session, store
from lib.bluetooth import btreport
from lib.cards import origins
from lib.reports import capture, results
from lib.session import Damaged, Session
H = bytes.fromhex
k = bad = 0
def ok(what, good, info=''):
    global k, bad; k += 1
    if not good: bad += 1; print('FAILED', what, info)
def put(name, data): return store.save(D + '/' + name, data)
def said(f, *a, answers=()):
    o, left = io.StringIO(), list(answers); reports.input = lambda t='': (o.write(t), left.pop(0) if left else (_ for _ in ()).throw(EOFError))[1]
    with contextlib.redirect_stdout(o): f(*a)
    return o.getvalue()
def raises(f, *a):
    try: f(*a)
    except Damaged as e: return str(e)
def facts(r): return {o['code']: o for o in r.observations}
flat = lambda t: ' '.join(t.split())

# --- captures
def pcap(packets, order='<', magic=0xA1B2C3D4, link=1): return struct.pack(order + 'IHHiIII', magic, 2, 4, 0, 0, 65535, link) + b''.join(struct.pack(order + 'IIII', s, u, len(d), n or len(d)) + d for s, u, d, n in packets)
def q(data): return capture.quality(io.BytesIO(data))
plain = [(100, 0, b'abcd', 0), (101, 500000, b'abcd', 9), (100, 900000, b'abcd', 0), (130, 0, b'abcd', 0)]
for order, magic in (('<', 0xA1B2C3D4), ('>', 0xA1B2C3D4), ('<', 0xA1B23C4D), ('>', 0xA1B23C4D)):
    x = q(pcap(plain, order, magic)); i = x.interfaces[0]
    ok('pcap %s %x' % (order, magic), (x.packets, x.shortened, x.tail, i.backwards, i.pauses, x.dropped, x.seconds) == (4, 1, '', 1, 1, (None, False), 30.0), vars(i))
    path = put('flags-%s-%x.pcap' % ('le' if order == '<' else 'be', magic),
               pcap(plain, order, magic, link=0x24000000 | 256))
    ok('pcap flags do not hide Bluetooth %s %x' % (order, magic),
       results.read(path).domain == 'bluetooth' and
       path in {r.path for r, _ in results.catalog(D, 'bluetooth')} and
       path not in {r.path for r, _ in results.catalog(D, 'wifi')})
whole = pcap(plain)
for cut in range(25, len(whole)): x = q(whole[:cut]); ok('cut at %d' % cut, x.tail == ('' if (cut - 24) % 20 == 0 else 'truncated') and x.packets == (cut - 24) // 20)
ok('damaged size', q(pcap(plain[:1]) + struct.pack('<IIII', 1, 1, 1 << 30, 1)).tail == 'damaged'); ok('only a header', q(pcap([])).seconds is None and q(pcap([])).packets == 0)
def radio(present, fields, more=b''): return struct.pack('<BBHI', 0, 0, 8 + len(more) + len(fields), present) + more + fields
dbm = radio(1 << 1 | 1 << 5, struct.pack('<Bb', 0, -40)); db = radio(1 << 12, b'\x1e'); aligned = radio(1 << 1 | 1 << 3 | 1 << 5, struct.pack('<BxHHb', 0, 2412, 0, -60))
ok('radiotap', capture.signals(127, dbm) == [('dBm', -40)] and capture.signals(127, db) == [('dB', 30)] and capture.signals(127, aligned) == [('dBm', -60)])
ok('radiotap with more words', capture.signals(127, radio(1 << 31 | 1 << 5, b'\xc4', struct.pack('<I', 0))) == [('dBm', -60)] and capture.signals(127, dbm[:8]) == [] and capture.signals(1, dbm) == [])
ok('LE signal', capture.signals(256, struct.pack('<BbbBIH', 0, -55, -128, 0, 0, 2)) == [('dBm', -55)] and capture.signals(256, struct.pack('<BbbBIH', 0, -55, -128, 0, 0, 0)) == [])
def block(kind, body, order='<'): body += bytes(-len(body) % 4); return struct.pack(order + 'II', kind, len(body) + 12) + body + struct.pack(order + 'I', len(body) + 12)
def opt(n, v, order='<'): return struct.pack(order + 'HH', n, len(v)) + v + bytes(-len(v) % 4)
shb = lambda o='<': block(0x0A0D0D0A, struct.pack(o + 'IHHq', 0x1A2B3C4D, 1, 0, -1), o)
idb = lambda link, res=None, o='<': block(1, struct.pack(o + 'HHI', link, 0, 0) + (opt(9, bytes([res]), o) if res is not None else b''), o)
epb = lambda n, t, d, extra=b'', o='<': block(6, struct.pack(o + 'IIIII', n, t >> 32, t & 0xFFFFFFFF, len(d), len(d)) + d + bytes(-len(d) % 4) + extra, o)
isb = lambda n, o='<', **c: block(5, struct.pack(o + 'III', n, 0, 0) + b''.join(opt(x, struct.pack(o + 'Q', v), o) for x, v in ((5, c.get('drop')), (7, c.get('system')), (4, c.get('got'))) if v is not None), o)
for order in '<>':
    for link in (1, 127, 187, 201, 251, 254, 256):
        # A later section may introduce a different interface and byte order.
        other = '>' if order == '<' else '<'
        data = shb(order) + idb(1, o=order) + epb(0, 1, b'payload', o=order) + shb(other) + idb(link, o=other)
        path = put('catalog-%s-%d.pcapng' % ('le' if order == '<' else 'be', link), data)
        domain = 'bluetooth' if link in results.BLUETOOTH_LINKS else 'wifi'
        ok('pcapng catalog domain %s %d' % (order, link),
           path in {r.path for r, _ in results.catalog(D, domain)} and
           path not in {r.path for r, _ in results.catalog(D, 'wifi' if domain == 'bluetooth' else 'bluetooth')})
class CountedCapture(io.BytesIO):
    def __init__(self, value):
        super().__init__(value)
        self.bytes_read = 0

    def read(self, size=-1):
        value = super().read(size)
        self.bytes_read += len(value)
        return value

large = shb() + idb(1) + epb(0, 1, bytes(8 << 20)) + shb('>') + idb(254, o='>')
metadata = CountedCapture(large)
meta_quality = capture.quality(metadata, metadata_only=True)
ok('catalog skips payload but finds later section', [i.link for i in meta_quality.interfaces] == [1, 254] and
   metadata.bytes_read < 256 and not meta_quality.tail, (metadata.bytes_read, meta_quality.tail))
ok('metadata scan detects truncated footer', capture.pcapng(io.BytesIO(large[:-1]), metadata_only=True).tail == 'truncated')
for label, damaged in (('unknown interface', epb(1, 1, b'x')),
                       ('invalid length', block(6, struct.pack('<IIIII', 0, 0, 1, 8, 8))),
                       ('short statistics', block(5, bytes(4))),
                       ('empty simple packet', block(3, b''))):
    path = put('damaged-' + label + '.pcapng', shb() + idb(1) + damaged + idb(256))
    result = results.read(path)
    ok('catalog stops at ' + label, result.partial and result.domain == 'wifi' and
       path in {r.path for r, _ in results.catalog(D, 'wifi')} and
       path not in {r.path for r, _ in results.catalog(D, 'bluetooth')})
full_capture = put('comparison-full.pcap', pcap(plain))
short_capture = put('comparison-cut.pcap', pcap(plain)[:25])
comparison = flat(said(reports.compare, full_capture, short_capture))
ok('truncated capture comparison caveat', 'Only in the first' in comparison and
   'what is missing there may still exist' in comparison, comparison)
ok('complete capture comparison has no caveat',
   'what is missing there may still exist' not in flat(said(reports.compare, full_capture, full_capture)))
for o in '<>':
    x = q(shb(o) + idb(127, o=o) + idb(127, 9, o) + epb(0, 10**6, dbm, o=o) + epb(1, 4 * 10**9, db, o=o) + isb(0, o, drop=3, system=2) + isb(0, o, drop=5, system=2, got=9))
    ok('pcapng ' + o, (x.packets, x.seconds, x.dropped, x.tail) == (2, 3.0, (7, False), ''), (x.packets, x.seconds, x.dropped, x.tail))
ng = shb() + idb(127) + idb(127) + epb(0, 1, dbm) + epb(1, 2, db) + isb(0, drop=0) + isb(1, drop=0)
ok('a real zero', q(ng).dropped == (0, True)); ok('only received', q(shb() + idb(1) + isb(0, got=5)).dropped == (None, False)); ok('counters in the packets', q(shb() + idb(1) + epb(0, 1, b'x', opt(4, struct.pack('<Q', 4)))).dropped == (4, True))
ok('no times', q(shb() + idb(1) + block(3, struct.pack('<I', 4) + b'abcd')).seconds is None); ok('two sections', q(ng + shb('>') + idb(1, o='>') + epb(0, 5, b'x', o='>')).packets == 3)
ok('unknown interface', q(shb() + epb(0, 1, b'x')).tail == 'damaged'); ok('wrong second size', q(ng[:-1] + b'\1').tail == 'damaged'); ok('other blocks', q(shb() + block(0xBAD, b'1234') + idb(1)).tail == '')
for cut in range(28, len(ng), 3): x = q(ng[:cut]); ok('pcapng cut at %d' % cut, x.packets <= 2)
r = results.read(put('channel-6-20260102-030405.pcapng', ng)); f = facts(r)
ok('units stay apart', [o['value'] for o in r.observations if o['code'] == 'capture.signal_mean'] == [-40, 30] and {o['unit'] for o in r.observations if 'signal' in o['code']} == {'dbm', 'db'} and f['capture.signal_mean']['coverage'] == 'partial')
r = results.read(put('x.pcap', whole)); f = facts(r); ok('unknown loss stays unknown', f['capture.dropped']['value'] is None and f['capture.dropped']['reason'] == 'no_counters' and f['capture.pauses']['value'] == 1 and f['capture.signal_mean']['value'] is None)
r = results.read(put('y.pcap', whole[:-3])); ok('cut tail', facts(r)['capture.packets']['coverage'] == 'partial' and r.warnings == ['file_truncated'])
ok('the pause is explained', 'does not mean that packets were lost' in flat(said(reports.show_file, put('z.pcap', whole))))

# --- cards
def classic(size=1024, change=()):
    data = bytearray(size)
    for first, blocks in results.carddump.sectors(data): end = (first + len(blocks)) * 16; data[end - 16:end] = b'\xff' * 6 + H('FF078069') + b'\xff' * 6
    data[:16] = H('11223344440804006263646566676869')
    for at, value in change: data[at:at + len(value)] = value
    return bytes(data)
a = put('auto/11223344-20260102-030405.bin', classic()); kinds = ['read'] * 1024; kinds[448:496] = ['unread'] * 48; kinds[496:502] = ['unread'] * 6; kinds[502:506] = ['reconstructed'] * 4; kinds[506:512] = ['unread'] * 6
origins.save(a, classic(), kinds, 'chameleon_auto'); b = put('auto/11223344-20260102-040405.bin', classic(change=[(64, b'new'), (448, b'zz')])); origins.save(b, classic(change=[(64, b'new'), (448, b'zz')]), ['read'] * 1024, 'chameleon_auto')
r = results.read(a); f = facts(r); ok('classic', (r.format, r.source, r.inferred, r.when) == ('classic', 'chameleon', None, '2026-01-02 03:04') and (f['classic.blocks_read']['value'], f['classic.blocks_read']['requested'], f['classic.blocks_read']['coverage']) == (60, 64, 'partial'), f)
c = results.compare(r, results.read(b)); ok('compared by blocks', c.changed == ['block 4'] and [n for n, _ in c.open] == ['block 28', 'block 29', 'block 30', 'block 31 key A', 'block 31 key B'] and 'block 31 access bits' in c.unchanged and c.unverified == {'block 31 access bits'}, (c.changed, c.open, c.unverified))
r = results.read(put('some.bin', classic())); ok('without origins', r.inferred and facts(r)['file.format']['evidence'] == 'inferred' and facts(r)['classic.blocks_saved']['coverage'] == 'unknown' and r.source is None and r.when is None)
ok('the size alone is not enough', results.read(put('random.bin', bytes(range(256)) * 4)).format == 'unknown'); ok('another layout', 'different layout' in raises(results.compare, r, results.read(put('big.bin', classic(4096)))))
ntag = H('04112233' ) ; uid = H('041122'); p0 = uid + bytes([0x88 ^ 4 ^ 0x11 ^ 0x22]); p1 = H('33445566'); pages = p0 + p1 + bytes([0x33 ^ 0x44 ^ 0x55 ^ 0x66, 0x48, 0, 0]) + H('E1101200') + bytes(41 * 4)
r = results.read(put('nfc-041122-20260102-030405.bin', pages)); ok('type 2', r.format == 'type2' and r.source == 'nfc' and r.title == 'NTAG213' and facts(r)['type2.pages_saved']['value'] == 45, r.title)
c = results.compare(r, results.read(put('n.bin', pages[:20] + b'x' + pages[21:]))); ok('type 2 compared', c.changed == ['page 5'] and len(c.unchanged) == 44); ok('different cards', 'different or unsupported' in raises(results.compare, r, results.read(a)))
def pm3(kind, **more): return json.dumps({'Created': 'proxmark3', 'FileType': kind, **more})
for kind in results.LF: r = results.read(put('proxmark3/lf-%d.json' % k, pm3(kind, Card={'ConfigBlock': '00148040'}, blocks={'0': '00148040', '1': 'FF8A1234', '2': '????????'}))); ok('LF ' + kind, r.format == 'pm3_lf' and '125 kHz' in r.title and facts(r)['lf.blocks_saved']['value'] == 2 and facts(r)['lf.config_saved']['value'] is True and r.source == 'proxmark')
blocks = {str(i): classic()[i * 16:i * 16 + 16].hex().upper() for i in range(64)}
for kind in ('mfc v2', 'mfc v3'): r = results.read(put('proxmark3/hf-mf.json', pm3(kind, blocks={**blocks, '5': '?' * 32}))); ok(kind, r.format == 'classic' and r.items['block 5'][0] == 'unread' and facts(r)['classic.blocks_saved']['value'] == 63, facts(r))
ok('classic with gaps in the numbers', results.read(put('proxmark3/hf-mf.json', pm3('mfc v2', blocks={'0': '00' * 16, '70': '00' * 16}))).warnings == ['unknown_layout'])
r = results.read(put('proxmark3/hf-mfu.json', pm3('mfu', blocks={'0': '04112233', '2': '00000000'}))); ok('mfu', r.format == 'type2' and facts(r)['type2.pages_saved']['value'] == 2 and r.items['page 1'][0] == 'unread')
r = results.read(put('proxmark3/d1.json', pm3('mfdes v1', Card={'VersionHW': '04', 'VersionSW': '04', 'AppListRefused': True}))); f = facts(r); ok('DESFire', f['desfire.version_saved']['value'] is True and f['desfire.applications']['value'] is None and f['desfire.applications']['reason'] == 'refused_by_card')
r = results.read(put('proxmark3/d2.json', pm3('mfdes v2', Applications={'000000': {}, '112233': {}}))); ok('DESFire applications', facts(r)['desfire.applications']['value'] == 2 and facts(r)['desfire.version_saved']['value'] is False)
for name, text in (('new', pm3('mfc v9')), ('odd', pm3('t55x7 \x1b[2J')), ('list', pm3(['x'])), ('other', '{"a": 1}'), ('broken', '{"Created": "proxmark3"'), ('text', 'hello'), ('empty', '')):
    r = results.read(put('proxmark3/u-%s.json' % name, text)); ok('unknown: ' + name, facts(r)['file.format']['coverage'] == 'unsupported' and facts(r)['file.size']['value'] == len(text) and '\x1b' not in said(reports.show_file, r.path))
r = results.read(put('auto/041122-20260102-030405-keys.txt', 'Card 041122\nCard, key 0, DES: 0011223344556677\nApplication 112233, key 1, AES: not in the lists\n')); ok('key check', [facts(r)[x]['value'] for x in ('keys.checked', 'keys.known')] == [2, 1])
r = results.read(put('bank-card-20260102-030405.json', json.dumps([{'aid': 'A0', 'number': '4929000000006', 'records': ['70']}]))); ok('bank card', r.format == 'payment_card' and facts(r)['payment.records']['value'] == 1 and '4929' not in said(reports.show_file, r.path) + json.dumps(r.observations))

# --- a saved document: whole, with a group missing, with another content
def tlv(t, d): return bytes([t]) + (bytes([len(d)]) if len(d) < 128 else b'\x82' + struct.pack('>H', len(d))) + d
DG = {1: b'P<UTOSENTINEL<<NAME', 2: b'picture', 3: b'finger'}
sod = tlv(0x30, tlv(6, H('678108010101')) + tlv(4, tlv(0x30, tlv(2, b'\0') + tlv(0x30, tlv(6, H('608648016503040201'))) + tlv(0x30, b''.join(tlv(0x30, tlv(2, bytes([n])) + tlv(4, hashlib.sha256(v).digest())) for n, v in DG.items())))))
def folder(name, files):
    for n, v in files.items(): put('%s/%s.bin' % (name, 'SOD' if n == 0 else 'DG%d' % n), v)
    return D + '/' + name
r = results.read(folder('passport-20260102-030405', {0: sod, 1: DG[1], 2: DG[2]})); f = facts(r); out = said(reports.show_file, r.path)
ok('document', r.groups.match == [1, 2] and f['document.groups_listed']['value'] == 3 and 'fit their checksum: 1, 2' in flat(out) and 'was not checked' in flat(out) and 'SENTINEL' not in out + json.dumps(r.observations), out)
r = results.read(folder('passport-20260102-040405', {0: sod, 1: b'other'})); f = facts(r); ok('missing group', r.groups.unread == [2] and r.groups.mismatch == [1] and f['document.groups_compared']['coverage'] == 'partial' and f['document.groups_compared']['reason'] == 'groups_missing' and r.warnings == ['document_mismatch'])
r = results.read(folder('passport-20260102-050405', {1: DG[1]})); f = facts(r); ok('no list', f['document.groups_listed']['value'] is None and f['document.groups_compared']['value'] == 0 and 'document.mismatches' not in f)
ok('another folder', 'no saved document' in raises(results.read, D + '/auto')); t = said(reports.main, ['capabilities']); ok('capabilities', 'Type 3: FeliCa recognized: yes, by nfcd. Read: public NDEF and FeliCa Lite blocks.' in flat(t) and 'Type 5: ISO 15693 recognized: yes, by nfcd. Read: public blocks and NDEF.' in flat(t))

# --- Bluetooth reports, made by the code that saves them
HEAD = 'Bluetooth device c0:a1:b2:c3:d4:e5 (LE, public), 2026-01-02 03:04:05\n\nWhat it announces:\n  Name           Watch\n  Signal         -50 dBm\n  Address        public\n'
SVC = '\nBattery Service\n  Battery Level: read, notify\n    %s\n    description: Main\n'
END = '\nWhat it says about itself:\n  Battery        87 %%\n\nValues read: %d, not given: %d\n'
one = put('bt-20260102-030405.txt', HEAD + SVC % '87 %' + SVC % '50 %' + '\nOwn\n  x: write\n' + END % (2, 0)); two = put('bt-20260102-040405.txt', HEAD.replace('Watch', 'Clock') + SVC % '87 %' + SVC % '(only after pairing)' + END % (1, 1))
r = results.read(one); f = facts(r); ok('report', f['gatt.services']['value'] == 3 and f['gatt.values_read']['value'] == 2 and f['gatt.values_read']['coverage'] == 'complete' and not r.partial, f)
c = results.compare(r, results.read(two)); ok('two of the same service', c.changed == ['announced: Name'] and c.first == ['service Own', 'rights of Own / x'] and ('value of Battery Service (2) / Battery Level', 'no value in the second') in c.open and 'value of Battery Service / Battery Level' in c.unchanged, vars(c))
cut = put('bt-20260102-050405.txt', HEAD + SVC % '87 %' + '\nNot complete: the connection broke off.\n'); t = flat(said(reports.compare, one, cut)); ok('a partial one', 'what is missing there may still exist' in t and 'Only in the first' in t and 'same card or device' in t, t); t = flat(said(reports.compare, one, two)); ok('two whole ones', 'may still exist' not in t)
r = results.read(put('bt-20260102-060405.txt', HEAD + '\nService without a kind\n  name: Serial\n  over: RFCOMM channel 1\n\nHeadset\n  over: RFCOMM channel 2\n\nServices: 2\n')); ok('classic services', not r.partial and r.items['Headset / over'] == ('observed', 'RFCOMM channel 2') and facts(r)['gatt.services']['value'] == 2, r.items)
r = results.read(put('ble-20260102-030405.txt', HEAD.replace('device c', 'LE device c').replace('(LE, public)', '(random)') + '\nNo result: it did not answer (x).\n')); ok('no services', r.partial and r.source == 'ble-radio' and facts(r)['gatt.services']['value'] == 0)
from lib.bluetooth import ble
class C:
    def __init__(s, **kw): s.__dict__.update(kw)
class Peer:
    def services(s): return [C(name='Battery Service', characteristics=lambda: [C(uuid='2a19', name='Battery Level', properties=0x12, value_handle=3, descriptors=lambda: [])])] * 2
    def read(s, h, long=False): return b'\x57'
with contextlib.redirect_stdout(io.StringIO()): rep = ble.Report(D, 'Bluetooth LE device c0:a1:b2:c3:d4:e5 (random)'); ble.announced(rep, {'name': 'W', 'makers': {}, 'data': {}, 'services': []}); ble.read_all(Peer(), rep, {}); rep.save()
r = results.read(rep.saved); ok('a report of ble.py', r.items['value of Battery Service (2) / Battery Level'] == ('observed', '87 %') and not r.partial and r.items['announced: Name'] == ('advertised', 'W'), r.items)
r = results.read(put('scans/bluetooth-20260102-030405.json', json.dumps({'source': 'bluetooth', 'start': 100, 'end': 160, 'devices': [{'address': 'c0:a1', 'name': 'SENTINEL'}, {'name': ''}]}))); ok('table', [facts(r)[x]['value'] for x in ('scan.devices', 'scan.named', 'scan.seconds')] == [2, 1, 60] and 'SENTINEL' not in said(reports.show_file, r.path))
R = __import__('random').Random(1); texts = [open(one, 'rb').read(), whole, ng, classic(), json.dumps({'Created': 'proxmark3', 'FileType': 'mfc v2', 'blocks': blocks}).encode(), sod]
for n in range(3000):
    d = bytearray(texts[n % len(texts)])
    for _ in range(R.randrange(1, 8)): d[R.randrange(len(d))] = R.randrange(256)
    open(T + '/fuzz', 'wb').write(d[:R.randrange(1, len(d) + 1)])
    try: results.read(T + '/fuzz')
    except Damaged: pass
    k += 1

# --- the evidence of a Bluetooth test: counted, compared only with the same expectation, exported without anything of the device
import copy
from lib.bluetooth import assessment, gatt, lifecycle, operations
RUN = 'ab' * 16; PLAN = {'scenario': 'access', 'transport': 'le', 'policy': [1]}
def evidence(*rules, **more):
    v = {k: None for k in assessment.KEYS}
    v.update(format=assessment.FORMAT, schema_version=1, run=RUN, scenario='access', plan_sha256='a' * 64, policy_sha256='b' * 64, tool='bluetooth', start_utc='2026-01-02T03:04:05Z', transport='le', backend='bluez', role='client', versions={'bluez': '5.88-1'},
             targets=[{'address': '00:00:5E:00:53:AA', 'address_type': 'public'}], states=[{'state': 'unpaired', 'available': True, 'evidence': 'observed', 'reason': None}], rules=[], operations=[], events=[{'event': 'x', 'peer': 'SENTINEL'}], execution='completed', coverage='complete',
             cleanup={'status': 'restored', 'resources': []}, limitations=[], artifacts=[{'path': 'bluetooth/SENTINEL', 'size': 1}])
    for i, (label, verdict) in enumerate(rules, 1):
        v['operations'].append({'ordinal': i, 'at_ms': 5, 'label': label, 'method': 'read', 'state': 'unpaired', 'size': 1, 'delivery': 'acknowledged', 'verified': None, 'error': None, 'error_number': None, 'seconds': 0.1, 'artifact': None})
        v['rules'].append({'label': label, 'access': 'read', 'state': 'unpaired', 'expected': 'deny', 'verdict': verdict, 'reason': None, 'operation': i})
    return {**v, **more}
def saved(v, run=RUN): return put('bluetooth/%s/assessment.json' % run, json.dumps(v))
one = saved(evidence(('180f#1/2a19#1', 'violated'), ('180f#1/2a1a#1', 'inconclusive'))); two = saved(evidence(('180f#1/2a19#1', 'satisfied'), ('180f#1/2a1a#1', 'satisfied')), 'cd' * 16)
r = results.read(one); f = facts(r); ok('evidence', (r.format, r.domain, r.source) == ('bluetooth_assessment', 'bluetooth', 'bluetooth') and r.when.startswith('2026-01-0') and f['bluetooth.rules_violated']['value'] == 1 and f['bluetooth.operations']['value'] == 2, f)
t = said(reports.show_file, one); ok('evidence on the screen', 'NOT as expected: 1' in t and 'violated' in t and 'SENTINEL' not in t and '53:AA' not in t, t)
t = flat(said(reports.compare, one, two)); ok('evidence compared', 'Changed: 1' in t and 'not comparable: 1' in t and '2a19' in t, t)
three = saved(evidence(policy_sha256='c' * 64), 'ef' * 16); ok('another expectation', 'expected different things' in (raises(reports.compare, one, three) or ''))
good = evidence(('180f#1/2a19#1', 'violated'))
for change in ({'schema_version': 2}, {'schema_version': True}, {'extra': 1}, {'run': '../x'}, {'scenario': 'x'}, {'execution': []}, {'rules': [{}]}, {'rules': None}, {'rules': [{**good['rules'][0], 'verdict': 'fine'}]}, {'rules': [{**good['rules'][0], 'operation': 7}]}, {'operations': [{**good['operations'][0], 'label': 'a\x1b[2J'}]},
               {'operations': [{**good['operations'][0], 'seconds': float('nan')}]}, {'cleanup': {'status': 'fine', 'resources': []}}, {'cleanup': 5}, {'campaign': {'attempted': -1}}, {'versions': {'a': 5}}, {'limitations': ['A B']}, {'events': [5]}, {'artifacts': [5]}):
    ok('damaged evidence %s' % change, raises(results.read, saved({**copy.deepcopy(good), **change}, '12' * 16)))
missing = dict(good); del missing['rules']; ok('evidence without its rules', raises(results.read, saved(missing, '12' * 16))); shutil.rmtree(D + '/bluetooth/' + '12' * 16)
put('bluetooth/' + RUN + '/contacts.vcf', 'SENTINEL'); put('bluetooth/' + RUN + '/plan.json', json.dumps({'format': 'dkit-bluetooth-plan'})); f = put('bluetooth/' + RUN + '/local-hci.pcap', pcap([(5, 0, b'\0\0\0\2abc', 0)], link=254)); ok('local recording', results.read(f).domain == 'bluetooth' and 'HCI' in results.read(f).title)
t = said(reports.main, ['files', '--domain', 'bluetooth']); ok('evidence in the catalog', flat(t).count('assessment.json') == 3 and 'local-hci.pcap' in t and 'contacts' not in t and 'plan.json' not in t, t)
with contextlib.redirect_stdout(io.StringIO()): name = reports.add(one)
text = json.dumps(reports.model(name)) + reports.page(reports.model(name)); ok('evidence exported', 'SENTINEL' not in text and '53:AA' not in text and '2a19' not in text and RUN not in text and 'bluetooth.rules_violated' in text, text)

# Real assessment serialization for each typed RF transport; no backend is opened.
# A refused controller submission is one attempt and zero accepted packets.
for transport in ('phy', 'esb', 'dot15d4'):
    settings = {'frequencies_mhz': [2400]} if transport == 'phy' else {'channels': [0 if transport == 'esb' else 11]}
    plan = operations.checked(operations.draft('rf-packets', transport, 'whad', rf_packets=settings,
                                              consent=['interference'], limits={'rf_seconds': 1}))
    runtime = lifecycle.Runtime(T + '/rf-runtime-' + transport)
    with assessment.Run('ble-radio', plan, D, runtime, say=lambda *_: None) as rf_run:
        rf_run.session.hardware = {}
        rf_run.limit('receiver_effect_unverified')
        rf_run.value['campaign'] = {'attempted': 1, 'planned': 1, 'reason': 'local_refusal', 'submitted_pdus': 0}
        rf_run.value['events'].append({'event': 'local_refusal', 'private_fixture': 'SENTINEL-RF-PAYLOAD'})
        rf_run.operation('rf-packet', 'send', gatt.Outcome('local_error', error='local_refusal'), size=32)
    path = os.path.join(rf_run.folder, 'assessment.json')
    raw = json.load(open(path)); assessment.check(raw)
    r = results.read(path); f = facts(r)
    ok(transport + ' RF assessment retains typed transmitter and zero accepted',
       raw['role'] == 'transmitter' and raw['targets'] == [] and raw['campaign']['submitted_pdus'] == 0 and
       f['bluetooth.transport']['value'] == transport and f['bluetooth.operations_local_error']['value'] == 1 and
       f['bluetooth.operations_queued']['value'] == 0 and f['bluetooth.cases']['value'] == 1 and not runtime.locks)
    text = flat(said(reports.show_file, path))
    ok(transport + ' RF file shows neutral transport and attempted cases',
       'Transport: ' + transport in text and 'Cases attempted: 1 of 1' in text and
       'Kind of Bluetooth' not in text and 'Cases sent' not in text, text)
    with contextlib.redirect_stdout(io.StringIO()): imported = reports.add(path)
    text = flat(said(reports.show_record, imported))
    ok(transport + ' imported RF summary preserves attempt semantics',
       'Transport: ' + transport in text and 'Cases attempted: 1 of 1' in text and 'SENTINEL' not in text, text)
    said(reports.export, imported, 'json', True); said(reports.export, imported, 'html', True)
    exported = json.load(open(D + '/sessions/' + imported + '/report.json'))
    page = open(D + '/sessions/' + imported + '/report.html').read()
    observations = {item['code']: item for item in exported['observations']}
    ok(transport + ' RF export preserves schema keys and zero queued',
       exported['schema_version'] == 1 and observations['bluetooth.transport']['value'] == transport and
       observations['bluetooth.operations_queued']['value'] == 0 and observations['bluetooth.cases']['value'] == 1)
    ok(transport + ' RF export labels and privacy', 'Transport' in page and 'Cases attempted' in page and
       'Kind of Bluetooth' not in page and 'Cases sent' not in page and
       'SENTINEL' not in page + json.dumps(exported) and 'private_fixture' not in page + json.dumps(exported))
shutil.rmtree(D + '/bluetooth'); shutil.rmtree(D + '/sessions')

# --- the catalog
t = said(reports.main, ['files']); ok('catalog', all(x in t for x in ('rfid, pm3 lf:', 'rfid, classic:', 'wifi, capture:', 'bluetooth, bluetooth report:', 'nfc, document:', 'time not known')) and '.meta.json' not in t and 'u-text' not in t, t)
t = said(reports.main, ['files', '--domain', 'bluetooth']); ok('catalog of a domain', 'classic' not in t and 'bluetooth table' in t)

# --- records: list, show, compare
def record(tool, *obs, cleanup='not_required', domain='nfc', files=(), **know):
    with Session(domain, tool, D) as s:
        s.cleanup = cleanup; s.hardware = {}
        for o in obs: s.observe(*o[:3], **(o[3] if len(o) > 3 else {}))
        for key, value in know.items(): s.know(key, value, 'usb_id')
        for x in files: s.keep(x)
    return s.id
ok('no records yet', 'no records' in said(reports.main, ['list'])); private = put('SENTINEL-name.bin', b'SENTINEL')
x = record('nfc', ('ndef.records', 0, 'records'), ('test.a', 5, 'items'), ('test.b', None, None, {'coverage': 'unavailable', 'reason': 'no_answer'}), ('test.u', 1, 'bytes'), ('test.same', 1), files=[private], adapter_model='Reader <b>&"\'', firmware_version='rev 0ffe4711aabb22 of /home/SENTINEL', driver_version='c0:a1:b2:c3:d4:e5')
y = record('nfc', ('ndef.records', None, 'records', {'coverage': 'unavailable', 'reason': 'no_answer'}), ('test.a', 6, 'items'), ('test.u', 1, 'kib'), ('test.same', 1), ('test.new', 1), cleanup='failed')
w = record('airodump', ('recording.files', 1, 'files'), domain='wifi')
t = said(reports.main, ['list']); ok('list', x[:8] in t and w[:8] in t and 'NOT EVERYTHING WAS PUT BACK' in flat(t) and 'coverage partial' in flat(t))
ok('filters', w[:8] not in said(reports.main, ['list', '--domain', 'nfc']) and x[:8] not in said(reports.main, ['list', '--source', 'airodump']) and 'no records' in said(reports.main, ['list', '--status', 'failed']) and 'no records' in said(reports.main, ['list', '--until', '2001-01-01']) and x[:8] in said(reports.main, ['list', '--since', '2001-01-01']))
t = flat(said(reports.main, ['show', x[:8]])); ok('show', 'NFC records: 0 records' in t and 'Test b (' not in t.replace('Test b: not known (unavailable, no answer)', '') and 'SENTINEL-name.bin: there' in t, t)
ok('cleanup comes before the results', said(reports.main, ['show', y]).index('NOT EVERYTHING') < said(reports.main, ['show', y]).index('Test a'))
t = flat(said(reports.main, ['compare', x[:8], y[:8]])); ok('compare', all(p in t for p in ('Changed: 1, the same: 1, only in the first: 1, only in the second: 1, not comparable: 2', 'Changed: test.a (operation)', 'ndef.records (operation): no value in the second', 'test.u (operation): different units')), t)
ok('other tools', 'different tools' in raises(reports.compare, x, w) and 'cannot be compared' in raises(reports.compare, x, a) and 'no record' in raises(reports.compare, x, 'ffff0000')); ok('one character', raises(reports.full_id, x[:3]))
t = said(reports.main, ['verify', x]); ok('verify', 'unchanged' in t); open(private, 'w').write('SENTINEl'); ok('verify finds a change', 'CHANGED' in said(reports.main, ['verify', x]) and 'there' in said(reports.main, ['show', x])); os.remove(private); ok('missing file', 'not there any more' in said(reports.main, ['show', x]))

# --- export: the same in both forms, nothing private
sums = lambda: {os.path.join(p, n): hashlib.sha256(open(os.path.join(p, n), 'rb').read()).hexdigest() for p, _, f in os.walk(D) for n in f}
before = sums(); t = said(reports.main, ['export', x, 'json'], answers=['no']); ok('declined', 'Nothing was saved' in t and sums() == before)
for answers in ([], ['']): 
    try: said(reports.main, ['export', x, 'json'], answers=answers)
    except EOFError: pass
    ok('no answer', sums() == before)
t = said(reports.main, ['export', x, 'json'], answers=['yes']); said(reports.main, ['export', x, 'html', '--yes']); said(reports.main, ['export', x, 'html', '--yes'])
base = '%s/sessions/%s/report' % (D, x); J = open(base + '.json').read(); W = open(base + '.html').read(); ok('again beside it', os.path.exists(base + '-2.html') and {p: h for p, h in sums().items() if p in before} == before)
ok('nothing private', not any(p in v for v in (J, W) for p in ('SENTINEL', '0ffe4711', 'c0:a1', D, x, '/home', '.bin')) and '(removed)' in J and '(removed)' in W, J)
ok('escaped', 'Reader &lt;b&gt;&amp;&quot;&#x27;' in W and '<b>' not in W and json.loads(J)['hardware']['adapter_model']['value'] == 'Reader <b>&"\''); ok('nothing to run or load', not re.search(r'<script|https?:|src=|href=|<img|<link|onerror', W, re.I) and "default-src 'none'" in W)
import html
model = json.loads(J); text = flat(html.unescape(re.sub('<[^>]*>', ' ', W)))
ok('the same results', all(flat('%s %s %s' % (reports.title(o), reports.described(o), o['code'])) in text for o in model['observations']) and model['files'] == {'missing': 1} and 'not there' not in J and all(flat('%s %s' % (reports.words(n), v)) in text for n, v in model['run'].items() if v is not None))
said(reports.main, ['export', y, 'json', '--yes']); m2 = json.load(open('%s/sessions/%s/report.json' % (D, y))); ok('cleanup in it', m2['run']['cleanup'] == 'failed' and m2['observations'][0]['value'] is None and m2['observations'][0]['reason'] == 'no_answer')
s = Session('nfc', 'x', D); ok('not of a running one', 'no result' in raises(reports.export, s.id, 'json', True)); s.end()

for v in ('Droidian 20261115', '5.10.168-volla-vidofnir', '2026-12-28+Classic6'): ok('not private: ' + v, reports.public(v) == v)
for v in ('20262115', '4929000000006', 'a@b', '11223344', '0011223344aabb', '04-11-22-33', '202611151'): ok('private: ' + v, reports.public(v) == '(removed)')
s = json.load(open(session.data_root() + '/sessions/%s/manifest.json' % y)); s['tool_version'] = '0a1b2c3d4e5f'; json.dump(s, open(D + '/sessions/%s/manifest.json' % y, 'w')); ok('own version', reports.model(y)['run']['tool_version'] == '0a1b2c3d4e5f')
# --- import: only on request, only the summary
before = sums(); said(reports.main, ['show', a]); said(reports.main, ['compare', a, b]); ok('looking changes nothing', sums() == before)
said(reports.main, ['import', a]); m, h, o, _ = session.details(D, reports.pick(source='reports')[0]['id']); ok('import', m['tool'] == 'reports' and m['warnings'] == ['imported_history_unknown'] and len(m['artifacts']) == 1 and not any(v[0] for v in h.values()) and any(v['code'] == 'classic.blocks_read' for v in o))
outside = T + '/out.bin'; open(outside, 'wb').write(classic()); said(reports.main, ['import', outside]); found = [m for m in reports.pick() if 'source_not_in_data_folder' in m['warnings']]; ok('from outside', len(found) == 1 and found[0]['artifacts'] == [])
ok('unknown is not imported', 'not supported' in raises(reports.add, D + '/proxmark3/u-text.json')); ok('nothing old was changed', {p: h for p, h in sums().items() if p in before} == before)

# --- the menu, and as a program with only this tool installed, without root
menu_text = said(reports.menu, answers=[''])
t = flat(menu_text)
menu_labels = ['Number: Session results', 'Two numbers: Compare results',
               'e NUMBER: Export report', 'f: Saved captures and dumps', 't: NFC capabilities']
ok('menu describes results before file utilities and capabilities',
   all(label in t for label in menu_labels) and
   [t.find(label) for label in menu_labels] == sorted(t.find(label) for label in menu_labels), t)
ok('menu labels fit a narrow phone terminal',
   all(len(line) <= 32 for line in menu_text.splitlines()
       if line.startswith(('Number:', 'Two numbers:', 'e NUMBER:', 'f:', 't:', 'Enter:'))))
# Capture argparse help without changing its normal successful exit.
def help_output():
    try:
        reports.main(['--help'])
    except SystemExit as error:
        if error.code:
            raise
t = flat(said(help_output))
ok('help describes artifact verification and capability limits',
   'verify saved artifact checksums' in t and 'inspect NFC backend evidence and software formats' in t, t)
t = said(reports.menu, answers=['1', '1 2', 'x', '99', '1 2 3', 't', 'f', '', 'e 1', 'json', 'no', '']); ok('menu', t.count('Type one or two numbers') == 3 and 'Type 5' in t and 'Nothing was saved' in t, t[-300:])
only = T + '/work/only'; os.mkdir(T + '/work') # the folder for the phone, as the installer makes it
subprocess.run(['bash', '-c', 'die() { echo "$*" >&2; exit 1; }; . "$SRC/lib/apps.sh"; . "$SRC/lib/installer/deploy.sh"; WORK="$1"; stage "$1/only" reports', 'x', T + '/work'], env={**os.environ, 'SRC': os.path.abspath(ROOT + '/tools')}, check=True)
ok('only this tool', [n for _, _, names in os.walk(only + '/apps') for n in sorted(names)] == ['reports.py', 'reports.sh']); os.system('chmod 755 %s %s/work' % (T, T))
drop = ['setpriv', '--reuid=65534', '--clear-groups'] if os.getuid() == 0 else []
if drop: os.system('chown -R 65534 ' + D)
run = lambda *args: subprocess.run([*drop, 'unshare', '-rn'][:len(drop)] + [sys.executable, '-I', '-B', only + '/apps/phone/reports.py', *args], env={'PATH': os.environ['PATH'], 'OUT': D}, capture_output=True, text=True, stdin=subprocess.DEVNULL, cwd='/')
r = run('list'); ok('only the viewer, without root', r.returncode == 0 and w[:8] in r.stdout and not r.stderr, r); r = run('show', a); ok('a file', 'Blocks read: 60 of 64' in flat(r.stdout), r); r = run('export', w, 'html', '--yes'); ok('export without root', r.returncode == 0 and os.path.exists('%s/sessions/%s/report.html' % (D, w)), r)
for args in (['show', 'nothing'], ['compare', a, one], ['import', '/none'], ['export', 'ffffffff', 'json']): r = run(*args); ok('error for %s' % args[0], r.returncode == 1 and r.stderr.startswith('Not done: ') and 'Traceback' not in r.stderr, r)
print('%d checks, %d failed' % (k, bad)); sys.exit(1 if bad else 0)
