# nfc.py and its libraries without a phone: NFC tags, NDEF, and a passport chip with BAC and
# PACE. The numbers of the login come from the worked examples in ICAO 9303 part 11.
import contextlib, hashlib, io, json, os, random, stat, sys, tempfile, types
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
sys.path[:0] = [os.path.join(ROOT, 'tools', 'apps', 'cards'), os.path.join(ROOT, 'tools')]
sys.dont_write_bytecode = True
gi, repo = types.ModuleType('gi'), types.ModuleType('gi.repository')
repo.Gio = types.SimpleNamespace()
repo.GLib = types.SimpleNamespace(Error=type('Error', (Exception,), {'message': 'gone'}), Variant=lambda kind, value: value)
sys.modules.update({'gi': gi, 'gi.repository': repo})
T = tempfile.TemporaryDirectory()
os.environ['OUT'] = T.name
import mfdread, cards as nfc
from lib.cards import carddump, cipher, desfire, document_chip, emv, ndef, passport as p, type4_reader
H, R = bytes.fromhex, random.Random(9)
k = bad = 0
def ok(what, good):
    global k, bad
    k += 1
    if not good:
        bad += 1
        print('FAILED', what)
def refused(f, *a, kind=(p.Refused, ValueError)):
    try: f(*a)
    except kind as e: return str(e) or 'yes'
def with_input(lines, f, *a): # what it prints, with these answers to its questions
    lines, out = list(lines), io.StringIO()
    nfc.input = lambda text='': (print(text), lines.pop(0))[1]
    with contextlib.redirect_stdout(out): f(*a)
    return out.getvalue() + ('UNUSED' if lines else '')

# --- ICAO 9303-11, appendix D: BAC and the protected commands
info = p.printed('L898902C', '690806', '940623')
ok('printed data', info == b'L898902C<369080619406236')
fixed, sent = [H('781723860C06C226'), H('0B795240CB7049B01C19B33E32804F0B')], []
def example(c):
    sent.append(c.hex().upper())
    return H({0x84: '4608F919887022129000', 0x82: '46B9342A41396CD7386BF5803104D7CEDC122B9132139BAF2EEDC94EE178534F2F2D235D074D74499000',
              0xA4: '990290008E08FA855A5D4C50A8ED9000', 0xB0: '8709019FF0EC34F9922651990290008E08AD55CC17140B2DED9000'}[c[1]])
real, p.os = p.os, types.SimpleNamespace(urandom=lambda n: fixed.pop(0))
safe = p.bac(example, info); p.os = real
ok('BAC login', sent[1] == '008200002872C29C2371CC9BDB65B779B8E8D37B29ECC154AA56A8799FAE2F498F76ED92F25F1448EEA8AD90A728')
ok('protected select', safe(H('00A4020C02011E')) == H('9000') and sent[-1].endswith('8E08BF8B92D635FF24F800'))
ok('protected read', safe(H('00B0000004')) == H('60145F019000') and sent[-1] == '0CB000000D9701048E08ED6705417E96BA5500')
ok('a changed answer is refused', refused(safe, H('00B0000004')))
# --- appendix G: PACE with brainpoolP256r1 and AES
key = p.derive(hashlib.sha1(b'T22000129364081251010318').digest(), 3, 16)
ok('PACE nonce', cipher.cbc(key, H('95A3A016522EE98D01E76CB6B98B42C3'), False, bytes(16)) == H('3F00C4D39D153F2B2A214A078D899B22'))
c = cipher.Curve('brainpoolP256r1')
one, two = (int(x, 16) for x in ('7F4EF07B9EA82FD78AD689B38D0BC78CF21F249D953BC46F4C6E19259C010F99', '498FF49756F2DC1587840041839A85982BE7761D14715FB091EFA7BCE9058560'))
base = c.add(c.multiply(0x3F00C4D39D153F2B2A214A078D899B22, c.g), c.multiply(one, c.multiply(two, c.g)))
ok('PACE mapping', base[0] == 0x8CED63C91426D4F0EB1435E7CB1D74A46723A0AF21C89634F65A9AE87A9265E2)
ok('AES-CMAC, RFC 4493', [cipher.cmac(H('2B7E151628AED2A6ABF7158809CF4F3C'), H('6BC1BEE22E409F96E93D7E117393172AAE2D8A571E03AC9C9EB76FAC45AF8E51')[:n]).hex() for n in (0, 16)]
   == ['bb1d6929e95937287fa37d129b756746', '070a16b46b4d4144f79bdd9dd04a287c'])
for name in p.CURVES.values():
    c = cipher.Curve(name)
    ok(name, c.multiply(c.n, c.g) is None and c.decode(c.encode(c.multiply(5, c.g))) == c.multiply(5, c.g))
ok('a point beside the curve is refused', refused(c.decode, c.encode((c.g[0], c.g[1] ^ 1))))

