# What ble.py and ble_record.py in lib/bluetooth add to the table: announcements, trackers, the search by
# signal, saved scans, the check of a device and of a recording. Everything here is made up.
import contextlib, io, os, random, stat, struct, sys, tempfile, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path[:0] = [os.path.join(ROOT, "tools", "apps", "bluetooth"), os.path.join(ROOT, "tools")]
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding='utf-8')
import importlib.util
spec = importlib.util.spec_from_file_location('n_app', os.path.join(ROOT, 'tools', 'apps', 'bluetooth', 'ble-radio.py'))
n = importlib.util.module_from_spec(spec); spec.loader.exec_module(n)
from lib.bluetooth import ble, ble_record as rec
k = 0
def ok(c, t):
    global k; k += 1
    if not c: print('FAILED', t); sys.exit(1)
def ad(*r): return b''.join(bytes([len(v) + 1, t]) + v for t, v in r)
def pdu(kind, a, data=b'', rnd=0): d = bytes.fromhex(a.replace(':', ''))[::-1] + data; return bytes([kind | (64 if rnd else 0), len(d)]) + d
def quiet(f, *a, **w):
    o = io.StringIO()
    with contextlib.redirect_stdout(o): f(*a, **w)
    return o.getvalue()
def u16(x): return struct.pack('<H', x)
R = random.Random(7)

# --- fields of an advertisement
own = '6e400001-b5a3-f393-e0a9-e50e24dcca9e'
raw = bytes.fromhex(own.replace('-', ''))[::-1]
i = ble.advertised(ad((1, b'\6'), (8, b'Wa'), (9, b'Watch'), (0x19, u16(0xC1)), (10, b'\xf8'), (3, u16(0x180D) + u16(0x180F)),
                      (7, raw), (0x16, u16(0xFCD2) + b'\x40'), (0xFF, u16(0x4C) + b'\x10\5'), (0x21, raw + b'z')))
ok(i == {'flags': 6, 'short': 'Wa', 'name': 'Watch', 'appearance': 0xC1, 'tx': -8, 'services': [0x180D, 0x180F, own],
         'data': {0xFCD2: b'\x40', own: b'z'}, 'makers': {0x4C: b'\x10\5'}}, i)
ok(ble.unpack(__import__('json').loads(__import__('json').dumps(ble.pack(i)))) == i, 'pack')
H = lambda *r: ble.recognize(ble.advertised(ad(*r)))
ok(H((0x19, u16(0xC1))) == 'watch' and H((0x19, u16(0)), (0xFF, u16(0x75) + b'x')) == 'Samsung', 'appearance')
ok(H((7, raw)) == 'Nordic UART' and H((3, u16(0x1800) + u16(0x180F) + u16(0x180D))) == 'Heart Rate' and H((3, u16(0x1800))) == '', 'services')
# --- addresses
for a, r, c in (('c0', 1, 0), ('ff', 1, 0), ('7f', 1, 1), ('40', 1, 1), ('00', 1, 1), ('3f', 1, 1), ('7f', 0, 0), ('00', 0, 0)):
    ok(ble.changes((a + ':00:00:00:00:01', bool(r))) == bool(c), ('changes', a, r))
# --- trackers
T = lambda *r: ble.tracker(ble.advertised(ad(*r)))
ok(T((0xFF, u16(0x4C) + b'\x12\x19\x10' + bytes(24))) == ('AirTag or similar', True), 'airtag')
ok(T((0xFF, u16(0x4C) + b'\x12\x02\x18\1')) == ('AirPods', False), 'airpods with owner')
ok(T((0xFF, u16(0x4C) + b'\x10\5\1\2')) is None and T((0xFF, u16(0x4C) + b'\x12')) is None and T((0xFF, u16(0x75) + b'\x12\x19\x10')) is None, 'no tracker')
for b0, away in ((0x11, None), (0x12, True), (0x13, True), (0x15, False)):
    ok(T((0x16, u16(0xFD5A) + bytes([b0]) + bytes(19))) == ('SmartTag', away), 'smarttag')
