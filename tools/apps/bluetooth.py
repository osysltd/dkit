"""Table of the Bluetooth devices around, LE and classic, for the tool bluetooth.

python3 bluetooth.py [folder]. It uses the built-in adapter through BlueZ. After the table
a device can be chosen. Of an LE device it lists the services and reads every value it gives
away, of a classic one it asks which services there are (SDP). The report is also written to
a file in the folder (~/x23-data). It never pairs: it talks to the device itself, because
BlueZ would pair on its own when a value needs that. It writes to a device only if you ask
for notifications: that is a subscription, which is taken back at the end.
"""
import os
import signal
import socket
import struct
import sys
import time

from gi.repository import Gio, GLib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), '..', 'lib'))
import ble # pylint: disable=wrong-import-position
from ble import clean, short # pylint: disable=wrong-import-position

BLUEZ, ADAPTER, DEVICE = 'org.bluez', 'org.bluez.Adapter1', 'org.bluez.Device1'
PROPERTIES, OBJECTS = 'org.freedesktop.DBus.Properties', 'org.freedesktop.DBus.ObjectManager'
AGENT = '/x23/bluetooth'
GONE = 60 # BlueZ only reports changes, so a device may be quiet for longer than with the dongle
PATIENCE = 15 # seconds for one answer
CLASSES = {1: 'computer', 2: 'phone', 3: 'network', 4: 'audio/video', 5: 'keyboard or mouse',
           6: 'printer or camera', 7: 'wearable', 8: 'toy', 9: 'health'}
AUDIO = {1: 'headset', 2: 'hands-free', 4: 'microphone', 5: 'loudspeaker', 6: 'headphones', 7: 'portable audio',
         8: 'car audio', 9: 'set-top box', 10: 'hi-fi', 15: 'display'}
SERVICES = {
    0x1101: 'Serial Port', 0x1103: 'Dial-up Networking', 0x1104: 'IrMC Sync', 0x1105: 'Object Push',
    0x1106: 'File Transfer', 0x1108: 'Headset', 0x110A: 'Audio Source', 0x110B: 'Audio Sink',
    0x110C: 'Remote Control Target', 0x110D: 'Advanced Audio', 0x110E: 'Remote Control',
    0x110F: 'Remote Control Controller', 0x1112: 'Headset Gateway', 0x1115: 'Network User',
    0x1116: 'Network Access Point', 0x1117: 'Network Group', 0x111E: 'Hands-Free', 0x111F: 'Hands-Free Gateway',
    0x1124: 'Keyboard or Mouse (HID)', 0x112D: 'SIM Access', 0x112E: 'Phone Book Client',
    0x112F: 'Phone Book Server', 0x1130: 'Phone Book Access', 0x1131: 'Headset', 0x1132: 'Message Server',
    0x1133: 'Message Notification', 0x1134: 'Message Access', 0x1200: 'Device Identification',
    0x1203: 'Generic Audio', 0x1303: 'Video Source', 0x1304: 'Video Sink',
    0x1800: 'Generic Access', 0x1801: 'Generic Attribute', 0x1802: 'Immediate Alert', 0x1803: 'Link Loss',
    0x1804: 'Tx Power', 0x1805: 'Current Time', 0x1808: 'Glucose', 0x1809: 'Health Thermometer',
    0x180A: 'Device Information', 0x180D: 'Heart Rate', 0x180E: 'Phone Alert Status', 0x180F: 'Battery',
    0x1810: 'Blood Pressure', 0x1811: 'Alert Notification', 0x1812: 'Human Interface Device',
    0x1814: 'Running Speed and Cadence', 0x1816: 'Cycling Speed and Cadence', 0x1818: 'Cycling Power',
    0x1819: 'Location and Navigation', 0x181A: 'Environmental Sensing', 0x181B: 'Body Composition',
    0x181C: 'User Data', 0x181D: 'Weight Scale', 0x1822: 'Pulse Oximeter', 0x1826: 'Fitness Machine',
    0x1844: 'Volume Control', 0x184E: 'Audio Stream Control', 0x184F: 'Broadcast Audio Scan',
    0x1850: 'Published Audio Capabilities', 0x1855: 'Telephony and Media Audio',
    0xFE2C: 'Google Fast Pair', 0xFE59: 'Nordic Firmware Update', 0xFE95: 'Xiaomi', 0xFEF3: 'Google'}
