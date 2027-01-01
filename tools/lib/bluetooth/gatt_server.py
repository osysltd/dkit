"""Shows the fixture of peripheral.py as a real LE device, through the GATT server and the advertising of BlueZ.

BlueZ tells who reads or writes, so each question is checked against the plan. It does not tell who
subscribes, and sends a notification to all: so an unknown device that connects is disconnected at once,
and nothing is notified while it is there."""
from lib.bluetooth import bluez_backend, peripheral
from lib.bluetooth.bluez_backend import ADAPTER, BLUEZ, CHARACTERISTIC, DESCRIPTOR, DEVICE, PROPERTIES, SERVICE, BusError
from lib.bluetooth.problems import Gone, Unavailable

ROOT = '/dkit/fixture'
GATT, ADVERTISING = 'org.bluez.GattManager1', 'org.bluez.LEAdvertisingManager1'
ROOT_XML = '''<node><interface name="org.freedesktop.DBus.ObjectManager">
<method name="GetManagedObjects"><arg type="a{oa{sa{sv}}}" direction="out"/></method></interface></node>'''
VALUE_XML = '''<node><interface name="%s">
<method name="ReadValue"><arg type="a{sv}" direction="in"/><arg type="ay" direction="out"/></method>
<method name="WriteValue"><arg type="ay" direction="in"/><arg type="a{sv}" direction="in"/></method>
<method name="StartNotify"/><method name="StopNotify"/><method name="Confirm"/></interface></node>'''
ADVERTISEMENT_XML = '''<node><interface name="org.bluez.LEAdvertisement1"><method name="Release"/>
<property name="Type" type="s" access="read"/><property name="ServiceUUIDs" type="as" access="read"/>
<property name="LocalName" type="s" access="read"/></interface></node>'''
ERRORS = {'read_not_permitted': 'NotPermitted', 'write_not_permitted': 'NotPermitted', 'insufficient_authorization': 'NotAuthorized',
          'invalid_offset': 'InvalidOffset', 'invalid_value_length': 'InvalidValueLength', 'unlikely_error': 'Failed'}