ok(T((0x16, u16(0xFEAA) + b'\x40' + bytes(20))) == ('Google Find Hub tag', False) and T((0x16, u16(0xFEAA) + b'\x41' + bytes(20)))[1], 'google')
ok(T((0x16, u16(0xFEAA) + b'\x10\0\0a')) is None, 'a beacon is no tracker')
ok(T((3, u16(0xFEED))) == ('Tile', None) and T((3, u16(0xFE33))) == ('Chipolo', None), 'tile, chipolo')
ok(T((0x16, u16(0xFCB2) + b'\1\0x')) == ('Apple Find My', True) and T((0x16, u16(0xFCB2) + b'\2\1x')) == ('Google Find Hub tag', False), 'common format')
# --- beacons and sensors
B = lambda *r: ble.beacon(ble.advertised(ad(*r)))
x = B((0xFF, u16(0x4C) + b'\2\x15' + bytes(range(16)) + b'\0\1\0\2\xc5'))
ok(x == ('iBeacon', [('network', '00010203-0405-0607-0809-0a0b0c0d0e0f'), ('beacon', '1 / 2')]), x)
x = B((0xFF, u16(0x499) + bytes.fromhex('0512FC5394C37C0004FFFC040CAC364200CDCBB8334C884F'))) # from the description of the format
ok(dict(x[1]) == {'temperature': '24.30 °C', 'humidity': '53.5 %', 'pressure': '1000.4 hPa', 'battery': '2.98 V'}, x)
x = B((0x16, u16(0xFCD2) + bytes.fromhex('4002CA0903BF13'))) # from the description of the format
ok(x == ('BTHome temperature'.split()[0] + ' 25.06°C 50.55%', [('temperature', '25.06 °C'), ('humidity', '50.55 %')]), x)
ok(B((0x16, u16(0xFCD2) + bytes.fromhex('4002F0D8')))[1] == [('temperature', '-100 °C')] and 'encrypted' in B((0x16, u16(0xFCD2) + b'\x41zz'))[1][0][1], 'bthome')
ok(B((0x16, u16(0xFEAA) + b'\x10\xeb\3example\7'))[1] == [('web page', 'https://example.com')], 'url')
x = B((0x16, u16(0xFEAA) + bytes.fromhex('20000BB81580000000010000D2F0')))
ok(x[1] == [('battery', '3.00 V'), ('temperature', '21.5 °C'), ('runs for', '0.1 days')], x)
for _ in range(20000):
    d = R.randbytes(R.randrange(0, 40)); f = R.choice([(0xFF, 0x4C), (0xFF, 0x499), (0x16, 0xFCD2), (0x16, 0xFEAA), (0x16, 0xFD5A), (0x16, 0xFCB2), (0xFF, 0x4C)])
    d = R.choice([b'', b'\x12\x19', b'\2\x15', b'\5', b'\x40', b'\x20\0', b'\x10\0\3']) + d
    i = ble.advertised(ad((f[0], u16(f[1]) + d)))
    text = ble.recognize(i) + str(ble.beacon(i)) + str(ble.tracker(i))
    ok(text.isprintable(), text)
    k += 1

# --- a missing signal is not the nearest device
t = n.Table(); t.add(pdu(0, 'c0a1b2c3d401', ad((9, b'Quiet')), 1), None, now=1); t.add(pdu(0, 'c0a1b2c3d402', ad((9, b'Near')), 1), -50, now=1)
l = t.lines(60, now=1); ok('Near' in l[2] and 'Quiet' in l[3] and '   ?' in l[3], l)
t.add(pdu(0, 'c0a1b2c3d401', b'', 1), -40, now=2); ok('Quiet' in t.lines(60, now=2)[2] and '-40' in t.lines(60, now=2)[2], 'signal later')
t.add(pdu(4, '7fa1b2c3d403', ad((3, u16(0xFEED))), 1), -70, now=2); l = t.lines(60, now=2)
ok('(Tile)' in l[4] and '03~' in l[4] and l[5] == '~ 1 with an address that changes', l)
t = ble.Table(); t.MOST = 100
for j in range(1000): t.update(('c0:00:00:00:%02x:%02x' % (j >> 8, j & 255), True), -50, now=j)
ok(len(t.devices) <= 100 and ('c0:00:00:00:03:e7', True) in t.devices, 'does not grow for ever')

