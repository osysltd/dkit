"""An LE device this phone pretends to be, for testing an app: services with made-up values, who may use
them, and simple rules for what happens after a write. The same engine answers for BlueZ and for the
dongle, gatt_server.py and whad_backend.py only carry the questions to it.

It is a test device. It does not copy the keys, the bonds or the functions of a real one."""
import threading
import time

from lib.bluetooth.gatt import MOST, full
from lib.bluetooth.operations import address, choice, fields, number, octets, several, text
from lib.bluetooth.problems import Invalid

PROPERTIES = ('read', 'write', 'write-without-response', 'notify', 'indicate')
ACCESS = ('open', 'paired', 'authorized')
ERRORS = {'read_not_permitted': 0x02, 'write_not_permitted': 0x03, 'insufficient_authorization': 0x08, 'invalid_offset': 0x07, 'invalid_value_length': 0x0D,
          'unlikely_error': 0x0E}
RESERVED = {full(x) for x in ('1800', '1801', '2902', '2900', '2903')} # these belong to the stack
TRACKERS = {full(x) for x in ('fd5a', 'feed', 'feec', 'fe33', 'fcb2', 'feaa')} # never announced: it would look like a real tag
EVENTS = 2000


def checked(value, backend='bluez'):
    fields(value, 'fixture', ('name', 'services'), ('authorized', 'rules', 'advertise'))
    out = {'name': text(value['name'], 20, 'The name of the fixture'), 'services': [], 'rules': []}
    out['authorized'] = [address(a, 'authorized') for a in several(value.get('authorized', []), 20, 'authorized')]
    names = {}
    services = several(value['services'], 10, 'services')
    if not services:
        raise Invalid('The fixture needs a service.')
    for service in services:
        fields(service, 'A service', ('uuid', 'characteristics'))
        uuid = full(service['uuid'])
        if uuid in RESERVED or uuid in TRACKERS:
            raise Invalid('The service %s cannot be part of a fixture.' % service['uuid'])
        values = []
        for c in several(service['characteristics'], 40, 'characteristics'):
            c = characteristic(c, backend)
            if c['id'] in names:
                raise Invalid('The id %s is there twice.' % c['id'])
            names[c['id']] = c
            values.append(c)
        if not values:
            raise Invalid('A service needs a characteristic.')
        out['services'].append({'uuid': uuid, 'characteristics': values})
    for r in several(value.get('rules', []), 100, 'rules'):
        out['rules'].append(rule(r, names))
    known = [s['uuid'] for s in out['services']]
    out['advertise'] = list(dict.fromkeys(full(u) for u in several(value.get('advertise', known[:1]), 3, 'advertise')))
    if not set(out['advertise']) <= set(known):
        raise Invalid('advertise can only name services of the fixture.')
    return out


def characteristic(c, backend):
    fields(c, 'A characteristic', ('id', 'uuid', 'properties'), ('value', 'read', 'write', 'most', 'accept', 'descriptors'))
    out = {'id': text(c['id'], 30, 'id'), 'uuid': full(c['uuid']), 'value': octets(c.get('value', ''), MOST, 'value')}
    if out['uuid'] in RESERVED:
        raise Invalid('The characteristic %s belongs to the Bluetooth stack.' % c['uuid'])
    out['properties'] = [choice(p, PROPERTIES, 'properties') for p in several(c['properties'], len(PROPERTIES), 'properties')]
    if not out['properties'] or len(set(out['properties'])) != len(out['properties']):
        raise Invalid('properties needs at least one, each once.')
    if backend == 'bluez' and {'write', 'write-without-response'} <= set(out['properties']):
        raise Invalid('BlueZ confirms every write to %s if it also takes writes without response, even one that is refused here. '
                      'Use two characteristics.' % out['id'])
    for key in ('read', 'write'):
        out[key] = choice(c.get(key, 'open'), ACCESS, key)
        if out[key] == 'paired' and backend == 'whad':
            raise Invalid('The dongle cannot demand a pairing in a fixture. Use "authorized", or the adapter of the phone.')
    out['most'] = number(c.get('most', MOST), 1, MOST, 'most')
    if len(out['value']) > 2 * out['most']:
        raise Invalid('The value of %s is longer than most.' % out['id'])
    out['accept'] = choice(c.get('accept', 'any'), ('any', 'increasing'), 'accept') # increasing: the first byte is a counter
    out['descriptors'] = []
    for d in several(c.get('descriptors', []), 5, 'descriptors'):
        fields(d, 'A descriptor', ('uuid', 'value'))
        uuid = full(d['uuid'])
        if uuid in RESERVED:
            raise Invalid('The descriptor %s belongs to the Bluetooth stack.' % d['uuid'])
        out['descriptors'].append({'uuid': uuid, 'value': octets(d['value'], MOST, 'value')})
    if out['descriptors'] and backend == 'whad':
        raise Invalid('The dongle gives descriptors to everybody, so a fixture on it cannot have some.')
    return out


