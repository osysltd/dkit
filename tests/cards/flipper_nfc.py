"""Verify separate NFC reader observations against a Flipper tag definition."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / 'tools'
sys.path.insert(0, str(TOOLS))

from lib.cards import capture, ndef


HEX = re.compile(r'(?:[0-9a-f]{2})(?:\s*[0-9a-f]{2})*', re.I)


def read_definition(path):
    fields = {}
    for line in path.read_text(encoding='ascii').splitlines():
        if not line or line.startswith('#'):
            continue
        name, separator, value = line.partition(': ')
        if not separator or not value or name in fields and name != 'NDEF Data':
            raise ValueError(f'Invalid or repeated fixture field: {name}')
        fields[name] = fields.get(name, '') + (' ' if name in fields else '') + value
    if fields.get('Filetype') != 'Flipper NFC device' or fields.get('Version') != '4':
        raise ValueError('Expected a version 4 Flipper NFC device file')
    return fields


def as_bytes(value):
    if not isinstance(value, str) or not HEX.fullmatch(value):
        raise ValueError('Expected a nonempty hexadecimal byte string')
    return bytes.fromhex(value)


def memory(fields, prefix, count, width):
    keys = [key for key in fields if re.fullmatch(rf'{prefix} [0-9]+', key)]
    if keys != [f'{prefix} {number}' for number in range(count)]:
        raise ValueError(f'Expected {count} consecutive {prefix.lower()} fields')
    values = [as_bytes(fields[key]) for key in keys]
    if any(len(value) != width for value in values):
        raise ValueError(f'Expected {width} bytes per {prefix.lower()}')
    return b''.join(values)


def type2_expected(fields):
    data = memory(fields, 'Page', int(fields['Pages total']), 4)
    found = ndef.find(data[16:])
    if found.problem or not found.message:
        raise ValueError('Fixture must contain a complete Type 2 NDEF message')
    end = 16 + found.start + len(ndef.field(found.message))
    return data[: (end + 3) // 4 * 4]


def type4_expected(fields):
    message = as_bytes(fields['NDEF Data'])
    if len(message) != int(fields['NDEF Data Size']):
        raise ValueError('Type 4 NDEF length disagrees with the fixture bytes')
    return message


def compare_observations(fields, observations):
    if not isinstance(observations, dict) or 'UID' not in observations or len(observations) < 2:
        raise ValueError('Provide the observed UID and at least one other field')
    mismatches = []
    for name, actual in observations.items():
        if name not in fields:
            raise ValueError(f'Field is absent from the fixture: {name}')
        if as_bytes(actual) != as_bytes(fields[name]):
            mismatches.append(name)
    return mismatches


def live_read(fields, reader, port, seconds):
    from lib.cards import nfc_doctor_rf as rf

    kind = fields['Device type']
    print(f'Fixture: {fields.get("NTAG/Ultralight type", kind)}', flush=True)
    print('Emulate this fixture on Flipper. Keep other tags away from the reader.', flush=True)
    folder = str(Path.home() / 'dkit-data')
    if kind == 'NTAG/Ultralight':
        expected = type2_expected(fields)
        if reader == 'chameleon':
            raise ValueError('Use --observed for a Chameleon Type 2 readback')
        if reader == 'phone':
            if expected[:3] + expected[4:8] != as_bytes(fields['UID']):
                raise ValueError('Use Proxmark or --observed for NTAG I2C memory layout')
            return rf.read_phone_type2(expected, folder, seconds)
        if not port:
            raise ValueError('--port is required for Proxmark')
        return rf.read_proxmark_type2('/opt/proxmark3/bin/proxmark3', port, expected, seconds)
    if kind != 'Type 4 Tag':
        raise ValueError('Use --observed for this protocol with the captured UID and public data fields')

    expected = type4_expected(fields)
    if reader == 'proxmark':
        if not port:
            raise ValueError('--port is required for Proxmark')
        return rf.proxmark_read('/opt/proxmark3/bin/proxmark3', port, expected, seconds)

    backend = 'nfcd' if reader == 'phone' else 'chameleon'
    arguments = ['read', '--backend', backend, '--profile', 'type4', '--seconds', str(seconds), '--json']
    if reader == 'chameleon':
        if not port:
            raise ValueError('--port is required for Chameleon')
        arguments += ['--port', port]
    with tempfile.TemporaryDirectory(prefix='dkit-flipper-') as scratch:
        # The controller lease uses the ordinary Cards recovery directory.
        output = folder if backend == 'nfcd' else scratch
        result = subprocess.run(rf.card_command(TOOLS, *arguments), env={**os.environ, 'OUT': output},
                                capture_output=True, text=True, timeout=seconds + 12, check=False)
        return rf.comparison(result, output, expected)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture', type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--observed', type=Path, help='JSON map of actual Flipper field names to read-back hex bytes')
    action.add_argument('--reader', choices=('phone', 'proxmark', 'chameleon'), help='perform a Type 2 or Type 4 read on X23')
    parser.add_argument('--port', help='USB reader serial port on X23')
    parser.add_argument('--seconds', type=int, default=15)
    options = parser.parse_args(argv)
    if not 1 <= options.seconds <= 30 or options.port and options.reader not in ('proxmark', 'chameleon'):
        parser.error('--seconds must be 1..30 and --port is only for a USB reader')
    try:
        fields = read_definition(options.fixture)
        if options.observed:
            observations = json.loads(options.observed.read_text(encoding='ascii'), object_pairs_hook=capture.pairs)
            mismatches = compare_observations(fields, observations)
            if mismatches:
                print('FAIL Mismatched fields: ' + ', '.join(mismatches))
                return 1
            print(f'PASS {options.fixture.name}: {len(observations)} observed fields match')
        else:
            problem = live_read(fields, options.reader, options.port, options.seconds)
            if problem:
                print(f'FAIL {problem}')
                return 1
            print(f'PASS {options.fixture.name}: exact reader data match')
        return 0
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f'FAIL {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