VALUES = {
    0x2A00: 'Device Name', 0x2A01: 'Appearance', 0x2A04: 'Preferred Connection Parameters', 0x2A05: 'Service Changed',
    0x2A06: 'Alert Level', 0x2A07: 'Tx Power Level', 0x2A19: 'Battery Level', 0x2A1C: 'Temperature Measurement',
    0x2A23: 'System ID', 0x2A24: 'Model Number', 0x2A25: 'Serial Number', 0x2A26: 'Firmware Revision',
    0x2A27: 'Hardware Revision', 0x2A28: 'Software Revision', 0x2A29: 'Manufacturer Name',
    0x2A2A: 'Regulatory Certification', 0x2A2B: 'Current Time', 0x2A35: 'Blood Pressure Measurement',
    0x2A37: 'Heart Rate Measurement', 0x2A38: 'Body Sensor Location', 0x2A39: 'Heart Rate Control Point',
    0x2A4A: 'HID Information', 0x2A4B: 'Report Map', 0x2A4C: 'HID Control Point', 0x2A4D: 'Report',
    0x2A4E: 'Protocol Mode', 0x2A50: 'PnP ID', 0x2A6D: 'Pressure', 0x2A6E: 'Temperature', 0x2A6F: 'Humidity',
    0x2A9D: 'Weight Measurement', 0x2AA6: 'Central Address Resolution', 0x2AC9: 'Resolvable Private Address Only',
    0x2B29: 'Client Supported Features', 0x2B2A: 'Database Hash', 0x2B3A: 'Server Supported Features'}
REFUSED = {1: 'the device does not know it', 2: 'not readable', 5: 'only after pairing', 6: 'not supported',
           8: 'only with permission', 0x0A: 'not found', 0x0C: 'only after pairing', 0x0F: 'only after pairing'}


class Refused(Exception):
    def __init__(self, code):
        super().__init__('error 0x%02x' % code)
        self.code = code
        self.reason = REFUSED.get(code, 'error 0x%02x' % code)


class ConnectionLost(Exception):
    pass


class AnswerLost(Exception):
    """No answer in time. A late one could be taken for the next answer, so this ends the reading."""


def title(uuid, names):
    number = short(uuid)
    if number is None:
        return str(uuid)
    return '%s (0x%04X)' % (names[number], number) if number in names else '0x%04X' % number


# --- the table, from BlueZ

def class_name(number):
    """What a classic device says it is"""
    major, minor = number >> 8 & 31, number >> 2 & 63
    return AUDIO.get(minor, CLASSES[4]) if major == 4 else CLASSES.get(major, '')


def hint(device):
    """Something to recognize a device without a name by"""
    kind = class_name(device.get('Class', 0)) or ble.KINDS.get(device.get('Appearance', 0) >> 6, '')
    if kind and kind != ble.KINDS[0]:
        return kind
    for number in device.get('ManufacturerData', {}):
        return ble.MAKERS.get(number, 'maker 0x%04x' % number)
    for uuid in [*device.get('ServiceData', {}), *device.get('UUIDs', [])]:
        if short(uuid) in ble.SERVICES:
            return ble.SERVICES[short(uuid)]
    return ''


