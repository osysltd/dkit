"""The Bluetooth devices around, LE and classic, and tests of single ones, for the tool bluetooth.

  python3 bluetooth.py --table FOLDER      table of the devices, then look at one or find it
  python3 bluetooth.py --trackers FOLDER   only tags made to be found
  python3 bluetooth.py --menu FOLDER [entry]   the tests, with questions
  python3 bluetooth.py COMMAND ...         the tests, see lib/bluetooth/cli.py

The table and the look at one device never pair: that talks to the device itself, because BlueZ would
pair on its own when a value needs it. It lists the services of an LE device and reads every value it
gives away, and asks a classic one which services there are (SDP). It writes only if you ask for
notifications: that is a subscription, which is taken back at the end. The report is also written to a
file in the folder (~/dkit-data). The tests can write, pair and pose, but only after your consent.
"""
import pathlib
import secrets
import signal
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])) # the folder above apps and lib
from lib.bluetooth import ble, cli, lifecycle, menus # pylint: disable=wrong-import-position
from lib.bluetooth.att import AnswerLost, ConnectionLost, LowEnergy, Refused # pylint: disable=wrong-import-position
from lib.bluetooth.ble import clean, short # pylint: disable=wrong-import-position
from lib.bluetooth.bluez_backend import ADAPTER, BLUEZ, DEVICE, OBJECTS, PROPERTIES, Bus, BusError, choose_adapter # pylint: disable=wrong-import-position
from lib.bluetooth.classic import Classic, list_records # pylint: disable=wrong-import-position
from lib.bluetooth.problems import Unavailable # pylint: disable=wrong-import-position
from lib.session import Session, closed # pylint: disable=wrong-import-position

AGENT = '/dkit/bluetooth'
GONE = 60 # BlueZ only reports changes, so a device may be quiet for longer than with the dongle
CLASSES = {1: 'computer', 2: 'phone', 3: 'network', 4: 'audio/video', 5: 'keyboard or mouse',
           6: 'printer or camera', 7: 'wearable', 8: 'toy', 9: 'health'}
AUDIO = {1: 'headset', 2: 'hands-free', 4: 'microphone', 5: 'loudspeaker', 6: 'headphones', 7: 'portable audio',
         8: 'car audio', 9: 'set-top box', 10: 'hi-fi', 15: 'display'}


# --- the table, from BlueZ

def class_name(number):
    """What a classic device says it is"""
    major, minor = number >> 8 & 31, number >> 2 & 63
    return AUDIO.get(minor, CLASSES[4]) if major == 4 else CLASSES.get(major, '')


