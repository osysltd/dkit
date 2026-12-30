"""Read-only Plus inventory and bounded supplied-key reads via the pinned client."""
import dataclasses
import json
import os
import pathlib
import re
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import time
from lib.cards import capture

REVISION = 'ddb90fe0ec55'
LAYOUTS = {'1k': 64, '2k': 128, '4k': 256}
MAX_OUTPUT = 128 * 1024
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
ROW = re.compile(r'^\s*(?:\[[^]]+\]\s*)?(\d+)\s*\|\s*((?:[0-9a-fA-F]{2}\s+){15}[0-9a-fA-F]{2})\s*\|')


class BackendError(RuntimeError):
    pass

def version_family(data):
    """NXP AN10833: product-type low nibble, never ISO-DEP alone."""
    if not isinstance(data, bytes) or len(data) < 7 or data[0] != 4:
        return None
    return {1: 'desfire', 2: 'mifare_plus'}.get(data[1] & 15)


@dataclasses.dataclass
class Credential:
    kind: str
    key: str = dataclasses.field(repr=False)


def sector(block):
    if type(block) is not int or not 0 <= block < 256:
        raise ValueError('invalid Plus block')
    return block // 4 if block < 128 else 32 + (block - 128) // 16


def blocks(text, layout):
    if layout not in LAYOUTS or not isinstance(text, str) or not text:
        raise ValueError('explicit layout and block range required')
    result = []
    for part in text.split(','):
        if not re.fullmatch(r'\d+(?:-\d+)?', part):
            raise ValueError('invalid block range')
        ends = list(map(int, part.split('-')))
        first, last = ends[0], ends[-1]
        if not 0 <= first <= last < LAYOUTS[layout]:
            raise ValueError('block range exceeds the declared layout')
        result.extend(range(first, last + 1))
    if len(result) != len(set(result)):
        raise ValueError('duplicate requested blocks')
    return sorted(result)


