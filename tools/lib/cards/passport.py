# Reads a passport or identity card with a chip as in ICAO 9303. It opens only for who knows
# what is printed on it: the document number and two dates (BAC or PACE), or the 6 digit
# number on the front of a card (CAN, only PACE). Used with a function that sends one APDU
# and returns the answer with its two status bytes.
import hashlib, os
from typing import NamedTuple
from lib.cards import emv
from lib.cards.cipher import Curve, block, cbc, cmac, retail_mac, xor

APPLICATION = bytes.fromhex('A0000002471001')
CARD_ACCESS, COM, SOD = 0x011C, 0x011E, 0x011D
CARD_SECURITY = 0x011D # the same number as SOD, but outside of the application
PACE = bytes.fromhex('04007F0007020204')
CURVES = {8: 'prime192v1', 10: 'secp224r1', 12: 'prime256v1', 15: 'secp384r1', 18: 'secp521r1', 9: 'brainpoolP192r1',
          11: 'brainpoolP224r1', 13: 'brainpoolP256r1', 14: 'brainpoolP320r1', 16: 'brainpoolP384r1', 17: 'brainpoolP512r1'}
KEY_SIZES = {1: 16, 2: 16, 3: 24, 4: 32} # 1 is 3DES, the others are AES
MAPPINGS = {2: 'ECDH-GM', 4: 'ECDH-IM', 6: 'ECDH-CAM'} # how the nonce becomes a point; 1 and 3 are the forms without curves
HASHES = {'2B0E03021A': 'sha1', '608648016503040201': 'sha256', '608648016503040202': 'sha384',
          '608648016503040203': 'sha512', '608648016503040204': 'sha224'}
DETAILS = {0x5F0E: 'Full name', 0x5F10: 'Personal number', 0x5F11: 'Place of birth', 0x5F42: 'Address', 0x5F12: 'Phone',
           0x5F13: 'Profession', 0x5F2B: 'Date of birth', 0x5F19: 'Issued by', 0x5F26: 'Date of issue'}

class Refused(Exception):
    pass

class AccessUnavailable(Refused):
    code = 'access_method_unavailable'
    def __init__(self, message, code=None):
        super().__init__(message)
        if code is not None:
            self.code = code

class IncompleteFile(Refused):
    def __init__(self, message, partial, lost=False):
        super().__init__(message)
        self.partial = partial
        self.lost = lost

def access_info(access):
    """Describe advertised variants without broadening the existing implementation."""
    result = []
    try:
        objects = list(emv.tlv(access, strict=True))
        for tag, value in objects:
            if tag != 0x30:
                continue
            parts = list(emv.tlv(value, strict=True))
            if not parts or parts[0][0] != 6 or not parts[0][1].startswith(PACE):
                continue
            oid = parts[0][1]
            numbers = [int.from_bytes(v, 'big') for t, v in parts[1:] if t == 2]
            mapping = MAPPINGS.get(oid[8] if len(oid) == 10 else None)
            cipher = {1: '3DES', 2: 'AES-128', 3: 'AES-192', 4: 'AES-256'}.get(oid[9] if len(oid) == 10 else None)
            parameter = numbers[1] if len(numbers) == 2 else None
            ready = (mapping and cipher and parameter in CURVES and numbers[0] == 2
                     and not (mapping == 'ECDH-IM' and parameter == 10) and not (mapping == 'ECDH-CAM' and cipher == '3DES'))
            result.append({'oid': oid.hex(), 'mapping': mapping, 'cipher': cipher, 'parameter_id': parameter,
                           'curve': CURVES.get(parameter), 'status': 'implemented' if ready else 'unavailable',
                           **({} if ready else {'reason': 'unsupported_pace_variant'})})
    except ValueError as e:
        raise AccessUnavailable('malformed EF.CardAccess; no access-method fallback was attempted') from e
    return result

def length(n):
    return bytes([n]) if n < 128 else bytes([0x81, n]) if n < 256 else bytes([0x82]) + n.to_bytes(2, 'big')

