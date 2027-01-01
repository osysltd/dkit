"""Synthetic over-the-air Doctor checks using the existing Cards transports."""

import contextlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

from lib.cards import apdu, capture, carddump, chameleon_import, chameleon_transport, ndef, nfc_lifecycle, nfcd_transport, plus, type4, type4_reader


FIXTURES = ('text', 'url', 'vcard', 'combined', 'long')
VCARD = b'BEGIN:VCARD\r\nVERSION:3.0\r\nFN:DKIT Test Fixture\r\nEND:VCARD\r\n'


def fixture(name):
    text = ndef.text('DKIT NFC test')
    url = ndef.link('https://example.org/dkit-nfc')
    vcard = type4.vcard(VCARD)
    records = {'text': [text], 'url': [url], 'vcard': [vcard],
               'combined': [text, url, vcard], 'long': [ndef.text('DKIT ' * 128)]}
    return type4.message(records[name])


def identify_hf(binary, port):
    client = plus.Client(binary, port)
    try:
        _, output = client.invoke(['--port', port, '-c', 'hf search'], b'', 22)
        families = hf_families(output)
        if families == ['ISO 14443-A tag']:
            _, version = client.invoke(['--port', port, '-c', 'hf 14a raw -3sc 60'], b'', 8)
            if model := nxp_type2_model(version):
                return [model + ' (ISO 14443-A, NFC Type 2)']
        return families
    finally:
        client.drop()


def hf_families(output):
    output = re.sub(r'\x1b\[[0-9;]*m', '', output)
    return list(dict.fromkeys(re.findall(r'Valid ([a-z0-9 ./-]{1,60}) found', output, re.I)))


def nxp_type2_model(output):
    output = re.sub(r'\x1b\[[0-9;]*m', '', output)
    versions = re.findall(r'\b00[ \t]+04[ \t]+(03|04)[ \t]+[0-9a-f]{2}[ \t]+[0-9a-f]{2}'
                          r'[ \t]+[0-9a-f]{2}[ \t]+([0-9a-f]{2})[ \t]+03\b', output, re.I)
    models = {carddump.VERSIONS[(int(kind, 16), int(size, 16))][0] for kind, size in versions
              if (int(kind, 16), int(size, 16)) in carddump.VERSIONS}
    return next(iter(models)) if len(models) == 1 else None


def card_command(tools, *arguments):
    return [sys.executable, '-u', str(tools / 'apps/cards/cards.py'), *arguments]


def capture_matches(path, expected):
    data = capture.load(path)
    for item in data['objects']:
        if item['id'] == 'ndef' and item['coverage'] == 'complete':
            return b''.join(bytes.fromhex(part['data']) for part in item['ranges']) == expected
    return False


def comparison(result, folder, expected):
    try:
        report = json.loads(result.stdout)
    except ValueError:
        raise RuntimeError('Cards did not return a structured read result') from None
    if report.get('cleanup') == 'failed' or report.get('reason') == 'cleanup_failed':
        raise RuntimeError('Cards reader cleanup failed; run dkit cards recover for that backend')
    if result.returncode or report.get('status') != 'completed':
        return report.get('reason') or 'read_failed'
    path = Path(report['capture']).resolve(strict=True)
    if not path.is_relative_to(Path(folder).resolve()):
        raise RuntimeError('Cards capture escaped the private test directory')
    return None if capture_matches(path, expected) else 'ndef_mismatch'


def read_external_fixture(tools, backend, port, name, seconds):
    expected = fixture(name)
    arguments = ['read', '--backend', backend, '--profile', 'type4', '--seconds', str(seconds), '--json']
    if port:
        arguments += ['--port', port]
    with tempfile.TemporaryDirectory(prefix='dkit-nfc-') as scratch:
        # The phone must use the ordinary lease root for interrupted recovery.
        folder = str(Path.home() / 'dkit-data') if backend == 'nfcd' else scratch
        result = subprocess.run(card_command(tools, *arguments), env={**os.environ, 'OUT': folder},
                                capture_output=True, text=True, timeout=seconds + 12, check=False)
        problem = comparison(result, folder, expected)
    if problem:
        print(f'FAIL {problem}')
        return 1
    print(f'PASS Exact {len(expected)} NDEF bytes')
    return 0


