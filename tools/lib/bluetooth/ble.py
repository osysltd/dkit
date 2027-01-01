"""Used by BLE Radio and Bluetooth Audit, everything that does not depend on the adapter:
what an advertisement says, the table of devices, trackers, the search by signal, the saved
scans, and the report about one device with every value it gives away.

python3 ble.py folder shows the saved scans."""
import json
import os
import pathlib
import re
import shutil
import sys
import threading
import time
import unicodedata

if __name__ == '__main__': # started as a program, not imported
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib import store # pylint: disable=wrong-import-position
from lib.bluetooth import advertisements # pylint: disable=wrong-import-position

MAKERS = {
    0x0002: 'Intel', 0x0006: 'Microsoft', 0x000D: 'Texas Instruments', 0x000F: 'Broadcom', 0x001D: 'Qualcomm',
    0x0046: 'MediaTek', 0x004C: 'Apple', 0x0057: 'Harman', 0x0059: 'Nordic Semiconductor', 0x0065: 'HP',
    0x006B: 'Polar', 0x0075: 'Samsung', 0x0078: 'Nike', 0x0087: 'Garmin', 0x009E: 'Bose', 0x00C4: 'LG',
    0x00CC: 'Beats', 0x00D1: 'Polar', 0x00E0: 'Google', 0x0103: 'Bang & Olufsen', 0x012D: 'Sony',
    0x0157: 'Huami', 0x0171: 'Amazon', 0x0180: 'Gigaset', 0x01AB: 'Meta', 0x01DA: 'Logitech', 0x022B: 'Tesla',
    0x027D: 'Huawei', 0x02D5: 'Omron', 0x02E5: 'Espressif', 0x02F2: 'GoPro', 0x038F: 'Xiaomi',
    0x0494: 'Sennheiser', 0x0499: 'Ruuvi', 0x04D8: 'Fujifilm', 0x0553: 'Nintendo', 0x05A7: 'Sonos',
    0x0600: 'iRobot', 0x067C: 'Tile', 0x0822: 'Adafruit', 0x08A4: 'Realme', 0x08AA: 'DJI'}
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
    0xFCB2: 'Tracker', 0xFCD2: 'BTHome sensor', 0xFD5A: 'Samsung SmartTag', 0xFD69: 'Samsung Find',
    0xFD6F: 'Exposure notification', 0xFE2C: 'Google Fast Pair', 0xFE33: 'Chipolo tag',
    0xFE59: 'Nordic Firmware Update', 0xFE95: 'Xiaomi', 0xFEAA: 'Eddystone beacon', 0xFEEC: 'Tile tag',
    0xFEED: 'Tile tag', 0xFEF3: 'Google',
    '6e400001-b5a3-f393-e0a9-e50e24dcca9e': 'Nordic UART', '03b80e5a-ede8-4b33-a751-6ce34ec4c700': 'MIDI',
    '7905f431-b5ce-4e99-a40f-4b1e122d00d0': 'Apple Notifications',
    '00001530-1212-efde-1523-785feabcd123': 'Nordic Firmware Update'}
# What a device says about itself: number of the characteristic, name, how to show it
ABOUT = {0x2A00: ('Name', 'text'), 0x2A01: ('Appearance', 'kind'), 0x2A24: ('Model', 'text'),
         0x2A25: ('Serial number', 'text'), 0x2A26: ('Firmware', 'text'), 0x2A27: ('Hardware', 'text'),
         0x2A28: ('Software', 'text'), 0x2A29: ('Manufacturer', 'text'), 0x2A23: ('System ID', 'hex'),
         0x2A50: ('PnP ID', 'pnp'), 0x2A19: ('Battery', 'percent')}
RIGHTS = ((0x02, 'read'), (0x04, 'write'), (0x08, 'write'), (0x10, 'notify'), (0x20, 'indicate'))
KINDS = {0: 'not given', 1: 'phone', 2: 'computer', 3: 'watch', 4: 'clock', 5: 'display', 6: 'remote control',
         7: 'glasses', 8: 'tag', 9: 'key ring', 10: 'media player', 11: 'barcode scanner', 12: 'thermometer',
         13: 'heart rate sensor', 14: 'blood pressure monitor', 15: 'keyboard, mouse or gamepad',
         16: 'glucose meter', 17: 'running sensor', 18: 'cycling sensor', 21: 'sensor', 22: 'light',
         37: 'audio device', 49: 'pulse oximeter', 50: 'scale'}
CONFIGS = (0x2902, 0x2903) # descriptions of a value that only hold our own settings
SCREEN = 32 # bytes of a value on the screen, the file has all
GONE = 30 # seconds without a packet until a device leaves the table

def clean(name):
    """The name as text. It comes from a stranger, so nothing that controls the terminal."""
    text = name.decode('utf-8', 'replace')
    return ''.join(c for c in text if c.isprintable()).strip()


def width(text):
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in text)


def fit(text, size):
    """The text in exactly this many columns."""
    if width(text) > size:
        while text and width(text) > size - 1:
            text = text[:-1]
        text += '~'
    return text + ' ' * (size - width(text))


# --- what a device announces