class Devices:
    """What BlueZ finds. Its messages arrive while wait() runs."""
    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        self.table = ble.Table('type', GONE)
        self.found = {} # path: properties
        self.restore = False
        objects = self.call('/', OBJECTS, 'GetManagedObjects')[0]
        self.adapter = next((path for path in sorted(objects) if ADAPTER in objects[path]), None)
        if not self.adapter:
            raise LookupError('There is no Bluetooth adapter.')
        self.settings = objects[self.adapter][ADAPTER]
        if not self.settings.get('Powered'):
            raise LookupError('Bluetooth is off. Switch it on in the settings and start again.')
        for path, interfaces in objects.items():
            self.added(path, interfaces)
        for interface, name, what in ((OBJECTS, 'InterfacesAdded', lambda a: self.added(*a)),
                                      (PROPERTIES, 'PropertiesChanged', None)):
            self.bus.signal_subscribe(BLUEZ, interface, name, None, None, Gio.DBusSignalFlags.NONE,
                                      self.message, what)

    def call(self, path, interface, name, signature=None, *values):
        arguments = GLib.Variant(signature, values) if signature else None
        return self.bus.call_sync(BLUEZ, path, interface, name, arguments, None,
                                  Gio.DBusCallFlags.NONE, 10000, None).unpack()

    def pairable(self, value):
        self.call(self.adapter, PROPERTIES, 'Set', '(ssv)', ADAPTER, 'Pairable', GLib.Variant('b', value))

    def start(self):
        # No pairing, also not if a device asks for it: there is nothing behind the path of
        # the agent, so BlueZ gets an error for every question, and that means no.
        self.call('/org/bluez', 'org.bluez.AgentManager1', 'RegisterAgent', '(os)', AGENT, 'NoInputNoOutput')
        self.call('/org/bluez', 'org.bluez.AgentManager1', 'RequestDefaultAgent', '(o)', AGENT)
        self.restore = bool(self.settings.get('Pairable'))
        self.pairable(False)
        self.call(self.adapter, ADAPTER, 'SetDiscoveryFilter', '(a{sv})', {'Transport': GLib.Variant('s', 'auto')})
        self.call(self.adapter, ADAPTER, 'StartDiscovery')

    def stop(self):
        """Ends the search, BlueZ forgets the strangers by itself."""
        try:
            self.call(self.adapter, ADAPTER, 'StopDiscovery')
        except GLib.Error:
            pass # it is over already, for example because Bluetooth was switched off

    def close(self):
        """BlueZ removes the agent when this program ends. If there is no other one, it allows
        no pairing then in any case."""
        if self.restore:
            try:
                self.pairable(True)
            except GLib.Error as e:
                print('Pairing could not be allowed again: ' + e.message)

    def message(self, _bus, _sender, path, _interface, _name, arguments, what):
        arguments = arguments.unpack()
        if what:
            what(arguments)
        elif arguments[0] == DEVICE:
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
        self.table.update(key, device['RSSI'], clean(device.get('Name', '').encode('utf-8', 'replace')), hint(device),
                          bool(device.get('Connectable', True)) or 'classic' in device['kinds'], kind)

    def wait(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            while GLib.MainContext.default().iteration(False):
                pass
            time.sleep(0.05)

    def device(self, key):
        for device in self.found.values():
            if (device.get('Address', '').lower(), device.get('AddressType') == 'random') == key:
                return device
        return {}


# --- connections: both kinds of questions go over L2CAP

class Link:
    """A connection that never asks for encryption, so it cannot start a pairing."""
    def __init__(self, address, port=0, channel=0, kind=socket.BDADDR_BREDR):
        self.socket = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
        self.socket.settimeout(15)
        try:
            if channel: # the kernel needs to know that it is LE
                self.socket.bind((socket.BDADDR_ANY, 0, channel, socket.BDADDR_LE_PUBLIC))
            self.socket.connect((address, port, channel, kind))
        except BaseException:
            self.socket.close()
            raise

    def close(self):
        self.socket.close()

    def send(self, data):
        try:
            self.socket.send(data)
        except OSError as e:
            raise ConnectionLost from e

    def receive(self, end):
        """The next packet, until this time"""
        left = end - time.monotonic()
        if left <= 0:
            raise AnswerLost
        self.socket.settimeout(left)
        try:
            data = self.socket.recv(65535)
        except TimeoutError as e: # with a number it comes from the kernel: the device is gone
            raise (ConnectionLost if e.errno else AnswerLost) from e
        except OSError as e:
            raise ConnectionLost from e
        if not data:
            raise ConnectionLost
        return data


class Item:
    """A service, a characteristic or a description, with the names the report uses"""
    def __init__(self, **values):
        self.__dict__.update(values)


def uuid_text(raw):
    """A UUID as LE sends it, last byte first"""
    text = raw[::-1].hex()
    return text if len(raw) == 2 else '-'.join((text[:8], text[8:12], text[12:16], text[16:20], text[20:]))


class LowEnergy(Link):
    """Reads the services and values of an LE device. It only sends questions."""
    def __init__(self, address, random):
        self.news = [] # notifications: number of the value, contents
        super().__init__(address, 0, 4, socket.BDADDR_LE_RANDOM if random else socket.BDADDR_LE_PUBLIC)

    def ask(self, question):
        self.send(question)
        end = time.monotonic() + PATIENCE
        while True:
            data = self.receive(end)
            if data[0] == question[0] + 1:
                return data[1:]
            if data[0] == 1 and len(data) >= 5 and data[1] == question[0]:
                raise Refused(data[4])
            self.other(data)

    def other(self, data):
        """What the device sends without a question"""
        if data[0] in (0x1B, 0x1D) and len(data) > 2:
            self.news.append((struct.unpack_from('<H', data, 1)[0], data[3:]))
        if data[0] == 0x1D:
            self.send(b'\x1e') # received
        elif data[0] == 2:
            self.send(b'\x03\x17\x00') # the smallest packets, 23 bytes
        elif not data[0] & 0x41 and data[0] != 0x1E: # the device asks for values of this phone
            handle = data[1:3] if len(data) > 2 else b'\0\0'
            self.send(b'\x01' + data[:1] + handle + (b'\x0a' if data[0] in (4, 6, 8, 16) else b'\x06'))

    def subscribe(self, handle, value):
        """The only thing this program ever writes: 1 notify, 2 indicate, 0 nothing any more"""
        self.ask(struct.pack('<BHH', 0x12, handle, value))

    def listen(self, end):
        """The notifications until this time, each as soon as it is there"""
        while True:
            while self.news:
                yield self.news.pop(0)
            try:
                self.other(self.receive(end))
            except AnswerLost:
                return

    def entries(self, code, first, last, kind):
        """All answers to a question about a range of handles: (first bytes, rest) of each entry"""
        while first <= last:
            try:
                data = self.ask(struct.pack('<BHH', code, first, last) + kind)
            except Refused as e:
                if e.code == 0x0A:
                    return # there are no more
                raise
            if code == 4: # format instead of a length
                size = {1: 4, 2: 18}.get(data[0] if data else 0, 0)
            else:
                size = data[0] if data else 0
            data = data[1:]
            if size < 4 or len(data) < size:
                return
            top = 0
            for i in range(0, len(data) - size + 1, size):
                entry = data[i:i + size]
                handle = struct.unpack_from('<H', entry, 2 if code == 16 else 0)[0]
                top = max(top, handle)
                yield entry
            if top < first:
                return # it goes round in circles
            first = top + 1

    def services(self):
        for entry in list(self.entries(16, 1, 0xFFFF, b'\x00\x28')):
            first, last = struct.unpack_from('<HH', entry)
            uuid = uuid_text(entry[4:]) if len(entry) in (6, 20) else '?'
            yield Item(name=title(uuid, SERVICES), characteristics=lambda a=first, b=last: self.values(a, b))

    def values(self, first, last):
        found = [e for e in self.entries(8, first, last, b'\x03\x28') if len(e) in (7, 21)]
        for i, entry in enumerate(found):
            _, rights, handle = struct.unpack_from('<HBH', entry)
            uuid = uuid_text(entry[5:])
            end = struct.unpack_from('<H', found[i + 1])[0] - 1 if i + 1 < len(found) else last
            yield Item(uuid=uuid, name=title(uuid, VALUES), properties=rights, value_handle=handle,
                       descriptors=lambda a=handle + 1, b=end: self.descriptions(a, b))

    def descriptions(self, first, last):
        try:
            for entry in list(self.entries(4, first, last, b'')):
                yield Item(type_uuid=uuid_text(entry[2:]), handle=struct.unpack_from('<H', entry)[0])
        except Refused:
            return

    def read(self, handle, long=False):
        value = self.ask(struct.pack('<BH', 10, handle))
        while long and len(value) and len(value) % 22 == 0 and len(value) < 512:
            try:
                more = self.ask(struct.pack('<BHH', 12, handle, len(value)))
            except Refused:
                break # it was complete
            if not more:
                break
            value += more
        return value

    def encrypted(self):
        """The device can switch encryption on if it was paired with this phone before."""
        try:
            return self.socket.getsockopt(274, 4, 2)[0] > 1 # SOL_BLUETOOTH, BT_SECURITY
        except OSError:
            return False


# --- classic: the list of services (SDP)

def element(data, at=0, depth=0):
    """One value of an SDP answer and where the next one starts. ('uuid', text), numbers, bytes, lists"""
    if at >= len(data) or depth > 8:
        raise ValueError
    kind, size = data[at] >> 3, data[at] & 7
    at += 1
    if size < 5:
        length = 0 if kind == 0 else 1 << size
    else:
        width = 1 << (size - 5)
        length = int.from_bytes(data[at:at + width], 'big')
        at += width
    end = at + length
    if end > len(data):
        raise ValueError
    raw = data[at:end]
    if kind in (6, 7):
        items = []
        while at < end:
            item, at = element(data[:end], at, depth + 1)
            items.append(item)
        return items, end
    if kind == 3:
        text = raw.hex()
        if length == 4:
            text = '%s-0000-1000-8000-00805f9b34fb' % text
        elif length == 16:
            text = '-'.join((text[:8], text[8:12], text[12:16], text[16:20], text[20:]))
        return ('uuid', text), end
    if kind in (1, 5):
        return int.from_bytes(raw, 'big'), end
    if kind == 2:
        return int.from_bytes(raw, 'big', signed=True), end
    return raw, end


class Classic(Link):
    """Asks a classic device for its services, this needs no pairing."""
    def __init__(self, address):
        super().__init__(address, 1)

    def ask(self, group):
        """The records with this number in them, each as {attribute: value}"""
        answer, more, number = b'', b'\0', 0
        pattern = b'\x35\x03\x19' + struct.pack('>H', group)
        while len(answer) < 1 << 17 and number < 2000:
            number += 1
            question = pattern + b'\xff\xff' + b'\x35\x05\x0a\x00\x00\xff\xff' + more
            self.send(struct.pack('>BHH', 6, number, len(question)) + question)
            end = time.monotonic() + PATIENCE
            while True:
                data = self.receive(end)
                if len(data) >= 7 and struct.unpack_from('>H', data, 1)[0] == number:
                    break
            if data[0] != 7:
                raise Refused(data[6])
            size = struct.unpack_from('>H', data, 5)[0]
            answer += data[7:7 + size]
            more = data[7 + size:]
            if not size or len(more) < 2 or not more[0]:
                break
        try:
            records = element(answer)[0]
        except ValueError:
            return []
        return [dict(zip(r[::2], r[1::2])) for r in records if isinstance(r, list) and len(r) % 2 == 0
                and all(isinstance(key, int) for key in r[::2])] if isinstance(records, list) else []

    def records(self):
        found = {}
        for group in (0x1002, 0x0100, 0x1200): # public ones, all with L2CAP, identification
            for record in self.ask(group):
                key = record.get(0)
                found.setdefault(key if isinstance(key, int) else len(found) + (1 << 32), record)
        return list(found.values())


def uuids(value):
    """The UUIDs in a list, also in lists in it"""
    if isinstance(value, tuple):
        return [value[1]]
    return [u for item in value for u in uuids(item)] if isinstance(value, list) else []


def way(value):
    """How a service is reached, from its list of protocols"""
    out = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, list) and item and isinstance(item[0], tuple):
            protocol = short(item[0][1])
            number = item[1] if len(item) > 1 and isinstance(item[1], int) else None
            if protocol == 3 and number is not None:
                out.append('RFCOMM channel %d' % number)
            elif protocol == 0x0100 and number is not None:
                out.append('L2CAP port 0x%04x' % number)
    return ', '.join(out)