def do(tag, value): # a tag with its length and value
    return tag.to_bytes((tag.bit_length() + 7) // 8, 'big') + length(len(value)) + value

def pad(data, size):
    return data + b'\x80' + bytes(-(len(data) + 1) % size)

def unpad(data):
    data = data.rstrip(b'\0')
    if data[-1:] != b'\x80':
        raise Refused('an answer of the card was damaged')
    return data[:-1]

def check_digit(text):
    return str(sum((int(c, 36) if c != '<' else 0) * (7, 3, 1)[i % 3] for i, c in enumerate(text)) % 10)

def printed(number, birth, expiry): # the secret: document number and the dates as YYMMDD, with their check digits
    number = number.ljust(9, '<')
    return (number + check_digit(number) + birth + check_digit(birth) + expiry + check_digit(expiry)).encode()

def derive(secret, counter, size):
    data = secret + counter.to_bytes(4, 'big')
    return (hashlib.sha1(data) if size == 16 else hashlib.sha256(data)).digest()[:size]

class Secure: # sends APDUs encrypted and with a checksum
    mapping = card_security = None # of PACE with chip authentication: (curve, point of the card, its proof) and the signed file with its keys
    def __init__(self, send, enc, mac, counter):
        self.send, self.enc, self.mac, self.counter, self.size = send, enc, mac, int.from_bytes(counter, 'big'), len(counter)

    def step(self): # counter, start value of the encryption
        self.counter = (self.counter + 1) % (1 << 8 * self.size)
        counter = self.counter.to_bytes(self.size, 'big')
        return counter, block(self.enc, counter, True) if self.size == 16 else bytes(8)

    def checksum(self, data):
        data = pad(data, self.size)
        return cmac(self.mac, data)[:8] if self.size == 16 else retail_mac(self.mac, data)

    def __call__(self, command, long=False): # long: the answer can have more than 256 bytes
        counter, iv = self.step()
        head, rest = bytes([command[0] | 0x0C]) + command[1:4], command[4:]
        data, le = (b'', rest) if len(rest) < 2 else (rest[1:1 + rest[0]], rest[1 + rest[0]:])
        body = do(0x87, b'\x01' + cbc(self.enc, pad(data, self.size), True, iv)) if data else b''
        body += do(0x97, b'\0\0' if long else le) if le else b''
        body += do(0x8E, self.checksum(counter + pad(head, self.size) + body))
        answer = self.send(head + (b'\0' + len(body).to_bytes(2, 'big') + body + b'\0\0' if long else bytes([len(body)]) + body + b'\0'))
        counter, iv = self.step()
        if len(answer) <= 2: # an error without protection ends the session
            if answer == b'\x90\0':
                raise Refused('an answer of the card was not protected')
            return answer
        parts = dict(emv.tlv(answer[:-2]))
        signed = answer[:-2 - 10]
        if answer[-12:-10] != b'\x8E\x08' or parts.get(0x99) is None or self.checksum(counter + signed) != answer[-10:-2]:
            raise Refused('the checksum of an answer is wrong')
        data = unpad(cbc(self.enc, parts[0x87][1:], False, iv)) if 0x87 in parts else b''
        return data + parts[0x99]

def bac(send, secret):
    seed = hashlib.sha1(secret).digest()[:16]
    enc, mac = derive(seed, 1, 16), derive(seed, 2, 16)
    challenge = emv.good(send(bytes.fromhex('0084000008')))
    if not challenge:
        raise Refused('the card gives no challenge')
    ours, key = os.urandom(8), os.urandom(16)
    data = cbc(enc, ours + challenge + key, True, bytes(8))
    answer = emv.good(send(bytes.fromhex('0082000028') + data + retail_mac(mac, pad(data, 8)) + b'\x28'))
    if not answer or len(answer) != 40:
        raise Refused('the card does not open: the number or a date is wrong')
    if retail_mac(mac, pad(answer[:32], 8)) != answer[32:]:
        raise Refused('the checksum of the login is wrong')
    plain = cbc(enc, answer[:32], False, bytes(8))
    if plain[:16] != challenge + ours:
        raise Refused('the card answered with a wrong challenge')
    seed = xor(key, plain[16:])
    return Secure(send, derive(seed, 1, 16), derive(seed, 2, 16), challenge[4:] + ours[4:])

def pace_offers(access): # (object identifier, number of the curve, only one offer with this identifier)
    out, last = [], None
    for tag, value in emv.tlv(access):
        if tag == 0x06:
            last, numbers = value, []
        elif tag == 0x02 and last and last.startswith(PACE) and len(last) == 10:
            numbers.append(int.from_bytes(value, 'big'))
            if len(numbers) == 2:
                out.append((last, numbers[1]))
    ids = [o[0] for o in out]
    return [(oid, n, ids.count(oid) == 1) for oid, n in out if oid[8] in MAPPINGS and oid[9] in KEY_SIZES and n in CURVES]

def integrated(curve, nonce, ours, aes): # the point of the integrated mapping: both nonces give a number, the number a point
    first, second = (bytes.fromhex(x) for x in (
        ('A668892A7C41E3CA739F40B057D85904', 'A4E136AC725F738B01C1F60217C188AD') if len(ours) == 16 else
        ('D463D65234124EF7897054986DCA0A174E28DF758CBAA03F240616414D5A1676', '54BD7255F0AAF831BEC3423FCF39D69B6CBF066677D0FAAE5AADD99DF8E53517')))
    if len(nonce) != len(first):
        raise ValueError('the nonce does not fit the integrated mapping')
    encrypt = lambda key, data: cbc(key, data, True, bytes(16 if aes else 8))
    key, out = encrypt(ours, nonce)[:len(ours)], b''
    while len(out) * 8 < curve.p.bit_length() + 64:
        out += encrypt(key, second)
        key = encrypt(key, first)[:len(ours)]
    return curve.point(int.from_bytes(out, 'big') % curve.p)

def pace(send, offer, secret, kind, random=None): # kind 1: printed data, 2: CAN
    oid, number, single = offer
    size, aes, curve = KEY_SIZES[oid[9]], oid[9] != 1, Curve(CURVES[number])
    random = random or (lambda: int.from_bytes(os.urandom(curve.size + 8), 'big') % (curve.n - 1) + 1)
    def general(tag, value, last=False):
        body = do(0x7C, do(tag, value) if value else b'')
        answer = send(bytes([0 if last else 0x10, 0x86, 0, 0, len(body)]) + body + b'\0')
        if emv.good(answer) is None:
            raise Refused('the card does not open: the number or a date is wrong' if last else 'the card refuses PACE with %s' % answer.hex().upper())
        return dict(emv.tlv(answer[:-2]))
    def token(key, point): # what each side shows to prove that it has the same key
        data = do(0x7F49, do(0x06, oid) + do(0x86, curve.encode(point)))
        return cmac(key, data)[:8] if aes else retail_mac(key, pad(data, 8))
    data = do(0x80, oid) + do(0x83, bytes([kind])) + (b'' if single else do(0x84, bytes([number])))
    answer = send(bytes.fromhex('0022C1A4') + bytes([len(data)]) + data)
    if emv.good(answer) is None:
        raise Refused('the card refuses PACE with %s' % answer.hex().upper())
    try:
        nonce = general(0x80, b'')[0x80]
        nonce = cbc(derive(secret, 3, size), nonce, False, bytes(16 if aes else 8))
        mapped = None
        if MAPPINGS[oid[8]] == 'ECDH-IM':
            ours = os.urandom(size)
            general(0x81, ours)
            base = integrated(curve, nonce, ours, aes)
        else:
            ours = random()
            mapped = curve.decode(general(0x81, curve.encode(curve.multiply(ours, curve.g)))[0x82])
            base = curve.add(curve.multiply(int.from_bytes(nonce, 'big'), curve.g), curve.multiply(ours, mapped))
        ours = random()
        public = curve.multiply(ours, base)
        theirs = curve.decode(general(0x83, curve.encode(public))[0x84])
        if theirs == public:
            raise Refused('the card sent our own key back')
        shared = curve.multiply(ours, theirs)[0].to_bytes(curve.size, 'big')
        enc, mac = derive(shared, 1, size), derive(shared, 2, size)
        answer = general(0x85, token(mac, theirs), True)
        if answer[0x86] != token(mac, public):
            raise Refused('the proof of the card is wrong')
        safe = Secure(send, enc, mac, bytes(16 if aes else 8))
        if MAPPINGS[oid[8]] == 'ECDH-CAM':
            proof = unpad(cbc(enc, answer[0x8A], False, block(enc, b'\xff' * 16, True)))
            safe.mapping = curve, mapped, int.from_bytes(proof, 'big')
    except (KeyError, TypeError, ValueError) as e:
        raise Refused('PACE failed: %s' % e)
    return safe

def read_file(send, number, progress=None, lost=()): # None if the card does not give it
    if emv.good(send(bytes.fromhex('00A4020C02') + number.to_bytes(2, 'big'))) is None:
        return None
    answer = send(bytes.fromhex('00B0000008'))
    data = emv.good(answer)
    if data is None and isinstance(answer, bytes) and len(answer) > 2:
        raise IncompleteFile('the initial read response was not accepted', answer[:-2])
    if not data:
        return None
    try:
        _, i = emv.tag_at(data, 0)
    except ValueError as e:
        raise IncompleteFile('a file header is damaged', data) from e
    if i >= len(data):
        raise IncompleteFile('a file header is incomplete', data)
    n = data[i] & 0x7F if data[i] & 0x80 else 0
    if data[i] == 0x80 or n > 3 or i + 1 + n > len(data):
        raise IncompleteFile('a file length is invalid or incomplete', data)
    total = i + 1 + n + (int.from_bytes(data[i + 1:i + 1 + n], 'big') if n else data[i])
    if total > 0x8000 or total < len(data):
        raise IncompleteFile('a file length exceeds the supported range', data)
    while len(data) < total:
        if len(data) > 0x7FFF: # the short command cannot point further
            raise Refused('a file of the card is longer than 32 KB')
        requested = min(223, total - len(data))
        try:
            answer = send(bytes([0, 0xB0, len(data) >> 8, len(data) & 255, requested]))
            part = emv.good(answer)
        except (KeyboardInterrupt, SystemExit) as e:
            e.document_partial = data
            raise
        except lost as e:
            raise IncompleteFile('the connection broke off in the middle of a file', data, lost=True) from e
        if not part:
            extra = answer[:-2] if part is None and isinstance(answer, bytes) and len(answer) > 2 else b''
            raise IncompleteFile('the card stopped in the middle of a file', data + extra)
        if len(part) > requested:
            raise IncompleteFile('the card returned more data than requested', data + part)
        data += part
        if progress:
            progress(len(data), total)
    return data[:total]

def open_card(send, secret, can=None): # (the protected function, how it was opened)
    if emv.good(send(bytes.fromhex('00A4000C023F00'))) is None:
        if emv.good(send(bytes.fromhex('00A4000C'))) is None:
            raise AccessUnavailable('master file context is unavailable', 'master_context_unavailable')
    access = read_file(send, CARD_ACCESS) or b''
    advertised = access_info(access)
    implemented = {(item['oid'], item['parameter_id']) for item in advertised if item['status'] == 'implemented'}
    offers = [offer for offer in pace_offers(access) if (offer[0].hex(), offer[1]) in implemented]
    if advertised and not offers:
        raise AccessUnavailable('advertised PACE variants are unavailable; BAC fallback was not attempted')
    if offers: # the mapping that also proves the chip comes first
        offers.sort(key=lambda offer: MAPPINGS[offer[0][8]] != 'ECDH-CAM')
        safe = pace(send, offers[0], can.encode() if can else hashlib.sha1(secret).digest(), 2 if can else 1)
        how = 'PACE'
        if safe.mapping: # its signed keys are beside the application
            try:
                safe.card_security = read_file(safe, CARD_SECURITY)
            except Refused: # reported as not available, the document can still be read
                pass
    elif can:
        raise Refused('this card does not open with the CAN, use the document number and the dates')
    if emv.good((safe if offers else send)(bytes.fromhex('00A4040C07') + APPLICATION)) is None:
        raise Refused('there is no passport application')
    if not offers:
        safe, how = bac(send, secret), 'BAC'
    safe.access_info = {'method': how, 'credential_source': 'CAN' if can else 'MRZ', 'implementation': 'project',
                        'qualification': 'standard_vectors_and_simulation', 'offered': advertised,
                        'selected': next((item for item in advertised if offers and item['oid'] == offers[0][0].hex()
                                          and item['parameter_id'] == offers[0][1]), None)}
    return safe, how

def names_of(com): # the numbers of the data groups that EF.COM lists
    tags = {0x61: 1, 0x75: 2, 0x63: 3, 0x76: 4, 0x65: 5, 0x66: 6, 0x67: 7, 0x68: 8, 0x69: 9, 0x6A: 10, 0x6B: 11, 0x6C: 12, 0x6D: 13, 0x6E: 14, 0x6F: 15, 0x70: 16}
    listed = dict(emv.tlv(com or b'')).get(0x5C, b'')
    return [tags[t] for t in listed if t in tags]

USEFUL = (1, 2, 11, 12) # fingers and iris need the key of a state, the others are of no use here
KEYS = (14, 15) # the public keys of the chip, for document_chip

class Document: # what was asked for and what came. files: number of the data group: its bytes, 0 is the signed list of checksums
    def __init__(self, listed, assumed=False, requested=None):
        self.listed, self.assumed = listed, assumed
        self.listing_complete, self.listing_error = not assumed, None
        self.requested = [n for n in listed if n in USEFUL] if requested is None else list(requested)
        self.files, self.errors = {}, {}
        self.keys, self.card_security = [], None # which of KEYS the chip should have

class Result(NamedTuple): # the requested data groups by the outcome of their checksum
    match: list
    mismatch: list
    no_reference: list
    unread: list

def read_all(safe, progress=None, lost=(), *, requested=None, observed=None): # lost: errors after which nothing more can be read
    if requested is not None and (not isinstance(requested, (list, tuple)) or not requested
            or any(type(n) is not int or n not in USEFUL for n in requested) or len(requested) != len(set(requested))):
        raise ValueError('invalid requested document groups')
    gone = None
    def get(number, report=None): # (bytes, why not)
        nonlocal gone
        if gone:
            return None, 'the connection broke off'
        try:
            data = read_file(safe, number, report, lost)
            return data, None if data is not None else 'the card does not give it'
        except Refused as e:
            if getattr(e, 'lost', False):
                gone = True
            return getattr(e, 'partial', None), str(e)
        except lost:
            gone = True
            return None, 'the connection broke off'
    com, com_error = get(COM)
    listed = names_of(com)
    doc = observed if observed is not None else Document(listed or [1, 2], not listed, requested)
    doc.listed, doc.assumed = listed or [1, 2], not listed
    duplicate = len(listed) != len(set(listed))
    doc.listing_complete = bool(listed) and com_error is None and not duplicate
    doc.listing_error = 'com_read_incomplete' if com_error else 'duplicate_com_groups' if duplicate else None
    doc.requested = list(requested) if requested is not None else list(dict.fromkeys(n for n in doc.listed if n in USEFUL))
    for n, number in [(n, 0x0100 + n) for n in doc.requested] + [(0, SOD)]:
        try:
            data, why = get(number, progress and n and (lambda a, b, n=n: progress(n, a, b)) or None)
        except (KeyboardInterrupt, SystemExit) as error:
            if getattr(error, 'document_partial', None) is not None:
                doc.files[n] = error.document_partial
            doc.errors[n] = 'read_interrupted'
            raise
        if data is not None:
            doc.files[n] = data
        if why:
            doc.errors[n] = why
    doc.keys = [n for n in KEYS if n in doc.listed or n in signed_hashes(doc.files.get(0, b''))[1]]
    for n in doc.keys:
        data, why = get(0x0100 + n)
        if data is not None:
            doc.files[n] = data
        if why:
            doc.errors[n] = why
    return doc

def signed_hashes(sod): # (name of the hash, {data group: checksum})
    parts = list(emv.tlv(sod))
    try:
        at = parts.index((0x06, bytes.fromhex('678108010101')))
        inner = list(emv.tlv(next(v for t, v in parts[at + 1:] if t == 0x04)))
        name = HASHES[next(v for t, v in inner if t == 0x06).hex().upper()]
    except (ValueError, StopIteration, KeyError):
        return None, {}
    return name, {int.from_bytes(a[1], 'big'): b[1] for a, b in zip(inner, inner[1:]) if a[0] == 0x02 and b[0] == 0x04}

def compare(doc): # each requested data group with its checksum in the signed list
    name, hashes = signed_hashes(doc.files.get(0, b''))
    out = Result([], [], [], [])
    for n in doc.requested:
        if n not in doc.files or n in doc.errors:
            out.unread.append(n)
        elif n not in hashes:
            out.no_reference.append(n)
        else:
            (out.match if hashlib.new(name, doc.files[n]).digest() == hashes[n] else out.mismatch).append(n)
    return out

def explain(doc, result, authentication=None): # lines for the screen: checks and their limits
    row = lambda numbers: ', '.join(map(str, numbers))
    checked = result.match + result.mismatch
    out = ['Data groups on the chip: %s%s.' % (row(doc.listed), ' (assumed, the list of the chip could not be read)' if doc.assumed else '')]
    skipped = [n for n in doc.listed if n not in doc.requested]
    if skipped:
        out.append('Not asked for: %s.' % row(skipped))
    out.append('Checksums compared: %d of %d requested data groups.' % (len(checked), len(doc.requested)))
    if checked and len(result.match) == len(doc.requested):
        out.append('The data fits the checksums on the chip.')
    elif result.match:
        out.append('Data group %s fits its checksum.' % row(result.match))
    if result.mismatch:
        out.append('Data group %s does not fit its checksum. This does not show when or why it differs.' % row(result.mismatch))
    if result.no_reference:
        why = doc.errors.get(0)
        out.append('Data group %s has no usable checksum on the chip%s, so it is not known if it fits.' % (row(result.no_reference), ' (the list: %s)' % why if why else ''))
    out += ['Data group %d was not read: %s.' % (n, doc.errors.get(n, 'no reason')) for n in result.unread]
    if authentication is None:
        out.append('The signature of the issuer was not checked: this is no proof that the document is genuine.')
    else:
        out.append('Hash comparisons alone do not establish issuer authenticity.')
    return out

def mrz(dg1): # the printed lines as (name, value)
    text = dict(emv.tlv(dg1)).get(0x5F1F, b'').decode('latin-1')
    if len(text) == 90: # an identity card with three lines
        number, optional, birth, sex, expiry, nation, names = text[5:14], text[15:30], text[30:36], text[37], text[38:44], text[45:48], text[60:]
        if text[14] == '<' and optional.strip('<'): # a long number goes on in the next field, its last digit is a check digit
            number += optional.split('<')[0][:-1]
    elif len(text) in (72, 88):
        w = len(text) // 2
        number, birth, sex, expiry, nation, names = text[w:w + 9], text[w + 13:w + 19], text[w + 20], text[w + 21:w + 27], text[w + 10:w + 13], text[5:w]
    else:
        return []
    last, _, first = names.partition('<<')
    clean = lambda s: ' '.join(s.replace('<', ' ').split())
    date = lambda s: '%s.%s.%s' % (s[4:], s[2:4], s[:2])
    return [('Name', clean(first)), ('Surname', clean(last)), ('Document', clean(text[:2]) + ' ' + clean(number)), ('Issued by', clean(text[2:5])),
            ('Nationality', clean(nation)), ('Born', date(birth)), ('Sex', clean(sex) or '-'), ('Valid until', date(expiry))]

def more_details(data): # of data group 11 or 12
    return [(DETAILS[t], ' '.join(v.decode('utf-8', 'replace').replace('<', ' ').split()) if v[:1].isalnum() or v[:1] > b'\x7f' else v.hex())
            for t, v in emv.tlv(data) if t in DETAILS and v]

def photo(dg2): # (ending of the file, picture) or None
    for start, end in ((b'\xff\xd8\xff', 'jpg'), (bytes.fromhex('0000000C6A502020'), 'jp2'), (b'\xff\x4f\xff\x51', 'j2k')):
        at = dg2.find(start)
        if at >= 0:
            return end, dg2[at:]
    return None