def load_credentials(path, layout):
    if layout not in LAYOUTS:
        raise ValueError('invalid Plus layout')
    with capture.private_file(path) as file:
        info = os.fstat(file.fileno())
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError('credential file must belong to this user and allow no group/other access')
        raw = file.read(65537)
    if len(raw) > 65536:
        raise ValueError('credential file exceeds size limit')
    try:
        value = json.loads(raw, object_pairs_hook=capture.pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError('invalid credential file') from None
    if not isinstance(value, dict) or set(value) != {'format', 'version', 'sectors'} or value['format'] != 'dkit-plus-keys' or type(value['version']) is not int or value['version'] != 1 or not isinstance(value['sectors'], dict):
        raise ValueError('invalid credential file format')
    out = {}
    for number, item in value['sectors'].items():
        if not re.fullmatch(r'0|[1-9][0-9]?', number) or int(number) > sector(LAYOUTS[layout] - 1):
            raise ValueError('credential sector exceeds the declared layout')
        if not isinstance(item, dict) or set(item) != {'type', 'key'} or item['type'] not in ('A', 'B') or not isinstance(item['key'], str) or not re.fullmatch('[0-9a-fA-F]{32}', item['key']):
            raise ValueError('each sector needs one explicit A/B credential of 16 bytes')
        out[int(number)] = Credential(item['type'], item['key'].lower())
    return out


def parse_reply(code, output, expected):
    text = ANSI.sub('', output)
    found, diagnostics = {}, []
    for line in text.splitlines():
        match = ROW.match(line)
        if match:
            number = int(match[1])
            if number in found or number not in expected:
                return {}, 'ambiguous_output'
            found[number] = bytes.fromhex(match[2])
        elif re.match(r'^\s*(?:\[[^]]+\]\s*)?\d+\s*\|', line):
            return {}, 'malformed_output'
        else:
            diagnostics.append(line)
    low = '\n'.join(diagnostics).lower()
    if 'mac' in low and ('not equal' in low or 'mismatch' in low):
        return {}, 'integrity_rejected'
    if 'authentication error' in low or 'authentication failed' in low:
        return {}, 'authentication_refused'
    if any(word in low for word in ('timeout', 'not responding', 'no card', 'disconnected', 'connection failed')):
        return {}, 'transport_failed'
    if code or any(word in low for word in ('error', '[!]', '[-]', 'warning:', 'failed', 'mismatch')):
        return {}, 'backend_rejected'
    return (found, None) if set(found) == set(expected) else ({}, 'incomplete_output')


def parse_version(code, output):
    """Accept only the patched client's complete, unambiguous version marker."""
    text = ANSI.sub('', output)
    markers = []
    for line in text.splitlines():
        if 'DKIT_MFP_VERSION' in line:
            match = re.fullmatch(r'\s*(?:\[[+=>]\]\s*)?DKIT_MFP_VERSION ([0-9a-fA-F]{56})\s*', line)
            if not match:
                return None, 'malformed_output'
            markers.append(bytes.fromhex(match[1]))
    if len(markers) > 1:
        return None, 'ambiguous_output'
    if code or any(word in text.lower() for word in ('error', '[!]', '[-]', 'warning:', 'failed', 'mismatch')):
        return None, 'backend_rejected'
    return (markers[0], None) if markers else (None, 'version_unavailable')


def version_observations(raw):
    """Decode reported NXP version fields; no originality or SL claim follows."""
    hardware, software = raw[:7], raw[7:14]
    family = version_family(hardware)
    if family != version_family(software):
        family = None
    generation = None
    if family == 'mifare_plus' and hardware[1] == 2:
        generation = {(0x11, 0): 'ev1', (0x22, 0): 'ev2'}.get(tuple(hardware[3:5]))
    size, bounds, reason = None, None, 'unsupported_storage_code'
    exponent = hardware[5] >> 1
    if hardware[5] != software[5]:
        reason = 'inconsistent_storage_codes'
    elif family == 'mifare_plus' and 10 <= exponent <= 16:
        lower = 1 << exponent
        if hardware[5] & 1:
            bounds = [lower, lower * 2]
            reason = 'reported_capacity_range'
        else:
            size, reason = lower, None
    return {'family': family, 'family_origin': 'reported_version',
            'reported_generation': generation, 'capacity_bytes': size,
            'capacity_range_bytes': bounds, 'capacity_reason': reason,
            'hardware': {'vendor': hardware[0], 'product': hardware[1], 'subtype': hardware[2],
                         'major': hardware[3], 'minor': hardware[4], 'storage_code': hardware[5], 'protocol': hardware[6]},
            'software': {'vendor': software[0], 'product': software[1], 'subtype': software[2],
                         'major': software[3], 'minor': software[4], 'storage_code': software[5], 'protocol': software[6]},
            'card_security_level': None, 'security_level_reason': 'not_established_by_get_version',
            'get_version': 'observed', 'evidence': 'pinned_client_read_only_get_version',
            'emulation': 'not_implemented'}


class Client:
    def __init__(self, binary, port):
        self.binary, self.port = os.path.abspath(binary), port
        self.cleanup_failed = False
        self._unreaped_process = None

    def invoke(self, arguments, payload, seconds):
        """Keep echoed secrets in bounded memory; no command/history/log file."""
        if self.cleanup_failed:
            raise BackendError('cleanup_failed')
        with tempfile.TemporaryDirectory(prefix='dkit-plus-') as folder:
            process = subprocess.Popen([self.binary, '--incognito', *arguments], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=folder,
                                       env={**os.environ, 'LC_ALL': 'C'}, start_new_session=True)
            selector, output = selectors.DefaultSelector(), bytearray()
            try:
                process.stdin.write(payload)
                process.stdin.close()
                selector.register(process.stdout, selectors.EVENT_READ)
                deadline = time.monotonic() + seconds
                while selector.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise BackendError('backend_timeout')
                    for key, _ in selector.select(min(remaining, 0.2)):
                        data = os.read(key.fileobj.fileno(), 8192)
                        if not data:
                            selector.unregister(key.fileobj)
                            continue
                        output.extend(data)
                        if len(output) > MAX_OUTPUT:
                            raise BackendError('backend_output_limit')
                code = process.wait(timeout=max(0.01, deadline - time.monotonic()))
                if list(pathlib.Path(folder).iterdir()):
                    raise BackendError('backend_created_file')
                return code, output.decode('utf-8', 'replace')
            except subprocess.TimeoutExpired:
                raise BackendError('backend_timeout') from None
            finally:
                primary, cleanup_error = sys.exc_info()[1], None
                for resource in (selector, process.stdout, process.stdin):
                    try:
                        resource.close()
                    except Exception as error:
                        cleanup_error = error
                try:
                    if process.poll() is None:
                        try:
                            os.killpg(process.pid, signal.SIGTERM)
                        except ProcessLookupError:
                            pass
                        try:
                            process.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            try:
                                os.killpg(process.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                            process.wait(timeout=1)
                except (OSError, subprocess.TimeoutExpired, KeyboardInterrupt) as error:
                    cleanup_error = error
                if cleanup_error is not None:
                    self.cleanup_failed = True
                    self._unreaped_process = process if process.poll() is None else None
                    if primary is not None:
                        primary.cleanup_failed = True
                    else:
                        error = cleanup_error if isinstance(cleanup_error, KeyboardInterrupt) else BackendError('cleanup_failed')
                        error.cleanup_failed = True
                        raise error from None

    def version(self, timeout=5):
        code, output = self.invoke(['--version'], b'', timeout)
        if code or not re.search(r'\b' + REVISION + r'\b', output):
            raise BackendError('unsupported_client_revision')
        return REVISION

    def inventory(self, timeout):
        return self.invoke(['--port', self.port, '--debug', '0'],
                           b'hf mfp info --read-only\nexit\n', timeout)

    def command(self, block, count, credential, timeout):
        if type(count) is not int or not 1 <= count <= 3 or sector(block) != sector(block + count - 1) or not isinstance(credential, Credential) or credential.kind not in ('A', 'B') or not re.fullmatch('[0-9a-f]{32}', credential.key):
            raise ValueError('invalid bounded Plus read command')
        # No admin key number, write, personalization, default key, or MAC bypass option.
        command = 'hf mfp rdbl --blk %d --count %d --key %s%s\n' % (
            block, count, credential.key, ' --keyb' if credential.kind == 'B' else '')
        command += 'hf 14a reader --drop\nexit\n'
        return self.invoke(['--port', self.port, '--debug', '0'], command.encode('ascii'), timeout)

    def drop(self):
        code, output = self.invoke(['--port', self.port, '--debug', '0'], b'hf 14a reader --drop\nexit\n', 5)
        if code or any(word in output.lower() for word in ('error', 'timeout', '[!]')):
            raise BackendError('cleanup_failed')


def inspect(client, seconds=30):
    """Acquire public GetVersion once, without keys, personalization or retries."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 < seconds <= 3600:
        raise ValueError('invalid inventory time limit')
    deadline = time.monotonic() + seconds
    left = deadline - time.monotonic()
    if left <= 0:
        raise BackendError('backend_timeout')
    version = client.version(min(5, left))
    raw, reason, errors, started = None, None, [], False
    try:
        left = deadline - time.monotonic()
        if left <= 0:
            reason = 'read_time_limit'
        else:
            started = True
            code, output = client.inventory(left)
            raw, reason = parse_version(code, output)
    except BackendError as error:
        reason = str(error) if str(error) in ('backend_timeout', 'backend_output_limit', 'backend_created_file',
                                             'cleanup_failed') else 'backend_unavailable'
    except OSError:
        reason = 'backend_unavailable'
    except KeyboardInterrupt:
        reason = 'interrupted'
    finally:
        primary = sys.exc_info()[1]
        if started:
            try:
                client.drop()
            except (BackendError, OSError, KeyboardInterrupt):
                errors.append({'scope': 'cleanup', 'reason': 'cleanup_failed'})
                if primary is not None:
                    primary.cleanup_failed = True
    observations = {'family': None, 'family_origin': 'unknown', 'card_security_level': None,
                    'security_level_reason': 'not_established_by_get_version',
                    'get_version': 'unavailable', 'emulation': 'not_implemented'}
    if raw is not None:
        observations = version_observations(raw)
        if observations['family'] != 'mifare_plus':
            errors.append({'scope': 'inventory', 'reason': 'unexpected_family'})
        obj = capture.item('version', data=raw, kind='metadata', scope='public_version', stability='stable')
    else:
        obj = capture.item('version', coverage='unavailable', origin='unread', reason=reason,
                           kind='metadata', scope='public_version')
    read = ['version'] if raw is not None else []
    record = capture.make('proxmark', 'mifare_plus_inventory', ['version'], [obj], discovered=read,
                          read=read, version=version, technology='iso14443_a', errors=errors)
    record['application']['parameters'] = {'operation': 'read_only_get_version'}
    record['radio']['observations'] = observations
    return capture.check(record)


def read(client, layout, requested, credentials, seconds=180):
    if layout not in LAYOUTS or not isinstance(requested, list) or not requested or len(requested) != len(set(requested)) or any(type(n) is not int or not 0 <= n < LAYOUTS[layout] for n in requested):
        raise ValueError('invalid explicit Plus read scope')
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 < seconds <= 3600:
        raise ValueError('invalid read time limit')
    requested = sorted(requested)
    sectors = sorted({sector(n) for n in requested})
    if any(n not in credentials or not isinstance(credentials[n], Credential) or credentials[n].kind not in ('A', 'B') or not re.fullmatch('[0-9a-f]{32}', credentials[n].key) for n in sectors):
        raise ValueError('every requested sector needs an explicit credential')
    deadline = time.monotonic() + seconds
    left = deadline - time.monotonic()
    if left <= 0:
        raise BackendError('backend_timeout')
    version = client.version(min(5, left))
    pending, results, denied, stopped, errors, started = list(requested), {}, {}, None, [], False
    try:
        while pending:
            first = pending.pop(0)
            group = [first]
            while pending and len(group) < 3 and pending[0] == group[-1] + 1 and sector(pending[0]) == sector(first):
                group.append(pending.pop(0))
            reason = stopped or denied.get(sector(first))
            values = {}
            if not reason:
                left = deadline - time.monotonic()
                if left <= 0:
                    stopped = reason = 'read_time_limit'
                else:
                    try:
                        started = True
                        code, output = client.command(first, len(group), credentials[sector(first)], min(15, left))
                        values, reason = parse_reply(code, output, group)
                    except BackendError as e:
                        stopped = reason = str(e)
                    except OSError:
                        stopped = reason = 'backend_unavailable'
                    except KeyboardInterrupt:
                        stopped = reason = 'interrupted'
                    if reason == 'transport_failed':
                        stopped = reason
                    if reason:
                        denied[sector(first)] = reason
            for number in group:
                results[number] = (values.get(number), reason)
    finally:
        primary = sys.exc_info()[1]
        if started:
            try:
                client.drop()
            except (BackendError, OSError, KeyboardInterrupt):
                errors.append({'scope': 'cleanup', 'reason': 'cleanup_failed'})
                if primary is not None:
                    primary.cleanup_failed = True
    objects, verified = [], []
    for number in requested:
        value, reason = results[number]
        identifier = 'block.%04d' % number
        if value is not None:
            verified.append(identifier)
            objects.append(capture.item(identifier, data=value, scope='sector.%d' % sector(number), kind='block', stability='stable'))
        else:
            objects.append(capture.item(identifier, coverage='unavailable', origin='unread', reason=reason,
                                        scope='sector.%d' % sector(number), kind='block'))
    ids = ['block.%04d' % n for n in requested]
    record = capture.make('proxmark', 'mifare_plus_sl3', ids, objects, discovered=ids, read=verified,
                          version=version, technology='iso14443_a', errors=errors)
    record['application']['parameters'] = {'layout': layout, 'layout_origin': 'user_declared',
                                           'family_origin': 'user_declared', 'credential_source': 'explicit_file',
                                           'key_types': {str(n): credentials[n].kind for n in sectors}}
    record['radio']['observations'] = {'family': 'mifare_plus', 'family_origin': 'user_declared',
                                       'card_security_level': None, 'version': None,
                                       'verified_sl3_sectors': sorted({sector(n) for n, (value, _) in results.items() if value is not None}),
                                       'evidence': 'pinned_client_encrypted_read_mac_checked',
                                       'emulation': 'not_implemented', 'get_version': 'not_performed'}
    return capture.check(record)
