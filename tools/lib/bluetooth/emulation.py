"""This phone as another classic device: its name and kind, and services that really do something.

A name and a kind alone are only a costume. They copy no keys and no functions, so what counts is what
a device of the plan does with the services. All others are refused by the pairing agent."""
import os
import socket
import time

from lib import store
from lib.bluetooth import bluez_backend, gatt, obex
from lib.bluetooth.bluez_backend import BLUEZ, PROPERTIES, Agent, Bus, BusError
from lib.bluetooth.problems import Gone, Unavailable

PROFILE = '/dkit/spp'
PROFILE_XML = '''<node><interface name="org.bluez.Profile1"><method name="Release"/>
<method name="NewConnection"><arg type="o" direction="in"/><arg type="h" direction="in"/><arg type="a{sv}" direction="in"/></method>
<method name="RequestDisconnection"><arg type="o" direction="in"/></method></interface></node>'''
PUSH, PUSH_XML = '/dkit/opp', '''<node><interface name="org.bluez.obex.Agent1"><method name="Release"/><method name="Cancel"/>
<method name="AuthorizePush"><arg type="o" direction="in"/><arg type="s" direction="out"/></method></interface></node>'''
WATCH = 0x0708 # a wristwatch, the kind most phones show the most harmless question for
OFFERED = {'spp': '1101', 'opp': '1105', 'a2dp': '110b'}
NOT_POSSIBLE = {'hid': 'owned_by_bluetoothd', 'hfp': 'owned_by_pulseaudio', 'pan': 'not_qualified', 'pbap': 'only_as_client', 'map': 'only_as_client'}
BIGGEST = 1 << 20


def wear(run, adapter, identity, seconds):
    """The name and the kind, visible for a limited time. All of it is in the journal before it is changed"""
    j = run.journal
    j.change_class(identity.get('class', WATCH))
    j.change('Alias', identity['name'])
    j.change('DiscoverableTimeout', seconds + 30) # BlueZ ends it itself if this program cannot
    j.change('PairableTimeout', seconds + 30)
    j.change('Pairable', True)
    j.change('Discoverable', True)
    run.say('\nThis phone now looks like "%s" for %d seconds.' % (identity['name'], seconds))


class Visitors(Agent):
    """The agent for devices that come by themselves"""
    seen = ()

    def stranger(self, path):
        address = self.address(path)
        if address and address not in self.seen:
            self.seen = (*self.seen, address)
            self.say('  %s wanted to pair and was refused. If it is your test device, start again with this address.' % address)


class Serial:
    """The serial port: it sends back what a device of the plan sends"""
    def __init__(self, bus, adapter, peers, marker, say=print):
        self.bus, self.adapter, self.peers, self.marker, self.say = bus, adapter, peers, marker.encode(), say
        self.open, self.events, self.refused = {}, [], 0

    def start(self, closing):
        self.sender = self.bus.owner()
        end = self.bus.export(PROFILE, PROFILE_XML, self.asked)
        closing('serial_object', end)
        v = self.bus.variant
        options = {'Name': v('s', 'Serial Port'), 'Role': v('s', 'server'), 'RequireAuthentication': v('b', True), 'RequireAuthorization': v('b', True)}
        closing('serial_profile', self.stop)
        try:
            self.bus.call(BLUEZ, '/org/bluez', 'org.bluez.ProfileManager1', 'RegisterProfile', '(osa{sv})', PROFILE, gatt.full(OFFERED['spp']), options)
        except BusError as e:
            raise Unavailable('BlueZ does not take the serial port (%s).' % e.name, 'profile_' + e.kind) from e

    def stop(self):
        for s, _ in self.open.values():
            s.close()
        self.open = {}
        try:
            self.bus.call(BLUEZ, '/org/bluez', 'org.bluez.ProfileManager1', 'UnregisterProfile', '(o)', PROFILE)
        except BusError as e:
            if e.name not in ('DoesNotExist', *bluez_backend.NOT_THERE):
                raise

    def asked(self, sender, _interface, name, values, reply):
        if sender != self.sender:
            reply.error('org.bluez.Error.Rejected')
        elif name == 'NewConnection':
            address = values[0].rpartition('/dev_')[2].replace('_', ':')
            handle = reply.file(values[1])
            if address not in self.peers or not values[0].startswith(self.adapter.path + '/'):
                os.close(handle)
                self.refused += 1
                reply.error('org.bluez.Error.Rejected')
                return
            s = socket.socket(fileno=handle)
            s.setblocking(False)
            self.open[values[0]] = s, bytearray()
            self.events.append({'event': 'serial_connected', 'peer': address, 'result': 'accepted'})
            reply.value()
        else:
            if name == 'RequestDisconnection' and values[0] in self.open:
                self.open.pop(values[0])[0].close()
            reply.value()

    def step(self):
        for path, (s, got) in list(self.open.items()):
            try:
                data = s.recv(1024)
                if data:
                    got += data
                    s.sendall(data)
            except BlockingIOError:
                continue
            except OSError:
                data = b''
            if not data or len(got) > BIGGEST:
                s.close()
                del self.open[path]
            elif self.marker in got:
                self.events.append({'event': 'serial_marker', 'peer': path.rpartition('/dev_')[2].replace('_', ':'), 'result': 'verified', 'size': len(self.marker)})
                self.say('  The marker came over the serial port and was sent back.')
                got.clear()