# --- trackers near for long
tag = lambda a: pdu(2, a, ad((0xFF, u16(0x4C) + b'\x12\x19\x10' + bytes(24))), 1)
t = n.Trackers(); t.start = 0
for s in range(0, 1300, 5): t.add(tag('7fa1b2c3d401' if s < 650 else '7fa1b2c3d402'), -60, now=s)
t.add(pdu(0, 'c0a1b2c3d409', ad((9, b'Watch')), 1), -30, now=1290); t.add(pdu(2, '7fa1b2c3d402', ad((0xFF, u16(0x4C) + b'\x10\5\1')), 1), -60, now=1296)
g = t.tags(1300); ok(len(g) == 1 and g[0]['addresses'] == 2 and g[0]['warn'] and g[0]['near'] > 1200, g)
l = t.lines(80, 24, now=1300); ok(l[0].startswith('1 trackers, 1 near you for long') and l[1].startswith('! AirTag or similar, -60 dBm') and 'away from its owner, 2 addresses' in l[2], l)
t = n.Trackers()
for s in range(0, 300, 5): t.add(tag('7fa1b2c3d401'), -60, now=s); t.add(tag('7fa1b2c3d402'), -62, now=s)
ok(len(t.tags(300)) == 2 and not any(x['warn'] for x in t.tags(300)), 'two at the same time are two')
t = n.Trackers()
for s in range(0, 900, 5): t.add(pdu(2, '7fa1b2c3d401', ad((0x16, u16(0xFD5A) + b'\x15' + bytes(19))), 1), -60, now=s)
ok(not t.tags(900)[0]['warn'], 'near its owner'); ok('near its owner' in t.lines(80, now=900)[2], 'said')
t = n.Trackers({'7f:a1:b2:c3:d4:01': '09:10'}); t.add(tag('7fa1b2c3d401'), -60, now=1); ok(t.tags(1)[0]['warn'] and 'also here at 09:10' in t.lines(80, now=1)[2], 'earlier')
ok('None so far' in n.Trackers().lines(80, 24)[1], 'none')
for _ in range(300):
    t = n.Trackers()
    for _ in range(40): t.add(tag('7fa1b2c3d4%02x' % R.randrange(30)), R.choice([None, -50, -90]), now=R.random() * 2000)
    for c, r in ((36, 12), (53, 24), (90, None)): l = t.lines(c, r, now=2000); ok(all(ble.width(x) <= c for x in l) and (not r or len(l) < r), (c, r, l))

# --- the search by signal
key = ('c0:a1:b2:c3:d4:01', True)
f = n.Finder(key, 'My keys'); f.start = 0; ok('Not heard yet.' in f.lines(50, now=0), 'silent')
for s in range(20): f.add(pdu(0, 'c0a1b2c3d401', b'', 1), -90 + s * 2, now=s / 2); f.add(pdu(0, 'c0a1b2c3d402', b'', 1), -20, now=s / 2)
l = f.lines(50, now=9.5); ok('getting closer' in ' '.join(l) and 'best so far: -52 dBm' in l and l[0] == 'My keys', l)
for s in range(20): f.add(pdu(0, 'c0a1b2c3d401', b'', 1), -55 - s * 2, now=10 + s / 2)
l = f.lines(50, now=19.5); ok('getting farther' in ' '.join(l) and 'FAR' in ' '.join(l), l)
ok('Not heard for 40 seconds.' in f.lines(50, now=59.5), 'gone'); ok(max(map(len, f.lines(36, now=19.5))) <= 36, 'width')
bar = lambda r: (lambda f: (f.update(key, r, now=1), f.lines(50, now=1)[3].count('#'))[1])(n.Finder(key, 'x'))
ok(bar(-30) > bar(-60) > bar(-90) >= 1 and bar(-127) == 1 and bar(20) == 48, 'bar')

# --- saved scans
folder = tempfile.mkdtemp()
def table(*devices):
    t = n.Table(); now = time.monotonic(); t.start = now - 120
    for a, r, name in devices: t.add(pdu(0, a, ad((9, name.encode())) if name else b'', r), -60, now=now)
    return t
o = quiet(ble.keep, table(('c0a1b2c3d401', 1, 'Watch'), ('7fa1b2c3d402', 1, 'Phone'), ('7fa1b2c3d403', 1, ''), ('00a1b2c3d404', 0, 'Printer\x1b[2J')), 'ble-radio', folder)
path = o.split('Scan saved: ')[1].strip(); ok(stat.S_IMODE(os.stat(path).st_mode) == 0o600 and 'Compared' not in o, o)
os.rename(path, path.replace(time.strftime('%Y'), '2020'))
o = quiet(ble.keep, table(('c0a1b2c3d401', 1, 'Watch'), ('7fa1b2c3d412', 1, 'Phone'), ('7fa1b2c3d413', 1, ''), ('00a1b2c3d405', 0, 'Lamp')), 'ble-radio', folder)
ok('New: 1\n  00:a1:b2:c3:d4:05  -60 dBm  Lamp' in o and 'Not here any more: 1\n  00:a1:b2:c3:d4:04' in o and 'In both: 2' in o and '1 then, 1 now' in o and '2 min:' in o and '\x1b' not in o, o)
for bad in ('{', '[]', '{"source":"ble-radio","start":1,"end":2,"devices":[{"address":"x"}]}', '{"source":"ble-radio","start":1,"end":2,"devices":[1]}', ''):
    open(os.path.join(folder, 'scans', 'nrf52840-99990101-000000.json'), 'w').write(bad); ok(len(ble.earlier_scans(folder)) == 2, 'damaged')
