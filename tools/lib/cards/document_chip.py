"""Has the chip the private keys of its signed files? Chip and Active Authentication of ICAO 9303 part 11.

A copy of a document can hold every signed file, but not these keys. Nothing on the card is
changed. A result says only that the chip has the key; document_auth says who signed the key.
"""
import hashlib
import os

from lib.cards import apdu, emv, passport
from lib.cards.cipher import Curve
from lib.cards.document_auth import CARD_OBJECT, HASHES, fields, one, outcome, signed_content

H = bytes.fromhex
KEY, AGREEMENT = H('04007F000702020102'), H('04007F000702020302') # both on curves; without curves it is 01 at the end
OTHER_KEY = H('04007F000702020101')
SIGNATURE = H('678108010105') # ActiveAuthenticationInfo
RSA, EC, STANDARD = H('2A864886F70D010101'), H('2A8648CE3D0201'), H('04007F00070102')
CURVE_IDS = {'2a8648ce3d030101': 8, '2b81040021': 10, '2a8648ce3d030107': 12, '2b81040022': 15, '2b81040023': 18,
             '2b2403030208010103': 9, '2b2403030208010105': 11, '2b2403030208010107': 13,
             '2b2403030208010109': 14, '2b240303020801010b': 16, '2b240303020801010d': 17}
PLAIN = {n: name for n, name in enumerate(('sha1', 'sha224', 'sha256', 'sha384', 'sha512'), 1)} # last byte of 0.4.0.127.0.7.1.1.4.1.x
SIGNED_WITH = {**{'04007f000701010401%02x' % n: name for n, name in PLAIN.items()}, '2a8648ce3d0401': 'sha1',
               **{'2a8648ce3d04030%d' % n: name for n, name in enumerate(('sha224', 'sha256', 'sha384', 'sha512'), 1)}}
TRAILERS = {0x33: 'sha1', 0x34: 'sha256', 0x35: 'sha512', 0x36: 'sha384', 0x38: 'sha224'} # ISO 9796-2, before CC


class Unverifiable(Exception):
    pass


def number(field):
    if field[0] != 2 or not field[1] or field[1][0] & 0x80:
        raise ValueError('a positive number is missing')
    return int.from_bytes(field[1], 'big')


def curve_of(kind, value):
    """One of the known curves. Any other parameters are refused, they could make the check worthless."""
    if kind == 6 and value.hex() in CURVE_IDS:
        return Curve(passport.CURVES[CURVE_IDS[value.hex()]])
    if kind == 2 and int.from_bytes(value, 'big') in passport.CURVES:
        return Curve(passport.CURVES[int.from_bytes(value, 'big')])
    if kind == 0x30:
        parts = fields(value)
        if len(parts) < 5 or parts[3][0] != 4:
            raise ValueError('incomplete curve parameters')
        field, form, point = fields(parts[1][1]), fields(parts[2][1]), parts[3][1]
        if len(field) == 2 and field[1][0] == 2 and len(form) >= 2:
            wanted = number(field[1]), int.from_bytes(form[0][1], 'big'), int.from_bytes(form[1][1], 'big'), number(parts[4])
            for name in passport.CURVES.values():
                curve = Curve(name)
                x, y = curve.g[0].to_bytes(curve.size, 'big'), curve.g[1]
                if (curve.p, curve.a, curve.b, curve.n) == wanted and point in (curve.encode(curve.g), bytes([2 + (y & 1)]) + x):
                    return curve
    raise Unverifiable('unsupported_curve')


def public_key(value):
    """SubjectPublicKeyInfo as ('ec', Curve, point) or ('rsa', modulus, exponent)."""
    parts = fields(value)
    if len(parts) != 2 or parts[0][0] != 0x30 or parts[1][0] != 3 or parts[1][1][:1] != b'\0':
        raise ValueError('invalid public key')
    algorithm, key = fields(parts[0][1]), parts[1][1][1:]
    if not algorithm or algorithm[0][0] != 6:
        raise ValueError('invalid key algorithm')
    if algorithm[0][1] == RSA:
        n, e = (number(field) for field in fields(one(key, 0x30)))
        if not 1024 <= n.bit_length() <= 8192 or not n & 1 or not e & 1 or not 1 < e < 1 << 64:
            raise Unverifiable('unsupported_rsa_key')
        return 'rsa', n, e
    if algorithm[0][1] in (EC, STANDARD) and len(algorithm) == 2:
        curve = curve_of(*algorithm[1])
        return 'ec', curve, curve.decode(key)
    raise Unverifiable('unsupported_key_algorithm')


