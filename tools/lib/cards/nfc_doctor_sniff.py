"""Verify a controlled NFC-A exchange in a bounded Chameleon LIVE trace."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import re
import tempfile
import time
from types import SimpleNamespace

from lib.cards import apdu, chameleon_sniff, chameleon_transport, nfc_doctor_rf, type4


def unpack_parity(data):
    """Unpack LSB-first 9-bit NFC-A symbols and verify odd parity."""
    count = len(data) * 8 // 9
    if (count * 9 + 7) // 8 != len(data):
        return b''
    packed = int.from_bytes(data, 'little')
    result = bytearray()
    for _ in range(count):
        symbol = packed & 0x1ff
        if symbol.bit_count() % 2 != 1:
            return b''
        result.append(symbol & 255)
        packed >>= 9
    return bytes(result)


def exchange_seen(records, request, reply):
    from lib.cards.chameleon_device import crc_a

    block = None
    for code, _, data in records:
        if code in (0x45, 0x47):
            data = unpack_parity(data)
        if len(data) < 3 or data[0] & 0xF6 != 0x02 or crc_a(data[:-2]) != data[-2:]:
            block = None
            continue
        # A complete I-block has a sequence bit and may include a CID.
        cid_present = bool(data[0] & 0x08)
        if cid_present and len(data) < 4:
            block = None
            continue
        header = data[0] & 1, (data[1] & 0x0F if cid_present else None)
        payload = data[1 + cid_present:-2]
        if code in (0x44, 0x45):
            block = header if payload == request else None
        else:
            if code in (0x46, 0x47) and block == header and payload == reply:
                return True
            block = None
    return False


def capture_exchange(port, read):
    # One owner per USB device. Drain Chameleon's live stream while the
    # independent Proxmark operation runs with its own deadline and cleanup.
    raw = bytearray()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(read)
        drain_until = None
        while drain_until is None or time.monotonic() < drain_until:
            if drain_until is None and pending.done():
                # The firmware flushes LIVE records on a deferred ~600 ms tick.
                drain_until = time.monotonic() + 1.25
            available = port.in_waiting
            if available:
                raw.extend(port.receive(min(available, 4096)))
                if len(raw) > 65536:
                    raise RuntimeError('Synthetic sniffer trace exceeded its byte limit')
            else:
                time.sleep(0.01)
        request, reply = pending.result()
    tail, records = chameleon_sniff.parse_sniff_stream(raw)
    if exchange_seen(records, request, reply):
        return True
    reader_frames = sum(code in (0x44, 0x45) for code, _, _ in records)
    card_frames = sum(code in (0x46, 0x47) for code, _, _ in records)
    print(f'Chameleon LIVE trace: {reader_frames} reader frames, {card_frames} card frames, '
          f'{len(tail)} trailing bytes')
    return False


@contextmanager
def live_logging(device, manager):
    old_log = device.command('LOGMODE?')
    if old_log not in ('OFF', 'MEMORY', 'LIVE'):
        raise RuntimeError('Original Chameleon log mode could not be established')
    try:
        device.command('CONFIG=ISO14443A_SNIFF')
        if device.command('CONFIG?') != 'ISO14443A_SNIFF':
            raise RuntimeError('Chameleon did not enter ISO14443A_SNIFF')
        device.command('LOGMODE=LIVE')
        if device.command('LOGMODE?') != 'LIVE':
            raise RuntimeError('Chameleon did not start live logging')
        yield
    finally:
        if not manager.restore(['LOGMODE=' + old_log]) or device.command('LOGMODE?') != old_log:
            raise RuntimeError('Original Chameleon log mode could not be restored')


def chameleon_sniffs(tools, ports, seconds, binary):
    cham = ports['chameleon'][0][0]
    prox = ports['proxmark'][0][0]
    folder = str(Path.home() / 'dkit-data')
    limits = apdu.Limits(seconds=seconds + 15)
    status = SimpleNamespace(cleanup='not_required')
    try:
        with chameleon_transport.open_device(tools / 'apps/cards/chameleon.py', cham, folder,
                                             limits=limits) as (device, manager), manager.reader(status):
            with live_logging(device, manager):
                seen = capture_exchange(device.port, lambda: nfc_doctor_rf.proxmark_type4_exchange(binary, prox, seconds))
    finally:
        if status.cleanup == 'failed':
            raise RuntimeError('Chameleon sniffer slot cleanup failed')
    if not seen:
        print('FAIL Chameleon did not capture the verified SELECT and reply with valid CRC and parity')
        return 1
    print('PASS Chameleon captured the exact SELECT and reply; log mode and reader slot restored')
    return 0


def proxmark_trace_frames(trace):
    # trace list -x formats NFC-A frames as ISO 14443 pcap pseudo-headers:
    # version, direction (FE reader/FF card), big-endian size, then the frame.
    for event, size, payload in re.findall(
            r'^000000[ \t]+00[ \t]+(fe|ff)[ \t]+([a-f0-9]{2}[ \t]+[a-f0-9]{2})'
            r'[ \t]+([a-f0-9 \t]+)$', trace, re.I | re.M):
        frame = bytes.fromhex(payload)
        if len(frame) == int.from_bytes(bytes.fromhex(size), 'big'):
            yield (0x44 if event.lower() == 'fe' else 0x46), 0, frame


def proxmark_trace(client, port):
    code, output = client.invoke(['--port', port, '-c', 'trace list -t 14a -x'], b'', 5)
    trace = re.sub(r'\x1b\[[0-9;]*m', '', output)
    length = re.search(r'Recorded activity \(\s*(\d+) bytes\s*\)', trace)
    if code or length is None:
        raise RuntimeError('Could not establish Proxmark trace state')
    return int(length[1]), trace


def proxmark_sniffs(binary, port, seconds, *, replace_trace=False):
    client = nfc_doctor_rf.plus.Client(binary, port)
    size, _ = proxmark_trace(client, port)
    if size and not replace_trace:
        raise RuntimeError('An existing Proxmark trace is present; save it first or explicitly allow replacement')

    command = apdu.encode(0, 0xA4, 4, 0, type4.AID)
    folder = str(Path.home() / 'dkit-data')
    with tempfile.TemporaryDirectory(prefix='dkit-nfc-') as scratch:
        with nfc_doctor_rf.proxmark_command(binary, port, scratch, 'hf 14a sniff -i', ready=b'to abort sniffing'):
            reply = nfc_doctor_rf.read_phone_apdu(command, folder, seconds)
    if reply[-2:] != b'\x90\x00':
        print('FAIL The phone did not select the synthetic NDEF application')
        return 1
    size, trace = proxmark_trace(client, port)
    records = list(proxmark_trace_frames(trace))
    if not exchange_seen(records, command, reply):
        reader_frames = sum(code == 0x44 for code, _, _ in records)
        card_frames = sum(code == 0x46 for code, _, _ in records)
        print(f'Proxmark trace: {size} bytes, {reader_frames} reader frames, {card_frames} card frames')
        print('FAIL Proxmark did not capture the exact phone SELECT and reply with valid CRC')
        return 1
    print('PASS Proxmark captured the exact phone SELECT and reply; sniffing stopped')
    return 0