ok(ble.earlier_scans(folder, 'bluetooth') == [] and ble.earlier_scans('/does/not/exist') == [], 'other source')
import builtins
def typed(*a): a = list(a); return lambda _='': a.pop(0)
real, builtins.input = builtins.input, typed('9', 'x', '1', '2 1', '')
o = quiet(ble.look_back, folder); ok(o.count('Type one or two') == 2 and 'New: 1' in o and 'Lamp' in o, o)
got = []; builtins.input = typed('0', 'f2', '1', 'F 1', 'f', ''); o = quiet(ble.choose, ['a', 'b'], lambda d: got.append(d), lambda d: got.append('find ' + d))
ok(got == ['find b', 'a', 'find a'] and 'There is no 0' in o and 'such number' in o, (got, o)); builtins.input = real
s = ble.earlier_scans(folder)[0]; d = dict(s[1]['devices'][0], tracker=True, address='7f:00:00:00:00:01', last=time.time() - 3600)
__import__('json').dump(dict(s[1], devices=[d, dict(d, address='7f:00:00:00:00:02', last=time.time() - 90000)]), open(s[0], 'w'))
ok(list(ble.seen_trackers(folder)) == ['7f:00:00:00:00:01'], 'trackers of the last day')

# --- the check of a device
class Lines:
    def __init__(s): s.t = []
    def add(s, a, b=None): s.t.append(a)
r = Lines(); ble.check(('00:a1:b2:c3:d4:04', False), {'name': 'Demo'}, {'given': {0x2A25}, 'count': 9, 'locked': 1, 'writable': ['Alert (0x2A06)'], 'update': True}, r); o = '\n'.join(r.t)
ok(all(x in o for x in ('never changes', 'its name: Demo', 'serial number', 'read: 9', 'itself: 1', 'Alert (0x2A06)', 'not known', 'firmware')), o)
r = Lines(); ble.check(('7f:a1:b2:c3:d4:04', True), {}, {}, r); ok(len(r.t) == 2 and 'ok Its address changes' in r.t[1], r.t)
r = Lines(); ble.announced(r, ble.advertised(ad((0xFF, u16(0x4C) + b'\x12\x19\x10' + bytes(24)))), None); ok('AirTag or similar, away from its owner' in '\n'.join(r.t), r.t)

# --- notifications over the dongle, with an imitation of WHAD
import types
class Gatt:
    cb = {}
    def register_notification_callback(s, h, f): s.cb[h] = f
class Device:
    def __init__(s): s.sent = []
    def services(s): return []
    def read(s, h, long=False): return b''
    def write(s, h, v):
        s.sent.append((h, v))
        if v == b'\1\0': Gatt.cb[30](30, b'\0\x48', indication=False)
class C:
    uuid, name, properties, value_handle, gatt = '2A37', 'Heart \x1b[2JRate', 0x10, 30, Gatt()
D = Device(); state = {}; r = Lines(); quiet(ble.notifications, n.Peer(D, state), [(C(), 31)], 1, r)
ok(D.sent == [(31, b'\1\0'), (31, b'\0\0')] and '72 per minute' in '\n'.join(r.t) and 'Received: 1' in '\n'.join(r.t) and '\x1b' not in '\n'.join(r.t) and 'beat' in state, (D.sent, r.t))
class ConnectionLostException(Exception): pass
D.write = lambda h, v: (_ for _ in ()).throw(ConnectionLostException())
try: quiet(ble.notifications, n.Peer(D, {}), [(C(), 31)], 1, Lines()); ok(False, 'lost')
except ConnectionLostException: ok(True, '')

# --- recordings
A, H2 = '7fa1b2c3d401', 'c0a1b2c3d402'
def connect(access=0x50655D3A, interval=24, latency=0, timeout=500, channels=b'\xff\xff\xff\xff\x1f', hop=7):
    d = bytes.fromhex(A)[::-1] + bytes.fromhex(H2)[::-1] + struct.pack('<I3sBHHHH5sB', access, b'abc', 2, 1, interval, latency, timeout, channels, hop | 0x20)
    return bytes([5 | 0x40 | 0x80, len(d)]) + d
