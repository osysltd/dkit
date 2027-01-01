"""Authenticated EMV RSA PIN encryption (Book 2 sections 6/7); no key analysis."""
import calendar
import datetime
import hashlib
import os
import pathlib
import secrets
import subprocess
import tempfile
from lib.cards import apdu, capture, emv


class Unavailable(RuntimeError):
    pass


def need(condition):
    if not condition:
        raise Unavailable('PIN encryption key could not be authenticated')


def der(tag, data):
    size = len(data)
    length = bytes([size]) if size < 128 else bytes([0x80 + (size.bit_length() + 7) // 8]) + size.to_bytes((size.bit_length() + 7) // 8, 'big')
    return bytes([tag]) + length + data


def rsa(key, data, *, recover=False):
    modulus, exponent = key
    need(64 <= len(modulus) <= 248 and modulus[0] >= 128 and modulus[-1] & 1
         and int.from_bytes(exponent, 'big') in (3, 65537) and len(data) == len(modulus))
    public = der(0x30, der(2, b'\0' + modulus) + der(2, exponent))
    with tempfile.TemporaryDirectory(prefix='dkit-pin-key-') as folder:
        path = pathlib.Path(folder, 'public.der')
        path.write_bytes(public)  # Only a public key ever goes to disk.
        try:
            result = subprocess.run(['openssl', 'pkeyutl', '-verifyrecover' if recover else '-encrypt',
                '-pubin', '-keyform', 'DER', '-inkey', str(path), '-pkeyopt', 'rsa_padding_mode:none'],
                input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=min(5, apdu.remaining_ms() / 1000), check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise Unavailable('PIN public-key operation unavailable') from None
    need(result.returncode == 0 and len(result.stdout) == len(modulus))
    return result.stdout


def certificate(signer, cert, remainder, exponent, pan, *, issuer=False, covered=b''):
    need(len(cert) == len(signer[0]) and bool(exponent))
    data = rsa(signer, cert, recover=True)
    digits, head = (4, 15) if issuer else (10, 21)
    need(len(data) >= head + 21 and data[:2] == bytes([0x6a, 2 if issuer else 4]) and data[-1] == 0xbc)
    need(data[head - 4:head - 2] == b'\x01\x01' and data[head - 1] == len(exponent))
    identity = data[2:2 + digits].hex().rstrip('f')
    need(identity.isascii() and identity.isdigit() and pan.isascii() and pan.isdigit())
    need(pan.startswith(identity) if issuer else pan == identity)
    expiry = data[2 + digits:4 + digits].hex()
    need(expiry.isdigit())
    month, year = int(expiry[:2]), 2000 + int(expiry[2:])
    need(1 <= month <= 12)
    need(datetime.date(year, month, calendar.monthrange(year, month)[1]) >= datetime.date.today())
    length, space = data[head - 2], len(data) - head - 21
    need(length > 0 and len(remainder) == max(0, length - space))
    if length < space:
        need(data[head + length:-21] == b'\xbb' * (space - length))
    need(hashlib.sha1(data[1:-21] + remainder + exponent + covered).digest() == data[-21:-1])
    key = data[head:head + min(length, space)] + remainder, exponent
    need(64 <= len(key[0]) <= 248 and key[0][0] >= 128 and key[0][-1] & 1
         and int.from_bytes(exponent, 'big') in (3, 65537))
    return key


def static_data(app, tags):
    afl = tags.get('94', b'')
    emv.afl_records(afl)  # Validate the external file locator before interpreting it.
    result = b''
    for offset in range(0, len(afl), 4):
        file, first, _, count = afl[offset:offset + 4]
        for number in range(first, first + count):
            raw = bytes.fromhex(app.get('records', {}).get('%d.%d' % (file >> 3, number), ''))
            need(bool(raw))
            if file >> 3 <= 10:
                parts = list(emv.tlv(raw, strict=True, recursive=False))
                need(len(parts) == 1 and parts[0][0] == 0x70)
                raw = parts[0][1]
            result += raw
    if '9F4A' in tags:
        need(tags['9F4A'] == b'\x82' and len(tags.get('82', b'')) == 2)
        result += tags['82']
    return result


def trusted_key(app, folder=None):
    """Use the locally provisioned CAPK store; never trust a card-supplied root."""
    try:
        tags = {tag: bytes.fromhex(value) for tag, value in app['tags'].items()}
        need(len(tags.get('8F', b'')) == 1 and bool(tags.get('90')) and bool(tags.get('9F32')))
        rid, index = bytes.fromhex(app['aid'])[:5], tags['8F']
        folder = folder or os.environ.get('OUT') or os.path.expanduser('~/dkit-data')
        with capture.private_file(os.path.join(folder, 'keys', 'capk.txt')) as file:
            raw = file.read((1 << 20) + 1)
        need(len(raw) <= 1 << 20)
        signers = []
        for line in raw.decode('ascii').splitlines():
            parts = line.split()
            if len(parts) != 8 or parts[3] != 'rsa' or parts[6] != 'sha1':
                continue
            try:
                root_rid, root_index, exponent, modulus, digest = (bytes.fromhex(parts[n].replace(':', '')) for n in (0, 1, 4, 5, 7))
            except ValueError:
                continue
            if root_rid == rid and root_index == index and hashlib.sha1(rid + index + modulus + exponent).digest() == digest:
                signers.append((modulus, exponent))
        pan = app.get('number', '')
        for root in signers:
            try:
                issuer = certificate(root, tags['90'], tags.get('92', b''), tags['9F32'], pan, issuer=True)
            except Unavailable:
                continue
            dedicated = any(tag in tags for tag in ('9F2D', '9F2E', '9F2F'))
            if dedicated:
                return certificate(issuer, tags.get('9F2D', b''), tags.get('9F2F', b''), tags.get('9F2E', b''), pan)
            return certificate(issuer, tags.get('9F46', b''), tags.get('9F48', b''), tags.get('9F47', b''), pan,
                               covered=static_data(app, tags))
    except (OSError, ValueError, KeyError, UnicodeError):
        raise Unavailable('PIN encryption trust data unavailable or invalid') from None
    raise Unavailable('PIN encryption key could not be authenticated')


def encipher(exact, block, key):
    token = apdu.ACTIVE.set(None)
    try:
        answer = apdu.response_bytes(exact(bytes.fromhex('0084000008')))
        if len(answer) != 10 or answer[-2:] != b'\x90\x00':
            raise Unavailable('Card did not supply an eight-byte PIN challenge')
        message = bytearray(b'\x7f' + block + answer[:8] + secrets.token_bytes(len(key[0]) - 17))
        try:
            return rsa(key, message)
        finally:
            message[:] = bytes(len(message))
    finally:
        apdu.ACTIVE.reset(token)
