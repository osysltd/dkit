"""ICAO Passive Authentication with OpenSSL CMS; no chip-authentication claim."""
import hashlib
import math
import os
import pathlib
import re
import shutil
import stat
import subprocess
import tempfile
import time
from lib.cards import capture

SIGNED_DATA = bytes.fromhex('2A864886F70D010702')
LDS_OBJECT = bytes.fromhex('678108010101')
CARD_OBJECT = bytes.fromhex('04007F0007030201') # content of EF.CardSecurity
HASHES = {'2b0e03021a': 'sha1', '608648016503040201': 'sha256', '608648016503040202': 'sha384',
          '608648016503040203': 'sha512', '608648016503040204': 'sha224'}
MAX_SOD = 1024 * 1024
PROOFS = ('active_authentication', 'chip_authentication')
MAX_GROUP = 16 * 1024 * 1024


def fields(data):
    """The few definite-length DER containers used by CMS and LDS SecurityObject."""
    out, i = [], 0
    while i < len(data):
        if len(out) >= 64 or i + 2 > len(data):
            raise ValueError('invalid DER container')
        tag, size = data[i:i + 2]
        i += 2
        if tag & 31 == 31:
            raise ValueError('unexpected DER tag')
        if size & 128:
            count = size & 127
            if not 1 <= count <= 3 or i + count > len(data) or data[i] == 0:
                raise ValueError('invalid DER length')
            size = int.from_bytes(data[i:i + count], 'big')
            i += count
            if size < 128:
                raise ValueError('nonminimal DER length')
        if i + size > len(data):
            raise ValueError('truncated DER value')
        out.append((tag, data[i:i + size]))
        i += size
    return out


def one(data, tag):
    found = fields(data)
    if len(found) != 1 or found[0][0] != tag:
        raise ValueError('unexpected DER container')
    return found[0][1]


def signed_content(cms, kind):
    """The bytes inside CMS SignedData with one signer, without checking its signature."""
    if not isinstance(cms, bytes) or len(cms) > MAX_SOD:
        raise ValueError('invalid SOD size')
    outer = fields(one(cms, 0x30))
    if len(outer) != 2 or outer[0] != (6, SIGNED_DATA) or outer[1][0] != 0xA0:
        raise ValueError('SOD is not CMS SignedData')
    signed = fields(one(outer[1][1], 0x30))
    if len(signed) < 4 or signed[0][0] != 2 or signed[1][0] != 0x31 or signed[2][0] != 0x30 or signed[-1][0] != 0x31:
        raise ValueError('invalid CMS SignedData')
    signers = fields(signed[-1][1])
    if len(signers) != 1 or signers[0][0] != 0x30:
        raise ValueError('one document signer is required')
    encapsulated = fields(signed[2][1])
    if len(encapsulated) != 2 or encapsulated[0] != (6, kind) or encapsulated[1][0] != 0xA0:
        raise ValueError('unexpected signed content')
    return one(encapsulated[1][1], 4)


def decode(sod):
    if not isinstance(sod, bytes) or len(sod) > MAX_SOD:
        raise ValueError('invalid SOD size')
    cms = one(sod, 0x77)
    security = fields(one(signed_content(cms, LDS_OBJECT), 0x30))
    if len(security) not in (3, 4) or security[0] not in ((2, b'\0'), (2, b'\1')) or security[1][0] != 0x30 or security[2][0] != 0x30:
        raise ValueError('invalid LDS SecurityObject')
    if (security[0][1] == b'\1') != (len(security) == 4):
        raise ValueError('invalid LDS version information')
    if len(security) == 4:
        version = fields(security[3][1]) if security[3][0] == 0x30 else []
        if len(version) != 2 or any(tag != 0x13 or not value.isdigit() for tag, value in version):
            raise ValueError('invalid LDS version information')
    algorithm = fields(security[1][1])
    if not algorithm or algorithm[0][0] != 6 or len(algorithm) > 2 or len(algorithm) == 2 and algorithm[1] != (5, b''):
        raise ValueError('invalid hash algorithm identifier')
    name = HASHES.get(algorithm[0][1].hex())
    hashes = {}
    for tag, data in fields(security[2][1]):
        pair = fields(data) if tag == 0x30 else []
        if len(pair) != 2 or pair[0][0] != 2 or len(pair[0][1]) != 1 or pair[1][0] != 4:
            raise ValueError('invalid data group hash')
        number = pair[0][1][0]
        if not 1 <= number <= 16 or number in hashes or name and len(pair[1][1]) != hashlib.new(name).digest_size:
            raise ValueError('invalid data group hash')
        hashes[number] = pair[1][1]
    if not 2 <= len(hashes) <= 16:
        raise ValueError('invalid data group hash count')
    return cms, name, hashes


