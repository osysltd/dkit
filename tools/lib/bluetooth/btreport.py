# Reads the reports that Bluetooth (bt-*.txt) and nRF52840 (ble-*.txt) have saved about one
# device, to compare two of them. The text is the one of ble.Report, ble.read_all() and
# bluetooth.list_records().
import re

FIRST = re.compile(r'Bluetooth (LE )?device [0-9a-fA-F:]{17} \(([^()]*)\), \d{4}-\d\d-\d\d \d\d:\d\d:\d\d')
ENDS = ('Not complete', 'No result', 'No connection', 'Stopped.')
RIGHTS = {'read', 'write', 'notify', 'indicate', '-'}

class Report:
    """items: {(kind, name, number, ...): (state, value)}. The number tells apart services and
    characteristics with the same name. State: advertised, observed or unavailable"""
    def __init__(self):
        self.items, self.le, self.classic, self.complete, self.encrypted = {}, False, False, True, False
        self.services = self.values = self.locked = 0

def is_report(text):
    return bool(FIRST.match(text))

def parse(text):
    lines = text.split('\n')
    if not FIRST.match(lines[0]):
        raise ValueError('it is no report about a Bluetooth device')
    out, seen = Report(), {}
    ended = {'le': False, 'classic': False}
    def number(*key): # 1 for the first one with this name, 2 for the next
        seen[key] = seen.get(key, 0) + 1
        return seen[key]
    part, service, about = 'start', None, None
    for line, before in zip(lines[1:], lines):
        text = line.strip()
        if not text:
            continue
        if not line.startswith(' '): # a new part
            about = None
            if text == 'What it announces:':
                part = 'announced'
            elif text.startswith(ENDS):
                out.complete, part = False, 'end'
            elif text.startswith('The connection was encrypted'):
                out.encrypted, part = True, 'end'
            elif text.startswith('Values read: '):
                ended['le'], part = True, 'end'
            elif re.fullmatch(r'Services: \d+', text):
                ended['classic'], out.classic, part = True, True, 'end'
            elif text == 'It shows no services.':
                ended['le'], part = True, 'end'
            elif text.endswith(':') or text.startswith(('It has no notifications', 'Over Bluetooth LE it', 'so this does not')):
                part = 'other'
            elif not before.strip(): # the name of a service
                part = 'service'
                service = (text, number('service', text))
                out.items[('service', *service)] = 'observed', 'there'
                out.services += 1
            continue
        if part == 'announced':
            name, _, value = text.partition(' ')
            if name not in ('Signal', 'Address'):
                out.items[('announced', name, number('announced', name))] = 'advertised', value.strip()
        elif part != 'service':
            continue
        elif line.startswith('    '): # a value, or a descriptor
            if not about:
                continue
            label, _, value = text.partition(': ')
            why = re.fullmatch(r'\(([^()]*)\)', text)
            if about and ('value', *about) not in out.items and 'read' in out.items[('rights', *about)][1].split(', '):
                out.items[('value', *about)] = ('unavailable', why[1]) if why else ('observed', text)
                out.values += not why
                out.locked += bool(why)
            elif value:
                gone = value in ('only after pairing', 'not readable', 'no answer')
                out.items[('descriptor', *about, label, number('descriptor', *about, label))] = 'unavailable' if gone else 'observed', value
        else:
            name, _, value = text.rpartition(': ')
            if name and set(value.split(', ')) <= RIGHTS: # a characteristic
                about = (*service, name, number('characteristic', *service, name))
                out.items[('rights', *about)] = 'observed', value
                out.le = True
            else: # a line about a classic service
                label, _, value = text.partition(' ')
                out.items[('about', *service, label.rstrip(':'), number('about', *service, label))] = 'observed', value
                out.classic = True
    # a report that ended early says nothing about what is missing in it
    if out.le and not ended['le'] or out.classic and not ended['classic'] or not out.services:
        out.complete = False
    return out

def label(key): # one item for the screen
    kind, name, number = key[:3]
    name = name + (' (%d)' % number if number > 1 else '')
    if len(key) > 3:
        name += ' / ' + key[3] + (' (%d)' % key[4] if key[4] > 1 else '')
    if len(key) > 5:
        name += ' / ' + key[5]
    return {'service': 'service ', 'announced': 'announced: ', 'rights': 'rights of ', 'value': 'value of ', 'descriptor': '', 'about': ''}[kind] + name