class Inbox:
    """Takes files that a device of the plan pushes, and nothing from others"""
    def __init__(self, session, peers, folder, marker, keep, say=print):
        self.bus, self.peers, self.folder, self.marker, self.keep, self.say = session, peers, folder, marker.encode(), keep, say
        self.files, self.events, self.kept, self.states = {}, [], [], {}

    def start(self, closing):
        closing('push_object', self.bus.export(PUSH, PUSH_XML, self.asked))
        closing('push_signals', self.bus.listen(obex.OBEX, PROPERTIES, 'PropertiesChanged', self.changed))
        closing('push_agent', self.stop)
        try:
            self.bus.call(obex.OBEX, '/org/bluez/obex', 'org.bluez.obex.AgentManager1', 'RegisterAgent', '(o)', PUSH)
        except BusError as e:
            raise Unavailable('obexd does not take the agent for files (%s).' % e.name, 'push_' + e.kind) from e
        self.sender = self.bus.owner(obex.OBEX)

    def stop(self):
        for file, _ in self.files.values():
            obex.remove(file) # not complete
        try:
            self.bus.call(obex.OBEX, '/org/bluez/obex', 'org.bluez.obex.AgentManager1', 'UnregisterAgent', '(o)', PUSH)
        except BusError as e:
            if e.name not in ('DoesNotExist', *bluez_backend.NOT_THERE):
                raise

    def asked(self, sender, _interface, name, values, reply):
        if name != 'AuthorizePush':
            reply.value()
            return
        try:
            transfer = self.bus.call(obex.OBEX, values[0], PROPERTIES, 'GetAll', '(s)', obex.TRANSFER)[0]
            address = self.bus.get(obex.OBEX, transfer['Session'], obex.SESSION, 'Destination').upper()
        except (BusError, KeyError):
            address = None
        good = sender == self.sender and address in self.peers and transfer.get('Size', 0) <= BIGGEST and len(self.files) < 20
        self.events.append({'event': 'push', 'peer': address if address in self.peers else 'stranger', 'result': 'accepted' if good else 'refused'})
        if not good:
            reply.error('org.bluez.obex.Error.Rejected')
            return
        file = os.path.join(self.folder, 'received-%d' % (len(self.files) + len(self.kept) + 1)) # the name from the device is not used
        self.files[values[0]] = file, address
        reply.value('(s)', file)

    def changed(self, path, values):
        if path in self.files and values[0] == obex.TRANSFER and values[1].get('Status') in ('complete', 'error'):
            self.states[path] = values[1]['Status']

    def step(self):
        for path, state in list(self.states.items()):
            del self.states[path]
            file, address = self.files.pop(path)
            try:
                if state != 'complete':
                    raise obex.Failed('transfer_error')
                data = obex.verified(file, None)
                known = self.marker in data
                self.events.append({'event': 'push_received', 'peer': address, 'result': 'verified' if known else 'received', 'size': len(data)})
                self.say('  A file with %d bytes came%s.' % (len(data), ', with the marker' if known else ''))
                if self.keep:
                    self.kept.append(file)
                    continue
            except obex.Failed as e:
                self.events.append({'event': 'push_received', 'peer': address, 'result': e.reason})
            obex.remove(file)