def list_records(records, report):
    for record in records:
        kinds = uuids(record.get(1, []))
        report.add('\n' + (', '.join(title(u, SERVICES) for u in kinds[:3]) or 'Service without a kind'))
        for key, name in ((0x0100, 'name'), (0x0101, 'about'), (0x0102, 'provider')):
            if isinstance(record.get(key), bytes) and clean(record[key].rstrip(b'\0')):
                report.add('  %s: %s' % (name, clean(record[key].rstrip(b'\0'))))
        path = way(record.get(4))
        if path:
            report.add('  over: ' + path)
        for profile in record.get(9) if isinstance(record.get(9), list) else []:
            if isinstance(profile, list) and len(profile) > 1 and isinstance(profile[0], tuple) and isinstance(profile[1], int):
                report.add('  profile: %s, version %d.%d' % (title(profile[0][1], SERVICES), profile[1] >> 8, profile[1] & 255))
        numbers = [record.get(k) for k in (0x0201, 0x0202, 0x0203)]
        if 0x1200 in [short(u) for u in kinds] and all(isinstance(n, int) for n in numbers):
            source = record.get(0x0205)
            source = {1: 'Bluetooth', 2: 'USB'}.get(source if isinstance(source, int) else 0, 'unknown')
            report.add('  %s maker 0x%04x, product 0x%04x, version 0x%04x' % (source, *numbers))
    report.add('\nServices: %d' % len(records))