def rule(r, names):
    fields(r, 'A rule of the fixture', ('on', 'id'), ('value', 'set', 'to', 'delay_ms', 'error', 'times'))
    out = {'on': choice(r['on'], ('read', 'write'), 'on'), 'id': choice(r['id'], names, 'id'), 'delay_ms': number(r.get('delay_ms', 0), 0, 10000, 'delay_ms'),
           'times': number(r.get('times', 1000000), 1, 1000000, 'times')}
    if 'value' in r:
        if out['on'] != 'write':
            raise Invalid('Only a rule for a write can ask for a value.')
        out['value'] = octets(r['value'], MOST, 'value')
    if 'error' in r:
        out['error'] = choice(r['error'], ERRORS, 'error')
    if ('set' in r) != ('to' in r) or 'set' in r and 'error' in r:
        raise Invalid('A rule has set and to, or an error.')
    if 'set' in r:
        out['set'] = choice(r['set'], names, 'set')
        out['to'] = r['to'] if r['to'] in ('same', 'count') else octets(r['to'], names[out['set']]['most'], 'to')
        if out['to'] == 'same' and out['on'] != 'write':
            raise Invalid('"same" needs a write.')
    return out


class Refusal(Exception):
    def __init__(self, name):
        super().__init__(name)
        self.name, self.number = name, ERRORS[name]