class Audio:
    """PulseAudio plays what comes. This only watches the state of the stream of a device of the plan"""
    def __init__(self, bus, adapter, peers, say=print):
        self.bus, self.peers, self.say, self.events = bus, {adapter.path + '/dev_' + p.replace(':', '_'): p for p in peers}, say, []

    def start(self, closing):
        closing('audio_signals', self.bus.listen(BLUEZ, PROPERTIES, 'PropertiesChanged', self.changed))

    def changed(self, path, values):
        peer = next((p for top, p in self.peers.items() if path.startswith(top + '/')), None)
        if peer and values[0] == 'org.bluez.MediaTransport1' and values[1].get('State') in ('idle', 'pending', 'active'):
            self.events.append({'event': 'audio', 'peer': peer, 'result': values[1]['State']})
            self.say('  Audio stream: ' + values[1]['State'])

    def step(self):
        """Everything comes by signals"""


def expect_peers(run, adapter, peers):
    """Notes the bonds that may come. A device that was paired before keeps its bond, and that is only used"""
    there = adapter.bonds()
    for p in peers:
        if p['address'] in there:
            run.limit('existing_bond_used')
        else:
            run.journal.expect_bond(p['address'])
    return there


def wait_for_bond(run, bus, adapter, agent, peers, seconds):
    """The address of a device of the plan that has a bond now, or None. Bonds of other devices do not count"""
    wanted, end = {p['address'] for p in peers}, time.monotonic() + seconds
    while time.monotonic() < end:
        found = wanted & adapter.bonds()
        if found:
            return sorted(found)[0]
        if bus.wait(1, lambda: agent.waiting):
            agent.serve()
    return None


def serve(run, bus, adapter, plan, session=None, marker='DKIT-TEST-MARKER', question=bluez_backend.ask):
    """classic emulate: the services of the plan for its devices, for a limited time"""
    seconds, peers = plan['limits']['emulation_seconds'], {p['address'] for p in plan['peers']}
    wanted = [p for p in plan['profiles'] if p in OFFERED]
    for p in plan['profiles']:
        if p not in OFFERED:
            run.limit(p + '_' + NOT_POSSIBLE[p])
            run.say('  %s: not possible, %s' % (p, NOT_POSSIBLE[p].replace('_', ' ')))
    if not wanted:
        raise Unavailable('None of these profiles can be offered here.', 'no_profile_possible')
    parts = []
    if 'spp' in wanted:
        parts.append(Serial(bus, adapter, peers, marker, run.say))
    if 'opp' in wanted:
        parts.append(Inbox(run.journal.files(session or Bus(session=True)), peers, run.folder, marker, 'payload' in plan['consent'], run.say))
    if 'a2dp' in wanted:
        parts.append(Audio(bus, adapter, peers, run.say))
    expect_peers(run, adapter, plan['peers'])
    with Visitors(bus, adapter, peers, plan['pairing']['capability'], [OFFERED[p] for p in wanted], True, run.say, question) as agent:
        try:
            for part in parts:
                part.start(run.close_with)
            wear(run, adapter, plan.get('identity') or {'name': 'dkit fixture'}, seconds)
            run.say('Pair your test device with it and use: %s. Ctrl+C ends it.' % ', '.join(wanted))
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                bus.wait(0.1, lambda: agent.waiting)
                agent.serve()
                for part in parts:
                    part.step()
                if not int(time.monotonic() * 10) % 50 and not adapter.get('Powered'):
                    raise Gone()
        finally:
            events = [e for part in parts for e in part.events]
            run.value['events'] += agent.events + events
            for part in parts:
                for file in getattr(part, 'kept', ()):
                    run.artifact(file)
            if agent.seen or any(getattr(p, 'refused', 0) for p in parts):
                run.limit('unknown_client_refused')
            if not events:
                run.limit('no_client_came')