# --- the report about one device

def announced(device, report):
    """What it tells everybody, this needs no connection"""
    report.add('\nWhat it announces:')
    name = clean(device.get('Name', '').encode('utf-8', 'replace'))
    lines = [('Name', name or '-'), ('Signal', '%d dBm' % device['RSSI'] if 'RSSI' in device else '-')]
    if device.get('Class'):
        lines.append(('Kind', '%s (0x%06x)' % (class_name(device['Class']) or 'unknown', device['Class'])))
    if device.get('Appearance'):
        lines.append(('Appearance', ble.show(struct.pack('<H', device['Appearance']), 'kind')))
    for number, value in device.get('ManufacturerData', {}).items():
        lines.append(('Maker', '%s: %s' % (ble.MAKERS.get(number, '0x%04x' % number), bytes(value).hex(' '))))
    for uuid, value in device.get('ServiceData', {}).items():
        lines.append(('Data', '%s: %s' % (title(uuid, SERVICES), bytes(value).hex(' '))))
    for uuid in device.get('UUIDs', []):
        lines.append(('Service', title(uuid, SERVICES)))
    for name, text in lines:
        report.add('  %-14s %s' % (name, text))


def connect(kind, *arguments):
    """A connection does not always work at once."""
    for left in (1, 0):
        try:
            return kind(*arguments)
        except OSError:
            if not left:
                raise
            time.sleep(1)