def advertised(data):
    """The fields of an advertisement: {name, short, appearance, flags, tx, makers, services, data}.
    Services are numbers, the maker's own ones are text."""
    info = {'makers': {}, 'services': [], 'data': {}}
    while len(data) > 1 and 0 < data[0] < len(data):
        what, value = data[1], data[2:1 + data[0]]
        if what == 0x08:
            info['short'] = clean(value)
        elif what == 0x09:
            info['name'] = clean(value)
        elif what == 0x01 and value:
            info['flags'] = value[0]
        elif what == 0x0A and len(value) == 1:
            info['tx'] = int.from_bytes(value, 'little', signed=True)
        elif what == 0x19 and len(value) == 2:
            info['appearance'] = int.from_bytes(value, 'little')
        elif what == 0xFF and len(value) > 1:
            info['makers'][value[0] | value[1] << 8] = bytes(value[2:])
        elif what in (0x02, 0x03):
            info['services'] += [value[i] | value[i + 1] << 8 for i in range(0, len(value) - 1, 2)]
        elif what in (0x06, 0x07):
            info['services'] += [uuid_text(value[i:i + 16]) for i in range(0, len(value) - 15, 16)]
        elif what == 0x16 and len(value) > 1:
            info['data'][value[0] | value[1] << 8] = bytes(value[2:])
        elif what == 0x21 and len(value) > 15:
            info['data'][uuid_text(value[:16])] = bytes(value[16:])
        data = data[1 + data[0]:]
    return info


def join(old, new):
    """Adds what one more packet says: the name and the data often come in different ones."""
    for key, value in new.items():
        if isinstance(value, dict):
            old[key] = {**old.get(key, {}), **value}
        elif isinstance(value, list):
            old[key] = list(dict.fromkeys([*old.get(key, []), *value]))
        elif value not in (None, ''):
            old[key] = value
    return old


def pack(info):
    """The fields as they go into a file: bytes as hex"""
    return {k: {str(n): bytes(d).hex() for n, d in v.items()} if isinstance(v, dict) else v for k, v in info.items()}


def unpack(info):
    return {k: {int(n) if n.isdigit() else n: bytes.fromhex(d) for n, d in v.items()} if isinstance(v, dict) else v
            for k, v in info.items()}


def uuid_text(raw):
    """A UUID as LE sends it, last byte first"""
    text = bytes(raw[::-1]).hex()
    return text if len(raw) == 2 else '-'.join((text[:8], text[8:12], text[12:16], text[16:20], text[20:]))


def title(uuid, names):
    number = short(uuid) if not isinstance(uuid, int) else uuid
    if number is None:
        name = names.get(str(uuid).lower())
        return '%s (%s)' % (name, uuid) if name else str(uuid)
    return '%s (0x%04X)' % (names[number], number) if number in names else '0x%04X' % number


def changes(key):
    """Does this address change by itself? Only a random one whose first two bits are 11 is fixed."""
    address, random = key
    return bool(random) and int(address[:2], 16) >> 6 != 3


def address_kind(key):
    return 'changing' if changes(key) else 'random but fixed' if key[1] else 'public, fixed'


def tracker(info):
    """(kind, away from its owner or None if it does not say) of a tag made to be found, or None"""
    apple, data = info['makers'].get(0x4C, b''), info['data']
    if len(apple) > 2 and apple[0] == 0x12: # the network Find My
        kind = {0x10: 'AirTag or similar', 0x18: 'AirPods'}.get(apple[2] & 0x18, 'Apple Find My')
        return kind, apple[1] == 0x19
    samsung = data.get(0xFD5A, b'')
    if samsung and samsung[0] & 0xF8 == 0x10:
        return 'SmartTag', {1: None, 2: True, 3: True}.get(samsung[0] & 7, False)
    if data.get(0xFEAA, b'')[:1] in (b'\x40', b'\x41'):
        return 'Google Find Hub tag', data[0xFEAA][0] == 0x41
    if len(data.get(0xFCB2, b'')) > 1: # the common format of Apple and Google
        return {1: 'Apple Find My', 2: 'Google Find Hub tag'}.get(data[0xFCB2][0], 'Tracker'), not data[0xFCB2][1] & 1
    for number, kind in ((0xFEED, 'Tile'), (0xFEEC, 'Tile'), (0xFE33, 'Chipolo')):
        if number in data or number in info['services']:
            return kind, None
    return None


BTHOME = { # number: bytes, with a sign, factor, name, unit
    0x00: (1, 0, 0, '', ''), 0x01: (1, 0, 1, 'battery', '%'), 0x02: (2, 1, .01, 'temperature', '°C'),
    0x03: (2, 0, .01, 'humidity', '%'), 0x04: (3, 0, .01, 'pressure', 'hPa'), 0x05: (3, 0, .01, 'light', 'lx'),
    0x06: (2, 0, .01, 'mass', 'kg'), 0x08: (2, 1, .01, 'dew point', '°C'), 0x09: (1, 0, 1, 'count', ''),
    0x0A: (3, 0, .001, 'energy', 'kWh'), 0x0B: (3, 0, .01, 'power', 'W'), 0x0C: (2, 0, .001, 'voltage', 'V'),
    0x0D: (2, 0, 1, 'PM2.5', 'µg/m³'), 0x0E: (2, 0, 1, 'PM10', 'µg/m³'), 0x10: (1, 0, 1, 'power on', ''),
    0x11: (1, 0, 1, 'open', ''), 0x12: (2, 0, 1, 'CO2', 'ppm'), 0x13: (2, 0, 1, 'TVOC', 'µg/m³'),
    0x14: (2, 0, .01, 'moisture', '%'), 0x15: (1, 0, 1, 'battery low', ''), 0x1A: (1, 0, 1, 'door open', ''),
    0x21: (1, 0, 1, 'motion', ''), 0x2D: (1, 0, 1, 'window open', ''), 0x2E: (1, 0, 1, 'humidity', '%'),
    0x2F: (1, 0, 1, 'moisture', '%'), 0x3A: (1, 0, 1, 'button', ''), 0x45: (2, 1, .1, 'temperature', '°C')}