c = rec.connection(connect(latency=4)); ok(c == {'access': 0x50655D3A, 'interval': 30.0, 'latency': 4, 'timeout': 5.0, 'channels': 37, 'hop': 7}, c)
ok(rec.settings(c) == 'every 30 ms, may skip 4, given up after 5 s, 37 of 37 channels, hop 7', rec.settings(c))
ok(rec.connection(connect(interval=0)) is None and rec.connection(connect()[:30]) is None, 'impossible')
t = n.HostTable(); t.add(connect(), -50, now=1); ok('every 30 ms' in t.lines(200, now=2)[-1] and 'every' not in ' '.join(t.lines(200, 20, now=2)), 'links')
def pcap(*p, crc=3):
    out = b'\xd4\xc3\xb2\xa1\2\0\4\0ble\0\0\0\0\0' + struct.pack('<II', 65535, 256) # WHAD writes its own name in here
    for i, (access, d) in enumerate(p):
        x = struct.pack('<BbbBIH', 0, -50, -128, 0, 0, 1 | 2 | crc << 10) + struct.pack('<I', access) + d + b'crc'
        out += struct.pack('<IIII', 1700000000 + i, 0, len(x), len(x)) + x
    return out
AC = 0x50655D3A
ll = lambda *b: (AC, bytes([3, len(bytes(b))]) + bytes(b))
l2 = lambda cid, b: (AC, bytes([2, len(b) + 4]) + struct.pack('<HH', len(b), cid) + b)
adv = lambda p: (0x8E89BED6, p)
enc = lambda old: ll(3, *([1] * 10 if old else [0] * 10), *range(12)); rsp = ll(4, *range(12)); go = ll(5)
sm = lambda code, io, auth, size=16: l2(6, bytes([code, io, 0, auth, size, 0, 0]))
val = l2(4, b'\x1b\5\0secret')
def words(*p): 
    path = os.path.join(folder, 'ble-1.pcap'); open(path, 'wb').write(pcap(*p)); return quiet(rec.tell, path)