# --- a made-up passport
MRZ = 'P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<L898902C<3UTO6908061F9406236ZE184226B<<<<<14'
PHOTO = b'\xff\xd8\xff\xe0' + R.randbytes(9000)
DG = {1: p.do(0x61, p.do(0x5F1F, MRZ.encode())), 2: p.do(0x75, p.do(0x7F61, p.do(0x02, b'\1') + p.do(0x7F60, p.do(0x5F2E, b'FAC\0' + PHOTO)))),
      11: p.do(0x6B, p.do(0x5C, H('5F0E5F11')) + p.do(0x5F0E, b'ERIKSSON<<ANNA') + p.do(0x5F11, 'Kraków'.encode())), 3: p.do(0x63, b'secret')}
def seq(*parts): return p.do(0x30, b''.join(parts))
def signed(groups):
    sums = seq(*(seq(p.do(2, bytes([n])), p.do(4, hashlib.sha256(d).digest())) for n, d in groups.items()))
    inner = seq(p.do(2, b'\0'), seq(p.do(6, H('608648016503040201')), H('0500')), sums)
    return p.do(0x77, seq(p.do(6, H('2A864886F70D010702')), p.do(0xA0, seq(p.do(2, b'\3'), p.do(0x31, b''), seq(p.do(6, H('678108010101')), p.do(0xA0, p.do(4, inner)))))))
def offer(kind, size, curve): return seq(p.do(6, p.PACE + bytes([kind, size])), p.do(2, b'\2'), p.do(2, bytes([curve])))

CHIP_KEY, CHIP_CURVE = 0x1234567, cipher.Curve('brainpoolP256r1')
KEY_INFO = seq(p.do(6, document_chip.KEY), seq(seq(p.do(6, document_chip.STANDARD), p.do(2, b'\x0d')), p.do(3, b'\0' + CHIP_CURVE.encode(CHIP_CURVE.multiply(CHIP_KEY, CHIP_CURVE.g)))))
SECURITY = seq(p.do(6, H('2A864886F70D010702')), p.do(0xA0, seq(p.do(2, b'\3'), p.do(0x31, b''), seq(p.do(6, H('04007F0007030201')), p.do(0xA0, p.do(4, p.do(0x31, KEY_INFO)))), p.do(0x31, seq(p.do(2, b'\1'))))))