class Devices:
    """What BlueZ finds. Its messages arrive while wait() runs."""
    def __init__(self, bus=None, ask=None):
        self.bus = bus or Bus()
        self.table = ble.Table('type', GONE)
        self.found = {} # path: properties
        self.unit = choose_adapter(self.bus, ask=ask)
        self.adapter, self.settings = self.unit.path, self.unit.values
        self.runtime, self.journal = lifecycle.Runtime(), None
        for path, interfaces in self.bus.objects().items():
            self.added(path, interfaces)
        self.bus.listen(BLUEZ, OBJECTS, 'InterfacesAdded', lambda _path, values: self.added(*values))
        self.bus.listen(BLUEZ, PROPERTIES, 'PropertiesChanged', self.message)

    def call(self, path, interface, name, signature=None, *values):
        return self.bus.call(BLUEZ, path, interface, name, signature, *values)

    def start(self):
        """No pairing, also not if a device asks for it: there is nothing behind the path of the agent, so BlueZ
        gets an error for every question, and that means no."""
        try:
            self.runtime.lock((self.unit.radio, 'control'))
            self.journal = lifecycle.Journal(self.runtime, secrets.token_hex(16), 'bluetooth', self.unit)
        except Unavailable as e: # without a place for them it still can look around
            print('%s\nSo other tools are not kept away from the adapter meanwhile.' % e)
        if self.journal:
            self.journal.change('Pairable', False)
        self.call('/org/bluez', 'org.bluez.AgentManager1', 'RegisterAgent', '(os)', AGENT, 'NoInputNoOutput')
        self.call('/org/bluez', 'org.bluez.AgentManager1', 'RequestDefaultAgent', '(o)', AGENT)
        if self.journal and self.unit.get('Pairable'): # BlueZ switches it on for the first agent, and off after the last one
            self.unit.set('Pairable', False)

    def search(self, table, screen):
        """Fills the table until Ctrl+C. Returns False if Bluetooth was switched off."""
        self.table = table
        way, again = 'auto', 0
        if isinstance(table, ble.Trackers):
            way, again = 'le', 2
        elif isinstance(table, ble.Finder):
            way, again = ('le', 1) if 'LE' in self.device(table.key).get('kinds', ()) else ('bredr', 0)
        # With a limit for the signal BlueZ reports every change of it, not only big ones
        wanted = {'Transport': self.bus.variant('s', way), 'RSSI': self.bus.variant('n', -127)}
        try:
            self.call(self.adapter, ADAPTER, 'SetDiscoveryFilter', '(a{sv})', wanted)
            self.call(self.adapter, ADAPTER, 'StartDiscovery')
            while self.settings.get('Powered'):
                self.wait(again or 1)
                if screen:
                    ble.draw(table)
                if again and self.settings.get('Powered'):
                    # The chip reports a device once in 10 seconds, but anew after each start
                    self.stop()
                    try:
                        self.call(self.adapter, ADAPTER, 'StartDiscovery')
                    except BusError:
                        self.wait(1) # the message that Bluetooth was switched off may come later
                        if self.settings.get('Powered'):
                            raise
            return False
        except KeyboardInterrupt:
            return True
        finally:
            self.stop()

    def stop(self):
        """Ends the search, BlueZ forgets the strangers by itself."""
        try:
            self.call(self.adapter, ADAPTER, 'StopDiscovery')
        except BusError:
            pass # it is over already, for example because Bluetooth was switched off

    def close(self):
        """BlueZ removes the agent when this program ends. If there is no other one, it allows
        no pairing then in any case."""
        if self.journal:
            with lifecycle.undisturbed():
                if self.journal.restore() not in ('restored', 'not_required'):
                    print('Pairing could not be allowed again. Try it with: dkit bluetooth recover')
        self.runtime.unlock()

    def message(self, path, arguments):
        if arguments[0] == DEVICE:
            self.heard(path, arguments[1])
        elif path == self.adapter and arguments[0] == ADAPTER:
            self.settings.update(arguments[1])

    def added(self, path, interfaces):
        kinds = {name for word, name in (('Bearer.LE', 'LE'), ('Bearer.BREDR', 'classic'))
                 for i in interfaces if word in i}
        if DEVICE in interfaces or kinds:
            self.found.setdefault(path, {}).setdefault('kinds', set()).update(kinds)
            self.heard(path, interfaces.get(DEVICE, {}))

    def heard(self, path, changed):
        device = self.found.setdefault(path, {'kinds': set()})
        device.update(changed)
        if 'RSSI' not in device or 'Address' not in device:
            return # known from earlier, but not here
        if device.get('Class'):
            device['kinds'].add('classic')
        if device.get('AddressType') == 'random' or not device['kinds']:
            device['kinds'].add('LE')
        kind = 'both' if len(device['kinds']) > 1 else 'class' if 'classic' in device['kinds'] else 'LE'
        key = device['Address'].lower(), device.get('AddressType') == 'random'
        self.table.update(key, device['RSSI'], hint=class_name(device.get('Class', 0)), kind=kind,
                          opens=bool(device.get('Connectable', True)) or 'classic' in device['kinds'], info=information(device))

    def wait(self, seconds):
        self.bus.wait(seconds)

    def device(self, key):
        for device in self.found.values():
            if (device.get('Address', '').lower(), device.get('AddressType') == 'random') == key:
                return device
        return {}


# --- the report about one device

def information(device):
    """What BlueZ knows from the advertisements, in the form of ble.advertised()"""
    uuid = lambda text: text.lower() if short(text) is None else short(text)
    info = {'makers': {n: bytes(v) for n, v in device.get('ManufacturerData', {}).items()},
            'data': {uuid(u): bytes(v) for u, v in device.get('ServiceData', {}).items()},
            'services': [uuid(u) for u in device.get('UUIDs', [])]}
    name = clean(device.get('Name', '').encode('utf-8', 'replace'))
    for key, value in (('name', name), ('appearance', device.get('Appearance')), ('tx', device.get('TxPower'))):
        if value not in (None, '', 0):
            info[key] = value
    return info


def connect(kind, *arguments):
    """A connection does not always work at once."""
    for left in (1, 0):
        try:
            return kind(*arguments)
        except OSError:
            if not left:
                raise
            time.sleep(1)


def read_low_energy(key, report, seconds, info, state, adapter):
    print('\nConnecting over Bluetooth LE ...', flush=True)
    link = connect(LowEnergy, *key, adapter)
    try:
        ble.read_all(link, report, state)
        if link.encrypted():
            report.add('The connection was encrypted: this phone and the device were paired before,\n'
                       'so this does not show what a stranger can read.')
        elif state.get('found'):
            ble.check(key, info, state, report)
        if seconds and state.get('news'):
            ble.notifications(link, state['news'], seconds, report)
        elif seconds:
            report.add('\nIt has no notifications.')
    finally:
        link.close()