class Server:
    def __init__(self, bus, adapter, fixture, say=print, *, disconnect_unknown=True):
        self.bus, self.adapter, self.fixture, self.say = bus, adapter, fixture, say
        self.disconnect_unknown = disconnect_unknown
        self.paths, self.ends, self.strangers, self.held, self.known = {}, [], set(), 0, adapter.bonds()
        self.tree = self.build()
        fixture.changed = self.changed

    def build(self):
        """{path: {interface: {property: value}}}, as BlueZ asks for it"""
        v, out = self.bus.variant, {}
        for i, s in enumerate(self.fixture.plan['services']):
            top = '%s/service%d' % (ROOT, i)
            out[top] = {SERVICE: {'UUID': v('s', s['uuid']), 'Primary': v('b', True)}}
            for j, c in enumerate(s['characteristics']):
                path = '%s/char%d' % (top, j)
                self.paths[path] = c['id'], None
                flags = list(c['properties'])
                for key, words in (('read', ['read']), ('write', ['write', 'write-without-response'])):
                    if c[key] == 'paired' and set(words) & set(flags):
                        flags.append('encrypt-' + key)
                out[path] = {CHARACTERISTIC: {'UUID': v('s', c['uuid']), 'Service': v('o', top), 'Flags': v('as', flags)}}
                for n, d in enumerate(c['descriptors']):
                    self.paths['%s/desc%d' % (path, n)] = c['id'], bytes.fromhex(d['value'])
                    out['%s/desc%d' % (path, n)] = {DESCRIPTOR: {'UUID': v('s', d['uuid']), 'Characteristic': v('o', path), 'Flags': v('as', ['read'])}}
        return out

    def peer(self, options):
        return options.get('device', '').rpartition('/dev_')[2].replace('_', ':').upper()

    def asked(self, path, name, values, reply):
        name_of, fixed = self.paths[path]
        if name in ('StartNotify', 'StopNotify'):
            self.fixture.subscribe(name_of, None, name == 'StartNotify')
            reply.value()
        elif name == 'Confirm':
            self.fixture.log('confirmed', name_of, 'not_told', 'observed')
            reply.value()
        else:
            options = values[-1]
            peer, offset = self.peer(options), options.get('offset', 0)
            try:
                if fixed is not None:
                    self.fixture.may('read', name_of, peer)
                    if name != 'ReadValue':
                        raise peripheral.Refusal('write_not_permitted')
                    self.fixture.log('read_descriptor', name_of, peer, 'answered', len(fixed) - offset)
                    reply.value('(ay)', fixed[offset:])
                elif name == 'ReadValue':
                    value, delay = self.fixture.read(name_of, peer, offset)
                    self.answer(delay, lambda: reply.value('(ay)', value))
                else:
                    delay = self.fixture.write(name_of, peer, bytes(values[0]), offset, options.get('type') == 'command')
                    self.answer(delay, reply.value)
            except peripheral.Refusal as e:
                reply.error('org.bluez.Error.' + ERRORS[e.name])

    def answer(self, delay, action):
        self.bus.later(delay, action) if delay else action()

    def changed(self, name, value):
        """A new value goes to the subscribers"""
        c = self.fixture.all[name]
        if not {'notify', 'indicate'} & set(c['properties']):
            return
        if self.strangers:
            self.held += 1
            self.fixture.log('notification_held', name, 'not_told', 'stranger_connected', len(value))
            return
        path = next(p for p, (n, fixed) in self.paths.items() if n == name and fixed is None)
        self.bus.emit(path, PROPERTIES, 'PropertiesChanged', '(sa{sv}as)', CHARACTERISTIC, {'Value': self.bus.variant('ay', value)}, [])
        self.fixture.log('notified', name, 'not_told', 'accepted', len(value)) # by BlueZ, not confirmed by the client

    def connected(self, path, values):
        if values[0] != DEVICE or 'Connected' not in values[1] or not path.startswith(self.adapter.path + '/dev_'):
            return
        address, on = path.rpartition('/dev_')[2].replace('_', ':'), values[1]['Connected']
        if address in self.known and address not in self.fixture.peers:
            return # one of the user's own devices, for example headphones
        self.fixture.connection(address, on)
        if address in self.fixture.peers:
            self.say('  %s has %s' % (address, 'connected' if on else 'gone'))
        elif on:
            self.strangers.add(path)
            if self.disconnect_unknown:
                self.say('  %s is not in the plan and was disconnected. If it is your test device, start again with this address.' % address)
                self.bus.start(BLUEZ, path, DEVICE, 'Disconnect')
        else:
            self.strangers.discard(path)

    def register(self, interface, method, path):
        """BlueZ asks for the objects before it answers, so this must not block"""
        call = self.bus.start(BLUEZ, self.adapter.path, interface, method, '(oa{sv})', path, {}, seconds=20)
        self.bus.wait(20, lambda: call.done)
        try:
            if not call.done:
                raise BusError('NoReply')
            call.result()
        except BusError as e:
            raise Unavailable('BlueZ does not take the %s (%s).' % ('services' if interface == GATT else 'advertisement', e.name), 'fixture_' + e.kind) from e

    def start(self, closing):
        """closing(name, action): what is taken back at the end"""
        def managed(sender, _interface, _name, _values, reply):
            reply.value('(a{oa{sa{sv}}})', self.tree) if sender == self.sender else reply.error('org.bluez.Error.NotAuthorized')
        self.sender = self.bus.owner()
        closing('gatt_objects', lambda: [end() for end in self.ends])
        self.ends.append(self.bus.export(ROOT, ROOT_XML, managed))
        for path in self.paths:
            kind = DESCRIPTOR if self.paths[path][1] is not None else CHARACTERISTIC

            def value(sender, _interface, name, values, reply, path=path):
                self.asked(path, name, values, reply) if sender == self.sender else reply.error('org.bluez.Error.NotAuthorized')
            self.ends.append(self.bus.export(path, VALUE_XML % kind, value))
        shown = {'Type': ('s', 'peripheral'), 'ServiceUUIDs': ('as', self.fixture.plan['advertise']), 'LocalName': ('s', self.fixture.plan['name'])}
        self.ends.append(self.bus.export(ROOT + '/advertisement', ADVERTISEMENT_XML, lambda _s, _i, _n, _v, reply: reply.value(), lambda _i, name: shown[name]))
        self.ends.append(self.bus.listen(BLUEZ, PROPERTIES, 'PropertiesChanged', self.connected))
        for address, (path, d) in self.adapter.devices().items(): # these stay, but BlueZ would tell them every new value, too
            if d.get('Connected') and address not in self.known:
                self.fixture.connection(address, True)
                if address not in self.fixture.peers:
                    self.strangers.add(path)
                    self.say('  A device that is not in the plan was connected already. Until it is gone no new values are sent.')
        closing('gatt_application', lambda: self.forget(GATT, 'UnregisterApplication', ROOT))
        self.register(GATT, 'RegisterApplication', ROOT)
        closing('advertisement', lambda: self.forget(ADVERTISING, 'UnregisterAdvertisement', ROOT + '/advertisement'))
        self.register(ADVERTISING, 'RegisterAdvertisement', ROOT + '/advertisement')

    def forget(self, interface, method, path):
        try:
            self.bus.call(BLUEZ, self.adapter.path, interface, method, '(o)', path)
        except BusError as e:
            if e.name not in ('DoesNotExist', *bluez_backend.NOT_THERE): # then BlueZ has it no more, that is what we want
                raise

    def alive(self):
        """Is the adapter still there and switched on?"""
        try:
            return self.bus.get(BLUEZ, self.adapter.path, ADAPTER, 'Powered')
        except BusError:
            return False


def serve(run, bus, adapter, plan, agent=None, say=print):
    """Offers the fixture for the time of the plan. Returns the engine with everything that has happened"""
    fixture = peripheral.Fixture(plan['fixture'], plan['peers'])
    server = Server(bus, adapter, fixture, say)
    try:
        server.start(run.close_with)
        say('\n"%s" is there for %d seconds. Connect to it with the app under test. Ctrl+C ends it.' % (plan['fixture']['name'], plan['limits']['emulation_seconds']))
        end = fixture.clock() + plan['limits']['emulation_seconds']
        while fixture.clock() < end:
            if bus.wait(min(5, max(0, end - fixture.clock())), lambda: agent and agent.waiting):
                agent.serve()
            if not server.alive():
                raise Gone()
    finally:
        record(run, fixture, server.held)
    return fixture


def record(run, fixture, held=0):
    """What the clients did, for the evidence"""
    run.value['events'] += fixture.events
    if fixture.dropped:
        run.limit('events_not_all_kept')
    if fixture.strangers:
        run.limit('unknown_client_refused')
    if held:
        run.limit('notifications_held_back')
    if not any(e['peer'] in fixture.peers for e in fixture.events):
        run.limit('no_client_came')
    for (what, result), n in sorted(fixture.counts().items()):
        run.say('  %-20s %-10s %d' % (what.replace('_', ' '), result, n))