class Passport: # the side of the card
    def __init__(self, access=b'', can=b'123456', damage=None):
        self.files = {0x100 + n: d for n, d in DG.items()}
        self.files.update({p.COM: p.do(0x60, p.do(0x5C, H('6175636B'))), p.SOD: signed(DG)})
        if damage: self.files[damage] = self.files[damage][:-1] + b'!'
        self.access, self.can, self.safe, self.file, self.app, self.longest = access, can, None, None, False, 0
    def __call__(self, command):
        ok('length byte', len(command) in (4, 5) or len(command) - 5 - command[4] in (0, 1))
        if not self.safe: return self.plain(command)
        s = self.safe; counter, iv = s.step()
        parts, head = dict(emv.tlv(command[5:-1])), command[:4]
        assert head[0] & 0x0C == 0x0C and s.checksum(counter + p.pad(head, s.size) + command[5:-11]) == parts[0x8E]
        data = p.unpad(cipher.cbc(s.enc, parts[0x87][1:], False, iv)) if 0x87 in parts else b''
        answer = self.plain(bytes([head[0] & 0xF3]) + head[1:] + (bytes([len(data)]) + data if data else b'') + parts.get(0x97, b''))
        counter, iv = s.step()
        body = p.do(0x87, b'\1' + cipher.cbc(s.enc, p.pad(answer[:-2], s.size), True, iv)) if answer[:-2] else b''
        body += p.do(0x99, answer[-2:])
        out = body + p.do(0x8E, s.checksum(counter + body)) + b'\x90\0'
        self.longest = max(self.longest, len(out)); ok('fits a short answer', len(out) <= 258)
        return out
    def plain(self, c):
        ins, data = c[1], c[5:5 + c[4]] if len(c) > 5 else b''
        if ins == 0xA4 and c[2] == 4: self.app = data == p.APPLICATION; return H('9000')
        if ins == 0xA4 and c[2] == 0: self.app = False; return H('9000')
        if ins == 0xA4:
            n = int.from_bytes(data, 'big')
            self.file = (self.files.get(n) if self.app and self.safe else None if self.app else
                         self.access if n == p.CARD_ACCESS else SECURITY if n == p.CARD_SECURITY and self.safe else None)
            return H('9000') if self.file else H('6A82')
        if ins == 0xB0:
            at = c[2] << 8 | c[3]
            return self.file[at:at + (c[4] or 256)] + H('9000')
        if ins == 0x84: self.rnd = R.randbytes(8); return self.rnd + H('9000')
        if ins == 0x82:
            enc, mac = (p.derive(hashlib.sha1(info).digest()[:16], n, 16) for n in (1, 2))
            if cipher.retail_mac(mac, p.pad(data[:32], 8)) != data[32:]: return H('6300')
            got, mine = cipher.cbc(enc, data[:32], False, bytes(8)), R.randbytes(16)
            out = cipher.cbc(enc, self.rnd + got[:8] + mine, True, bytes(8)); seed = cipher.xor(got[16:], mine)
            self.later = p.Secure(None, p.derive(seed, 1, 16), p.derive(seed, 2, 16), self.rnd[4:] + got[4:8])
            return self.finish(out + cipher.retail_mac(mac, p.pad(out, 8)))
        if ins == 0x22:
            t = dict(emv.tlv(data)); self.oid = t[0x80]; self.curve = cipher.Curve(p.CURVES[t[0x84][0] if 0x84 in t else p.pace_offers(self.access)[0][1]])
            self.secret = self.can if t[0x83] == b'\2' else hashlib.sha1(info).digest(); return H('9000')
        if ins == 0x86: return self.general(dict(emv.tlv(data)))
        return H('6D00')
    def finish(self, answer): # the session begins after this answer
        self.safe = self.later; return answer + H('9000')
    def general(self, t):
        size, aes, curve = p.KEY_SIZES[self.oid[9]], self.oid[9] != 1, self.curve
        def out(tag, v): return p.do(0x7C, p.do(tag, v))
        def token(mac, point):
            d = p.do(0x7F49, p.do(6, self.oid) + p.do(0x86, curve.encode(point)))
            return cipher.cmac(mac, d)[:8] if aes else cipher.retail_mac(mac, p.pad(d, 8))
        if 0x81 in t and self.oid[8] == 4:
            self.base = p.integrated(curve, self.nonce, t[0x81], aes); return out(0x82, b'') + H('9000')
        if 0x81 in t:
            self.x = R.randrange(1, curve.n); self.base = curve.add(curve.multiply(int.from_bytes(self.nonce, 'big'), curve.g), curve.multiply(self.x, curve.decode(t[0x81])))
            return out(0x82, curve.encode(curve.multiply(self.x, curve.g))) + H('9000')
        if 0x83 in t:
            x = R.randrange(1, curve.n); self.theirs, self.ours = curve.decode(t[0x83]), curve.multiply(x, self.base)
            self.shared = curve.multiply(x, self.theirs)[0].to_bytes(curve.size, 'big')
            return out(0x84, curve.encode(self.ours)) + H('9000')
        if 0x85 in t:
            enc, mac = p.derive(self.shared, 1, size), p.derive(self.shared, 2, size)
            if token(mac, self.ours) != t[0x85]: return H('6300')
            self.later = p.Secure(None, enc, mac, bytes(16 if aes else 8)); answer = p.do(0x86, token(mac, self.theirs))
            if self.oid[8] == 6: # the proof of the key in SECURITY
                proof = (self.x * pow(CHIP_KEY, -1, curve.n) % curve.n).to_bytes(curve.size, 'big')
                answer += p.do(0x8A, cipher.cbc(enc, p.pad(proof, 16), True, cipher.block(enc, b'\xff' * 16, True)))
            return self.finish(p.do(0x7C, answer))
        self.nonce = R.randbytes(32 if self.oid[8] == 4 and size > 16 else 16)
        return out(0x80, cipher.cbc(p.derive(self.secret, 3, size), self.nonce, True, bytes(16 if aes else 8))) + H('9000')

def check(card, *secret):
    safe, how = p.open_card(card, *secret)
    doc = p.read_all(safe); files = doc.files
    ok('files of ' + how, doc.listed == [1, 2, 3, 11] and not doc.assumed and set(files) == {0, 1, 2, 11} and all(files[n] == DG[n] for n in (1, 2, 11)))
    return how, doc
how, doc = check(Passport(), info)
ok('BAC', how == 'BAC' and p.compare(doc) == ([1, 2, 11], [], [], []))
for kind, size, curve in ((2, 2, 13), (2, 2, 12), (2, 1, 12), (2, 3, 16), (2, 4, 15), (6, 2, 13), (2, 4, 18), (4, 1, 12), (4, 2, 13), (4, 4, 18)):
    access = p.do(0x31, offer(3, 2, 13) + offer(kind, size, curve))
    ok('PACE %d %d %d' % (kind, size, curve), check(Passport(access), info)[0] == 'PACE')
ok('PACE with the CAN', check(Passport(p.do(0x31, offer(2, 2, 12))), None, '123456')[0] == 'PACE')
safe, _ = p.open_card(Passport(p.do(0x31, offer(2, 2, 13) + offer(6, 2, 13))), info); doc = p.read_all(safe)
ok('the mapping that proves the chip comes first', safe.access_info['selected']['mapping'] == 'ECDH-CAM' and doc.files[1] == DG[1])
ok('PACE proves the chip', document_chip.perform(safe, doc, {}) == {'chip_authentication': {'status': 'valid', 'method': 'PACE-CAM', 'key_source': 'card_security'},
    'active_authentication': {'status': 'unavailable', 'reason': 'not_offered'}} and doc.card_security == SECURITY)