class Fixture:
    """Answers the questions of clients. Only peers of the plan get anything, and what needs an authorization is checked
    here and not only announced. changed(id, value) is called after a rule or a write has changed a value."""
    def __init__(self, value, peers, clock=time.monotonic):
        self.plan, self.clock, self.start = value, clock, clock()
        self.peers = {p['address'] for p in peers}
        self.authorized = set(value['authorized'])
        self.all = {c['id']: c for s in value['services'] for c in s['characteristics']}
        self.lock = threading.RLock() # the dongle asks from its own threads
        self.events, self.dropped, self.strangers = [], 0, 0
        self.changed = lambda name, data: None
        self.reset()

    def reset(self):
        with self.lock:
            self.values = {name: bytes.fromhex(c['value']) for name, c in self.all.items()}
            self.counters, self.used = {}, {}

    def log(self, what, name, peer, result, size=0):
        if len(self.events) >= EVENTS:
            self.dropped += 1
            return
        self.events.append({'at_ms': round((self.clock() - self.start) * 1000), 'event': what, 'id': name, 'peer': peer, 'result': result, 'size': size})

    def refuse(self, what, name, peer, why, size=0):
        self.log(what, name, peer, why, size)
        raise Refusal(why)

    def may(self, what, name, peer, size=0):
        """A stranger is counted, and gets no value"""
        if peer not in self.peers:
            self.strangers += 1
            self.refuse(what, name, 'stranger', 'insufficient_authorization', size)
        need = self.all[name]['write' if what == 'write' else 'read']
        if need == 'authorized' and peer not in self.authorized:
            self.refuse(what, name, peer, 'insufficient_authorization', size)

    def rules(self, what, name, value=None):
        for i, r in enumerate(self.plan['rules']):
            if r['on'] == what and r['id'] == name and ('value' not in r or bytes.fromhex(r['value']) == value) and self.used.get(i, 0) < r['times']:
                self.used[i] = self.used.get(i, 0) + 1
                yield r

    def read(self, name, peer, offset=0):
        """(value from the offset, delay in ms) or Refusal"""
        with self.lock:
            peer = peer.upper()
            self.may('read', name, peer)
            if 'read' not in self.all[name]['properties']:
                self.refuse('read', name, peer, 'read_not_permitted')
            value = self.values[name]
            if offset > len(value):
                self.refuse('read', name, peer, 'invalid_offset')
            delay, news = 0, []
            for r in list(self.rules('read', name)) if not offset else ():
                delay = max(delay, r['delay_ms'])
                if 'error' in r:
                    self.refuse('read', name, peer, r['error'])
                news += self.apply(r, None)
            self.log('read', name, peer, 'answered', len(value) - offset)
        self.tell(news)
        return value[offset:], delay

    def write(self, name, peer, value, offset=0, command=False):
        """The delay in ms, or Refusal"""
        with self.lock:
            peer, value = peer.upper(), bytes(value)
            self.may('write', name, peer, len(value))
            c = self.all[name]
            if ('write-without-response' if command else 'write') not in c['properties']:
                self.refuse('write', name, peer, 'write_not_permitted', len(value))
            if offset > len(self.values[name]):
                self.refuse('write', name, peer, 'invalid_offset', len(value))
            value = self.values[name][:offset] + value
            if len(value) > c['most']:
                self.refuse('write', name, peer, 'invalid_value_length', len(value))
            if c['accept'] == 'increasing':
                if not value or value[0] <= self.counters.get(name, -1): # an old or repeated command
                    self.refuse('write', name, peer, 'write_not_permitted', len(value))
            delay, chosen = 0, list(self.rules('write', name, value))
            for r in chosen:
                delay = max(delay, r['delay_ms'])
                if 'error' in r:
                    self.refuse('write', name, peer, r['error'], len(value))
            if c['accept'] == 'increasing':
                self.counters[name] = value[0]
            news = [(name, value)] if self.values[name] != value else []
            self.values[name] = value
            for r in chosen:
                news += self.apply(r, value)
            self.log('write', name, peer, 'accepted', len(value))
        self.tell(news)
        return delay

    def apply(self, r, value):
        if 'set' not in r:
            return []
        name, former = r['set'], self.values[r['set']]
        if r['to'] == 'count': # how often it happened, as one or more bytes
            new = (int.from_bytes(former or b'\0', 'little') + 1).to_bytes(max(1, len(former)) + 1, 'little')
            new = new[:max(1, len(former))] if not new[-1] else new
        else:
            new = value if r['to'] == 'same' else bytes.fromhex(r['to'])
        self.values[name] = new[:self.all[name]['most']]
        return [(name, self.values[name])] # also told if it is the same: it happened

    def subscribe(self, name, peer, on):
        """peer None: the stack does not say who it was"""
        with self.lock:
            self.log('subscribe' if on else 'unsubscribe', name, peer.upper() if peer else 'not_told', 'accepted')

    def connection(self, peer, on):
        with self.lock:
            known = peer.upper() in self.peers
            self.log('connected' if on else 'disconnected', '', peer.upper() if known else 'stranger', 'observed')

    def tell(self, news):
        for name, value in news:
            self.changed(name, value)

    def counts(self):
        out = {}
        for e in self.events:
            key = e['event'], e['result'] if e['result'] in ('answered', 'accepted', 'observed') else 'refused'
            out[key] = out.get(key, 0) + 1
        return out


# what the menu offers without a file: a lamp whose commands carry a counter, and its state
DEMO = {
    'name': 'dkit fixture', 'services': [{'uuid': '7d1d0001-5bd9-4f4a-9f0e-d1c7d1700000', 'characteristics': [
        {'id': 'info', 'uuid': '7d1d0002-5bd9-4f4a-9f0e-d1c7d1700000', 'properties': ['read'], 'value': b'DKIT-TEST-MARKER'.hex()},
        {'id': 'command', 'uuid': '7d1d0003-5bd9-4f4a-9f0e-d1c7d1700000', 'properties': ['write'], 'accept': 'increasing', 'most': 20},
        {'id': 'accepted', 'uuid': '7d1d0004-5bd9-4f4a-9f0e-d1c7d1700000', 'properties': ['read', 'notify'], 'value': '00'},
        {'id': 'scratch', 'uuid': '7d1d0005-5bd9-4f4a-9f0e-d1c7d1700000', 'properties': ['read', 'write', 'indicate'], 'value': '00'},
        {'id': 'private', 'uuid': '7d1d0006-5bd9-4f4a-9f0e-d1c7d1700000', 'properties': ['read', 'write'], 'value': '2a', 'read': 'authorized', 'write': 'authorized'},
        {'id': 'twin1', 'uuid': '7d1d0007-5bd9-4f4a-9f0e-d1c7d1700000', 'properties': ['read'], 'value': '01'},
        {'id': 'twin2', 'uuid': '7d1d0007-5bd9-4f4a-9f0e-d1c7d1700000', 'properties': ['read'], 'value': '02'}]}],
    'rules': [{'on': 'write', 'id': 'command', 'set': 'accepted', 'to': 'count'}]}
