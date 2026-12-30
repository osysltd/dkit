"""RSA public keys of a bank card: recovery from its certificates and known weaknesses.

This is arithmetic on data the card already gave. It sends no command, derives no private
key and says nothing about a payment. The card holds a chain of certificates: a root key of
the payment system signs the key of the issuer, and this one signs the keys of the card
(EMV Book 2, sections 5, 6 and 7). The root keys come from the list that `dkit keys` saves.
"""
import hashlib
import math
import os
import re
from lib.cards import emv

ROOT_LIST = 'keys/capk.txt'
MAX_LIST = 1 << 20
SHORT_BITS = 1024
EXPONENTS = (3, 65537)
HASH_SIZE = 20 # SHA-1, the only hash of these certificates
TRAILER = HASH_SIZE + 1
SMALL_PRIMES = [n for n in range(2, 1000) if all(n % d for d in range(2, math.isqrt(n) + 1))]
SMALL_PRODUCT = math.prod(SMALL_PRIMES)


def powers(prime):
    found, value = set(), 1
    while value not in found:
        found.add(value)
        value = value * 65537 % prime
    return frozenset(found)


# CVE-2017-15361: the primes of these keys are powers of 65537 modulo many small primes, and so is
# their product. Only primes where these powers leave out some values tell the keys apart.
ROCA = {prime: values for prime in SMALL_PRIMES[1:] if prime <= 167
        for values in (powers(prime),) if len(values) < prime - 1}

WEAKNESSES = {
    'roca': 'ROCA (CVE-2017-15361), the private key may be computable',
    'small_factor': 'the modulus has a small factor',
    'shared_factor': 'it shares a factor with another key of this card',
    'short_modulus': 'shorter than %d bits' % SHORT_BITS,
    'unusual_exponent': 'the exponent is neither 3 nor 65537'}
REASONS = {
    'no_root_list': 'there is no usable list of root keys, get it with the icon Key lists or: dkit keys',
    'no_certificates': 'the card gave no certificates',
    'read_incomplete': 'not all records of the card were read',
    'no_root_key': 'the list has no root key for these certificates',
    'invalid_certificate': 'a certificate does not fit the key that should have signed it'}


def roots(data):
    """{(RID, index): [(modulus, exponent)]} of all lines that fit their own checksum."""
    out = {}
    for line in data[:MAX_LIST].decode('ascii', 'replace').splitlines():
        parts = line.split()
        if len(parts) != 8 or parts[3] != 'rsa' or parts[6] != 'sha1':
            continue
        try:
            rid, index, exponent, modulus, digest = (bytes.fromhex(parts[n].replace(':', '')) for n in (0, 1, 4, 5, 7))
        except ValueError:
            continue
        if len(rid) == 5 and len(index) == 1 and hashlib.sha1(rid + index + modulus + exponent).digest() == digest:
            out.setdefault((rid, index[0]), []).append((modulus, exponent)) # an index can have two lengths
    return out


def load(folder): # None without a usable list
    try:
        with open(os.path.join(folder, ROOT_LIST), 'rb') as f:
            return roots(f.read(MAX_LIST)) or None
    except OSError:
        return None


def weaknesses(modulus, exponent, others=()):
    n, found = int.from_bytes(modulus, 'big'), []
    if all(n % prime in values for prime, values in ROCA.items()):
        found.append('roca')
    if math.gcd(n, SMALL_PRODUCT) > 1:
        found.append('small_factor')
    if any(n != other and math.gcd(n, other) > 1 for other in (int.from_bytes(value, 'big') for value in others)):
        found.append('shared_factor')
    if n.bit_length() < SHORT_BITS:
        found.append('short_modulus')
    if int.from_bytes(exponent, 'big') not in EXPONENTS:
        found.append('unusual_exponent')
    return found


def static_data(app, tags):
    """The records the card key certificate also covers, or None if they are not complete."""
    out, files = b'', tags.get('94', b'')
    for i in range(0, len(files) - 3, 4):
        file, first, _, count = files[i:i + 4]
        for number in range(first, first + count):
            record = bytes.fromhex(app.get('records', {}).get('%d.%d' % (file >> 3, number), ''))
            parts = list(emv.tlv(record, recursive=False))
            if not parts or parts[0][0] != 0x70:
                return None
            out += parts[0][1] if file >> 3 <= 10 else record
    listed = tags.get('9F4A')
    if listed is None:
        return out
    return out + tags['82'] if listed == b'\x82' and '82' in tags else None