ok('PACE with two curves', check(Passport(p.do(0x31, offer(2, 2, 13) + offer(2, 2, 12))), info)[0] == 'PACE')
wrong = p.printed('L898902D', '690806', '940623')
ok('wrong number, BAC', 'number or a date is wrong' in refused(p.open_card, Passport(), wrong))
ok('wrong number, PACE', 'number or a date is wrong' in refused(p.open_card, Passport(p.do(0x31, offer(2, 2, 13))), wrong))
ok('wrong CAN', refused(p.open_card, Passport(p.do(0x31, offer(2, 2, 13))), None, '654321'))
ok('CAN without PACE', 'does not open with the CAN' in refused(p.open_card, Passport(), None, '123456'))
ok('a changed group is found', p.compare(p.read_all(p.open_card(Passport(damage=0x10B), info)[0])) == ([1, 2], [11], [], []))
def document(files, errors=(), listed=(1, 2, 11)): # as if this had been read
    d = p.Document(list(listed)); d.files, d.errors = dict(files), dict(errors); return d
def said(d): text = '\n'.join(p.explain(d, p.compare(d))); ok('no word of being genuine', 'no proof that the document is genuine' in text and 'issuer was not checked' in text); return text
d = document({1: DG[1], 11: DG[11], 0: signed({1: DG[1], 2: DG[2]})}, {2: 'the card stopped in the middle of a file'})
ok('one checked, one without reference, one unread', p.compare(d) == ([1], [], [11], [2]) and '1 of 3 requested' in said(d) and 'Data group 2 was not read: the card stopped' in said(d)
   and 'Data group 11 has no usable checksum' in said(d) and 'does not fit' not in said(d) and 'The data fits' not in said(d))
for sod in ({}, {0: b''}, {0: b'x' * 40}, {0: signed(DG).replace(H('608648016503040201'), H('608648016503040299'))}):
    d = document({1: DG[1], **sod}, listed=(1,)); ok('without checksums', p.compare(d) == ([], [], [1], []) and '0 of 1 requested' in said(d) and 'does not fit' not in said(d))
ok('nothing read', p.compare(document({})) == ([], [], [], [1, 2, 11]) and '0 of 3' in said(document({})))
ok('all agree', 'The data fits the checksums' in said(document({**DG, 0: signed(DG)})) and '3 of 3' in said(document({**DG, 0: signed(DG)})))
card = Passport(); del card.files[p.COM]; d = p.read_all(p.open_card(card, info)[0])
ok('an assumed list', d.assumed and d.listed == [1, 2] and 'assumed' in said(d) and '2 of 2' in said(d))
card = Passport(); del card.files[0x102]; d = p.read_all(p.open_card(card, info)[0]); ok('a group that is not given', p.compare(d) == ([1, 11], [], [], [2]))
class Lost(Exception): pass
def losing(safe, left): # the connection breaks off after this many commands
    def send(c):
        nonlocal left
        left -= 1
        if left < 0: raise Lost()
        return safe(c)
    return send
for left in range(0, 60, 3):
    d = p.read_all(losing(p.open_card(Passport(), info)[0], left), None, (Lost,)); c = p.compare(d); said(d)
    ok('broken off after %d' % left, not c.mismatch and sorted(sum(c, [])) == d.requested and all(
        DG[n].startswith(d.files[n]) and n in c.unread if n in d.errors else DG[n] == d.files[n]
        for n in d.files if n))
ok('other errors are not hidden', refused(p.read_all, losing(p.open_card(Passport(), info)[0], 5), kind=Lost))
ok('three lines', dict(p.mrz(p.do(0x61, p.do(0x5F1F, b'I<UTOD231458907<<<<<<<<<<<<<<<7408122F1204159UTO<<<<<<<<<<<6ERIKSSON<<ANNA<MARIA<<<<<<<<<<'))))
   == {'Name': 'ANNA MARIA', 'Surname': 'ERIKSSON', 'Document': 'I D23145890', 'Issued by': 'UTO', 'Nationality': 'UTO', 'Born': '12.08.74', 'Sex': 'F', 'Valid until': '15.04.12'})
for _ in range(3000): # damaged data must not end in a traceback
    d = bytearray(R.choice((DG[1], DG[11], signed(DG), offer(2, 2, 13)))); d[R.randrange(len(d))] = R.randrange(256); d = bytes(d[:R.randrange(len(d) + 1)])
    p.mrz(d); p.more_details(d); p.signed_hashes(d); p.pace_offers(d); p.photo(d); p.names_of(d); k += 1

stamp = iter(range(10**6)); nfc.now = lambda: str(next(stamp))
# the dialog: nothing is saved without a yes, and then only for the owner
def saved(): return sorted(os.path.relpath(os.path.join(a, f), T.name) for a, _, b in os.walk(T.name) for f in b)
ANSWERS = ['1', 'L898902C', '06.08.1969', '23.06.94']
out = with_input(ANSWERS + ['n'], nfc.read_passport, Passport())
ok('shown', all(x in out for x in ('Opened with BAC', 'ANNA MARIA', 'Kraków', 'fits the checksums')) and not saved())
out = with_input(ANSWERS + ['y'], nfc.read_passport, Passport(damage=0x10B))
ok('changed data is shown', 'Data group 11 does not fit its checksum' in out and 'was changed' not in out)
names = saved(); manifest = next(os.path.join(T.name, n) for n in names if os.path.basename(n) == 'capture.json')
captured = nfc.capture.load(manifest)
artifacts = {a['role']: os.path.join(os.path.dirname(manifest), a['path']) for a in captured['artifacts']}
ok('saved', set(artifacts) == {'document_dg1', 'document_dg11', 'document_dg2', 'document_sod', 'document_authentication', 'document_photo'})
folder = os.path.dirname(manifest)
authentication = json.load(open(artifacts['document_authentication']))
ok('document authentication summary is private and honest', authentication['signature']['status'] == 'unverifiable'
   and authentication['trust']['status'] == 'unverifiable' and authentication['access']['method'] == 'BAC'
   and 'L898902C' not in json.dumps(authentication) and MRZ not in json.dumps(authentication))
