"""Used by the tools nrf52840 and bluetooth: the table of devices, the list to choose
from, and the report about one device with every value it gives away."""
import os
import shutil
import sys
import threading
import time
import unicodedata

MAKERS = {0x0006: 'Microsoft', 0x004C: 'Apple', 0x0075: 'Samsung', 0x00E0: 'Google'}
SERVICES = {0xFE2C: 'Google Fast Pair', 0xFEAA: 'Eddystone beacon', 0xFD6F: 'Exposure notification'}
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


def order(found):
    return -round(found[1]['rssi']), found[0]


def label(d):
    return d['name'] or (d['hint'] and '(%s)' % d['hint']) or '-'


class Table:
    """The devices by address. The last column is the number of packets or the type."""
    def __init__(self, column='count', gone=GONE):
        self.devices = {}
        self.column = column
        self.gone = gone
        self.packets = 0
        self.start = time.monotonic()
        self.lock = threading.Lock()

    def update(self, key, rssi, name='', hint='', opens=False, kind='', now=None):
        """key: address, random address or not"""
        now = time.monotonic() if now is None else now
        with self.lock:
            self.packets += 1
            d = self.devices.setdefault(key, {'name': '', 'hint': '', 'rssi': rssi, 'count': 0, 'open': False})
            d['name'] = name or d['name']
            d['hint'] = hint or d['hint']
            d['open'] = opens or d['open']
            d['type'] = kind
            d['rssi'] += (rssi - d['rssi']) / 4 # smooth, so that the rows do not jump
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
        left = max(8, columns - 30)
        out.append('%s %-17s %4s %5s' % (fit('name or maker', left), 'address', 'dBm', self.column))
        room = len(show) if not rows else max(1, rows - 4)
        for (address, _), d in show[:room]:
            text = label(d)
            if not rows: # the list to choose from
                text = '%2d %s' % (len(out) - 1, text)
            out.append('%s %s %4d %5s' % (fit(text, left), address, round(d['rssi']), d[self.column]))
        if len(show) > room:
            out.append('... and %d weaker ones' % (len(show) - room))
        return [line[:columns] if line.isascii() else line for line in out]


def draw(table):
    size = shutil.get_terminal_size()
    body = table.lines(size.columns, size.lines) + ['Ctrl+C stops the table.']
    sys.stdout.write('\x1b[?25l\x1b[H' + '\x1b[K\n'.join(body) + '\x1b[K\x1b[J')
    sys.stdout.flush()


def result(table, screen):
    """All devices with numbers instead of the table on the screen"""
    if screen:
        sys.stdout.write('\x1b[H\x1b[J\x1b[?25h')
    print('All devices of this run:\n' + '\n'.join(table.lines(shutil.get_terminal_size().columns)))


def choose(devices, action):
    """Asks for numbers of the list and starts the action with these devices until Enter."""
    while True:
        try:
            answer = input('Number, or Enter to end: ').strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not answer:
            break
        if not answer.isdecimal() or not 1 <= int(answer) <= len(devices):
            print('There is no %s in the list.' % clean(answer.encode('utf-8', 'replace')))
            continue
        action(devices[int(answer) - 1])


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

    def add(self, text, full=None):
        print(text, flush=True)
        self.lines.append(text if full is None else full)

    def save(self):
        """The file is only for its owner, it can hold personal data."""
        try:
            os.makedirs(self.folder, exist_ok=True)
            path = os.path.join(self.folder, self.kind + time.strftime('-%Y%m%d-%H%M%S.txt'))
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as f:
                f.write('\n'.join(self.lines) + '\n')
            print('\nSaved: ' + path)
        except OSError as e:
            print('\nNot saved: %s' % e)


def read_value(peer, handle, state):
    """(value, None) or (None, why not). A lost connection is an exception."""
    state['beat'] = time.monotonic()
    try:
        value = bytes(peer.read(handle))
    except Exception as e: # pylint: disable=broad-except
        if 'Lost' in type(e).__name__ or 'Disconnected' in type(e).__name__:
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
            if 'Lost' in type(e).__name__ or 'Disconnected' in type(e).__name__:
                raise
    return value, None


def read_all(peer, report, state):
    """Every service with every value the device gives away without pairing"""
    about, count, locked = [], 0, 0
    for service in peer.services():
        state['found'] = True
        report.add('\n' + clean(service.name.encode()))
        for c in service.characteristics():
            rights = list(dict.fromkeys(word for bit, word in RIGHTS if int(c.properties) & bit))
            report.add('  %s: %s' % (clean(c.name.encode()), ', '.join(rights) or '-'))
            name, how = ABOUT.get(short(c.uuid), ('', ''))
            if 'read' in rights:
                value, error = read_value(peer, c.value_handle, state)
                if error:
                    locked += 1
                    report.add('    (%s)' % error)
                else:
                    count += 1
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
                title = {0x2901: 'description', 0x2904: 'format', 0x2908: 'report'}.get(number, clean(str(d.type_uuid).encode()))
                report.add('    %s: %s' % (title, error or show(value, how, SCREEN)),
                           '    %s: %s' % (title, error or show(value, how)))
    if not state.get('found'):
        report.add('\nIt shows no services.')
        return
    report.add('\nWhat it says about itself:')
    for name, text in about:
        report.add('  %-14s %s' % (name, text))
    if not about:
        report.add('  nothing')
    report.add('\nValues read: %d, not given: %d' % (count, locked))