def recover(signer, kind, certificate, remainder, exponent, number, covered=b''):
    """(modulus, verified) of the key in a certificate, or None if this key did not sign it.

    kind 2 is an issuer certificate, 4 one of the card. A key whose hash or card number cannot be
    confirmed, for example because a record is missing, is still the one in the certificate.
    """
    modulus, public = signer
    digits = 4 if kind == 2 else 10
    head = 11 + digits # up to the first byte of the modulus
    if len(certificate) != len(modulus) or len(certificate) < head + TRAILER:
        return None
    n, value = int.from_bytes(modulus, 'big'), int.from_bytes(certificate, 'big')
    if not n or value >= n:
        return None
    data = pow(value, int.from_bytes(public, 'big'), n).to_bytes(len(modulus), 'big')
    length, inside = data[head - 2], len(data) - head - TRAILER
    if (data[0], data[1], data[-1]) != (0x6A, kind, 0xBC) or data[head - 4:head - 2] != b'\x01\x01' or not length:
        return None
    if data[head - 1] != len(exponent) or len(remainder) != max(0, length - inside):
        return None
    known = data[2:2 + digits].hex().rstrip('f')
    fits = bool(number) and (number.startswith(known) if kind == 2 else number == known)
    digest = None if covered is None else hashlib.sha1(data[1:-TRAILER] + remainder + exponent + covered).digest()
    return data[head:head + min(length, inside)] + remainder, fits and digest == data[-TRAILER:-1]


def check(app, known):
    """The keys of one application of emv.read_application, with a reason if some could not be
    checked. known comes from load()."""
    tags = {tag: bytes.fromhex(value) for tag, value in app.get('tags', {}).items()}
    out = {'keys': []}
    def stop(reason):
        out['reason'] = reason
        return out
    unread = bool(app.get('unread_records')) or 'tags' not in app
    if not all(tags.get(tag) for tag in ('8F', '90', '9F32')):
        return stop('read_incomplete' if unread else 'no_certificates')
    out['root'] = '%s %02X' % (app['aid'][:10], tags['8F'][0])
    if known is None:
        return stop('no_root_list')
    signers = known.get((bytes.fromhex(app['aid'])[:5], tags['8F'][0]))
    if not signers:
        return stop('no_root_key')
    number = app.get('number', '')
    def add(name, key, exponent, verified):
        out['keys'].append({'name': name, 'modulus': key.hex(), 'exponent': exponent.hex(),
                            'bits': int.from_bytes(key, 'big').bit_length(), 'verified': verified})
        return key, exponent
    for signer in signers:
        found = recover(signer, 2, tags['90'], tags.get('92', b''), tags['9F32'], number)
        if found:
            break
    else:
        return stop('invalid_certificate')
    add('root', *signer, True) # the checksum of its line was checked
    issuer = add('issuer', found[0], tags['9F32'], found[1])
    for name, certificate, exponent, remainder, covered in (
            ('card', '9F46', '9F47', '9F48', static_data(app, tags)), ('pin', '9F2D', '9F2E', '9F2F', b'')):
        if not tags.get(certificate):
            if name == 'card' and unread:
                out['reason'] = 'read_incomplete'
            continue # a card without its own key is normal
        found = recover(issuer, 4, tags[certificate], tags.get(remainder, b''), tags.get(exponent, b''), number, covered)
        if found:
            add(name, found[0], tags[exponent], found[1])
        else:
            out['reason'] = 'invalid_certificate'
    moduli = [bytes.fromhex(key['modulus']) for key in out['keys']]
    for key, modulus in zip(out['keys'], moduli):
        key['weaknesses'] = weaknesses(modulus, bytes.fromhex(key['exponent']), moduli)
    return out


def lines(result): # for the screen and the log: no numbers of the card and no modulus
    names = {'root': 'root key', 'issuer': 'key of the issuer', 'card': 'key of the card', 'pin': 'key for the PIN'}
    out = []
    for key in result['keys']:
        text = ', '.join(WEAKNESSES[code] for code in key['weaknesses'])
        out.append('RSA %s, %d bits: %s%s' % (names[key['name']], key['bits'], 'WEAK, ' + text if text else 'no known weakness',
                                              '' if key['verified'] else ' (its certificate could not be confirmed)'))
    if 'reason' in result:
        root = ' (%s)' % result['root'] if result['reason'] == 'no_root_key' else ''
        out.append('RSA keys %s: %s%s.' % ('not all checked' if out else 'not checked', REASONS[result['reason']], root))
    return out


def summary(apps): # counts and codes only
    return [{'application': 'application_%d' % number, 'keys_checked': len(app['rsa_keys']['keys']),
             'keys_weak': sum(bool(key['weaknesses']) for key in app['rsa_keys']['keys']),
             'weaknesses': sorted({code for key in app['rsa_keys']['keys'] for code in key['weaknesses']}),
             'reason': app['rsa_keys'].get('reason')} for number, app in enumerate(apps, 1)]


def observe(session, apps):
    results = summary(apps)
    checked = sum(item['keys_checked'] for item in results)
    reason = next((item['reason'] for item in results if item['reason']), None)
    more = {'coverage': 'partial' if checked else 'unavailable', 'reason': reason} if reason else {}
    for code, count in (('payment.keys_checked', checked), ('payment.keys_weak', sum(item['keys_weak'] for item in results))):
        session.observe(code, count if checked else None, 'keys', scope='card', source='key_check', **more)


def inspect(apps, folder, session=None):
    """Add 'rsa_keys' to every application read; the result is saved with its private capture."""
    known = load(folder)
    for app in apps:
        app['rsa_keys'] = check(app, known)
    if apps and session:
        observe(session, apps)