URLS = ('http://www.', 'https://www.', 'http://', 'https://')
ENDS = ('.com/', '.org/', '.edu/', '.net/', '.info/', '.biz/', '.gov/', '.com', '.org', '.edu', '.net', '.info', '.biz', '.gov')


def bthome(data):
    if not data or data[0] >> 5 != 2:
        return None
    if data[0] & 1:
        return 'BTHome', [('BTHome', 'the values are encrypted')]
    found, at = [], 1
    while at < len(data) and data[at] in BTHOME:
        size, sign, factor, name, unit = BTHOME[data[at]]
        raw = data[at + 1:at + 1 + size]
        if len(raw) < size:
            break
        at += 1 + size
        if name:
            found.append((name, ('%.4g %s' % (int.from_bytes(raw, 'little', signed=bool(sign)) * factor, unit)).strip()))
    return ' '.join(['BTHome', *(text.replace(' ', '') for _, text in found[:2])]), found


def ruuvi(data):
    if len(data) < 18 or data[0] != 5:
        return None
    found = []
    number = lambda at, sign=False: int.from_bytes(data[at:at + 2], 'big', signed=sign)
    if number(1) != 0x8000:
        found.append(('temperature', '%.2f °C' % (number(1, True) * .005)))
    if number(3) != 0xFFFF:
        found.append(('humidity', '%.1f %%' % (number(3) * .0025)))
    if number(5) != 0xFFFF:
        found.append(('pressure', '%.1f hPa' % ((number(5) + 50000) / 100)))
    if number(13) >> 5 != 2047:
        found.append(('battery', '%.2f V' % (((number(13) >> 5) + 1600) / 1000)))
    return ' '.join(['RuuviTag', *(text.replace(' ', '') for _, text in found[:2])]), found


def eddystone(data):
    kind = data[0] if data else None
    if kind == 0x00 and len(data) >= 18:
        return 'Eddystone beacon', [('network', data[2:12].hex()), ('beacon', data[12:18].hex())]
    if kind == 0x10 and len(data) > 3 and data[2] < 4:
        url = URLS[data[2]] + ''.join(ENDS[b] if b < 14 else chr(b) if 32 < b < 127 else '' for b in data[3:])
        return 'Eddystone beacon', [('web page', url)]
    if kind == 0x20 and len(data) >= 14 and data[1] == 0:
        big = lambda a, b: int.from_bytes(data[a:b], 'big')
        found = [('battery', '%.2f V' % (big(2, 4) / 1000))] if big(2, 4) else []
        if big(4, 6) != 0x8000:
            found.append(('temperature', '%.1f °C' % (int.from_bytes(data[4:6], 'big', signed=True) / 256)))
        return 'Eddystone beacon', found + [('runs for', '%.1f days' % (big(10, 14) / 864000))]
    return None


def beacon(info):
    """(short text, [(name, value)]) of a beacon or sensor that tells its values to everybody, or None"""
    apple, data = info['makers'].get(0x4C, b''), info['data']
    if apple[:2] == b'\x02\x15' and len(apple) == 23:
        return 'iBeacon', [('network', uuid_text(apple[2:18][::-1])), ('beacon', '%d / %d' % (
            int.from_bytes(apple[18:20], 'big'), int.from_bytes(apple[20:22], 'big')))]
    return ruuvi(info['makers'].get(0x0499, b'')) or bthome(data.get(0xFCD2, b'')) or eddystone(data.get(0xFEAA, b''))


def recognize(info):
    """Something to recognize a device without a name by"""
    found = tracker(info) or beacon(info)
    if found:
        return found[0]
    kind = KINDS.get(info.get('appearance', 0) >> 6, '')
    if kind and kind != KINDS[0]:
        return kind
    for number in info['makers']:
        return MAKERS.get(number, 'maker 0x%04x' % number)
    for uuid in [*info['data'], *info['services']]:
        number = uuid if isinstance(uuid, int) else short(uuid)
        name = SERVICES.get(str(uuid).lower() if number is None else number)
        if name and (number is None or number > 0x1801 and number not in (0x180A, 0x180F)):
            return name
    return ''


def announced(report, info, rssi=None, more=()):
    """What it tells everybody, this needs no connection"""
    report.add('\nWhat it announces:')
    lines = [('Name', info.get('name') or info.get('short') or '-'),
             ('Signal', '-' if rssi is None else '%d dBm' % rssi), *more]
    if info.get('appearance'):
        lines.append(('Appearance', show(info['appearance'].to_bytes(2, 'little'), 'kind')))
    if 'tx' in info:
        lines.append(('Sends with', '%d dBm' % info['tx']))
    tag = tracker(info)
    if tag:
        lines.append(('Tracker', tag[0] + {True: ', away from its owner', False: ', near its owner'}.get(tag[1], '')))
    for name, text in (beacon(info) or ('', []))[1]:
        lines.append((name[0].upper() + name[1:], text))
    for number, value in info['makers'].items():
        lines.append(('Maker', '%s: %s' % (MAKERS.get(number, '0x%04x' % number), value.hex(' '))))
    for uuid, value in info['data'].items():
        lines.append(('Data', '%s: %s' % (title(uuid, SERVICES), value.hex(' '))))
    for uuid in info['services']:
        lines.append(('Service', title(uuid, SERVICES)))
    formats = advertisements.classify(info)
    for item in formats:
        lines.append(('BLE format', item['label'] + ': ' + item['evidence']))
    if formats:
        lines.append(('Evidence limit', 'Advertising fields do not authenticate the sender or prove spam.'))
    for name, text in lines:
        report.add('  %-14s %s' % (name, text))