def type2_fixture_prefix(raw, name):
    """Accept an exact synthetic NDEF fixture in an explicitly named slot."""
    data = ndef.field(fixture(name))
    if len(raw) < 16 or raw[12] != 0xE1 or len(data) > raw[14] * 8 or raw[16:16 + len(data)] != data:
        raise ValueError('Selected slot does not contain the exact synthetic Type 2 fixture')
    if raw[0] ^ raw[1] ^ raw[2] ^ raw[3] != 0x88 or raw[4] ^ raw[5] ^ raw[6] ^ raw[7] ^ raw[8]:
        raise ValueError('Type 2 fixture UID check bytes are invalid')
    return raw[:16 + ((len(data) + 3) // 4) * 4]


def ntag215_fixture(name):
    data = ndef.field(fixture(name))
    if len(data) > 496:
        raise ValueError('Synthetic NDEF does not fit an NTAG215')
    raw = bytearray(540)
    raw[:16] = bytes.fromhex('04 01 02 8F 03 04 05 06 04 48 00 00 E1 10 3E 00')
    raw[16:16 + len(data)] = data
    raw[527] = 0xff  # AUTH0: public synthetic pages do not require a password.
    raw[532:536] = b'\xff' * 4
    chameleon_import.validate(raw, 'NTAG215')
    return bytes(raw)


def prepare_tag(tools, port, slot, name):
    folder = str(Path.home() / 'dkit-data')
    with chameleon_transport.open_device(tools / 'apps/cards/chameleon.py', port, folder,
                                         limits=apdu.Limits(seconds=20)) as (_, device):
        device.write(slot, 'NTAG215', ntag215_fixture(name))
    print(f'PASS Saved and verified synthetic NTAG215 in slot {slot}; previous active slot restored')
    return 0


@contextlib.contextmanager
def phone_reader(folder):
    nfc = nfcd_transport
    if nfc.GLib is None:
        raise RuntimeError('Built-in NFC testing needs python3-gi')
    lease = nfc_lifecycle.Lease(nfc.power, nfc.power, nfc.identity, folder)
    with nfc_lifecycle.ScreenInhibitor(nfc.Gio, nfc.GLib) as screen, lease:
        lease.screen = screen
        cookie = nfc.call('/', 'Daemon', 'RequestMode', nfc.GLib.Variant('(uu)', (2, 5)))[0]
        lease.defer(lambda: nfc.call('/', 'Daemon', 'ReleaseMode', nfc.GLib.Variant('(u)', (cookie,))))
        yield nfc


def read_phone_type2(expected, folder, seconds):
    with phone_reader(folder) as nfc:
        end = time.monotonic() + seconds
        uid = expected[:3] + expected[4:8]
        while time.monotonic() < end:
            for path in nfc.call('/nfc0', 'Adapter', 'GetAll')[6]:
                try:
                    serial = bytes(nfc.call(path, 'TagType2', 'GetSerial')[0])
                    if serial != uid:
                        continue
                    for at in range(0, len(expected), 16):
                        value = bytes(nfc.call(path, 'TagType2', 'Read', nfc.GLib.Variant('(uu)', (0, at // 4)))[0])
                        part = expected[at:at + 16]
                        if value[:len(part)] != part:
                            return 'page_mismatch'
                    return None
                except nfc.DBusError:
                    pass
            time.sleep(0.1)
    return 'type2_fixture_not_detected'


def compare_type2_pages(code, output, expected):
    output = re.sub(r'\x1b\[[0-9;]*m', '', output)
    matches = re.findall(r'(\d+)/0x[0-9a-fA-F]+\s*\|\s*((?:[0-9a-fA-F]{2}\s+){4})\|', output)
    if code or [int(number) for number, _ in matches] != list(range(len(expected) // 4)):
        return 'missing_type2_pages'
    return None if b''.join(bytes.fromhex(value) for _, value in matches) == expected else 'page_mismatch'


def read_proxmark_type2(binary, port, expected, seconds):
    client = plus.Client(binary, port)
    requests = [f'hf mfu rdbl -b {page}' for page in range(len(expected) // 4)]
    try:
        output = client.invoke(['--port', port, '-c', '; '.join(requests)], b'', seconds)
    finally:
        client.drop()
    return compare_type2_pages(*output, expected)


def chameleon_type2_test(tools, ports, slot, name, seconds, binary):
    folder = str(Path.home() / 'dkit-data')
    path = tools / 'apps/cards/chameleon.py'
    with chameleon_transport.open_device(path, ports['chameleon'][0][0], folder,
                                         limits=apdu.Limits(seconds=seconds + 12)) as (_, device):
        first = device.active()
        try:
            snapshot, raw = device.snapshot(slot)
            if snapshot['config'] != 'NTAG215' and not snapshot['config'].startswith('MF_ULTRALIGHT'):
                raise ValueError('Selected slot is not an NTAG215 or Ultralight Type 2 fixture')
            expected = type2_fixture_prefix(raw, name)
            if 'proxmark' in ports:
                problem = read_proxmark_type2(binary, ports['proxmark'][0][0], expected, seconds)
            else:
                problem = read_phone_type2(expected, folder, seconds)
        finally:
            if not device.restore([f'SETTING={first}']) or device.active() != first:
                raise RuntimeError('Original Chameleon active slot could not be restored')
    if problem:
        print(f'FAIL {problem}')
        return 1
    print(f'PASS Exact {len(expected)} Type 2 bytes; original Chameleon slot restored')
    return 0


@contextlib.contextmanager
def proxmark_command(binary, port, folder, arguments, *, ready):
    with tempfile.TemporaryFile(dir=folder) as output:
        child = subprocess.Popen([binary, '--incognito', '--port', port, '-c', arguments],
                                 stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 cwd=folder, start_new_session=True)
        try:
            end = time.monotonic() + 8
            while time.monotonic() < end:
                data = os.pread(output.fileno(), 16384, 0)
                if child.poll() is not None:
                    raise RuntimeError('Proxmark client exited before readiness')
                if ready in data:
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError('Proxmark readiness did not appear')
            yield
        finally:
            if child.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    child.terminate()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            stop_proxmark(plus.Client(binary, port), port)


def stop_proxmark(client, port):
    code, reply = client.invoke(['--port', port, '-c', 'hw break; hw version'], b'', 8)
    if code or not re.search(r'Firmware\.+', reply):
        raise RuntimeError('Could not confirm Proxmark stopped its RF operation')


def read_phone_apdu(command, folder, seconds):
    with phone_reader(folder) as nfc:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for path in nfc.call('/nfc0', 'Adapter', 'GetAll')[6]:
                try:
                    if 'org.sailfishos.nfc.IsoDep' in nfc.call(path, 'Tag', 'GetInterfaces')[0]:
                        return nfc.sender(path, logical=False)(command)
                except nfc.DBusError:
                    pass
            time.sleep(0.1)
    return b''


def proxmark_iso_dep_test(tools, ports, seconds, binary, threshold):
    # Private synthetic AID and public bytes. No external card or credential.
    aid = bytes.fromhex('F0444B49540001')
    expected = b'DKIT-ISO-DEP\x90\x00'
    command = apdu.encode(0, 0xA4, 4, 0, aid)
    args = (f'hf 14a simaid -t 4 --uid 04010203040506 --aid {aid.hex()} '
            f'--selectaid_response {expected.hex()}')
    folder = str(Path.home() / 'dkit-data')
    with tempfile.TemporaryDirectory(prefix='dkit-nfc-') as scratch:
        with proxmark_command(binary, ports['proxmark'][0][0], scratch, args, ready=b'to abort simulation'):
            if 'chameleon' in ports:
                limits = apdu.Limits(seconds=seconds)
                with chameleon_transport.open_reader(tools / 'apps/cards/chameleon.py',
                                                     ports['chameleon'][0][0], folder,
                                                     limits=limits, threshold=threshold) as card:
                    reply = card.apdu(command)
            else:
                reply = read_phone_apdu(command, folder, seconds)
    if reply != expected:
        print('FAIL Synthetic ISO-DEP reply did not match')
        return 1
    print(f'PASS Exact {len(expected)} ISO-DEP reply bytes from Proxmark; simulation stopped')
    return 0


@contextlib.contextmanager
def phone_emulator(tools, fixture_file, folder, seconds, *, writable=False):
    # Keep the ordinary NFC lease identity so recovery can use the normal Cards command.
    env = {**os.environ, 'OUT': str(Path.home() / 'dkit-data')}
    arguments = card_command(tools, 'emulate', '--backend', 'nfcd', '--ndef', str(fixture_file),
                             '--duration', str(seconds))
    if writable:
        arguments.append('--writable')
    with tempfile.TemporaryFile(dir=folder) as output:
        child = subprocess.Popen(arguments, env=env, stdout=output, stderr=subprocess.STDOUT,
                                 start_new_session=True)
        try:
            end = time.monotonic() + 15
            while time.monotonic() < end:
                # pread does not move the shared file offset used by the child.
                log = os.pread(output.fileno(), 16384, 0)
                if child.poll() is not None:
                    raise RuntimeError('Phone Type 4 emulation failed to start: ' + log.decode(errors='replace').strip())
                if b'Type 4 NFC-A application registered' in log:
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError('Phone Type 4 emulation did not become ready')
            yield
        finally:
            if child.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    child.send_signal(signal.SIGTERM)
            try:
                status = child.wait(timeout=12)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                raise RuntimeError('Phone emulator did not stop cleanly; run dkit cards recover --backend nfcd') from None
            output.seek(0)
            log = output.read(16384)
            if status not in (0, 130) or b'"cleanup": "failed"' in log:
                if sys.exc_info()[0] is None or b'"cleanup": "failed"' in log:
                    raise RuntimeError('Phone emulator cleanup could not be verified; run dkit cards recover --backend nfcd')


def proxmark_read(binary, port, expected, seconds):
    client = plus.Client(binary, port)
    # The pinned client's native Type 4 command parses the card's CC and reads
    # the complete NLEN and payload. Give its CLI an unambiguous private path.
    with tempfile.TemporaryDirectory(prefix='dkit-nfc-pm3-', dir='/tmp') as folder:
        stem = Path(folder) / 'fixture'
        try:
            code, output = client.invoke(['--port', port, '-c', f'hf 14a ndefread -f {stem}'], b'', seconds)
        finally:
            try:
                client.drop()
            except Exception as error:
                raise RuntimeError('Proxmark RF field cleanup failed') from error
        if code:
            if re.search(r'No ISO14443-A Card in field', output, re.I):
                return 'nfc_a_activation_unconfirmed'
            if re.search(r"Card not in iso14443-4|Can.t get ATS", output, re.I):
                return 'iso_dep_activation_unconfirmed'
            return f'proxmark_ndef_read_failed_{code}'
        path = stem.with_suffix('.bin')
        if path.is_symlink() or not path.is_file():
            return 'ndef_dump_missing'
        with path.open('rb') as dump:
            return None if dump.read(len(expected) + 1) == expected else 'ndef_mismatch'


def proxmark_apdu_replies(output):
    # Pinned client prints one "<<< <hex> | <ascii>" line per APDU, followed
    # by its separate "<<< status:" line. Never compare the echoed command.
    return [bytes.fromhex(value) for value in re.findall(r'<<<[ \t]+([a-fA-F0-9 \t]+)\|', output)]


def proxmark_reference_result(code, output):
    output = re.sub(r'\x1b\[[0-9;]*m', '', output)
    if not re.search(r'\bUID:[ \t]+[0-9A-Fa-f]{2}', output):
        return 'nfc_a_activation_unconfirmed'
    if not re.search(r'\bSAK:[ \t]+[0-9A-Fa-f]{2}[ \t]+\[1\]', output) or not re.search(
            r'\bATS:[ \t]+(?:\[\d+\][ \t]+)?[0-9A-Fa-f]{2}', output):
        return 'iso_dep_activation_unconfirmed'
    replies = proxmark_apdu_replies(output)
    if len(replies) != 1 or len(replies[0]) < 2:
        return 'ndef_select_no_reply'
    if replies[0][-2:] != b'\x90\x00':
        return 'ndef_select_refused'
    return 'proxmark_command_failed' if code else None


def proxmark_type4_exchange(binary, port, seconds):
    client = plus.Client(binary, port)
    select_ndef = apdu.encode(0, 0xA4, 4, 0, type4.AID)
    # Keep one field and one selection. Looking for the card separately would
    # let a different activation pass and hide where the exchange failed.
    commands = f'hf 14a reader -k; hf 14a apdu -d {select_ndef.hex()}'
    try:
        code, output = client.invoke(['--port', port, '-c', commands], b'', seconds)
    finally:
        client.drop()
    problem = proxmark_reference_result(code, output)
    if problem:
        raise RuntimeError(f'Reference Type 4: {problem} (Proxmark status {code})')
    return select_ndef, proxmark_apdu_replies(re.sub(r'\x1b\[[0-9;]*m', '', output))[0]


def proxmark_type4_reference(binary, port, seconds):
    try:
        proxmark_type4_exchange(binary, port, seconds)
    except RuntimeError as error:
        print(f'FAIL {error}')
        return 1
    print('PASS Reference NFC-A and ISO-DEP activated, NDEF application selected in the same RF session')
    return 0


@contextlib.contextmanager
def doctor_chameleon_reader(tools, port, folder, limits, threshold):
    status = SimpleNamespace(cleanup='not_required')
    try:
        with chameleon_transport.open_reader(tools / 'apps/cards/chameleon.py', port, folder,
                                             status, limits=limits, threshold=threshold) as card:
            yield card.apdu
    finally:
        if status.cleanup == 'failed' or getattr(sys.exc_info()[1], 'reader_cleanup', None) == 'failed':
            raise RuntimeError('Chameleon reader cleanup failed')


def chameleon_read(tools, port, folder, expected, seconds, threshold):
    limits = apdu.Limits(seconds=seconds)
    try:
        with doctor_chameleon_reader(tools, port, folder, limits, threshold) as send:
            data, issue = type4_reader.read(send, limits=limits)
    except Exception as error:
        reason = getattr(error, 'transport_reason', None)
        if reason in ('rf_lost', 'malformed_response'):
            return reason
        raise
    if issue:
        return issue.code
    return None if data == expected else 'ndef_mismatch'


def require_type4_fixture(send, expected):
    data, issue = type4_reader.read(send, max_bytes=len(expected))
    if issue is not None or data != expected:
        detail = issue.code if issue else 'ndef_mismatch'
        raise RuntimeError(f'Synthetic Type 4 fixture did not match ({detail})')


def type4_update(send, offset, data, status=b'\x90\x00'):
    reply = send(apdu.encode(0, 0xD6, offset >> 8, offset & 255, data))
    if reply != status:
        raise RuntimeError(f'Type 4 UPDATE BINARY at offset {offset} did not return {status.hex().upper()}')


def verify_type4_write_protection(send, original):
    require_type4_fixture(send, original)
    type4_update(send, 0, b'\x00\x00', status=b'\x69\x82')
    require_type4_fixture(send, original)


def verify_type4_writes(connect, original, replacement):
    with connect() as send:
        require_type4_fixture(send, original)
        type4_update(send, 0, b'\x00\x00')
        for offset in range(0, len(replacement), 40):
            type4_update(send, 2 + offset, replacement[offset:offset + 40])
        type4_update(send, 0, len(replacement).to_bytes(2, 'big'))

    with connect() as send:
        require_type4_fixture(send, replacement)
        type4_update(send, 0, b'\x00\x00')
        type4_update(send, 2, original[:8])
        # Verify the pending update is visible before dropping this RF session.
        if send(bytes.fromhex('00B0000002')) != b'\x00\x00\x90\x00':
            raise RuntimeError('Type 4 incomplete update did not expose zero NLEN')

    with connect() as send:
        require_type4_fixture(send, replacement)


def phone_writable_test(tools, port, seconds, threshold):
    # Identify this phone's emulation by an unpredictable message before sending
    # any UPDATE to the selected NDEF file on the same connection.
    marker = secrets.token_hex(12)
    original = type4.message([ndef.text('DKIT original ' + marker)])
    replacement = type4.message([ndef.text('DKIT committed ' + marker)])
    capture_folder = str(Path.home() / 'dkit-data')
    limits = apdu.Limits(seconds=seconds)

    def connect():
        return doctor_chameleon_reader(tools, port, capture_folder, limits, threshold)

    with tempfile.TemporaryDirectory(prefix='dkit-nfc-') as scratch:
        profile = Path(scratch) / 'fixture.ndef'
        profile.write_bytes(original)
        with phone_emulator(tools, profile, scratch, seconds + 15), connect() as send:
            verify_type4_write_protection(send, original)
        print('PASS Read-only synthetic Type 4 rejected UPDATE and kept its message', flush=True)
        with phone_emulator(tools, profile, scratch, 3 * (seconds + 5) + 15, writable=True):
            verify_type4_writes(connect, original, replacement)
        print('PASS Writable synthetic Type 4 kept the exact committed message after an interrupted update', flush=True)
    return 0


def phone_emulation_test(tools, reader, port, name, repeat, reader_seconds, binary, threshold):
    expected = fixture(name)
    # Keep one host application available while each attempt reopens the
    # reader and drops its field, which forces a new RF activation.
    with tempfile.TemporaryDirectory(prefix='dkit-nfc-') as folder:
        profile = Path(folder) / 'fixture.ndef'
        profile.write_bytes(expected)
        failures = {}
        with phone_emulator(tools, profile, folder, repeat * (reader_seconds + 12) + 20):
            for attempt in range(1, repeat + 1):
                if reader == 'proxmark':
                    problem = proxmark_read(binary, port, expected, reader_seconds)
                else:
                    problem = chameleon_read(tools, port, str(Path.home() / 'dkit-data'),
                                             expected, reader_seconds, threshold)
                if problem:
                    failures[problem] = failures.get(problem, 0) + 1
                    print(f'FAIL Attempt {attempt}/{repeat}: {problem}', flush=True)
                else:
                    print(f'PASS Attempt {attempt}/{repeat}: exact {len(expected)} NDEF bytes', flush=True)
                if attempt < repeat:
                    time.sleep(0.25)
    print(f'{repeat - sum(failures.values())}/{repeat} exact reads; failures: {failures or "none"}')
    return 1 if failures else 0
