"""Explicit hardware checks for X23, Chameleon RevG and Proxmark3.

Run with --tools pointing to a verified development copy before the installed copy.
Use the reserved reader slot; never replace a saved card. Keep HF antennas close.
"""
import argparse
import contextlib
import hashlib
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import time

def load_app(path):
    ns = {'__name__': 'hardware_check', '__file__': str(path)}
    text = path.read_text(encoding='utf-8')
    if path.name == 'chameleon.py':
        text = text.split('if len(sys.argv) > 1:')[0]
    exec(compile(text, str(path), 'exec'), ns)
    return ns

def tree_hash(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts}

def type2_fixture(data):
    return (len(data) >= 16 and data[0] ^ data[1] ^ data[2] ^ data[3] == 0x88
            and data[4] ^ data[5] ^ data[6] ^ data[7] ^ data[8] == 0 and data[12] == 0xE1)

@contextlib.contextmanager
def keep_awake(Gio, GLib):
    flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
    desktop = Gio.DBusConnection.new_for_address_sync('unix:path=/run/user/%d/bus' % os.getuid(), flags, None, None)
    cookie = None
    try:
        locked = desktop.call_sync('org.gnome.ScreenSaver', '/org/gnome/ScreenSaver', 'org.gnome.ScreenSaver',
                                   'GetActive', None, None, 0, 10000, None).unpack()[0]
        if locked:
            raise RuntimeError('unlock the phone screen before this check')
        cookie = desktop.call_sync('org.gnome.SessionManager', '/org/gnome/SessionManager', 'org.gnome.SessionManager',
                                   'Inhibit', GLib.Variant('(susu)', ('dkit', 0, 'NFC hardware check', 8)),
                                   None, 0, 10000, None).unpack()[0]
        yield
    finally:
        try:
            if cookie is not None:
                desktop.call_sync('org.gnome.SessionManager', '/org/gnome/SessionManager', 'org.gnome.SessionManager',
                                  'Uninhibit', GLib.Variant('(u)', (cookie,)), None, 0, 10000, None)
        finally:
            desktop.close_sync(None)

@contextlib.contextmanager
def phone_reader(tools, out):
    nfc = load_app(tools / 'apps/cards/nfc.py')
    nfc['OUT'] = str(out)
    Gio, GLib = nfc['Gio'], nfc['GLib']
    with keep_awake(Gio, GLib):
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        def prop(method, value=None):
            args = GLib.Variant('(ss)', ('org.neard.Adapter', 'Powered')) if method == 'Get' else \
                   GLib.Variant('(ssv)', ('org.neard.Adapter', 'Powered', GLib.Variant('b', value)))
            return bus.call_sync('org.neard', '/nfc0', 'org.freedesktop.DBus.Properties', method,
                                 args, None, 0, 10000, None).unpack()
        powered = prop('Get')[0]
        try:
            if not powered:
                prop('Set', True)
            nfc['nfc']('/', 'Daemon', 'RequestMode', GLib.Variant('(uu)', (2, 5)))
            yield nfc
        finally:
            if not powered:
                prop('Set', False)