def order(found):
    rssi = found[1]['rssi']
    return rssi is None, -round(rssi or 0), found[0]


def label(d):
    name, hint = d['name'], d['hint']
    if name and hint.startswith('BLE: '):
        return '%s [%s]' % (name, hint[5:])
    return name or (hint and '(%s)' % hint) or '-'


def level(rssi):
    return '?' if rssi is None else '%d' % round(rssi)


class Table:
    """The devices by address. The last column is the number of packets or the type."""
    MOST = 4000 # devices, when there are more the ones that left long ago are dropped

    def __init__(self, column='count', gone=GONE):
        self.devices = {}
        self.column = column
        self.gone = gone
        self.packets = 0
        self.start = time.monotonic()
        self.lock = threading.Lock()

    def update(self, key, rssi, name='', hint='', opens=False, kind='', now=None, info=None):
        """key: address, random address or not. rssi: None if the adapter did not give it"""
        now = time.monotonic() if now is None else now
        with self.lock:
            self.packets += 1
            if len(self.devices) >= self.MOST and key not in self.devices:
                for old, _ in sorted(self.devices.items(), key=lambda f: f[1]['seen'])[:self.MOST // 4]:
                    del self.devices[old]
            d = self.devices.setdefault(key, {'name': '', 'hint': '', 'rssi': rssi, 'count': 0, 'open': False,
                                              'first': now, 'best': rssi, 'least': rssi, 'info': {}})
            if info:
                join(d['info'], info)
                name = name or d['info'].get('name') or d['info'].get('short', '')
                formats = advertisements.classify(d['info'])
                hint = 'BLE: ' + ', '.join(item['label'] for item in formats) if formats else hint or recognize(d['info'])
            d['name'] = name or d['name']
            d['hint'] = hint or d['hint']
            d['open'] = opens or d['open']
            d['type'] = kind
            if rssi is not None:
                if d['rssi'] is None:
                    d['rssi'] = d['best'] = d['least'] = rssi
                d['rssi'] += (rssi - d['rssi']) / 4 # smooth, so that the rows do not jump
                d['best'], d['least'] = max(d['best'], rssi), min(d['least'], rssi)
            d['count'] += 1
            d['seen'] = now

    def lines(self, columns, rows=None, now=None):
        """The table. With rows: only the devices that are still there, as many as fit."""
        now = time.monotonic() if now is None else now
        with self.lock:
            found = [(key, dict(d)) for key, d in self.devices.items()]
            packets = self.packets
        here = [f for f in found if now - f[1]['seen'] <= self.gone]
        seconds = int(now - self.start)
        out = ['%d devices, %d now, %s%d:%02d' % (len(found), len(here),
               '%d packets, ' % packets if self.column == 'count' else '', seconds // 60, seconds % 60)]
        show = here if rows else found
        show.sort(key=order)
        moving = sum(changes(key) for key, _ in show)
        left = max(8, columns - 30)
        out.append('%s %-17s %4s %5s' % (fit('name or maker', left), 'address', 'dBm', self.column))
        room = len(show) if not rows else max(1, rows - 5)
        for key, d in show[:room]:
            text = label(d)
            if not rows: # the list to choose from
                text = '%2d %s' % (len(out) - 1, text)
            out.append('%s %s%s%4s %5s' % (fit(text, left), key[0], '~' if changes(key) else ' ',
                                           level(d['rssi']), d[self.column]))
        if len(show) > room:
            out.append('... and %d weaker ones' % (len(show) - room))
        if moving:
            out.append('~ %d with an address that changes' % moving)
        return [line[:columns] if line.isascii() else line for line in out]


class Trackers(Table):
    """Only tags made to be found, and how long each has been near. Their addresses change, too:
    if one falls silent and the same kind starts about as strong, it is taken for the same tag."""
    LONG = 600 # seconds near until there is a warning
    SILENT = 20

    def __init__(self, earlier=None):
        super().__init__(gone=60)
        self.earlier = earlier or {} # address: time of an earlier scan

    def update(self, key, rssi, name='', hint='', opens=False, kind='', now=None, info=None):
        if info and not tracker(info):
            info = None
        if info or key in self.devices:
            super().update(key, rssi, name, hint, opens, kind, now, info)

    def tags(self, now):
        """One entry for each tag: the devices that follow each other are put together"""
        with self.lock:
            found = sorted((dict(d, key=key) for key, d in self.devices.items()), key=lambda d: d['first'])
        tags = []
        for d in found:
            kind, away = tracker(d['info'])
            same = [t for t in tags if t['kind'] == kind and changes(d['key']) and changes(t['key'])
                    and now - t['seen'] > self.SILENT and -3 <= d['first'] - t['seen'] <= 60
                    and None not in (t['rssi'], d['rssi']) and abs(t['rssi'] - d['rssi']) <= 15]
            before = self.earlier.get(d['key'][0])
            if same:
                t = min(same, key=lambda t: abs(t['rssi'] - d['rssi']))
                t.update(key=d['key'], seen=d['seen'], rssi=d['rssi'], away=away, before=t['before'] or before,
                         addresses=t['addresses'] + 1)
            else:
                tags.append({'kind': kind, 'away': away, 'key': d['key'], 'first': d['first'], 'seen': d['seen'],
                             'rssi': d['rssi'], 'addresses': 1, 'before': before})
        for t in tags:
            t['near'] = t['seen'] - t['first']
            t['warn'] = t['away'] is not False and (t['near'] >= self.LONG or bool(t['before']))
        return sorted(tags, key=lambda t: (not t['warn'], -t['near']))

    def lines(self, columns, rows=None, now=None):
        now = time.monotonic() if now is None else now
        tags = self.tags(now)
        if rows:
            tags = [t for t in tags if t['warn'] or now - t['seen'] <= self.gone]
        seconds = int(now - self.start)
        out = ['%d trackers, %d near you for long, %d:%02d' % (len(tags), sum(t['warn'] for t in tags),
                                                             seconds // 60, seconds % 60)]
        room = 2 * len(tags) if not rows else max(2, rows - 6)
        for t in tags[:room // 2]:
            out.append('%s %s, %s dBm, near for %d:%02d' % ('!' if t['warn'] else ' ', t['kind'], level(t['rssi']),
                                                           t['near'] // 60, t['near'] % 60))
            more = [{True: 'away from its owner', False: 'near its owner'}.get(t['away'], 'does not say if its owner is near')]
            if t['before']:
                more.append('also here at ' + t['before'])
            if t['addresses'] > 1:
                more.append('%d addresses' % t['addresses'])
            out.append('    ' + ', '.join(more))
        if len(tags) > room // 2:
            out.append('... and %d more' % (len(tags) - room // 2))
        if any(t['warn'] for t in tags):
            out += ['! If you have moved since the start, look for it.', '  At home it can belong to a neighbour.']
        elif not tags:
            out.append('None so far. A tag near its owner often stays silent.')
        return [line[:columns] for line in out]


class Finder(Table):
    """One device in big: is it getting closer?"""
    def __init__(self, key, name):
        super().__init__()
        self.key, self.name, self.heard = key, name, []

    def update(self, key, rssi, name='', hint='', opens=False, kind='', now=None, info=None):
        if key == self.key and rssi is not None:
            now = time.monotonic() if now is None else now
            super().update(key, rssi, now=now)
            with self.lock:
                self.heard = [x for x in self.heard if now - x[0] < 8] + [(now, rssi)]

    def lines(self, columns, rows=None, now=None):
        now = time.monotonic() if now is None else now
        out = [fit(self.name, columns - 1).rstrip(), self.key[0], '']
        with self.lock:
            d, heard = dict(self.devices.get(self.key, {})), list(self.heard)
        if not d:
            return out + ['Not heard yet.']
        new = [r for t, r in heard if now - t < 3]
        old = [r for t, r in heard if 3 <= now - t < 8]
        rssi = sum(new) / len(new) if new else d['rssi']
        size = max(10, columns - 2)
        bar = '#' * max(1, min(size, round((rssi + 100) / 65 * size)))
        out += [fit(bar, size).rstrip()] * 3
        place = next(text for least, text in ((-50, 'VERY CLOSE'), (-65, 'CLOSE'), (-80, 'NEAR'), (-999, 'FAR')) if rssi > least)
        step = sum(new) / len(new) - sum(old) / len(old) if new and old else 0
        out += ['', '%s   %d dBm   %s' % (place, round(rssi), 'getting closer' if step > 5 else 'getting farther' if step < -5 else ''),
                'best so far: %d dBm' % d['best']]
        if now - d['seen'] > 5:
            out.append('Not heard for %d seconds.' % (now - d['seen']))
            if changes(self.key):
                out.append('Its address changes. If it stays silent, search again.')
        return [line[:columns].rstrip() for line in out]


def draw(table):
    size = shutil.get_terminal_size()
    body = table.lines(size.columns, size.lines) + ['Ctrl+C ends it.']
    sys.stdout.write('\x1b[?25l\x1b[H' + '\x1b[K\n'.join(body) + '\x1b[K\x1b[J')
    sys.stdout.flush()


def result(table, screen, text='All devices of this run:'):
    """All devices with numbers instead of the table on the screen"""
    if screen:
        sys.stdout.write('\x1b[H\x1b[J\x1b[?25h')
    print(text + '\n' + '\n'.join(table.lines(shutil.get_terminal_size().columns)))


# --- the scans before this one

def private(folder, name, text):
    """Writes a new file only for its owner, it can hold personal data. Returns its path"""
    return store.save(os.path.join(folder, name), text)


def snapshot(table, source):
    """The table as it goes into the file"""
    offset = time.time() - time.monotonic()
    with table.lock:
        found = [(key, dict(d)) for key, d in sorted(table.devices.items(), key=order)]
        start = table.start + offset
    return {'source': source, 'start': round(start), 'end': round(time.time()), 'devices': [{
        'address': key[0], 'random': bool(key[1]), 'changes': changes(key), 'name': d['name'], 'hint': d['hint'],
        'type': d['type'], 'tracker': bool(d['info'] and tracker(d['info'])), 'rssi': d['rssi'] and round(d['rssi']),
        'best': d['best'], 'least': d['least'], 'count': d['count'], 'first': round(d['first'] + offset),
        'last': round(d['seen'] + offset), 'info': pack(d['info'])} for key, d in found]}


def earlier_scans(folder, source=None, most=30):
    """[(path, scan)], the newest first. Damaged files are left out."""
    found = []
    folder = os.path.join(folder, 'scans')
    names = [n for n in (os.listdir(folder) if os.path.isdir(folder) else []) if n.endswith('.json')]
    when = lambda n: (re.findall(r'\d{8}-\d{6}(?:-\d+)?', n) or [''])[-1]
    for name in sorted(names, key=lambda n: (when(n)[:15], int(when(n)[16:] or 1)), reverse=True):
        if len(found) == most:
            break
        try:
            with open(os.path.join(folder, name), encoding='utf-8') as f:
                scan = json.load(f)
            if source in (None, scan['source']) and scan['end'] >= scan['start'] > 0 and all(
                    {'address', 'random', 'changes', 'name', 'hint', 'best', 'first', 'last'} <= d.keys() for d in scan['devices']):
                found.append((os.path.join(folder, name), scan))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return found


def seen_trackers(folder):
    """{address: time} of the trackers in the scans of the last day, for the class Trackers"""
    seen = {}
    for _, scan in earlier_scans(folder):
        for d in scan['devices']:
            if d.get('tracker') and 600 < time.time() - d['last'] < 86400:
                seen.setdefault(d['address'], time.strftime('%H:%M', time.localtime(d['last'])))
    return seen


def moment(seconds):
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(seconds))


def lasted(scan):
    seconds = scan['end'] - scan['start']
    return '%d min' % round(seconds / 60) if seconds >= 60 else '%d s' % seconds


def compare(old, new, most=None):
    """What came and what left between two scans, as lines"""
    by_key = lambda scan: {(d['address'], d['random']): d for d in scan['devices']}
    a, b = by_key(old), by_key(new)
    same = a.keys() & b.keys()
    names = lambda found: {d['name'] for key, d in found.items() if key not in same and d['name'] and d['changes']}
    known = names(a) & names(b) # another address, but the same name
    came = [d for key, d in b.items() if key not in same and not (d['changes'] and (d['name'] in known or not d['name']))]
    left = [d for key, d in a.items() if key not in same and not (d['changes'] and (d['name'] in known or not d['name']))]
    out = ['Compared with %s, %s:' % (moment(old['start']), lasted(old))]
    for text, found in (('New', came), ('Not here any more', left)):
        out.append('%s: %d' % (text, len(found)))
        for d in found[:most]:
            out.append('  %s %4s dBm  %s' % (d['address'], level(d['best']), label(d)))
        if most and len(found) > most:
            out.append('  ... and %d more, all are in the file' % (len(found) - most))
    out.append('In both: %d' % (len(same) + len(known)))
    unknown = [sum(d['changes'] and not d['name'] and key not in same for key, d in x.items()) for x in (a, b)]
    if any(unknown):
        out.append('Without a name and with an address that changes, so they cannot be compared: %d then, %d now' % tuple(unknown))
    return out


def keep(table, source, folder, comparing=True):
    """Saves the scan and compares it with the last one from the same adapter. Returns its path"""
    if not table.devices:
        return None
    scan = snapshot(table, source)
    before = earlier_scans(folder, source, 1) if comparing else []
    try:
        path = private(os.path.join(folder, 'scans'), '%s-%s.json' % (source, time.strftime('%Y%m%d-%H%M%S')),
                       json.dumps(scan, ensure_ascii=False, indent=1))
    except OSError as e:
        print('\nThe scan was not saved: %s' % e)
        return None
    print()
    for _, old in before:
        print('\n'.join(compare(old, scan, 8)))
    print('Scan saved: ' + path)
    return path


def note_scan(s, table, path):
    """What the record of the run says about a scan"""
    with table.lock:
        s.observe('scan.devices', len(table.devices), 'devices', scope='surroundings')
    if path:
        s.keep(path)
    elif table.devices:
        s.warn('scan_not_saved')


def note_report(s, report, state, reason):
    """The same for the report about one device. reason: why it is not complete, or None"""
    more = {'coverage': 'partial', 'reason': reason} if reason else {}
    if 'count' in state:
        s.observe('gatt.values_read', state['count'], 'values', scope='device', requested=state['count'] + state['locked'], **more)
    elif 'records' in state:
        s.observe('sdp.records', state['records'], 'records', scope='device', **more)
    else:
        s.observe('device.contents', None, scope='device', coverage='unavailable', reason=reason or 'no_services')
    if report.saved:
        s.keep(report.saved)


def look_back(folder):
    """The menu for the earlier scans"""
    scans = earlier_scans(folder)
    if not scans:
        print('There are no scans yet. Each table is saved when it ends.')
        return
    for i, (_, s) in enumerate(scans, 1):
        print('%2d  %s  %-13s %d devices, %s' % (i, moment(s['start']), s['source'], len(s['devices']), lasted(s)))
    while True:
        try:
            answer = input('One number to see it, two to compare, Enter to end: ').split()
        except (EOFError, KeyboardInterrupt):
            break
        if not answer:
            break
        if len(answer) > 2 or not all(a.isdecimal() and 1 <= int(a) <= len(scans) for a in answer):
            print('Type one or two numbers of the list.')
            continue
        chosen = sorted((scans[int(a) - 1][1] for a in answer), key=lambda s: s['start'])
        if len(chosen) == 2:
            if chosen[0]['source'] != chosen[1]['source']:
                print('These are different kinds of tables, one shows what the other does not.')
            print('\n'.join(compare(*chosen)))
            continue
        for d in chosen[0]['devices']:
            print('%s%s %s dBm  %s-%s  %s' % (d['address'], '~' if d['changes'] else ' ', level(d['best']), *(
                time.strftime('%H:%M', time.localtime(d[k])) for k in ('first', 'last')), label(d)))


def choose(devices, action, find=None):
    """Asks for numbers of the list and starts the action with these devices until Enter.
    With f before the number: find, the search by the signal."""
    while True:
        try:
            answer = input('Number, %sor Enter to end: ' % ('f and number to find it by its signal, ' if find else '')).strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not answer:
            break
        start = action
        if find and answer[:1] in 'fF':
            start, answer = find, answer[1:].strip()
        if not answer.isdecimal() or not 1 <= int(answer) <= len(devices):
            print('There is no %s in the list.' % (clean(answer.encode('utf-8', 'replace')) or 'such number'))
            continue
        start(devices[int(answer) - 1])


def show(value, how='', limit=None):
    """A value that a device has sent, as text"""
    if not value:
        return '(empty)'
    number = int.from_bytes(value, 'little')
    if how == 'percent' and len(value) == 1:
        return '%d %%' % number
    if how == 'kind' and len(value) == 2:
        return '%s (0x%04x)' % (KINDS.get(number >> 6, 'unknown'), number)
    if how == 'pnp' and len(value) == 7:
        maker, product, version = (int.from_bytes(value[i:i + 2], 'little') for i in (1, 3, 5))
        return '%s maker 0x%04x, product 0x%04x, version 0x%04x' % (
            {1: 'Bluetooth', 2: 'USB'}.get(value[0], 'unknown'), maker, product, version)
    if how == 'text':
        return clean(value.rstrip(b'\0')) or '(empty)'
    raw = value[:limit].hex(' ') + (' ... %d bytes' % len(value) if limit and len(value) > limit else '')
    text = value.rstrip(b'\0')
    if how != 'hex' and len(text) > 1 and all(32 <= b < 127 for b in text):
        return '"%s"  %s' % (clean(text), raw)
    if how != 'hex' and len(value) in (1, 2, 4):
        return '%s  = %d' % (raw, number)
    return raw


def short(uuid):
    """The number of a standard service or characteristic, None for the maker's own ones"""
    text = str(uuid).lower().replace('0x', '')
    if len(text) == 36 and text.startswith('0000') and text.endswith('-0000-1000-8000-00805f9b34fb'):
        text = text[4:8]
    return int(text, 16) if len(text) == 4 else None


def problem(error):
    if hasattr(error, 'reason'):
        return error.reason
    name = type(error).__name__
    if name.startswith('Insufficient') and 'Resources' not in name:
        return 'only after pairing'
    if name == 'ReadNotPermittedError':
        return 'not readable'
    if 'Timeout' in name:
        return 'no answer'
    return name


class Report:
    """Prints lines and keeps them for the file. The file can have a longer text than the screen."""
    def __init__(self, folder, title, kind='ble'):
        self.lines = ['%s, %s' % (title, time.strftime('%Y-%m-%d %H:%M:%S'))]
        self.folder = folder
        self.kind = kind
        self.saved = None

    def add(self, text, full=None):
        print(text, flush=True)
        self.lines.append(text if full is None else full)

    def save(self):
        """The file is only for its owner, it can hold personal data."""
        try:
            self.saved = private(self.folder, self.kind + time.strftime('-%Y%m%d-%H%M%S.txt'), '\n'.join(self.lines) + '\n')
            print('\nSaved: ' + self.saved)
        except OSError as e:
            print('\nNot saved: %s' % e)


def lost(error):
    """Is the connection gone? Everything else is only an answer that was refused."""
    name = type(error).__name__
    return 'Lost' in name or 'Disconnected' in name or name == 'NotConnected'


def pulse(value):
    """Heart rate, the number is one or two bytes long"""
    if len(value) < 2 or value[0] & 1 and len(value) < 3:
        return show(value)
    return '%d per minute  %s' % (value[1] | (value[2] << 8 if value[0] & 1 else 0), value.hex(' '))


def ask_seconds(who):
    """How long to wait for notifications, 0 without them"""
    while True:
        answer = input('Also wait for notifications, like a pulse? The %s subscribes to them,\n'
                       'this writes a setting to the device. Seconds, or Enter = no: ' % who).strip()
        if not answer:
            return 0
        if answer.isdecimal() and 0 < int(answer) <= 3600:
            return int(answer)
        print('Type a number from 1 to 3600.')


def notifications(peer, found, seconds, report):
    """Subscribes to everything the device offers, shows what comes and takes it back."""
    report.add('\nNotifications, for %d seconds:' % seconds)
    names, done = {}, []
    try:
        for c, handle in found:
            rights = int(c.properties)
            if not rights & 0x30:
                continue
            try:
                peer.subscribe(c, handle, 1 if rights & 0x10 else 2)
                done.append((c, handle))
                names[c.value_handle] = c
            except Exception as e: # pylint: disable=broad-except
                if lost(e):
                    raise
                report.add('  %s: %s' % (clean(c.name.encode()), problem(e)))
        print('  Subscribed to %d of %d. Ctrl+C ends it.' % (len(done), len(found)), flush=True)
        start, count = time.monotonic(), 0
        for number, value in peer.listen(start + seconds) if done else ():
            c = names.get(number)
            if not c:
                continue
            count += 1
            how = ABOUT.get(short(c.uuid), ('', ''))[1]
            text = pulse(value) if short(c.uuid) == 0x2A37 else show(value, how)
            report.add('  %5.1f s  %s\n           %s' % (time.monotonic() - start, clean(c.name.encode()), text))
        report.add('  Received: %d' % count)
    except KeyboardInterrupt:
        report.add('  Stopped.')
    for c, handle in done:
        try:
            peer.subscribe(c, handle, 0)
        except Exception as e: # pylint: disable=broad-except
            if lost(e):
                raise
            # it also ends with the connection


def check(key, info, state, report):
    """What a stranger near the device can learn, from what was announced and read. It writes
    nothing, so it cannot say if writing needs a pairing."""
    report.add('\nWhat a stranger near it can learn or do:')
    if not changes(key):
        report.add('  !  Its address never changes, so it can be recognized everywhere.')
    else:
        report.add('  ok Its address changes from time to time.')
    name = info.get('name') or info.get('short')
    if name:
        report.add('  !  It tells everybody its name: ' + name)
    for number, text in ((0x2A25, 'its serial number'), (0x2A23, 'its system ID')):
        if number in state.get('given', ()):
            report.add('  !  It gives away %s without pairing.' % text)
    if state.get('count'):
        report.add('  %s Values anybody can read: %d' % ('! ' if state['count'] > 5 else '? ', state['count']))
    if state.get('locked'):
        report.add('  ok Values it keeps for itself: %d' % state['locked'])
    if state.get('writable'):
        report.add('  ?  Values that can be written: %d. Nothing was written, so it is not known\n'
                   '     if it asks for a pairing first:' % len(state['writable']))
        for text in state['writable']:
            report.add('       ' + text)
    if state.get('update'):
        report.add('  ?  It has a service for firmware updates. It should only take signed firmware.')


def read_value(peer, handle, state):
    """(value, None) or (None, why not). A lost connection is an exception."""
    state['beat'] = time.monotonic()
    try:
        value = bytes(peer.read(handle))
    except Exception as e: # pylint: disable=broad-except
        if lost(e):
            raise
        state['silent'] = state.get('silent', 0) + 1 if 'Timeout' in type(e).__name__ else 0
        if state['silent'] == 3:
            raise # it does not answer any more
        return None, problem(e)
    state['silent'] = 0
    if len(value) >= 22: # the most that fits into one answer at first, so there may be more
        try:
            value = max(value, bytes(peer.read(handle, long=True)), key=len)
        except Exception as e: # pylint: disable=broad-except
            if lost(e):
                raise
    return value, None


def read_all(peer, report, state):
    """Every service with every value the device gives away without pairing"""
    about, count, locked = [], 0, 0
    for service in peer.services():
        state['found'] = True
        report.add('\n' + clean(service.name.encode()))
        state['update'] = state.get('update') or any(x in service.name.lower() for x in ('fe59', '00001530-1212'))
        for c in service.characteristics():
            rights = list(dict.fromkeys(word for bit, word in RIGHTS if int(c.properties) & bit))
            report.add('  %s: %s' % (clean(c.name.encode()), ', '.join(rights) or '-'))
            name, how = ABOUT.get(short(c.uuid), ('', ''))
            if 'write' in rights:
                state.setdefault('writable', []).append(clean(c.name.encode()))
            if 'read' in rights:
                value, error = read_value(peer, c.value_handle, state)
                if error:
                    locked += 1
                    report.add('    (%s)' % error)
                else:
                    count += 1
                    if value:
                        state.setdefault('given', set()).add(short(c.uuid))
                    report.add('    ' + show(value, how, SCREEN), '    ' + show(value, how))
                if name:
                    about.append((name, error or show(value, how)))
            for d in c.descriptors():
                number = short(d.type_uuid)
                if number == 0x2902:
                    state.setdefault('news', []).append((c, d.handle))
                if number in CONFIGS:
                    continue
                value, error = read_value(peer, d.handle, state)
                how = 'text' if number == 0x2901 else 'hex'
                about_it = {0x2901: 'description', 0x2904: 'format', 0x2908: 'report'}.get(number, clean(str(d.type_uuid).encode()))
                report.add('    %s: %s' % (about_it, error or show(value, how, SCREEN)),
                           '    %s: %s' % (about_it, error or show(value, how)))
    if not state.get('found'):
        report.add('\nIt shows no services.')
        return
    report.add('\nWhat it says about itself:')
    for name, text in about:
        report.add('  %-14s %s' % (name, text))
    if not about:
        report.add('  nothing')
    report.add('\nValues read: %d, not given: %d' % (count, locked))
    state['count'], state['locked'] = count, locked


if __name__ == '__main__':
    look_back(sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser('~/dkit-data'))