def infos(data):
    """SecurityInfos as [(object identifier, the fields after it)]."""
    out = []
    for kind, value in fields(one(data, 0x31)):
        parts = fields(value) if kind == 0x30 else []
        if len(parts) < 2 or parts[0][0] != 6:
            raise ValueError('invalid SecurityInfo')
        out.append((parts[0][1], parts[1:]))
    return out


def agreement_keys(found):
    """The keys of the chip as [(number or None, SubjectPublicKeyInfo)]."""
    return [(number(parts[1]) if len(parts) > 1 else None, parts[0][1]) for oid, parts in found if oid == KEY and parts[0][0] == 0x30]


def choose(found):
    """(cipher, whether the identifier is on the chip, number of the key, its SubjectPublicKeyInfo), the best cipher first."""
    keys = agreement_keys(found)
    if not keys:
        raise Unverifiable('unsupported_key_agreement' if any(oid == OTHER_KEY for oid, _ in found) else 'not_offered')
    offers = [(oid[9], True, number(parts[1]) if len(parts) > 1 else None) for oid, parts in found
              if oid[:9] == AGREEMENT and len(oid) == 10 and oid[9] in passport.KEY_SIZES and number(parts[0]) == 1]
    for cipher, named, wanted in sorted(offers, key=lambda offer: -offer[0]) or [(1, False, None)]: # the oldest chips name only the key
        for name, key in keys:
            if name == wanted or len(keys) == 1 and None in (name, wanted):
                return cipher, named, wanted, key
    raise Unverifiable('no_key_for_the_offer')


def status(answer):
    return answer[-2:].hex() if isinstance(answer, bytes) and len(answer) >= 2 else 'none'