ok('photo', open(artifacts['document_photo'], 'rb').read() == PHOTO)
if os.name == 'posix': ok('only for the owner', stat.S_IMODE(os.stat(folder).st_mode) == 0o700 and stat.S_IMODE(os.stat(artifacts['document_photo']).st_mode) == 0o600)
ok('dates', nfc.day('6.8.1969') == nfc.day('690806') == nfc.day('06.08.69') == '690806' and all(refused(nfc.day, x) for x in ('', '691306', '32.01.2000', 'x')))
APP = {'aid': 'A0000000041010', 'label': 'Mastercard\x1b[2J', 'number': '5555555555554444', 'expiry': '3112', 'records': {}, 'payments': [{'date': '261201', 'shop': 'A\x1bB'}]}
emv.read_card = lambda send: [APP]
before = saved(); out = with_input(['n'], nfc.bank_card, None)
ok('bank card', '555555******4444' in out and '5555555555554444' not in out and '\x1b' not in out and 'until 12/31' in out and saved() == before)
with_input(['y'], nfc.bank_card, None); new = [n for n in saved() if n not in before]
manifest = next(os.path.join(T.name, n) for n in new if os.path.basename(n) == 'capture.json')
captured = nfc.capture.load(manifest)
raw = os.path.join(os.path.dirname(manifest), captured['artifacts'][0]['path'])
ok('bank card saved', len(new) == 2 and json.load(open(raw)) == [APP])

# --- NDEF
def one(record): return ndef.describe(ndef.records(ndef.message(*record))[0][0])
ok('link', ndef.message(*ndef.link('https://www.example.com')) == H('D1010C5502') + b'example.com' and one(ndef.link('https://www.example.com')) == ['Link: https://www.example.com'])
ok('text', one(ndef.text('Zażółć \x1b[2J')) == ['Text (en): Zażółć .[2J'])
ok('UTF-16', ndef.describe((1, b'T', b'', b'\x82pl' + 'ż'.encode('utf-16'))) == ['Text (pl): ż'])
ok('Wi-Fi', one(ndef.wifi('Home', 'secret 123')) == ['Wi-Fi: Home, WPA2, password: secret 123'] and one(ndef.wifi('Cafe', '')) == ['Wi-Fi: Cafe, open, password: -'])
ok('poster', ndef.describe((1, b'Sp', b'', ndef.message(*ndef.link('tel:112')))) == ['Smart poster:', '  Link: tel:112'])
ok('pieces', ndef.records(H('B101025401') + b'e' + H('5600016E')) == ([(1, b'T', b'', b'\1en')], None))
long = ndef.text('x' * 400); ok('long', ndef.records(ndef.message(*long)) == ([(1, b'T', b'', long[2])], None))
ok('fields before it', ndef.find(H('0103A00C340300FE')) == (5, b'', None) and ndef.find(b'\0\0\xfe') == (2, None, None) and ndef.find(bytes(9)) == (9, None, None))
code = lambda x: x[-1] and (x[-1].code, x[-1].offset)
A1, U1 = ndef.message(*ndef.link('https://a.b')), H('D4030178797A00') # the second: an unknown kind of record
two = bytes([A1[0] & 0xBF]) + A1[1:] + bytes([U1[0] & 0x7F]) + U1[1:]
ok('two records', ndef.records(two) == ([(1, b'U', b'', b'\4a.b'), (4, b'xyz', b'', b'\0')], None) and ndef.describe(ndef.records(two)[0][1])[0].startswith('xyz'))
for n in range(1, len(two)): # cut off anywhere
    r, problem = ndef.records(two[:n]); ok('cut after %d' % n, problem and (len(r) == 1) == (n >= len(A1)) and problem.offset == (0 if n < len(A1) else len(A1)))
ok('pieces that are missing', code(ndef.records(H('5600016E'))) == ('missing_fragment', 0) and code(ndef.records(H('B10102540165'))) == ('missing_fragment', 6)
   and code(ndef.records(H('B10102540165') + A1)) == ('missing_fragment', 6) and len(ndef.records(H('B10102540165') + A1)[0]) == 1)
