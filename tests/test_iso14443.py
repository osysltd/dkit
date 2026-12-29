# Tests ISO 14443-4, DESFire and bank cards of chameleon.py against simulated cards that lose frames, ask for time and chain.
import json, glob, os, random, sys
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'test_chameleon.py'), encoding='utf-8').read()
exec(src[:src.index('# a simulated 1K')])
crc, checks = ns['crc_a'], 0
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
def wire(card):
    def command(x):
        if x.startswith('SEND '):
            r = card.rf(H(x[5:]))
            if r is None: return 'NO DATA'
            ok(len(r) <= 61, 'fits into the answer of SEND')
            if random.random() < card.loss: r = bytes((r[0] ^ 4,)) + r[1:] if len(r) > 2 else r; bad = random.random() < .5
            else: bad = False
            Port.lines = ['%04X' % (len(r) * 8), 'PARITY ERROR' if bad else 'PARITY OK']; return r.hex().upper()
        if x.startswith('FIELD='): card.reset(); return None
        raise Failed('unexpected ' + x)
    ns['command'] = command; ns['port'] = Port()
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
    r = {0x60: H('0401011200180591AF'), 0x6A: H('0183020183039100')}
    if a[0] != 0x90: return H('6E00')
    if a[1] == 0xAF: des.n += 1; return H('0401010200180591AF') if des.n % 2 else H('04112233445566CD65155D2022179100')
    des.n = 0; return r.get(a[1], H('911C'))
for loss in (0, 0.03, 0.08):
    done = moved = 0
    for n in range(120):
        kind = n % 4; out = []; log = kind != 1
        wire(Card(des if kind == 3 else bank(log, kind == 2), loss, random.choice((2, 4, 5))))
        try: ns['handle_iso']('%s%03d' % (int(loss * 100), n), out.append)
        except Failed as e: moved += 1; ok(loss > 0, 'without loss: %s' % e); continue
        text = '\n'.join(out); done += 1
        if kind == 3: ok('DESFire EV2, 4096 bytes' in text and 'Applications: 028301 038301' in text, 'DESFire: ' + text); continue
        ok('A0000000041010 MASTERCARD, card 555544******2222, valid until 12/29, 2 records' in text, 'bank card: ' + text); ok(PAN not in text, 'number is masked')
        ok(('Payments: 3' in text and 'SHOP2' in text and '000000001250' in text) if log else 'shows no list' in text, 'payments: ' + text)
        f = glob.glob('%s/auto/%s%03d-*.json' % (OUT, int(loss * 100), n)); ok(len(f) == 1, 'one file'); d = json.load(open(f[0]))[0]
        ok(d['number'] == PAN and d['expiry'] == '2912' and (len(d['payments']) == 3 and d['payments'][2]['shop'] == 'SHOP2' if log else d['payments'] is None) and len(d['records']) == 2 and d['tags']['9F36'] == '0123' and len(d['tags']['9F46']) == 300, 'file')
    print('loss %d%%: %d read, %d gave up' % (loss * 100, done, moved))
print(checks, 'checks passed')
