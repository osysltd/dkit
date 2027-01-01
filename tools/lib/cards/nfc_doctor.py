"""Guided NFC qualification with explicit fixtures and USB topology checks."""

import argparse
from pathlib import Path
import re
import signal
import subprocess
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import session
from lib.cards import apdu, chameleon_transport, nfc_doctor_rf, plus


TOOLS = Path(__file__).resolve().parents[2]
CHAMELEON = TOOLS / 'apps/cards/chameleon.py'
PROXMARK = '/opt/proxmark3/bin/proxmark3'
USB_IDS = {(0x16D0, 0x04B2): 'chameleon', (0x9AC4, 0x4B8F): 'proxmark',
           (0x502D, 0x502D): 'proxmark', (0x2D2D, 0x504D): 'proxmark'}
PACKAGES = {
    'nfcd': '2+z2+1.2.6+x23.3',
    'nfcd-tools': '2+z2+1.2.6+x23.3',
    'nfcd-binder-plugin': '1.2.1+x23.1',
    'libnfcdef': '1.1.0+x23.1',
    'libnciplugin': '1.2.2+x23.2',
    'libncicore': '1.1.32+x23.2',
}
STOCK_REQUIRED = ('nfcd', 'nfcd-binder-plugin', 'libnciplugin', 'libncicore')
TOPOLOGIES = {
    'phone-chameleon': 'Plug Chameleon directly into the X23 USB OTG adapter. Unplug the hub and Proxmark.',
    'phone-proxmark': 'Plug Proxmark3 directly into the X23 USB OTG adapter. Unplug the hub and Chameleon.',
    'hub': 'Plug the hub into the X23, then plug Chameleon and Proxmark3 into that hub.',
}
RF_STEPS = {
    'phone-emulates': ('phone-chameleon', 'phone-proxmark'),
    'phone-writable': ('phone-chameleon',),
    'phone-reads': ('phone-chameleon', 'phone-proxmark', 'hub'),
    'chameleon-emulates': ('phone-chameleon', 'hub'),
    'proxmark-emulates': ('hub',),
    'proxmark-iso-dep': ('phone-proxmark', 'hub'),
    'proxmark-type4-reference': ('phone-proxmark', 'hub'),
    'chameleon-sniffs': ('hub',),
    'proxmark-sniffs': ('phone-proxmark', 'hub'),
}
INSTRUCTIONS = {
    'phone-emulates': 'Unlock the X23. Put the reader HF antenna flat against the back of the X23. Keep other tags away.',
    'phone-writable': 'Unlock the X23 and keep Chameleon flat against the back of the phone. Remove external tags. Only the temporary phone fixture receives test updates.',
    'phone-reads': 'Unlock the X23. Start the selected synthetic Type 4 fixture on the emulator, then hold its HF antenna against the back of the X23.',
    'chameleon-emulates': 'Use a dedicated Type 2 slot (2 or higher) containing the selected synthetic fixture. Hold Chameleon against the back of the X23 on direct OTG, or flat against the Proxmark HF loop on the hub.',
    'proxmark-emulates': 'Start the synthetic Proxmark fixture. Put its HF loop against Chameleon. Doctor uses Chameleon reader slot 1.',
    'proxmark-iso-dep': 'Put the Proxmark HF loop against the unlocked X23 on direct OTG, or flat against Chameleon on the hub. Doctor starts and stops the synthetic ISO-DEP target.',
    'proxmark-type4-reference': 'Place one known NFC-A Type 4 NDEF reference tag on the Proxmark HF loop. Keep the X23 and Chameleon antennas away from the loop.',
    'chameleon-sniffs': 'Place the synthetic NFC-A Type 4 reference on the Proxmark HF loop. Put Chameleon next to the contact area. Keep other tags away.',
    'proxmark-sniffs': 'Unlock the X23 and place the synthetic Type 4 reference on its back. Put the Proxmark HF loop beside the contact area, with any Chameleon antenna away.',
}


def command(*args):
    return subprocess.run(args, text=True, capture_output=True, timeout=8, check=False)


def package_profile(packages, held):
    if any(status not in ('installed', 'not-installed', 'config-files') for status, _ in packages.values()):
        return 'FAIL', 'At least one NFC package is partly installed'
    if any('+x23.' in version for status, version in packages.values() if status == 'installed'):
        different = [name for name, version in PACKAGES.items() if packages.get(name) != ('installed', version)]
        if different:
            return 'FAIL', 'X23 package mismatch: ' + ', '.join(different)
        if missing := sorted(PACKAGES.keys() - held):
            return 'FAIL', 'Missing X23 package holds: ' + ', '.join(missing)
        return 'PASS', 'X23 emulation stack'
    if missing := [name for name in STOCK_REQUIRED if packages.get(name, ('', ''))[0] != 'installed']:
        return 'FAIL', 'Missing Droidian NFC packages: ' + ', '.join(missing)
    return 'PASS', 'Droidian stock stack'