def wait_tag(nfc, interface, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for tag in nfc['here']()[1]:
            try:
                if interface in nfc['nfc'](tag, 'Tag', 'GetInterfaces')[0]:
                    return tag
            except nfc['GLib'].Error:
                pass
        time.sleep(0.2)
    state = nfc['nfc']('/nfc0', 'Adapter', 'GetAll')
    raise RuntimeError('no %s; card present=%s, tags=%d' % (interface, state[5], len(state[6])))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tools', required=True, type=pathlib.Path)
    parser.add_argument('--mode', required=True, choices=('inventory', 'inspect-cards', 'restore-reader', 'reader-field', 'sniff', 'pm3-reader', 'chameleon-reader', 'nfcd', 'phone-card'))
    parser.add_argument('--wait-seconds', type=int, default=25)
    args = parser.parse_args()
    if not 1 <= args.wait_seconds <= 120:
        parser.error('--wait-seconds must be between 1 and 120')
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(args.tools.resolve()))
    from serial import Serial
    from serial.tools.list_ports import comports
    from lib import session
    from lib.cards import apdu
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, session.closed)
    out = pathlib.Path.home() / 'dkit-data'
    if args.mode == 'phone-card':
        with phone_reader(args.tools, out) as nfc:
            tag = wait_tag(nfc, 'org.sailfishos.nfc.IsoDep', args.wait_seconds)
            with nfc['record']() as s, apdu.Run(s, 'nfcd', str(out)) as run:
                _, sw = nfc['transmit'](tag, 0, 0xA4, 4, 0, b'\xFF', 256)
            apdu.check(json.loads(pathlib.Path(run.result).read_text()))
            print('PASS: phone exchanged an APDU with the physical card; SW=%04X' % sw)
        return
    ports = list(comports())
    cham = [p.device for p in ports if (p.vid, p.pid) == (0x16D0, 0x04B2)]
    pm = [p.device for p in ports if (p.vid, p.pid) == (0x9AC4, 0x4B8F)]
    if len(cham) != 1:
        raise RuntimeError('expected one Chameleon 16d0:04b2; found %d. Proxmark ports are not used as Chameleon ports' % len(cham))
    if args.mode in ('pm3-reader', 'chameleon-reader') and len(pm) != 1:
        raise RuntimeError('this mode requires one Proxmark 9ac4:4b8f as the second device')
    installed = pathlib.Path('/usr/local/lib/dkit')
    before_install = tree_hash(installed)
    ns = load_app(args.tools / 'apps/cards/chameleon.py')
    ns['OUT'] = str(out)

    def pm3(command):
        result = subprocess.run(['/opt/proxmark3/bin/proxmark3', '--incognito', '-p', pm[0], '-c', command],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30)
        if result.returncode:
            raise RuntimeError('Proxmark command failed: ' + result.stdout[-2000:])
        return result.stdout

    with Serial(cham[0], 115200, timeout=6) as port, contextlib.ExitStack() as cleanup:
        ns['port'] = port
        command = ns['command']
        if args.mode in ('restore-reader', 'reader-field'):
            command('SETTING=1')
            command('CONFIG=ISO14443A_READER')
            command('FIELD=1' if args.mode == 'reader-field' else 'FIELD=0')
            assert command('SETTING?') == '1' and command('CONFIG?') == 'ISO14443A_READER'
            print('Slot 1: ISO14443A_READER. FIELD=%d accepted. No card slots changed.' % (args.mode == 'reader-field'))
            return
        first = command('SETTING?')
        logmode = command('LOGMODE?')
        try:
            slots = ns['slots']()
            configs = {}
            for number in slots:
                command('SETTING=%d' % number)
                configs[number] = command('CONFIG?')
        finally:
            command('SETTING=' + first)
        free = [number for number, config in configs.items() if config in ('NONE', 'ISO14443A_READER')]
        print('Chameleon firmware:', command('VERSION?'))
        print('Slots:', configs, 'available for reader tests:', free)
        if args.mode not in ('nfcd', 'sniff'):
            print('Proxmark client connection ready')
        if args.mode == 'inventory':
            return
        if args.mode == 'inspect-cards':
            try:
                for number, config in configs.items():
                    if config in ('NONE', 'ISO14443A_READER'):
                        continue
                    command('SETTING=%d' % number)
                    raw = ns['receive']('DOWNLOAD')
                    if config == 'NTAG215':
                        bcc0 = ns['carddump'].xor(raw[:4]) == 0x88
                        bcc1 = ns['carddump'].xor(raw[4:9]) == 0
                        print('Slot %d: NTAG bytes=%d BCC0=%s BCC1=%s NDEF_CC=%s' % (number, len(raw), bcc0, bcc1, raw[12] == 0xE1))
                    elif 'DESFIRE' in config:
                        image = ns['desfire_image'].parse(raw)
                        print('Slot %d: DESFire bytes=%d valid_image=%s' % (number, len(raw), image is not None))
            finally:
                command('SETTING=' + first)
            assert tree_hash(installed) == before_install
            print('PASS: read only; original active slot restored')
            return
        if args.mode == 'pm3-reader':
            cards = sorted((n for n, cfg in configs.items() if cfg not in ('NONE', 'ISO14443A_READER')),
                           key=lambda n: 'DESFIRE' not in configs[n])
            if not cards:
                raise RuntimeError('no emulation slot to check')
            try:
                command('SETTING=%d' % cards[0])
                expected_uid = command('UID?')
                config = command('CONFIG?')
                info = pm3('hf 14a reader')
                uid = re.search(r'UID\s*:\s*([0-9A-Fa-f ]+)', info)
                if not uid or uid[1].replace(' ', '').upper() != expected_uid.upper():
                    raise RuntimeError('emulator not seen; place the Chameleon over the Proxmark HF antenna')
                print('PASS: Proxmark independently selected the Chameleon card; UID matches, config:', config)
                if 'DESFIRE' in config:
                    response = pm3('hf 14a apdu -s -d 9060000000')
                    if not re.search(r'91\s*AF', response, re.I):
                        raise RuntimeError('DESFire GET_VERSION was not received')
                    print('PASS: Proxmark received DESFire GET_VERSION')
            finally:
                command('SETTING=' + first)
            assert tree_hash(installed) == before_install
            print('PASS: no slot contents, settings or installed files changed')
            return
        if configs.get(1) != 'ISO14443A_READER':
            raise RuntimeError('slot 1 must be reserved as ISO14443A_READER; no saved card was changed')
        slot = 1
        before_config = configs[slot]
        command('SETTING=%d' % slot)
        try:
            if command('CONFIG?') not in ('NONE', 'ISO14443A_READER'):
                raise RuntimeError('the selected slot is no longer available for reader tests')
            if args.mode == 'sniff':
                ns['ask'] = lambda _: ''
                for applied in (False, True):
                    def injected(text):
                        if text == 'LOGMODE=LIVE':
                            if applied:
                                command(text)
                            raise ns['Failed']('injected live-start failure')
                        return command(text)
                    ns['command'] = injected
                    with session.Session('rfid', 'chameleon', str(out)) as s:
                        try:
                            ns['live_sniff'](s)
                        except ns['Failed']:
                            pass
                        assert s.cleanup == 'restored'
                    assert command('CONFIG?') == before_config and command('LOGMODE?') == logmode
                ns['command'] = command
                print('PASS: startup failure before and after LOGMODE application restores both settings')
            elif args.mode == 'chameleon-reader':
                command('CONFIG=ISO14443A_READER')
                child = subprocess.Popen(['/opt/proxmark3/bin/proxmark3', '--incognito', '-p', pm[0], '-c',
                                          'hf 14a sim -t 3 --uid 04A1B2C3D4E5F6 -n 1'],
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                try:
                    time.sleep(2)
                    with session.Session('rfid', 'chameleon', str(out)) as s, apdu.Run(s, 'chameleon', str(out / 'auto')) as run:
                        reply = ns['IsoCard']().apdu(bytes.fromhex('9060000000'))
                        assert len(reply) >= 2
                    apdu.check(json.loads(pathlib.Path(run.result).read_text()))
                    print('PASS: Chameleon APDU transport received a reply from the Proxmark fixture')
                finally:
                    if child.poll() is None:
                        child.send_signal(signal.SIGINT)
                    try:
                        child.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.terminate()
                        child.communicate(timeout=5)
                    pm3('hw status')
            else:
                command('FIELD=0')
                with phone_reader(args.tools, out) as nfc:
                    type2 = None
                    for number, config in configs.items():
                        if config == 'NTAG215':
                            command('SETTING=%d' % number)
                            if type2_fixture(ns['receive']('DOWNLOAD')):
                                type2 = number
                                break
                    type4 = next((n for n, cfg in configs.items() if 'DESFIRE' in cfg), None)
                    if type2 is None or type4 is None:
                        raise RuntimeError('this check needs saved NTAG215 and DESFire fixtures; no slot was overwritten')
                    command('SETTING=%d' % type2)
                    wait_tag(nfc, 'org.sailfishos.nfc.TagType2', args.wait_seconds)
                    print('PASS: phone detects the Type 2 control fixture')
                    command('SETTING=1')
                    time.sleep(1)
                    command('SETTING=%d' % type4)
                    tag = wait_tag(nfc, 'org.sailfishos.nfc.IsoDep', args.wait_seconds)
                    with nfc['record']() as s, apdu.Run(s, 'nfcd', str(out)) as run:
                        _, sw = nfc['transmit'](tag, 0x90, 0x60, 0, 0, b'', 256)
                        assert sw == 0x91AF
                    apdu.check(json.loads(pathlib.Path(run.result).read_text()))
                    print('PASS: nfcd APDU transport received DESFire GET_VERSION from the Chameleon')
        finally:
            ns['command'] = command
            original_error = sys.exc_info()[0] is not None
            off = ['FIELD=0'] if args.mode == 'chameleon-reader' else []
            restore = ['CONFIG=' + before_config] if args.mode in ('sniff', 'chameleon-reader') else []
            restored = ns['put_back'](None, *off, 'LOGMODE=' + logmode, *restore, 'SETTING=' + first)
            if not restored:
                print('FAILED: device disconnected before settings could be restored; run --mode restore-reader after reconnecting')
                if not original_error:
                    raise RuntimeError('Chameleon settings were not restored')
            assert tree_hash(installed) == before_install, 'active installation changed during development test'
            if restored:
                print('PASS: original active slot restored; installed file hashes unchanged')

if __name__ == '__main__':
    main()