ok('field cut off', code(ndef.find(b'\3\x20' + A1)) == ('incomplete_field', 2 + len(A1)) and ndef.find(b'\3\x20' + A1).message == A1)
ok('length cut off', [code(ndef.find(x)) for x in (b'\3', b'\3\xff', b'\3\xff\1')] == [('invalid_length', 1)] * 3 and code(ndef.find(b'\1\x20abc')) == ('invalid_length', 2))
ok('unread rest', code(ndef.find(bytes(8), False)) == ('incomplete_field', 8) and ndef.find(b'\3\0', False) == (0, b'', None))
def told(*a): return with_input([], nfc.show_ndef, *a)
ok('empty', 'is empty' in told(b'') and 'is empty' in told(H('D00000')) and not any('is empty' in told(*x) for x in ((None,), (A1[:5],), (None, ndef.Problem('x', 0, 'x')), (U1,))))
ok('no field', 'There is no field' in told(None) and 'no field' not in told(None, ndef.Problem('x', 0, 'x')))
ok('the part before a damage is shown', all(x in told(two[:-1]) for x in ('https://a.b', 'WARNING', 'at byte %d' % len(A1))))
ok('damaged poster', 'Not complete' in ndef.describe((1, b'Sp', b'', two[:-1]))[-1] and 'damaged' in ndef.describe((1, b'T', b'', b'\x3fen'))[0])
for _ in range(5000):
    d = R.randbytes(R.randrange(60)); d = R.choice((d, b'\3' + d, H('D1015402') + d)); k += 1
    ndef.find(d); [ndef.describe(r) for r in ndef.records(d)[0]]; list(ndef.fields(d))