def pose(run, bus, adapter, plan, session=None, question=bluez_backend.ask):
    """The demonstration: a phone pairs with a harmless name, and gives away what its owner allows. Counted, and copied
    only if the plan has the consent for personal data"""
    expect_peers(run, adapter, plan['peers'])
    if any(p['address'] in adapter.bonds() for p in plan['peers']):
        raise Unavailable('This phone and the test phone are paired already. That bond is not touched, but then this shows nothing. '
                          'Remove it on both phones first.', 'existing_bond')
    seconds = plan['limits']['pairing_seconds']
    with Visitors(bus, adapter, [p['address'] for p in plan['peers']], plan['pairing']['capability'], (), True, run.say, question) as agent:
        try:
            wear(run, adapter, plan['identity'], seconds)
            run.say('Open Bluetooth on your phone, tap "%s" and confirm (up to %d s) ...' % (plan['identity']['name'], seconds))
            address = wait_for_bond(run, bus, adapter, agent, plan['peers'], seconds)
        finally:
            run.value['events'] += agent.events
    run.state('paired', address is not None, 'observed', None if address else 'pairing_timeout')
    if not address:
        run.say('No pairing in time. Nothing was read.')
        return
    run.say('Paired. Asking for contacts, calls and messages ...')
    collect(run, session, adapter, address, plan, 'personal_data' in plan['consent'])


def collect(run, session, adapter, address, plan, copy):
    """Contacts, calls and messages. Without copy only how many there are"""
    session = run.journal.files(session or Bus(session=True))
    most, seconds = plan['limits']['records'], plan['limits']['request_seconds'] * 4
    for profile in plan.get('profiles', ['pbap', 'map']):
        try:
            with obex.Connection(session, address, profile, adapter.address) as c:
                (book if profile == 'pbap' else messages)(run, c, most, seconds, copy)
        except (gatt.Denied, gatt.NoAnswer, gatt.Lost, gatt.NotPossible) as e:
            note(run, profile, 'connection', failure(e))


def failure(e):
    if isinstance(e, gatt.Denied):
        return gatt.Outcome('refused', error=e.name, access=e.access or e.name == 'connection_refused')
    if isinstance(e, gatt.NoAnswer):
        return gatt.Outcome('timeout', error='no_answer')
    if isinstance(e, gatt.NotPossible):
        return gatt.Outcome('local_error', error=e.reason)
    if isinstance(e, obex.Failed):
        return gatt.Outcome('timeout' if e.reason == 'timeout' else 'lost', error='transfer_' + e.reason.removeprefix('transfer_'))
    return gatt.Outcome('lost', error='connection_lost')


def note(run, label, method, outcome, size=0, text=None):
    run.operation(label, method, outcome, 'paired', size)
    run.say('  %-14s %s' % (label.replace('_', ' '), text or 'not given (%s)' % (outcome.error or outcome.delivery).replace('_', ' ')))


ANSWERS = (gatt.Denied, gatt.NoAnswer, gatt.Lost, gatt.NotPossible, obex.Failed)


def book(run, c, most, seconds, copy):
    for name, label in obex.BOOKS:
        try:
            number = obex.book_size(c, name)
            if copy and number:
                file = os.path.join(run.folder, label + '.vcf')
                got = obex.book_copy(c, name, file, most, seconds)
                run.artifact(file)
                note(run, label, 'copy', gatt.Outcome('acknowledged'), got, '%d of %d copied' % (got, number))
            else:
                note(run, label, 'count', gatt.Outcome('acknowledged'), number, '%d' % number)
        except ANSWERS as e:
            note(run, label, 'copy' if copy else 'count', failure(e))


def messages(run, c, most, seconds, copy):
    try:
        found = obex.inbox(c, most)
    except ANSWERS as e:
        note(run, 'messages', 'count', failure(e))
        return
    note(run, 'messages', 'count', gatt.Outcome('acknowledged'), len(found), '%d in the inbox%s' % (len(found), ' or more' if len(found) >= most else ''))
    if copy and found:
        index = os.path.join(run.folder, 'messages.txt')
        store.save(index, ''.join('  '.join(str(m.get(k, '')) for k in ('Timestamp', 'Sender', 'SenderAddress', 'Subject')) + '\n' for m in found.values()), rename=False)
        run.artifact(index)
    got, bad = 0, 0
    for i, path in enumerate(found if copy else (), 1):
        file = os.path.join(run.folder, 'message-%04d.txt' % i)
        try:
            obex.message_copy(c, path, file, seconds)
            run.artifact(file)
            got += 1
        except ANSWERS as e:
            bad += 1
            run.operation('message', 'copy', failure(e), 'paired')
            if isinstance(e, gatt.Lost):
                break
    if copy and found:
        out = gatt.Outcome('acknowledged') if not bad else gatt.Outcome('lost', error='not_all_copied')
        note(run, 'messages_copied', 'copy', out, got, '%d of %d copied' % (got, len(found)))
        if bad:
            run.limit('not_all_copied')