def pulse(value):
    """Heart rate, the number is one or two bytes long"""
    if len(value) < 2 or value[0] & 1 and len(value) < 3:
        return ble.show(value)
    return '%d per minute  %s' % (value[1] | (value[2] << 8 if value[0] & 1 else 0), value.hex(' '))


def notifications(link, found, seconds, report):
    """Subscribes to everything the device offers, shows what comes and takes it back."""
    report.add('\nNotifications, for %d seconds:' % seconds)
    names, handles = {}, []
    try:
        for c, handle in found:
            if not c.properties & 0x30:
                continue
            try:
                link.subscribe(handle, 1 if c.properties & 0x10 else 2)
                handles.append(handle)
                names[c.value_handle] = c
            except Refused as e:
                report.add('  %s: %s' % (c.name, e.reason))
        print('  Subscribed to %d of %d. Ctrl+C ends it.' % (len(handles), len(found)), flush=True)
        start, count = time.monotonic(), 0
        for number, value in link.listen(start + seconds) if handles else ():
            c = names.get(number)
            if not c:
                continue
            count += 1
            how = ble.ABOUT.get(short(c.uuid), ('', ''))[1]
            text = pulse(value) if short(c.uuid) == 0x2A37 else ble.show(value, how)
            report.add('  %5.1f s  %s\n           %s' % (time.monotonic() - start, c.name, text))
        report.add('  Received: %d' % count)
    except KeyboardInterrupt:
        report.add('  Stopped.')
    for handle in handles:
        try:
            link.subscribe(handle, 0)
        except Refused:
            pass # it also ends with the connection