def chip(safe, data):
    """Chip Authentication with data group 14: (outcome, the function with the new keys)."""
    cipher, named, name, key = choose(infos(one(data, 0x6E)))
    kind, curve, public = public_key(key)
    if kind != 'ec':
        raise ValueError('the key does not fit Chip Authentication')
    size, block = passport.KEY_SIZES[cipher], 8 if cipher == 1 else 16
    private = int.from_bytes(os.urandom(curve.size + 8), 'big') % (curve.n - 1) + 1
    ours = curve.encode(curve.multiply(private, curve.g))
    reference = b'' if name is None else passport.do(0x84, name.to_bytes(max(1, (name.bit_length() + 7) // 8), 'big'))
    about = {'method': 'ECDH-' + {1: '3DES', 2: 'AES-128', 3: 'AES-192', 4: 'AES-256'}[cipher], 'key_source': 'dg14'}
    def command(head, body, end=b''):
        answer = safe(head + bytes([len(body)]) + body + end)
        if emv.good(answer) is None:
            raise Unverifiable('refused_by_chip_' + status(answer))
    def general():
        command(H('002241A4'), passport.do(0x80, AGREEMENT + bytes([cipher])) + reference)
        command(H('00860000'), passport.do(0x7C, passport.do(0x80, ours)), b'\0')
    if cipher == 1: # the first chips know only this form, a few newer ones only the other
        try:
            command(H('002241A6'), passport.do(0x91, ours) + reference)
        except Unverifiable:
            if not named:
                raise
            general()
    else:
        general()
    shared = curve.multiply(private, public)[0].to_bytes(curve.size, 'big')
    fresh = passport.Secure(safe.send, passport.derive(shared, 1, size), passport.derive(shared, 2, size), bytes(block))
    try: # only the right chip can answer with these keys
        good = emv.good(fresh(H('00A4020C02010E'))) is not None
    except passport.Refused:
        good = False
    return outcome('valid' if good else 'invalid', None if good else 'chip_has_not_the_key', **about), fresh


def mapped(safe, sources):
    """Chip Authentication that came with PACE: the proof of the card makes its signed key the point of the mapping."""
    curve, point, proof = safe.mapping
    seen, checked = None, None
    for source, read in sources:
        try:
            keys = agreement_keys(read())
        except ValueError:
            seen = seen or 'malformed_key_file'
            continue
        for _, key in keys:
            try:
                kind, own, public = public_key(key)
            except (Unverifiable, ValueError):
                continue
            if kind == 'ec' and own.p == curve.p and own.b == curve.b:
                if curve.multiply(proof % curve.n, public) == point:
                    return outcome('valid', method='PACE-CAM', key_source=source)
                checked = checked or source
    if checked:
        return outcome('invalid', 'chip_has_not_the_key', method='PACE-CAM', key_source=checked)
    return outcome('unverifiable', seen or 'signed_key_not_read', method='PACE-CAM')


def recover(n, e, signature, challenge):
    """Hash of an ISO 9796-2 signature with message recovery (scheme 1), None if it does not fit."""
    size = (n.bit_length() + 7) // 8
    value = int.from_bytes(signature, 'big')
    if len(signature) != size or value >= n:
        return None
    value = pow(value, e, n)
    data = (value if value & 15 == 12 else n - value).to_bytes(size, 'big')
    name, end = ('sha1', 1) if data[-1] == 0xBC else (TRAILERS.get(data[-2]) if data[-1] == 0xCC else None, 2)
    start = next((i for i, byte in enumerate(data) if byte & 15 == 10), None)
    if name is None or start is None or data[0] & 0xE0 != 0x60:
        return None
    at = size - end - hashlib.new(name).digest_size
    if at <= start or data[at:-end] != hashlib.new(name, data[start + 1:at] + challenge).digest():
        return None
    return name


def ecdsa(curve, public, digest, r, s):
    if not (0 < r < curve.n and 0 < s < curve.n):
        return False
    e = int.from_bytes(digest, 'big') >> max(0, len(digest) * 8 - curve.n.bit_length())
    w = pow(s, -1, curve.n)
    point = curve.add(curve.multiply(e * w % curve.n, curve.g), curve.multiply(r * w % curve.n, public))
    return point is not None and point[0] % curve.n == r


def active(safe, data, about=()):
    """Active Authentication with data group 15. about: SecurityInfos of data group 14, they can name the hash."""
    kind, first, second = public_key(one(one(data, 0x6F), 0x30))
    size = (first.bit_length() + 7) // 8 if kind == 'rsa' else 2 * ((first.n.bit_length() + 7) // 8)
    challenge = os.urandom(8)
    # a long answer needs an extended command: encrypted data, 4 + 4 bytes around it and its status, 10 of the checksum
    answer = safe(H('0088000008') + challenge + b'\0', long=len(passport.pad(bytes(size), safe.size)) + 18 > 256)
    signature = emv.good(answer)
    more = {'method': 'RSA' if kind == 'rsa' else 'ECDSA', 'key_source': 'dg15'}
    if not signature:
        return outcome('unverifiable', 'refused_by_chip_' + status(answer), **more)
    if kind == 'rsa':
        name = recover(first, second, signature, challenge)
    else:
        named = [SIGNED_WITH.get(parts[1][1].hex()) for oid, parts in about if oid == SIGNATURE and len(parts) > 1]
        half, name = size // 2, None
        if len(signature) == size:
            r, s = (int.from_bytes(part, 'big') for part in (signature[:half], signature[half:]))
            name = next((hash_ for hash_ in ([x for x in named if x] or HASHES.values())
                         if ecdsa(first, second, hashlib.new(hash_, challenge).digest(), r, s)), None)
    return outcome('valid', hash=name, **more) if name else outcome('invalid', 'signature_does_not_fit', **more)


def perform(safe, doc, proofs, lost=()):
    """Fill proofs with both outcomes. Everything else must have been read before: a refusal can end the session."""
    gone = False
    def run(name, function):
        nonlocal gone
        if gone:
            proofs[name] = outcome('unverifiable', 'connection_lost')
            return
        try:
            proofs[name] = function()
        except Unverifiable as error:
            reason = str(error)
            proofs[name] = outcome('unavailable' if reason == 'not_offered' else 'unverifiable', reason)
        except lost:
            gone = True
            proofs[name] = outcome('unverifiable', 'connection_lost')
        except passport.Refused:
            proofs[name] = outcome('unverifiable', 'protected_answer_damaged')
        except apdu.Unsupported:
            proofs[name] = outcome('unverifiable', 'reader_has_no_long_commands')
        except ValueError:
            proofs[name] = outcome('unverifiable', 'malformed_data')
    def group(n):
        if n not in doc.keys:
            raise Unverifiable('offer_unknown' if doc.assumed and 0 not in doc.files else 'not_offered')
        if n not in doc.files or n in doc.errors:
            raise Unverifiable('key_file_not_read')
        return doc.files[n]
    def chip_proof():
        nonlocal safe
        if safe.mapping:
            sources = [('card_security', lambda: infos(signed_content(safe.card_security, CARD_OBJECT)))] if safe.card_security else []
            if 14 in doc.files and 14 not in doc.errors:
                sources.append(('dg14', lambda: infos(one(doc.files[14], 0x6E))))
            result = mapped(safe, sources)
            if result['status'] != 'unverifiable' or 14 not in doc.keys:
                return result
        result, safe = chip(safe, group(14))
        return result
    def active_proof():
        try:
            about = infos(one(group(14), 0x6E))
        except (Unverifiable, ValueError):
            about = ()
        return active(safe, group(15), about)
    doc.card_security = safe.card_security
    run('chip_authentication', chip_proof)
    run('active_authentication', active_proof)
    return proofs