nfc.time = types.SimpleNamespace(sleep=lambda s: None, time=iter(range(10**9)).__next__, strftime=None)
# --- tags: after the last page the reading goes on with page 0, past the end the tag is gone
class Tag:
    def __init__(self, count, shown=None, fixed=(), stop=None):
        self.p = [bytes([i, 0xA5, i ^ 255, 1]) for i in range(count)]
        self.p[:5] = [H('0411228F' if 0x88 ^ 4 ^ 0x11 ^ 0x22 == 0x8F else '041122BF'), H('33445566'), H('44480000'), bytes([0xE1, 0x10, (count - 9) // 2 if count > 20 else 6, 0]), H('0300FE00')]
        self.shown, self.fixed, self.stop, self.writes, self.path, self.faults = shown or count, fixed, stop, 0, 't0', 0
    def __call__(self, path, interface, method, args=None):
        if method == 'GetAll': return [0] * 5 + [True, [self.path]]
        if path != self.path: raise repo.GLib.Error()
        if method == 'GetSerial': return [[4, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66]]
        if R.random() < self.faults: # the connection broke off, nfcd finds the tag again under another name
            self.path = 't%d' % R.randrange(10**9)
            if method == 'Write' and R.random() < .5: return [0]
            raise repo.GLib.Error()
        if method == 'Read':
            if not args[1] < self.shown: raise AssertionError('page %d is past the end' % args[1])
            return [list(b''.join(self.p[(args[1] + i) % self.shown] for i in range(4)))]
        assert method == 'Write' and args[1] >= 4 and len(args[2]) == 4
        if self.writes == self.stop: raise repo.GLib.Error()
        self.writes += 1
        if args[1] not in self.fixed: self.p[args[1]] = bytes(args[2])
        return [4]
    def text(self): return ndef.find(b''.join(self.p[4:4 + self.p[3][2] * 2])).message
for count, shown in ((16, 16), (20, 20), (41, 41), (45, 45), (48, 44), (135, 135), (231, 231), (135, 30), (45, 5), (45, 6), (45, 7)):
    nfc.nfcd_transport.call = tag = Tag(count, shown); ok('all pages of %d, %d' % (count, shown), nfc.read_tag(nfc.Type2('t0')) == tag.p[:shown])
nfc.nfcd_transport.call = tag = Tag(135); tag.p[40:43] = tag.p[:3]; tag.p[57] = tag.p[0]
ok('a copy of the UID is not the end', nfc.read_tag(nfc.Type2('t0'))[:39] == tag.p[:39])
for before in (H('0300FE00'), H('00000300'), H('0103A00C')):
    for n in (1, 3, 40, 100, 300):
        nfc.nfcd_transport.call = tag = Tag(135); tag.p[4] = before; tag.p[5] = H('340300FE') if before[0] == 1 else tag.p[5]
        record = ndef.text('y' * n); old = list(tag.p); nfc.write_ndef(nfc.Type2('t0'), nfc.read_tag(nfc.Type2('t0')), record)
        ok('written', tag.text() == ndef.message(*record) and tag.p[:4] == old[:4] and tag.p[131:] == old[131:])
        for stop in range(tag.writes): # taken away too early: the old, the new or no data, never a mix
            nfc.nfcd_transport.call = tag = Tag(135, stop=stop); tag.p[4] = H('0300FE00')
            refused(nfc.write_ndef, nfc.Type2('t0'), nfc.read_tag(nfc.Type2('t0')), record, kind=repo.GLib.Error)
            ok('stopped after %d' % stop, not tag.text() or tag.text() == ndef.message(*record))
            if n > 40 and stop > 3: break
for n in range(60):
    nfc.nfcd_transport.call = tag = Tag(135); tag.faults = .05; t = nfc.Type2('t0'); old = nfc.read_tag(t)
    nfc.write_ndef(t, old, ndef.text('q' * n))
    ok('a bad connection', old == Tag(135).p and tag.text() == ndef.message(*ndef.text('q' * n)) and tag.p[60:] == old[60:])
nfc.nfcd_transport.call = tag = Tag(45, fixed=(5,)); ok('locked page', 'may be locked' in refused(nfc.write_ndef, nfc.Type2('t0'), nfc.read_tag(nfc.Type2('t0')), ndef.text('hello world')))
nfc.nfcd_transport.call = tag = Tag(16); ok('too long', 'it needs' in refused(nfc.write_ndef, nfc.Type2('t0'), nfc.read_tag(nfc.Type2('t0')), ndef.text('z' * 60)) and tag.writes == 0)
nfc.nfcd_transport.call = tag = Tag(45); before = saved()
out = with_input(['w', '1', 'example.com', 'y', 'w', '1', 'other.com', 'n', ''], nfc.tag_menu, nfc.Type2('t0'))
ok('menu', 'Written and checked.' in out and ndef.describe(ndef.records(tag.text())[0][0]) == ['Link: https://example.com'])
new = [n for n in saved() if n not in before]
raw = next(n for n in new if n.endswith('.bin')); data = open(os.path.join(T.name, raw), 'rb').read()
ok('Card dumps opens it', len(data) == 180 and 'NTAG213' in carddump.show(data, 45)[0] and any(raw == n for _, n, _ in mfdread.saved_cards()))
tag.p[3] = H('E110120F'); ok('read only', 'It is read only.' in with_input([], nfc.tag_menu, nfc.Type2('t0')))
tag.p[3] = bytes(4); ok('not prepared', 'not prepared' in with_input([], nfc.tag_menu, nfc.Type2('t0')))

# read again after an error, and what a tag shows that is taken away too early
def stopping(tag, page): # it is gone for good when this page is asked for
    def call(path, interface, method, args=None):
        if method == 'Read' and args[1] >= page: tag.path = 'gone'
        if tag.path == 'gone': raise repo.GLib.Error()
        return tag(path, interface, method, args)
    return call
def lost_menu(page, area):
    tag = Tag(45); data = area.ljust((len(area) + 3) // 4 * 4, b'\0'); tag.p[4:4 + len(data) // 4] = [data[i:i + 4] for i in range(0, len(data), 4)]
    nfc.nfcd_transport.call = stopping(tag, page); out = io.StringIO(); before = saved(); end = None
    with contextlib.redirect_stdout(out):
        try: nfc.tag_menu(nfc.Type2('t0'))
        except repo.GLib.Error: end = 'lost'
    new = [n for n in saved() if n not in before]
    manifest = next(os.path.join(T.name, n) for n in new if os.path.basename(n) == 'capture.json')
    ok('partial capture saved', nfc.capture.load(manifest)['coverage'] == 'partial' and end == 'lost'); return out.getvalue()
out = lost_menu(9, ndef.field(two + bytes(60))); ok('interrupted tag', 'stopped after 10 pages' in out and 'https://a.b' in out and 'WARNING: the NFC data' in out and 'empty' not in out)
out = lost_menu(9, bytes(100)); ok('interrupted before a field', 'the rest of the tag was not read' in out and 'There is no field' not in out and 'empty' not in out)
nfc.nfcd_transport.call = tag = Tag(45); tag.p[3] = H('E1401200'); ok('unknown format', 'format 4.0' in with_input([], nfc.tag_menu, nfc.Type2('t0')))
nfc.nfcd_transport.call = tag = Tag(45); tag.p[4] = H('FE000000'); ok('no field on a tag', 'There is no field' in with_input([''], nfc.tag_menu, nfc.Type2('t0')))

# a card with an NDEF application
MESSAGE = ndef.message(*ndef.text('w' * 600))
class Type4:
    def __call__(self, c):
        if c[1] == 0xA4: self.file = {0xE103: H('000F20003B00340406E10404000000'), 0xE104: len(MESSAGE).to_bytes(2, 'big') + MESSAGE}.get(int.from_bytes(c[5:7], 'big')); return H('9000' if self.file else '6A82')
        at = c[2] << 8 | c[3]; ok('not more than the card gives at once', c[4] <= 0x3B); return self.file[at:at + c[4]] + H('9000')
ok('type 4', type4_reader.read(Type4(), select_application=False, interrupted=(nfc.DBusError,)) == (MESSAGE, None) and code(type4_reader.read(lambda c: H('6A82'), select_application=False, interrupted=(nfc.DBusError,))) == ('read_failed', 0))
def type4(message, cc='000F20003B00340406E10404000000', size=None, stop=99): # stop: the command after which the card is gone, negative: it refuses
    files, state = {0xE103: H(cc), 0xE104: (len(message) if size is None else size).to_bytes(2, 'big') + message}, {'n': 0}
    def send(c):
        state['n'] += 1
        if state['n'] > abs(stop):
            if stop < 0: return H('6F00')
            raise repo.GLib.Error()
        if c[1] == 0xA4: state['f'] = files.get(int.from_bytes(c[5:7], 'big')); return H('9000' if state['f'] else '6A82')
        return state['f'][c[2] << 8 | c[3]:][:c[4]] + H('9000')
    return type4_reader.read(send, select_application=False, interrupted=(nfc.DBusError,))
ok('type 4, empty', type4(b'') == (b'', None) and 'is empty' in told(*type4(b'')))
for stop in (*range(1, 8), *range(-7, 0)):
    message, problem = type4(MESSAGE, stop=stop); text = told(message, problem)
    ok('type 4 stopped after %d' % stop, problem.code == ('read_interrupted' if stop > 0 else 'read_failed') and (message or b'') == MESSAGE[:max(0, abs(stop) - 4) * 59] and 'WARNING' in text and 'empty' not in text and 'no field' not in text)
ok('type 4, no field', code(type4(b'', '000F20003B00340506E10404000000')) == ('unknown_format', 0) and code(type4(b'', '000F50003B00340406E10404000000')) == ('unknown_format', 0))
ok('type 4, wrong length', code(type4(bytes(30), '000F20003B00340406E10400200000', 200)) == ('invalid_length', 30))
ok('type 4, damaged records', 'https://a.b' in told(*type4(two[:-1])) and 'WARNING' in told(*type4(two[:-1])) and 'WARNING' in told(*type4(two[:5])) and 'WARNING' not in told(*type4(two)))
ok('type 4, descriptor after another TLV', type4(MESSAGE, '001220003B00340501AA0406E10404000000') == (MESSAGE, None))
ok('type 4, skip a protected file', type4(MESSAGE, '001720003B00340406E1050020FF000406E10404000000') == (MESSAGE, None))
# answers in pieces
answers = {'00A40400': (b'ab', 0x6102), '00C00000': (b'cd', 0x9000), '00B00000': (b'', 0x6C03)}
nfc.nfcd_transport.transmit = lambda tag, *c: answers[bytes(c[:4]).hex().upper()] if c[5] != 3 else (b'xyz', 0x9000)
ok('pieces', nfc.nfcd_transport.sender('t')(H('00A4040001AA00')) == b'abcd\x90\0' and nfc.nfcd_transport.sender('t')(H('00B0000000')) == b'xyz\x90\0')
# the login to a DESFire card with AES, against the other side of it
def desfire_card(good):
    state = {}
    def answer(ins, data=b''):
        if ins == 0xAA: state['b'] = R.randbytes(16); state['c'] = cipher.cbc(good, state['b'], True, bytes(16)); return state['c'], 0xAF
        plain = cipher.cbc(good, data, False, state['c']); return b'', 0 if plain[16:] == state['b'][1:] + state['b'][:1] else 0xAE
    return answer
# types that are recognized, but not read: said as that, not as a fault of the card
for kind, code, words in ((1, 'type_1', 'cannot read this type'), (4, 'type_3_felica', 'cannot read this type'), (32, 'nfc_device', 'does not understand APDUs'), (99, None, 'does not understand APDUs')):
    seen = types.SimpleNamespace(observe=lambda *a, **kw: seen.got.append((a, kw)), got=[])
    nfc.nfcd_transport.call = lambda path, interface, method, args=None, kind=kind: [['org.sailfishos.nfc.Tag']] if method == 'GetInterfaces' else [kind]
    text = with_input([], nfc.describe, 't0', seen); ok('type %d' % kind, words in text and seen.got[0][0] == ('card.type', code) and seen.got[0][1].get('coverage') == (None if code else 'unsupported'))
card = desfire.Card(desfire_card(bytes(range(16))))
ok('DESFire login', card.login(0xAA, 0, bytes(range(16))) and not card.login(0xAA, 0, bytes(16)))
# the keys of an EV2, EV3 or unknown card are tried only after a yes
nfc.known_keys = lambda kind: [bytes(16)]
for version, answers, tries in ((1, [], True), (0x12, ['y'], True), (0x12, ['n'], False), (0x33, [''], False), (0x33, ['yes'], False), (None, ['n'], False), (None, ['y'], True)):
    sent, got = [], []
    def command(tag, ins, data=b''):
        sent.append(ins)
        if ins == 0x60: return (b'', 0x1C) if version is None else (bytes([4, 1, 1, version]) + bytes(24), 0)
        return (b'', {0x5A: 0, 0x6A: 0}.get(ins, 0x40))
    nfc.desfire_command = command
    text = with_input(answers, nfc.check_keys, 't0', types.SimpleNamespace(observe=lambda *a, **kw: got.append((a[1], kw.get('reason')))))
    ok('the question for version %s, %s' % (version, answers), any(i in (0x0A, 0x1A, 0xAA) for i in sent) == tries and ('were not tried' in text) != tries and ('lock a key for good' in text) == bool(answers) and 'UNUSED' not in text and ((None, 'declined') in got) != tries)
print('%d checks, %d failed' % (k, bad))
sys.exit(1 if bad else 0)