o = words(adv(connect()), val, val, ll(12, 9, 0x59, 0, 0, 0), ll(2, 0x13)); ok('NOT ENCRYPTED' in o and 'could read: 2' in o and 'Bluetooth 5.0, chip from Nordic' in o and 'ended by a user' in o and '7f:a1:b2:c3:d4:01 connected to c0:a1:b2:c3:d4:02' in o and 'secret' not in o, o)
o = words(adv(connect()), sm(1, 4, 0x0D), sm(2, 1, 0x0D), enc(False), rsp, go, val, (AC, b'\2\x09' + bytes(9))); ok('LE Secure Connections' in o and 'Encryption started' in o and 'WEAK' not in o and 'could read' not in o and 'Nobody' not in o, o)
o = words(adv(connect()), sm(1, 4, 0x0D), sm(2, 3, 1, 7), enc(False), rsp, go); ok('legacy' in o and 'WEAK' in o and 'Nobody' in o and '7 of 16' in o, o)
o = words(adv(connect()), enc(True), rsp, go); ok('earlier pairing, the old way' in o and 'Encryption started' in o, o)
o = words(adv(connect()), enc(False), rsp, (AC, b'\2\x0b' + bytes(11))); ok('Encryption started' in o and 'with LE Secure' in o, 'start not received')
o = words(adv(connect()), enc(True), rsp, ll(0x0D, 6), val); ok('refused' in o and 'could read: 1' in o, o)
o = words(adv(connect()), enc(True), val); ok('NOT ENCRYPTED' in o, 'only asked')
o = words((0x11223344, val[1])); ok('start is not in the recording' in o and 'could read: 1' in o, o)
o = words(adv(connect()), (0x11223344, val[1])); ok('1 connections' in o and 'connected to' in o, 'made-up access address')
# one outcome for each attempt, and how it is known
sm_fail = lambda reason: l2(6, bytes([5, reason])); pair = (sm(1, 4, 0x0D), sm(2, 1, 0x0D)); old = (sm(1, 4, 0x0D), sm(2, 3, 1, 7)); unread = (AC, b'\2\x0b' + bytes(11))
def says(o, *no): return not any(x in o for x in no)
o = words(adv(connect()), *old, sm_fail(4)); ok('legacy pairing) failed: the check of the number' in o and 'NOT ENCRYPTED' in o and says(o, 'Paired', 'WEAK', 'Nobody', 'Encryption', 'short'), o)
o = words(adv(connect()), *pair); ok('LE Secure Connections began. Its result is not in' in o and says(o, 'Paired', 'failed', 'Encryption'), o)
o = words(adv(connect()), *old); ok('If it was completed: WEAK' in o and says(o, 'Paired', 'failed'), o)
o = words(adv(connect()), *old, sm_fail(9), *pair, enc(False), rsp, go); ok('attempt 1 of 2' in o and 'failed: too many tries' in o and 'Paired in this recording: LE Secure Connections' in o and 'Encryption started.' in o and says(o, 'WEAK', 'NOT ENCRYPTED', 'inferred', 'earlier pairing'), o)
o = words(adv(connect()), *pair, enc(False), rsp, go, ll(0x0D, 0x3D)); ok('Encryption failed: wrong key' in o and 'failed (inferred)' in o and 'NOT ENCRYPTED' in o and says(o, 'Encryption started', 'Paired'), o)
o = words(adv(connect()), enc(True), rsp, go, ll(2, 0x3D)); ok('Encryption failed: the connection ended without it, wrong key' in o and says(o, 'Encryption started'), o)
o = words(adv(connect()), enc(True), rsp, ll(2, 0x13)); ok('Encryption failed' in o and says(o, 'Encryption started'), 'an end in the clear is no start: ' + o)
o = words(adv(connect()), enc(True), rsp, ll(0x11, 0x0F, 0x1A)); ok('Whether it started is not in' in o and says(o, 'refused', 'Encryption started'), 'another request was refused: ' + o)
o = words(adv(connect()), enc(True), rsp, ll(0x11, 3, 6)); ok('refused: the other device has no key' in o, o)
o = words(adv(connect()), enc(True), rsp, ll(0x0D, 6), enc(False), rsp, go); ok('attempt 1 of 2' in o and 'refused' in o and 'Encryption started.' in o and says(o, 'NOT ENCRYPTED'), o)
o = words(adv(connect()), enc(True), rsp, unread); ok('Encryption started (inferred: its start was not received' in o and says(o, 'Encryption started.', 'NOT ENCRYPTED'), o)
o = words(adv(connect()), *pair, enc(False), rsp, unread); ok('Connections (inferred: ' in o and says(o, 'Its result is not'), o)
o = words(adv(connect()), *pair, enc(True), rsp, go); ok('Its result is not in' in o and 'earlier pairing' in o and says(o, 'Paired'), 'another key: ' + o)
o = words(adv(connect()), enc(True)); ok('Whether it started is not in the recording' in o, 'missing end: ' + o)
o = words(unread, unread); ok('It is not known if it was encrypted' in o and says(o, 'NOT ENCRYPTED', 'Encryption started'), 'missing beginning: ' + o)
o = words(rsp, go); ok('Encryption started.' in o and says(o, 'earlier pairing', 'NOT ENC'), o); o = words(sm(2, 1, 0x0D), sm_fail(8)); ok('A pairing failed: without a reason' in o and says(o, 'attempt'), o)
o = words(sm_fail(4)); ok('A pairing failed' in o and 'NOT ENCRYPTED' in o, o)
o = words(adv(connect())); ok('did not follow' in o, o); o = words(adv(pdu(0, A))); ok('There is no connection' in o, o)
open(os.path.join(folder, 'x'), 'wb').write(pcap(val, crc=1)); ok('0 packets' in quiet(rec.tell, os.path.join(folder, 'x')), 'wrong checksum')
open(os.path.join(folder, 'x'), 'wb').write(pcap()[:20] + b'\1\0\0\0'); ok('There is no connection' in quiet(rec.tell, os.path.join(folder, 'x')), 'empty')
open(os.path.join(folder, 'x'), 'wb').write(b'hello'); ok('no recording' in quiet(rec.tell, os.path.join(folder, 'x')) and 'x: ' in quiet(rec.tell, os.path.join(folder, 'none') + '/x'), 'other file')
good = pcap(adv(connect()), sm(1, 4, 0x0D), sm(2, 3, 1), enc(False), rsp, go, val)
for _ in range(10000):
    d = bytearray(good[:R.choice([len(good), R.randrange(30, len(good))])])
    for _ in range(R.randrange(1, 9)): d[R.randrange(24, len(d))] = R.randrange(256)
    for t in rec.evaluate(bytes(d))[1]: t.verdict()
    k += 1
print(k, 'checks passed')
