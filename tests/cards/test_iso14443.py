# Tests ISO 14443-4, DESFire and bank cards of chameleon.py against simulated cards that lose frames, ask for time and chain.
import copy, json, glob, os, random, sys, types
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'test_chameleon.py'), encoding='utf-8').read()
exec(src[:src.index('# a simulated Mini')])
from lib.cards.chameleon_device import crc_a
crc, checks = crc_a, 0
ns['time'] = types.SimpleNamespace(sleep=lambda s: None, strftime=ns['time'].strftime) # the simulated card needs no pauses
def ok(x, what):
    global checks; checks += 1
    if not x: raise SystemExit('FAILED: ' + what)
def t(tag, v): h = bytes.fromhex(tag); return h + (bytes((len(v),)) if len(v) < 128 else bytes((0x81, len(v)))) + v
H = bytes.fromhex
class Card: # the card side of ISO 14443-4, with the rules for block numbers
    def __init__(s, app, loss, fsc=5, frame=48): s.app, s.loss, s.fsc, s.fr = app, loss, fsc, frame; s.reset()
    def reset(s): s.on = False; s.level = 0; s.iso = False; s.num = 1; s.inbuf = b''; s.out = []; s.last = None; s.pend = None
    def rf(s, d):
        if random.random() < s.loss: return None
        r = s.answer(d)
        if r is not None and random.random() < s.loss: return None
        return r
    def i_block(s):
        part, s.out = s.out[0], s.out[1:]; s.last = bytes((2 | (0x10 if s.out else 0) | s.num,)) + part; return s.last
    def answer(s, d):
        if d == b'\x52': s.iso = False; s.level = 0; return H('4403')
        if not s.iso:
            uid = [H('8804112233'[:8]), H('44556677')]; uid = [u + bytes((u[0] ^ u[1] ^ u[2] ^ u[3],)) for u in uid]
            if d in (H('9320'), H('9520')): return uid[(d[0] - 0x93) // 2]
            if d[1:2] == b'\x70': ok(crc(d[:-2]) == d[-2:], 'crc of select'); r = b'\x24' if d[0] == 0x93 else b'\x20'; s.level = d[0]; return r + crc(r)
            if d[0] == 0xE0: ok(d[1] == 0x40, 'FSD 48'); s.iso = True; s.num = 1; s.inbuf = b''; s.out = []; s.last = None; r = bytes((6, 0x70 | s.fsc)) + H('77810280'); return r + crc(r)
            return None
        ok(crc(d[:-2]) == d[-2:], 'crc of block'); ok(len(d) <= (16, 24, 32, 40, 48, 64)[s.fsc], 'block fits the card'); d = d[:-2]
        r = s.block(d); ok(r is None or len(r) + 2 <= 48, 'block fits the reader'); return r and r + crc(r)
    def block(s, d):
        if d[0] & 0xF7 == 0xF2: # confirmed the time
            if s.pend is None: return s.last
            ok(d[1] == 5, 'time as asked'); s.out, s.pend = s.pend, None; return s.i_block()
        if d[0] & 0xE6 == 0xA2: # R block
            if d[0] & 1 == s.num: return s.last # same number: once more
            if d[0] & 0x10: return bytes((0xA2 | s.num,)) # NAK, the block was not seen
            s.num ^= 1; return s.i_block() # ACK, next part
        ok(d[0] & 0xEE == 2, 'block type %02X' % d[0]); s.num ^= 1; ok(d[0] & 1 == s.num, 'block number'); s.inbuf += d[1:]
        if d[0] & 0x10: s.last = bytes((0xA2 | s.num,)); return s.last
        a, s.inbuf = s.app(s.inbuf), b''; n = s.fr - 3; s.out = [a[i:i + n] for i in range(0, len(a), n)]
        if random.random() < 0.3: s.pend = s.out; s.last = H('F205'); return s.last
        return s.i_block()
class Port:
    lines = []
    def readline(s): return s.lines.pop(0).encode() + b'\r\n'
EVERY, READER = [1, 2, 3, 4], '1' # slot 1 is reserved for the reader
CONFIGS = 'HF_READER,MF_DESFIRE,MF_DESFIRE_2KEV1,MF_DESFIRE_4KEV1,MF_DESFIRE_4KEV2,MF_CLASSIC_1K'
cloned = {} # the last card written into a slot: slot, config and the 8192-byte image
def wire(card):
    state = {'slot': READER, 'cfg': {READER: 'HF_READER'}, 'memory': {}}
    def command(x):
        if x.startswith('SEND '):
            r = card.rf(H(x[5:]))
            if r is None: return 'NO DATA'
            ok(len(r) <= 61, 'fits into the answer of SEND')
            if random.random() < card.loss: r = bytes((r[0] ^ 4,)) + r[1:] if len(r) > 2 else r; bad = random.random() < .5
            else: bad = False
            Port.lines = ['%04X' % (len(r) * 8), 'PARITY ERROR' if bad else 'PARITY OK']; return r.hex().upper()
        if x.startswith('FIELD='): card.reset(); return None
        if x == 'CONFIG=?': return CONFIGS
        if x == 'SETTING?': return state['slot']
        if x.startswith('SETTING='):
            if not 1 <= int(x[8:]) <= 4: raise Failed('invalid parameter')
            state['slot'] = x[8:]; return None
        if x == 'CONFIG?': return state['cfg'].get(state['slot'], 'NONE')
        if x.startswith('CONFIG='):
            if state['slot'] != READER: state['cfg'][state['slot']] = x[7:]
            return None
        if x == 'MEMSIZE?': return '8192' if state['cfg'].get(state['slot'], '').startswith('MF_') else '0'
        if x == 'STORE': return None
        raise Failed('unexpected ' + x)
    def send(text, data): # XMODEM upload, captured instead of driven over a port
        if text.split()[0] != 'UPLOAD': raise Failed('unexpected send ' + text)
        state['memory'][state['slot']] = bytes(data)
        cloned.clear(); cloned.update(slot=state['slot'], config=state['cfg'].get(state['slot']), image=bytes(data))
    ns['command'] = command; ns['send'] = send; ns['port'] = Port()
    ns['receive'] = lambda _: state['memory'].get(state['slot'], bytes(int(command('MEMSIZE?'))))
PAN = '5555444433332222'
def bank(log, sixc=False):
    recs = {(1, 1): t('70', t('57', H(PAN + 'D2912201' + '0000000000F')[:19] if False else H(PAN + 'D29122010000000F')) + t('5F20', b'TEST/CARD')), (2, 1): t('70', t('5A', H(PAN)) + t('5F24', H('291231')) + t('8F', b'\x05') + t('9F46', bytes(range(150))))}
    hist = [H('260102') + H('000000001250') + H('0985') + b'SHOP%d' % i + b'  ' for i in range(3)]
    def app(a):
        c = a[:2]
        if c == H('00A4'):
            name = a[5:5 + a[4]]
            if name == b'2PAY.SYS.DDF01': return t('6F', t('84', name) + t('A5', t('BF0C', t('61', t('4F', H('A0000000041010')) + t('87', b'\1'))))) + H('9000')
            if name == H('A0000000041010'): return t('6F', t('84', name) + t('A5', t('50', b'MASTERCARD') + t('9F38', H('9F66049F02069F37049A03') + H('9F1A025F2A029F4E14' + '9F1C08' * 3)) + (t('BF0C', t('9F4D', H('0B0A'))) if log else b''))) + H('9000')
            return H('6A82')
        if c == H('80A8'): ok(a[5:7] == bytes((0x83, a[4] - 2)) and len(a) == a[4] + 6, 'length of PDOL data'); ok(a[7:11] == H('36004000'), 'TTQ'); return t('77', t('82', H('1980')) + t('94', H('0801010010010100'))) + H('9000')
        if c == H('00B2'):
            sfi, n = a[3] >> 3, a[2]
            if sfi == 11: return hist[n - 1] + H('9000') if n <= 3 else H('6A83')
            r = recs[sfi, n]
            if sixc and a[4] == 0 and len(r) < 256: return bytes((0x6C, len(r)))
            return r + H('9000')
        if a[:4] == H('80CA9F4F'): return t('9F4F', H('9A039F02065F2A029F4E07')) + H('9000') if log else H('6A88')
        if a[:4] == H('80CA9F36'): return t('9F36', H('0123')) + H('9000')
        return H('6D00')
    return app
def des(a):
    r = {0x60: H('0401011200180591AF'), 0x5A: H('9100'), 0x6A: H('0183020183039100')}
    if a[0] != 0x90: return H('6E00')
    if a[1] == 0xAF: des.n += 1; return H('0401010200180591AF') if des.n % 2 else H('04112233445566CD65155D2022179100')
    des.n = 0; return r.get(a[1], H('911C'))
for loss in (0, 0.03, 0.08):
    done = moved = 0
    for n in range(120):
        kind = n % 4; out = []; log = kind != 1
        before_records = set(glob.glob(OUT + '/auto/captures/*/capture.json'))
        wire(Card(des if kind == 3 else bank(log, kind == 2), loss, random.choice((2, 4, 5))))
        try: ns['handle_iso']('%s%03d' % (int(loss * 100), n), EVERY, READER, out.append)
        except Failed as e: moved += 1; ok(loss > 0, 'without loss: %s' % e); continue
        text = '\n'.join(out); done += 1
        if kind == 3: ok('DESFire EV2, capacity code 18, estimated 4096 bytes' in text and 'Applications: 028301 038301' in text, 'DESFire: ' + text); continue
        ok('A0000000041010 MASTERCARD, card 555544******2222, valid until 12/29, 2 records' in text, 'bank card: ' + text); ok(PAN not in text, 'number is masked')
        ok(('Payments: 3' in text and 'SHOP2' in text and '000000001250' in text) if log else 'shows no list' in text, 'payments: ' + text)
        captures = set(glob.glob(OUT + '/auto/captures/*/capture.json')) - before_records
        f = []
        for path in captures:
            value = json.load(open(path))
            f.extend(os.path.join(os.path.dirname(path), a['path']) for a in value['artifacts'] if a['role'] == 'application_data')
        ok(len(f) == 1, 'one file'); d = json.load(open(f[0]))[0]
        ok(d['number'] == PAN and d['expiry'] == '2912' and (len(d['payments']) == 3 and d['payments'][2]['shop'] == 'SHOP2' if log else d['payments'] is None) and len(d['records']) == 2 and d['tags']['9F36'] == '0123' and len(d['tags']['9F46']) == 300, 'file')
    print('loss %d%%: %d read, %d gave up' % (loss * 100, done, moved))
# DESFire: the known keys are tried for the card and for each application
from lib.cards.cipher import block, cbc, xor
class Desfire: # keys: {(application, number): (login, key)}
    def __init__(s, keys, apps=True, slow=None, ev=1): s.tried, s.ev = 0, ev; s.keys, s.list, s.slow, s.aid, s.wait, s.logins = keys, apps, slow, bytes(3), None, 0
    def __call__(s, a):
        ok(a[0] == 0x90 and a[2:4] == b'\0\0', 'wrapped command'); ins, data = a[1], a[5:-1] if len(a) > 5 else b''
        out, status = s.native(ins, data); return out + bytes((0x91, status))
    def native(s, ins, data):
        if s.wait and ins != 0xAF: s.wait = None; return b'', 0xCA
        if ins == 0xAF and s.wait and s.wait[0] == 'version': s.wait = ('version', s.wait[1] + 1) if s.wait[1] < 1 else None; return (bytes((4, 1, 1, s.ev, 0, 0x18, 5)), 0xAF) if s.wait else (H('04112233445566CD65155D20221791'), 0)
        if ins == 0x60: s.wait = ('version', 0); return bytes((4, 1, 1, s.ev, 0, 0x18, 5)), 0xAF
        if ins == 0x6A: return (b''.join(sorted({k[0] for k in s.keys} - {bytes(3)})), 0) if s.list else (b'', 0xAE)
        if ins == 0x5A: s.aid = data; return b'', 0
        if ins in (0x0A, 0x1A, 0xAA):
            s.tried += 1
            if (s.aid, data[0]) not in s.keys: return b'', 0x40
            kind, key = s.keys[s.aid, data[0]]
            if kind != ins: return b'', 0xAE
            if s.slow == s.logins: return b'', 0xAD
            s.logins += 1; size = 16 if ins == 0xAA else 8; b = os.urandom(16 if ins != 0x0A else 8); c = cbc(key, b, True, bytes(size)); s.wait = (ins, key, b, c); return c, 0xAF
        if ins == 0xAF and s.wait:
            ins, key, b, c = s.wait; s.wait = None
            if ins == 0x0A: plain = b''.join(xor(block(key, data[i:i + 8], True), data[i - 8:i] if i else bytes(8)) for i in range(0, 16, 8))
            else: plain = cbc(key, data, False, c[-(16 if ins == 0xAA else 8):])
            return b'', 0 if plain[len(b):] == b[1:] + b[:1] else 0xAE
        return b'', 0x1C
K = {'des': bytes(range(8)), '2k': bytes(range(16, 32)), '3k': bytes(range(32, 56)), 'aes': bytes(range(64, 80)), 'own': bytes(range(200, 216))}
A1, A2 = H('112233'), H('445566')
CHIP = {(bytes(3), 0): (0x0A, K['des'] * 2), (A1, 0): (0xAA, K['aes']), (A1, 1): (0xAA, K['own']), (A1, 2): (0xAA, K['aes']), (A2, 0): (0x1A, K['3k']), (A2, 1): (0x1A, bytes(24))}
LIST = [bytes(16), K['des'], K['2k'], K['3k'], K['aes']]
def auto(chip, uid, keys=LIST, loss=0): # the lines on the screen, in the log and in the file
    out = []; wire(Card(chip, loss)); end = None
    try: ns['handle_iso'](uid, EVERY, READER, out.append, keys)
    except Failed as e: end = str(e)
    files = glob.glob('%s/auto/%s-*-keys.txt' % (OUT, uid))
    return '\n'.join(out), '\n'.join(getattr(l, 'log', l) for l in out), open(files[0]).read() if files else '', end, files
screen, log, saved, end, files = auto(Desfire(CHIP), 'D1')
ok(end is None and all(x in screen and x in saved for x in ('Card, key 0, DES: ' + K['des'].hex().upper(), 'Application 332211, key 0, AES: ' + K['aes'].hex().upper(),
    'Application 332211, key 1, AES: not in the lists', 'Application 332211, key 2, AES: ' + K['aes'].hex().upper(), 'Application 665544, key 0, 3K3DES: ' + K['3k'].hex().upper(),
    'Application 665544, key 1, 3K3DES: not in the lists')) and '4 of 6 keys are known' in screen, 'DESFire keys: ' + screen)
ok('Application 332211, key 0, AES: known' in log and '4 of 6 keys are known' in log and not any(k.hex().upper() in log for k in K.values()) and 'D1' not in log, 'no key in the log: ' + log)
ok(os.stat(files[0]).st_mode & 0o777 == 0o600 and len(files) == 1, 'the file is only for the owner')
screen, log, saved, end, files = auto(Desfire(CHIP, apps=False), 'D2'); ok('needs a key' in screen and '1 of 1 keys are known' in screen and end is None, 'only the card: ' + screen)
screen, log, saved, end, files = auto(Desfire(CHIP), 'D3', keys=[]); ok('no key lists yet' in screen and not files, 'without lists: ' + screen)
screen, log, saved, end, files = auto(Desfire(CHIP, slow=7), 'D4'); ok('slows down' in screen and end is None and saved.count('key ') == 2, 'stops when the card slows down: ' + screen)
class Leaving(Desfire): # taken away after some logins
    def __call__(s, a):
        if s.logins >= 4: card.loss = 1
        return super().__call__(a)
chip = Leaving(CHIP); out = []; card = Card(chip, 0); wire(card)
try: ns['handle_iso']('D5', EVERY, READER, out.append, LIST); ok(False, 'it was taken away')
except Failed as e: ok(getattr(e, 'transport_reason', None) == 'rf_lost', str(e))
saved = open(glob.glob(OUT + '/auto/D5-*-keys.txt')[0]).read(); ok('Card, key 0, DES: ' + K['des'].hex().upper() in saved and 'key 2' not in saved, 'what was found stays: ' + saved)
for n in range(6): screen, log, saved, end, files = auto(Desfire(CHIP), 'E%d' % n, loss=0.03); ok(end or '4 of 6 keys are known' in screen, 'with lost frames: ' + screen)
# EV2, EV3 and unknown versions can lock a key: nothing is tried without a clear yes, and each card asks again
def answer(text):
    def reply(question=''):
        asked.append(question)
        if text is None: raise EOFError
        return text
    return reply
for n, (ev, text, tries) in enumerate([(ev, text, text.strip().lower() == 'y' if text else False) for ev in (0x12, 0x22, 0x33, 0x42) for text in ('y', ' Y ', 'n', '', 'yes please', None)] + [(0, None, True), (1, None, True)]):
    asked = []; ns['input'] = answer(text); chip = Desfire(CHIP, ev=ev); screen, log, saved, end, files = auto(chip, 'F%02d' % n)
    ok(len(asked) == (ev > 1) and (not asked or 'lock a key for good' in asked[0] and '5 known keys' in asked[0]), 'the question for %02X: %s' % (ev, asked))
    ok((chip.tried > 0) == tries and bool(files) == tries and ('4 of 6 keys are known' in screen) == tries and ('were not tried' in screen) != tries and 'Applications: 332211 665544' in screen and end is None, '%02X, %r: %s' % (ev, text, screen))
asked = []; ns['input'] = answer('y'); [auto(Desfire(CHIP, ev=0x33), 'G%d' % n) for n in (1, 2)]; ok(len(asked) == 2, 'asks for each card')
asked = []; auto(Desfire(CHIP, ev=0x33), 'G3', keys=[]); ok(not asked, 'no question without keys')
class Seen(ns['Session']):
    def __init__(s):
        super().__init__('rfid', 'chameleon', OUT)
        s.got = []
    def observe(s, name, value=None, unit=None, **more):
        s.got.append((name, value, more.get('coverage'), more.get('reason')))
        super().observe(name, value, unit, **more)
ns['input'] = answer(None); wire(Card(Desfire(CHIP, ev=0x12), 0))
with Seen() as seen:
    ns['handle_iso']('H1', EVERY, READER, [].append, LIST, seen)
ok(('desfire.keys_checked', None, 'unavailable', 'declined') in seen.got, 'the record says why: %s' % seen.got)
# An incomplete capture keeps the observed keys without inventing unknown credentials.
from lib.cards import capture, desfire_image
before = set(glob.glob(OUT + '/auto/captures/*/capture.json'))
picture, original_capture = {}, ns['chameleon_slots'].capture
def save_picture(folder, kind, fields, *args, **kwargs):
    picture.update(copy.deepcopy(fields))
    return original_capture(folder, kind, fields, *args, **kwargs)
ns['chameleon_slots'].capture = save_picture
try:
    ns['input'] = answer('y'); cloned.clear(); wire(Card(Desfire(CHIP, ev=1), 0)); ns['handle_iso']('J1', EVERY, READER, [].append, LIST)
finally:
    ns['chameleon_slots'].capture = original_capture
ok(not cloned, 'partial DESFire credentials must not become zero-filled emulation')
captured = capture.load((set(glob.glob(OUT + '/auto/captures/*/capture.json')) - before).pop())
ok(captured['coverage'] == 'partial', 'partial capture state is explicit')
a1 = next(a for a in picture['apps'] if bytes(a['aid']) == A1)
ok(a1['keyvalues'][0] == K['aes'] and a1['keyvalues'][1] is None, 'observed and unavailable keys remain distinct')
# A separate complete synthetic fixture still exercises the existing emulator path.
for app in [picture['picc']] + picture['apps']:
    size = 24 if app['keytype'] == desfire_image.KEY_TYPE_3K3DES else 16
    app['keyvalues'] = [key if key is not None else bytes(size) for key in app['keyvalues']]
    app['keys_known'] = True
    app['files_read'] = True
    app['key_settings_raw'] = bytes((app['settings'], app['keys'] | app['keytype']))
    app['settings_complete'] = True
    app['iso_ids'] = False
    app['requested_files'] = []
picture['applications_read'] = True
eligibility = ns['profile_eligibility'].desfire(picture)
ok(eligibility['eligible'], 'complete synthetic profile eligibility: %s' % eligibility)
wire(Card(Desfire(CHIP, ev=1), 0))
ns['clone_desfire'](picture, 'synthetic', EVERY, READER, [].append)
ok(cloned.get('slot') == '2' and cloned['config'] == 'MF_DESFIRE_4KEV1' and len(cloned['image']) == 8192, 'complete synthetic profile cloned into slot 2')
back = desfire_image.parse(cloned['image'])
ok(back and back['uid'] == H('04112233445566'), 'the clone keeps the UID: %s' % (back and back['uid'].hex()))
aids = {bytes(a['aid']) for a in back['apps']}
ok(aids == {A1, A2}, 'both applications are in the clone: %s' % sorted(a.hex() for a in aids))
a1 = next(a for a in back['apps'] if bytes(a['aid']) == A1)
ok(a1['keytype'] == desfire_image.KEY_TYPE_AES and a1['keyvalues'][0] == K['aes'] and a1['keyvalues'][2] == K['aes'], 'app 112233 AES keys cloned: %s' % a1)
ok(back['picc']['keyvalues'][0] == K['des'] * 2, 'the card master key is cloned: %s' % back['picc']['keyvalues'][0].hex())
print(checks, 'checks passed')