def read_low_energy(key, report, seconds):
    print('\nConnecting over Bluetooth LE ...', flush=True)
    link = connect(LowEnergy, *key)
    try:
        state = {}
        ble.read_all(link, report, state)
        if seconds and state.get('news'):
            notifications(link, state['news'], seconds, report)
        elif seconds:
            report.add('\nIt has no notifications.')
        if link.encrypted():
            report.add('The connection was encrypted: this phone and the device were paired before.')
    finally:
        link.close()


def read_classic(key, report, _seconds=0):
    print('\nConnecting over classic Bluetooth ...', flush=True)
    link = connect(Classic, key[0])
    try:
        list_records(link.records(), report)
    finally:
        link.close()


def ask_seconds():
    """How long to wait for notifications, 0 without them"""
    while True:
        answer = input('Also wait for notifications, like a pulse? The phone subscribes to them,\n'
                       'this writes a setting to the device. Seconds, or Enter = no: ').strip()
        if not answer:
            return 0
        if answer.isdecimal() and 0 < int(answer) <= 3600:
            return int(answer)
        print('Type a number from 1 to 3600.')


def look(devices, key, folder):
    device = devices.device(key)
    kinds = device.get('kinds', set())
    seconds = 0
    if 'LE' in kinds and device.get('Connectable', True):
        try:
            seconds = ask_seconds()
        except (EOFError, KeyboardInterrupt):
            print()
            return
    report = ble.Report(folder, 'Bluetooth device %s (%s, %s)' % (
        key[0], ' and '.join(sorted(kinds)), 'random' if key[1] else 'public'), 'bt')
    try:
        announced(device, report)
        for kind, step in (('classic', read_classic), ('LE', read_low_energy)):
            if kind not in kinds:
                continue
            if kind == 'LE' and not device.get('Connectable', True):
                report.add('\nOver Bluetooth LE it only announces itself, it takes no connections.')
                continue
            try:
                step(key, report, seconds)
            except (ConnectionLost, AnswerLost, Refused) as e:
                report.add('\nNot complete: %s.' % {'ConnectionLost': 'the connection broke off. A device that insists on pairing does that',
                           'AnswerLost': 'it does not answer any more'}.get(type(e).__name__, str(e)))
            except OSError as e:
                report.add('\nNo connection (%s). It may be too far away, asleep, or connected to another device.'
                           % (e.strerror or 'no answer'))
    except KeyboardInterrupt:
        report.add('\nStopped.')
    report.save()
    print()


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser('~/x23-data')
    for number in (signal.SIGHUP, signal.SIGTERM): # so that close() also runs if the window is closed
        signal.signal(number, lambda *_: sys.exit(1))
    screen = sys.stdout.isatty()
    try:
        devices = Devices()
    except (LookupError, GLib.Error) as e:
        sys.exit(getattr(e, 'message', None) or e.args[0])
    try:
        lost = False
        try:
            devices.start()
            while devices.settings.get('Powered'):
                devices.wait(1)
                if screen:
                    ble.draw(devices.table)
            lost = True
        except KeyboardInterrupt:
            pass
        devices.stop()
        ble.result(devices.table, screen)
        if lost:
            sys.exit('\nBluetooth was switched off.')
        keys = [key for key, _ in sorted(devices.table.devices.items(), key=ble.order)]
        if keys and sys.stdin.isatty():
            print('\nLook at one of your own devices: the phone connects to it and reads what it gives away.')
            ble.choose(keys, lambda key: look(devices, key, folder))
    except GLib.Error as e:
        sys.exit('Bluetooth does not work: ' + e.message)
    finally:
        devices.close()


if __name__ == '__main__':
    main()