def read_packages():
    response = command('dpkg-query', '-W', '-f=${Package}\t${db:Status-Status}\t${Version}\n', *PACKAGES)
    # dpkg-query exits 1 if any package in the requested list is absent.
    if response.returncode not in (0, 1):
        raise RuntimeError('dpkg-query failed')
    packages = {}
    for row in response.stdout.splitlines():
        name, status, version = row.split('\t')
        if name in PACKAGES:
            packages[name] = (status, version)
    holds = command('apt-mark', 'showhold')
    if holds.returncode:
        raise RuntimeError('NFC package holds could not be read')
    return packages, set(holds.stdout.splitlines())


def discover_ports():
    from serial.tools.list_ports import comports

    ports = {}
    for port in comports():
        role = USB_IDS.get((port.vid, port.pid))
        if role:
            location = port.location.partition(':')[0] if port.location else ''
            ports.setdefault(role, []).append((port.device, location))
    return ports


def matches_topology(topology, locations):
    roles = ('chameleon', 'proxmark') if topology == 'hub' else (topology.removeprefix('phone-'),)
    if set(locations) != set(roles) or any(len(locations[role]) != 1 for role in roles):
        return False
    paths = [locations[role][0] for role in roles]
    if any(not re.fullmatch(r'\d+-\d+(?:\.\d+)*', path) for path in paths):
        return False
    if topology != 'hub':
        return '.' not in paths[0]
    parents = [path.rpartition('.')[0] for path in paths]
    return bool(parents[0]) and parents[0] == parents[1] and paths[0] != paths[1]


def probe_chameleon(port, folder):
    with chameleon_transport.open_device(CHAMELEON, port, folder, limits=apdu.Limits(seconds=6)) as (_, device):
        version = device.command('VERSION?')
        configs = device.command('CONFIG=?')
        if not version or not configs:
            raise RuntimeError('Chameleon firmware did not report its version and modes')
        print(f'PASS Chameleon firmware {version}')
        print(f'     Advertised modes: {configs}')
        first = device.active()
        try:
            device.command('SETTING=1')
            reader = device.command('CONFIG?')
        finally:
            if not device.restore([f'SETTING={first}']) or device.active() != first:
                raise RuntimeError('Chameleon active slot restoration failed')
        if reader != 'HF_READER':
            raise RuntimeError(f'Chameleon slot 1 reports {reader}; this checkout requires HF_READER')
        print('PASS Chameleon slot 1 is reserved for HF_READER')


def probe_proxmark(port):
    client = plus.Client(PROXMARK, port)
    code, output = client.invoke(['--port', port, '-c', 'hw version'], b'', 8)
    if code or 'firmware' not in output.lower():
        raise RuntimeError('Proxmark client did not report the device firmware')
    print('PASS Proxmark client reached the firmware')
    for row in output.splitlines():
        if re.search(r'git:|Iceman/|Firmware\.+', row, re.I):
            print('     ' + row.strip())


def check_phone():
    failed = False
    packages, holds = read_packages()
    status, profile = package_profile(packages, holds)
    print(f'{status} {profile}')
    for name in PACKAGES:
        state, version = packages.get(name, ('absent', ''))
        print('     ', name, state, version, '(held)' if name in holds else '')
    failed |= status != 'PASS'
    state = command('systemctl', 'is-active', 'nfcd')
    print('PASS nfcd service active' if state.returncode == 0 else 'FAIL nfcd service is not active')
    failed |= state.returncode != 0
    power = command('gdbus', 'call', '--system', '--dest', 'org.neard', '--object-path', '/nfc0',
                    '--method', 'org.freedesktop.DBus.Properties.Get', 'org.neard.Adapter', 'Powered')
    powered = re.fullmatch(r'\(<(true|false)>,\)', power.stdout.strip())
    if power.returncode or not powered:
        print('FAIL Built-in NFC adapter did not answer')
        return False
    print(f'PASS Built-in NFC adapter answered (Powered={powered[1]})')
    return not failed