def read_classic(key, report, _seconds, _info, state, adapter):
    print('\nConnecting over classic Bluetooth ...', flush=True)
    link = connect(Classic, key[0], adapter)
    try:
        records = link.records()
        state['records'] = len(records)
        list_records(records, report)
    finally:
        link.close()


def look(devices, key, folder):
    state, reason = {}, None
    device = devices.device(key)
    kinds = device.get('kinds', set())
    seconds = 0
    if 'LE' in kinds and device.get('Connectable', True):
        try:
            seconds = ble.ask_seconds('phone')
        except (EOFError, KeyboardInterrupt):
            print()
            return
    report = ble.Report(folder, 'Bluetooth device %s (%s, %s)' % (
        key[0], ' and '.join(sorted(kinds)), 'random' if key[1] else 'public'), 'bt')
    s = Session('bluetooth', 'bluetooth', folder)
    try:
        info = information(device)
        more = [('Address', ble.address_kind(key))]
        if device.get('Class'):
            more.append(('Kind', '%s (0x%06x)' % (class_name(device['Class']) or 'unknown', device['Class'])))
        ble.announced(report, info, device.get('RSSI'), more)
        for kind, step in (('classic', read_classic), ('LE', read_low_energy)):
            if kind not in kinds:
                continue
            if kind == 'LE' and not device.get('Connectable', True):
                report.add('\nOver Bluetooth LE it only announces itself, it takes no connections.')
                continue
            try:
                step(key, report, seconds, info, state, devices.unit.address)
            except (ConnectionLost, AnswerLost, Refused) as e:
                reason = {'ConnectionLost': 'connection_lost', 'AnswerLost': 'no_answer'}.get(type(e).__name__, 'refused')
                report.add('\nNot complete: %s.' % {'ConnectionLost': 'the connection broke off. A device that insists on pairing does that',
                           'AnswerLost': 'it does not answer any more'}.get(type(e).__name__, str(e)))
            except OSError as e:
                reason = 'no_connection'
                report.add('\nNo connection (%s). It may be too far away, asleep, or connected to another device.'
                           % (e.strerror or 'no answer'))
    except KeyboardInterrupt:
        report.add('\nStopped.')
        reason = 'stopped'
    report.save()
    ble.note_report(s, report, state, reason)
    s.end('interrupted' if reason == 'stopped' else 'completed')
    print()


def which(names):
    print('There are several adapters:')
    return menus.Menu.which_adapter(names)


def table_of(folder, trackers):
    """The table until Ctrl+C, and then a look at single devices"""
    for number in (signal.SIGHUP, signal.SIGTERM): # so that close() also runs if the window is closed
        signal.signal(number, closed)
    screen = sys.stdout.isatty()
    devices = Devices(ask=which if sys.stdin.isatty() else None)

    def search(table, text):
        there = devices.search(table, screen)
        ble.result(table, screen, text)
        return there

    def find(key):
        with table.lock:
            name = ble.label(table.devices[key])
        if not search(ble.Finder(key, name), 'Search ended:'):
            sys.exit('\nBluetooth was switched off.')
        print()

    try:
        devices.start()
        table = ble.Trackers(ble.seen_trackers(folder)) if trackers else ble.Table('type', GONE)
        with Session('bluetooth', 'bluetooth', folder) as s:
            there = search(table, 'Trackers of this run:' if trackers else 'All devices of this run:')
            ble.note_scan(s, table, ble.keep(table, 'bluetooth-tags' if trackers else 'bluetooth', folder, not trackers))
        if not there:
            sys.exit('\nBluetooth was switched off.')
        if trackers:
            return
        keys = [key for key, _ in sorted(table.devices.items(), key=ble.order)]
        if keys and sys.stdin.isatty():
            print('\nLook at one of your own devices: the phone connects to it and reads what it gives away.')
            ble.choose(keys, lambda key: look(devices, key, folder), find)
    finally:
        devices.close()


def main(args):
    if args[:1] in (['--table'], ['--trackers']) and len(args) == 2:
        return cli.guarded(table_of, args[1], args[0] == '--trackers')
    if args[:1] == ['--menu'] and len(args) in (2, 3):
        return cli.guarded(menus.main, 'bluetooth', *args[1:])
    return cli.guarded(cli.command, 'bluetooth', args)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