def read_file(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError('input must be a bounded regular file')
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError('input exceeds size limit')
        return data


def outcome(status, reason=None, **extra):
    return {'status': status, **({'reason': reason} if reason else {}), **extra}


def verify(files, requested=None, trust_store=None, at_time=None, deadline=None, proofs=None, card_security=None):
    """Return summary only. Hash consistency, CMS signature and trust stay distinct.

    proofs are the results of document_chip for a chip that was there, card_security its EF.CardSecurity.
    """
    when = int(time.time()) if at_time is None else at_time
    if deadline is not None and (type(deadline) not in (int, float) or not math.isfinite(deadline)):
        raise ValueError('invalid verification deadline')
    if type(when) is not int or not 0 <= when < 2 ** 63:
        raise ValueError('invalid verification time')
    if not isinstance(files, dict) or any(type(n) is not int or not 0 <= n <= 16 or not isinstance(v, bytes) or len(v) > MAX_GROUP for n, v in files.items()):
        raise ValueError('invalid document files')
    if requested is not None and (not isinstance(requested, (list, tuple)) or any(type(n) is not int or not 1 <= n <= 16 for n in requested)):
        raise ValueError('invalid requested groups')
    result = {'schema': 'dkit.document-auth.v1', 'verified_at': when,
              'structure': outcome('unavailable', 'missing_sod'),
              'hashes': outcome('unverifiable', 'missing_sod'),
              'signature': outcome('unverifiable', 'missing_sod'),
              'trust': outcome('unverifiable', 'no_trust_store' if trust_store is None else 'signature_not_verified',
                               policy='explicit_roots_at_verification_time', revocation='not_checked'),
              **{name: dict((proofs or {}).get(name, outcome('not_performed'))) for name in PROOFS}}
    roots = None
    if trust_store is not None:
        try:
            roots = read_file(trust_store, 4 * MAX_SOD)
            result['trust'].update(origin='explicit_pem_bundle', sha256=hashlib.sha256(roots).hexdigest())
        except (OSError, ValueError):
            result['trust']['reason'] = 'trust_store_unreadable'
    if 0 not in files:
        return result
    try:
        cms, name, hashes = decode(files[0])
    except ValueError:
        result['structure'] = outcome('invalid', 'malformed_sod')
        result['hashes'] = outcome('unverifiable', 'malformed_sod')
        result['signature'] = outcome('unverifiable', 'malformed_sod')
        return result
    result['structure'] = outcome('valid')
    scope = sorted(set(hashes) | (set(files) - {0}) if requested is None else set(requested))
    matched, mismatched, missing, unreferenced = [], [], [], []
    for number in scope:
        if number not in files:
            missing.append(number)
        elif number not in hashes or name is None:
            unreferenced.append(number)
        else:
            (matched if hashlib.new(name, files[number]).digest() == hashes[number] else mismatched).append(number)
    result['hashes'] = outcome('mismatch' if mismatched else 'unverifiable' if missing or unreferenced or not scope else 'match',
                               algorithm=name, requested=scope, matched=matched, mismatched=mismatched,
                               missing=missing, unreferenced=unreferenced)
    if name is None:
        result['hashes']['reason'] = 'unsupported_hash_algorithm'
    check_signature(result, cms, roots, when, deadline)
    if card_security is not None:
        result['card_security'] = card_security_result(card_security, roots, when, deadline)
    for proof in (result[name] for name in PROOFS):
        number = {'dg14': 14, 'dg15': 15}.get(proof.get('key_source'))
        if number:
            fits = number in files and number in hashes and name and hashlib.new(name, files[number]).digest() == hashes[number]
            proof['key_hash'] = 'match' if fits else 'mismatch' if number in hashes and name else 'unverifiable'
    return result


def card_security_result(cms, roots, when, deadline):
    result = {'structure': outcome('valid'), 'signature': outcome('unverifiable', 'malformed_card_security'),
              'trust': outcome('unverifiable', 'no_trust_store' if roots is None else 'signature_not_verified')}
    try:
        signed_content(cms, CARD_OBJECT)
    except ValueError:
        result['structure'] = outcome('invalid', 'malformed_card_security')
        return result
    check_signature(result, cms, roots, when, deadline)
    return result


def check_signature(result, cms, roots, when, deadline):
    """Fill in signature and trust of CMS SignedData; roots are PEM certificates or None."""
    binary = shutil.which('openssl')
    if not binary:
        result['signature'] = outcome('unverifiable', 'openssl_unavailable')
        return
    def timeout():
        seconds = 10 if deadline is None else min(10, deadline - time.monotonic())
        if seconds <= 0:
            raise subprocess.TimeoutExpired(binary, 0)
        return seconds
    try:
        version = subprocess.run([binary, 'version'], capture_output=True, timeout=timeout(), check=False)
        text = version.stdout.decode('ascii', 'replace').strip()
        if version.returncode or not re.match(r'^OpenSSL 3\.', text):
            result['signature'] = outcome('unverifiable', 'openssl_3_required')
            return
        result['backend'] = text[:160]
        parsed = subprocess.run([binary, 'cms', '-cmsout', '-noout', '-inform', 'DER'], input=cms,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=timeout(), check=False)
        if parsed.returncode:
            result['structure'] = outcome('invalid', 'cms_structure_rejected')
            result['signature'] = outcome('unverifiable', 'cms_structure_rejected')
            return
        base = [binary, 'cms', '-verify', '-binary', '-inform', 'DER', '-out', os.devnull]
        signature = subprocess.run([*base, '-noverify'], input=cms, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                   env={**os.environ, 'LC_ALL': 'C'}, timeout=timeout(), check=False)
        if signature.returncode:
            if b'signer certificate not found' in signature.stderr.lower():
                result['signature'] = outcome('unverifiable', 'signer_certificate_missing')
            elif b'unsupported' in signature.stderr.lower():
                result['signature'] = outcome('unverifiable', 'signature_algorithm_unavailable')
            else:
                result['signature'] = outcome('invalid', 'cms_signature_rejected')
            return
        result['signature'] = outcome('valid')
        if roots is not None:
            with tempfile.TemporaryDirectory(prefix='dkit-document-') as folder:
                path = pathlib.Path(folder) / 'roots.pem'
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(roots)
                trust = subprocess.run([*base, '-CAfile', str(path), '-no-CAfile', '-no-CApath', '-no-CAstore', '-purpose', 'any',
                                        '-attime', str(when), '-verify_depth', '8'], input=cms,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=timeout(), check=False)
            result['trust'].update(status='trusted' if trust.returncode == 0 else 'unverifiable')
            if trust.returncode == 0:
                result['trust'].pop('reason', None)
            else:
                result['trust']['reason'] = 'chain_not_valid_at_verification_time'
    except subprocess.TimeoutExpired:
        if result['signature']['status'] != 'valid':
            result['signature'] = outcome('unverifiable', 'openssl_timeout')
        result['trust'].update(status='unverifiable', reason='openssl_timeout')
    except OSError:
        if result['signature']['status'] != 'valid':
            result['signature'] = outcome('unverifiable', 'openssl_unavailable')
        result['trust'].update(status='unverifiable', reason='openssl_unavailable')


def capture_files(path):
    record = capture.load(path)
    if record['application']['kind'] != 'document':
        raise ValueError('capture is not a document')
    requested = []
    for identifier in record['requested']:
        if identifier == 'sod':
            continue
        if not re.fullmatch(r'dg([1-9]|1[0-6])', identifier):
            raise ValueError('invalid document capture scope')
        requested.append(int(identifier[2:]))
    objects = {obj['id']: obj for obj in record['objects']}
    files, seen = {}, set()
    for artifact in record['artifacts']:
        match = re.fullmatch(r'document_(sod|dg([1-9]|1[0-6]))', artifact['role'])
        if not match:
            continue
        identifier = match[1]
        if identifier in seen or identifier not in objects:
            raise ValueError('inconsistent document capture artifacts')
        seen.add(identifier)
        number = int(match[2]) if match[2] else 0
        data = read_file(pathlib.Path(path).parent / artifact['path'], MAX_GROUP if number else MAX_SOD)
        if len(data) != artifact['byte_length'] or hashlib.sha256(data).hexdigest() != artifact['sha256']:
            raise ValueError('document artifact changed during verification')
        obj = objects[identifier]
        if not isinstance(obj['value'], dict) or type(obj['value'].get('bytes_observed')) is not int or obj['value']['bytes_observed'] != len(data):
            raise ValueError('document object length does not match artifact')
        if obj['coverage'] == 'complete' and obj['origin'] == 'read':
            files[number] = data
    return files, requested


def verify_folder(folder, **options):
    folder = pathlib.Path(folder)
    if folder.is_symlink():
        raise ValueError('document capture must not be a link')
    manifest = folder / 'capture.json' if folder.is_dir() else folder
    if manifest.is_file() or manifest.is_symlink():
        files, requested = capture_files(manifest)
        return verify(files, requested=requested, **options)
    if not folder.is_dir():
        raise ValueError('document capture must be a directory or capture manifest')
    files = {}
    for number in range(17):
        path = folder / ('DG%d.bin' % number if number else 'SOD.bin')
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        files[number] = read_file(path, MAX_GROUP if number else MAX_SOD)
    return verify(files, **options)


def explain(result):
    lines = ['Passive Authentication:', '  SOD structure: ' + result['structure']['status'],
             '  Data group hashes: ' + result['hashes']['status'], '  SOD signature: ' + result['signature']['status'],
             '  Document signer trust: ' + result['trust']['status']]
    for key in ('structure', 'hashes', 'signature', 'trust'):
        if result[key].get('reason'):
            lines.append('  %s: %s' % (key, result[key]['reason']))
    for name in PROOFS:
        proof = result[name]
        more = ', '.join(str(proof[key]) for key in ('method', 'reason') if proof.get(key))
        lines.append('%s: %s%s' % (name.replace('_', ' ').title(), proof['status'].replace('_', ' '), ' (%s)' % more if more else ''))
    lines.append({None: 'This does not prove presence of the original chip.',
                  False: 'The chip has the private key of its files, but it is not confirmed who issued this key.',
                  True: 'The chip is the one that the issuer made: it has the private key of a file that the issuer signed.'}[original(result)])
    lines.append('Revocation was not checked.')
    return lines


def original(result):
    """None without a proof of the chip, else whether a trusted issuer signed its key."""
    proven = [result[name] for name in PROOFS if result[name]['status'] == 'valid']
    if not proven:
        return None
    def signed(proof):
        by = result.get('card_security') if proof.get('key_source') == 'card_security' else result if proof.get('key_hash') == 'match' else None
        return bool(by) and by['signature']['status'] == 'valid' and by['trust']['status'] == 'trusted'
    return any(map(signed, proven))