def inventory(folder, topology=None):
    try:
        okay = check_phone()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f'FAIL Phone inventory: {error}')
        okay = False
    ports = discover_ports()
    for role, probe in (('chameleon', lambda port: probe_chameleon(port, folder)), ('proxmark', probe_proxmark)):
        candidates = ports.get(role, [])
        if not candidates:
            print(f'SKIP {role}: no USB serial device detected')
            continue
        if len(candidates) != 1:
            print(f'FAIL {role}: expected one USB serial device, found {len(candidates)}')
            okay = False
            continue
        port, location = candidates[0]
        print(f'     {role}: {port} (USB {location or "location unavailable"})')
        try:
            probe(port)
        except Exception as error:
            print(f'FAIL {role}: {error}')
            okay = False
    if topology and not matches_topology(topology, {role: [location for _, location in found]
                                                     for role, found in ports.items()}):
        print('BLOCKED USB connection does not match the requested topology.')
        print(TOPOLOGIES[topology])
        return 2 if okay else 1
    return 0 if okay else 1


def rf_test(options):
    topology, step = options.topology, options.step
    print(TOPOLOGIES[topology], flush=True)
    ports = discover_ports()
    if not matches_topology(topology, {role: [location for _, location in found] for role, found in ports.items()}):
        print('BLOCKED USB connection does not match the requested topology.')
        return 2
    print(INSTRUCTIONS[step], flush=True)
    if step in ('phone-emulates', 'phone-writable'):
        response = command('gdbus', 'call', '--system', '--dest', 'org.sailfishos.nfc.daemon',
                           '--object-path', '/nfc0', '--method', 'org.sailfishos.nfc.Adapter.GetSupportedModes')
        modes = re.fullmatch(r'\(uint32 (\d+),\)', response.stdout.strip())
        if response.returncode or not modes or not int(modes[1]) & 8:
            print('BLOCKED nfcd does not advertise card emulation. Check the NFC package profile first.')
            return 2
        reader = topology.removeprefix('phone-')
        if step == 'phone-writable':
            return nfc_doctor_rf.phone_writable_test(TOOLS, ports[reader][0][0], options.seconds, options.threshold)
        return nfc_doctor_rf.phone_emulation_test(TOOLS, reader, ports[reader][0][0],
                                                 options.fixture, options.repeat, options.seconds, PROXMARK,
                                                 options.threshold)
    if step in ('phone-reads', 'proxmark-emulates'):
        backend = 'nfcd' if step == 'phone-reads' else 'chameleon'
        return nfc_doctor_rf.read_external_fixture(
            TOOLS, backend, ports['chameleon'][0][0] if backend == 'chameleon' else None,
            options.fixture, options.seconds)
    if step == 'chameleon-emulates':
        return nfc_doctor_rf.chameleon_type2_test(TOOLS, ports, options.slot, options.fixture,
                                                 options.seconds, PROXMARK)
    if step == 'proxmark-iso-dep':
        return nfc_doctor_rf.proxmark_iso_dep_test(TOOLS, ports, options.seconds, PROXMARK, options.threshold)
    if step == 'proxmark-type4-reference':
        return nfc_doctor_rf.proxmark_type4_reference(PROXMARK, ports['proxmark'][0][0], options.seconds)
    if step == 'chameleon-sniffs':
        from lib.cards import nfc_doctor_sniff
        return nfc_doctor_sniff.chameleon_sniffs(TOOLS, ports, options.seconds, PROXMARK)
    if step == 'proxmark-sniffs':
        from lib.cards import nfc_doctor_sniff
        return nfc_doctor_sniff.proxmark_sniffs(PROXMARK, ports['proxmark'][0][0], options.seconds,
                                               replace_trace=options.replace_proxmark_trace)
    print('BLOCKED This matrix row still needs a qualified fixture and an automated assertion.')
    return 2


def main(arguments=None):
    parser = argparse.ArgumentParser(prog='dkit doctor nfc')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--plan', action='store_true', help='show the connection sequence without probing devices')
    action.add_argument('--rf', action='store_true', help='run an explicit synthetic RF step')
    action.add_argument('--fixture-hex', choices=nfc_doctor_rf.FIXTURES, help='print the synthetic Type 4 NDEF bytes')
    action.add_argument('--prepare-ntag215', action='store_true', help='save a synthetic tag in an explicitly selected empty slot')
    action.add_argument('--identify-tag', action='store_true', help='identify the physical tag on the Proxmark HF loop')
    parser.add_argument('--topology', choices=TOPOLOGIES, help='require the selected USB connection')
    parser.add_argument('--expect-tag', help='require this model or family for --identify-tag')
    parser.add_argument('--step', choices=RF_STEPS, help='select one RF direction and role')
    parser.add_argument('--fixture', choices=nfc_doctor_rf.FIXTURES, default='text')
    parser.add_argument('--slot', type=int, help='explicit preloaded synthetic Chameleon Type 2 slot (2..32)')
    parser.add_argument('--repeat', type=int, default=1, help='independent phone emulation reads (1..30)')
    parser.add_argument('--threshold', type=int, help='temporary Chameleon reader threshold (1..4095)')
    parser.add_argument('--seconds', type=int, default=10, help='seconds per read (1..30)')
    parser.add_argument('--replace-proxmark-trace', action='store_true',
                        help='allow proxmark-sniffs to replace an existing device trace')
    options = parser.parse_args(arguments)
    if not (1 <= options.repeat <= 30 and 1 <= options.seconds <= 30):
        parser.error('--repeat and --seconds must be in 1..30')
    if options.rf and (options.step is None or options.topology not in RF_STEPS[options.step]):
        parser.error('--rf requires --step and a topology that supports that step; see --plan')
    if not options.rf and options.step:
        parser.error('--step requires --rf')
    if options.expect_tag is not None and (not options.identify_tag or not options.expect_tag.strip()):
        parser.error('--expect-tag requires --identify-tag and a nonempty model or family')
    if options.replace_proxmark_trace and options.step != 'proxmark-sniffs':
        parser.error('--replace-proxmark-trace requires --rf --step proxmark-sniffs')
    if options.step == 'chameleon-emulates' or options.prepare_ntag215:
        if options.slot is None or not 2 <= options.slot <= 32:
            parser.error('this action requires an explicit --slot in 2..32')
    elif options.slot is not None:
        parser.error('--slot is for the chameleon-emulates step')
    if options.repeat != 1 and options.step != 'phone-emulates':
        parser.error('--repeat currently applies to phone-emulates')
    if options.threshold is not None and (not 1 <= options.threshold <= 4095 or
            (options.step, options.topology) not in (('phone-emulates', 'phone-chameleon'),
                                                     ('phone-writable', 'phone-chameleon'),
                                                     ('proxmark-iso-dep', 'hub'))):
        parser.error('--threshold requires a Chameleon reader RF step and a value in 1..4095')
    if options.fixture_hex:
        print(nfc_doctor_rf.fixture(options.fixture_hex).hex())
        return 0
    if options.plan:
        print('Required before each RF check: identify the actual tag or verify the synthetic fixture.')
        print('  Place only the intended tag in the antenna field.')
        print('  Physical control example: dkit doctor nfc --identify-tag --expect-tag NTAG213')
        print('  Continue only after the actual model or fixture matches. Repeat after changing the tag.')
        for name in [options.topology] if options.topology else TOPOLOGIES:
            print(f'{name}: {TOPOLOGIES[name]}')
            for step, valid in RF_STEPS.items():
                if name in valid:
                    print(f'  {step}: {INSTRUCTIONS[step]}')
        return 0
    try:
        if options.identify_tag:
            connected = discover_ports()
            if options.topology and not matches_topology(options.topology, {
                    role: [location for _, location in entries] for role, entries in connected.items()}):
                print('BLOCKED USB connection does not match the requested topology.')
                print(TOPOLOGIES[options.topology])
                return 2
            ports = connected.get('proxmark', [])
            if len(ports) != 1:
                print('BLOCKED Expected exactly one USB Proxmark for tag identification.')
                return 2
            print('Place only the control tag on the Proxmark HF loop.', flush=True)
            families = nfc_doctor_rf.identify_hf(PROXMARK, ports[0][0])
            if len(families) != 1:
                print('BLOCKED Could not establish one HF tag type: ' + (', '.join(families) or 'no HF tag detected'))
                return 2
            actual = families[0]
            labels = {actual.casefold(), actual.partition(' (')[0].casefold()}
            if options.expect_tag and options.expect_tag.strip().casefold() not in labels:
                print(f'BLOCKED Expected {options.expect_tag}, detected {actual}.')
                return 2
            print('PASS Detected HF tag type: ' + actual)
            return 0
        if options.prepare_ntag215:
            ports = discover_ports().get('chameleon', [])
            if len(ports) != 1:
                print('BLOCKED Expected exactly one USB Chameleon to prepare the fixture.')
                return 2
            return nfc_doctor_rf.prepare_tag(TOOLS, ports[0][0], options.slot, options.fixture)
        if options.rf:
            return rf_test(options)
        return inventory(str(Path.home() / 'dkit-data'), options.topology)
    except KeyboardInterrupt:
        print('Interrupted.')
        return 130
    except (ImportError, OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        reason = getattr(error, 'transport_reason', None)
        suffix = f' ({reason})' if reason in ('rf_lost', 'malformed_response') else ''
        print(f'FAIL NFC diagnostic: {error}{suffix}')
        return 1


if __name__ == '__main__':
    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, session.closed)
    sys.exit(main())
