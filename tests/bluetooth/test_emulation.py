# This phone as another device: the fixture engine, its GATT server, the classic services, the
# demonstration with a phone, and what is taken over OBEX. Has the regressions of DEF-BT-01 to 05
import os, signal, socket, stat, struct, subprocess, sys, time, types
from fake_bluez import FakeBus, HCI, ME, OTHER, PEER, ROOT, Place, end, ok, pairs_with_question, path_of, plan, raises
from lib import session
from lib.bluetooth import bluez_backend, classic, emulation, gatt, gatt_server, obex, operations, peripheral, privileged, profiles, scenarios
from lib.bluetooth.bluez_backend import DEVICE, BusError
from lib.bluetooth.peripheral import Refusal

# --- the engine: only devices of the plan, permissions, a counter against repeated commands, rules
def fixture(**more):
    v = operations.checked(plan('emulate', fixture={**peripheral.DEMO, **more}))
    return peripheral.Fixture(v['fixture'], v['peers'])
f = fixture(authorized=[OTHER]); told = []; f.changed = lambda name, value: told.append((name, value))
ok(f.read('info', PEER.lower()) == (b'DKIT-TEST-MARKER', 0) and f.read('info', PEER, 14) == (b'ER', 0) and f.read('info', PEER, 16)[0] == b''); ok(raises(Refusal, f.read, 'info', PEER, 17).number == 7)
ok(raises(Refusal, f.read, 'info', OTHER).name == 'insufficient_authorization' and f.strangers == 1 and OTHER not in str(f.events), 'a stranger'); ok(raises(Refusal, f.read, 'command', PEER).number == 2); ok(raises(Refusal, f.write, 'info', PEER, b'x').number == 3)
ok(raises(Refusal, f.read, 'private', PEER).number == 8 and raises(Refusal, f.write, 'private', PEER, b'x').number == 8); ok(fixture(authorized=[PEER]).read('private', PEER)[0] == b'*')
f.write('command', PEER, b'\1on'); ok(f.values['accepted'] == b'\1' and ('accepted', b'\1') in told); ok(raises(Refusal, f.write, 'command', PEER, b'\1on').number == 3 and f.values['accepted'] == b'\1', 'the same command again'); raises(Refusal, f.write, 'command', PEER, b'\2', command=True); f.write('command', PEER, b'\2'); ok(f.values['accepted'] == b'\2')
raises(Refusal, f.write, 'command', PEER, b''); ok(raises(Refusal, f.write, 'command', PEER, b'\3' * 21).number == 13); f.write('scratch', PEER, b'abc'); f.write('scratch', PEER, b'X', 1); ok(f.values['scratch'] == b'aX'); ok(raises(Refusal, f.write, 'scratch', PEER, b'x', 9).number == 7)
f.reset(); ok(f.values['accepted'] == b'\0'); f.write('command', PEER, b'\1'); ok(f.values['accepted'] == b'\1')
f = fixture(rules=[{'on': 'read', 'id': 'info', 'error': 'unlikely_error', 'times': 2}, {'on': 'write', 'id': 'scratch', 'value': '07', 'set': 'accepted', 'to': 'same', 'delay_ms': 30}])
raises(Refusal, f.read, 'info', PEER); raises(Refusal, f.read, 'info', PEER); ok(f.read('info', PEER)[0] and f.write('scratch', PEER, b'\7') == 30 and f.values['accepted'] == b'\7' and f.write('scratch', PEER, b'\6') == 0)
for _ in range(peripheral.EVENTS + 5): f.read('info', PEER)
ok(len(f.events) == peripheral.EVENTS and f.dropped > 0, 'does not grow for ever')

# --- its server on BlueZ
operations.LIMITS['emulation_seconds'] = (1, 3600); operations.LIMITS['pairing_seconds'] = (1, 600)
def execute(value, bus, answers=(), user=None):
    bluez_backend.Bus = lambda session=False: bus
    p = Place(); p.answers = list(answers); p.bus = bus
    code, v = scenarios.execute(scenarios.Context('bt-emulate', operations.checked(value), p.data, p.say, p.question, bus, user or bus, p.runtime)); return code, v, p
LE = lambda **more: plan('emulate', fixture=peripheral.DEMO, consent=['emulation'], **more)
bus = FakeBus(); C = gatt_server.ROOT + '/service0/char'; seen = {}
def life():
    tree = bus.ask(gatt_server.ROOT, 'GetManagedObjects').result[0]; seen['flags'] = tree[C + '1']['org.bluez.GattCharacteristic1']['Flags']; dev = lambda a, **m: {'device': path_of(a), **m}
    ok(bus.ask(gatt_server.ROOT, 'GetManagedObjects', sender=':1.7').failed and bus.ask(C + '0', 'ReadValue', dev(PEER), sender=':1.7').failed, 'other programs')
    get = bus.exports[gatt_server.ROOT + '/advertisement'][1]; ok(get('', 'LocalName') == ('s', 'dkit fixture'))
    bus.signal(path_of(PEER), bluez_backend.PROPERTIES, 'PropertiesChanged', DEVICE, {'Connected': True}, [])
    ok(bus.ask(C + '0', 'ReadValue', dev(PEER, offset=5)).result == (b'TEST-MARKER',)); ok(bus.ask(C + '0', 'ReadValue', dev(OTHER)).failed.endswith('NotAuthorized')); ok(bus.ask(C + '0', 'ReadValue', {}).failed, 'without a name')
    bus.ask(C + '2', 'StartNotify'); ok(bus.ask(C + '1', 'WriteValue', b'\1', dev(PEER, type='request')).result == () and bus.emitted[-1][0] == C + '2' and bus.emitted[-1][2][1] == {'Value': b'\1'}, bus.emitted)
    ok(bus.ask(C + '1', 'WriteValue', b'\1', dev(PEER, type='command')).failed.endswith('NotPermitted')); n = len(bus.emitted)
    bus.signal(path_of(OTHER), bluez_backend.PROPERTIES, 'PropertiesChanged', DEVICE, {'Connected': True}, []); ok(('Disconnect', path_of(OTHER)) in bus.calls, 'a stranger is disconnected')
    bus.ask(C + '1', 'WriteValue', b'\2', dev(PEER, type='request')); ok(len(bus.emitted) == n, 'and hears nothing'); bus.signal(path_of(OTHER), bluez_backend.PROPERTIES, 'PropertiesChanged', DEVICE, {'Connected': False}, [])
    bus.ask(C + '1', 'WriteValue', b'\3', dev(PEER, type='request')); ok(len(bus.emitted) == n + 1)
bus.script = [life]; code, v, p = execute(LE(), bus)
ok(code == 0 and seen['flags'] == ['write'] and not bus.exports and not bus.listeners and {'UnregisterApplication', 'UnregisterAdvertisement'} <= set(bus.names()) and v['cleanup']['status'] == 'restored', (code, v['cleanup'], bus.exports))
ok(set(v['limitations']) == {'unknown_client_refused', 'notifications_held_back'} and OTHER not in str(v) and any(e['event'] == 'write' and e['result'] == 'write_not_permitted' for e in v['events']), v['limitations'])
bus = FakeBus(); bus.device(OTHER, Paired=True); bus.script = [lambda: bus.signal(path_of(OTHER), bluez_backend.PROPERTIES, 'PropertiesChanged', DEVICE, {'Connected': True}, [])]; code, v, p = execute(LE(), bus); ok('Disconnect' not in bus.names() and 'no_client_came' in v['limitations'], 'headphones of the user stay')
def early():
    dev = lambda a, **m: {'device': path_of(a), **m}
    bus.ask(C + '1', 'WriteValue', b'\1', dev(PEER, type='request')); there.append(len(bus.emitted)); bus.signal(path_of(OTHER), bluez_backend.PROPERTIES, 'PropertiesChanged', DEVICE, {'Connected': False}, []); bus.ask(C + '1', 'WriteValue', b'\2', dev(PEER, type='request')); there.append(len(bus.emitted))
there = []; bus = FakeBus(); bus.device(OTHER, Connected=True); bus.script = [early]; code, v, p = execute(LE(), bus); ok('Disconnect' not in bus.names() and there == [0, 1] and OTHER not in str(v) and 'connected already' in p.text and 'notifications_held_back' in v['limitations'], (there, v['limitations'], 'a stranger from before the start'))
bus = FakeBus(); bus.refuse['RegisterAdvertisement'] = 'NotPermitted'; code, v, p = execute(LE(), bus); ok(code == 3 and v['reason'] == 'fixture_not_permitted' and 'UnregisterApplication' in bus.names() and not bus.exports, v)
bus = FakeBus(); bus.script = [lambda: bus.adapter.update(Powered=False)]; code, v, p = execute(LE(limits={'emulation_seconds': 1}), bus); ok(v['execution'] in ('failed', 'completed'))
bus = FakeBus(); bus.refuse['UnregisterApplication'] = 'Failed'; code, v, p = execute(LE(), bus); ok(code == 1 and v['cleanup']['status'] == 'failed', 'a service that stays is said')
def stop(): os.kill(os.getpid(), signal.SIGINT); time.sleep(0.05)
bus = FakeBus(); bus.script = [stop]; code, v, p = execute(LE(limits={'emulation_seconds': 600}), bus); ok(code == 0 and v['execution'] == 'completed' and 'ended_early' in v['limitations'] and not bus.exports, (code, v['execution']))
paired = plan('emulate', fixture={**peripheral.DEMO, 'rules': [], 'services': [{'uuid': '180f', 'characteristics': [{'id': 'a', 'uuid': '2a19', 'properties': ['read'], 'value': '64', 'read': 'paired'}]}]}, consent=['emulation', 'pairing'])
bus = FakeBus(); seen.clear(); bus.script = [lambda: seen.update(p=bus.adapter['Pairable'], f=bus.ask(gatt_server.ROOT, 'GetManagedObjects').result[0][C + '0']['org.bluez.GattCharacteristic1']['Flags'])]; code, v, p = execute(paired, bus); ok(seen == {'p': True, 'f': ['read', 'encrypt-read']} and bus.adapter['Pairable'] is False and code == 0, (seen, bus.adapter))

# --- obexd: contacts and messages of a phone. mode: how a transfer ends
def phone(bus, mode='complete', refuse=(), content=b'BEGIN:VCARD\nFN:Demo\nEND:VCARD\n' * 2):
    number = [0]
    def transfer(path, target, options):
        number[0] += 1; name = '/session/transfer%d' % number[0]
        data = content if mode != 'half' else b'BEGIN:VCARD\nhalf'
        if mode != 'missing': open(target, 'wb').write(data)
        state = {'Status': 'active', 'Size': len(data) if mode != 'short' else len(data) + 50}
        if mode == 'silent': bus.tree[name] = {obex.TRANSFER: state}
        elif mode != 'half': bus.script.append(lambda: bus.signal(name, bluez_backend.PROPERTIES, 'PropertiesChanged', obex.TRANSFER, {'Status': 'error' if mode == 'error' else 'complete'}, []))
        return name, state
    def gone(path, interface):
        if path not in bus.tree: raise BusError('UnknownObject')
        return (dict(bus.tree[path][interface]),)
    def create(path, address, options):
        contacted.append((address, options['Target'], options.get('Source')))
        if options['Target'] in refuse: raise BusError('Failed', 'Forbidden')
        return ('/session',)
    contacted = []
    if mode == 'half': bus.on['GetAll'] = lambda *_: (_ for _ in ()).throw(BusError('UnknownObject'))
    else: bus.on['GetAll'] = lambda path, interface: gone(path, interface) if bus.tree.get(path) else ({'Status': 'active'},)
    bus.on.update(CreateSession=create, GetSize=lambda _: (2,), PullAll=transfer, ListMessages=lambda *_: ({'/session/message1': {'Subject': 'SENTINEL', 'Sender': 'Demo', 'Timestamp': '20260102T030405'}},), Get=lambda path, target, _more: transfer(path, target, {}),
                  Search=lambda _p, _f, text, _o: ([('1.vcf', 'DKIT-TEST-MARKER')],))
    return contacted
classes = []
def change(_name, number): classes.append(number); now.adapter['Class'] = now.adapter['Class'] & ~0x1ffc | number & 0x1ffc
privileged.set_class = change
def pose(copy=False, mode='complete', came=PEER, old=(), answers=('yes',), script=None, refuse=(), gone=(), **more):
    global now
    bus = now = FakeBus(); bus.absent.update(gone); [bus.device(a, Paired=True) for a in old]; bus.device(came) if came and came not in old else None; contacted = phone(bus, mode, refuse); classes.clear()
    def comes():
        seen['worn'] = dict(bus.adapter); r = bus.ask('/dkit/agent', 'RequestConfirmation', path_of(came), 123456); r.then = lambda: r.failed or bus.tree[path_of(came)][DEVICE].update(Paired=True)
    bus.script = [comes] if came else []; bus.script += [script] if script else []
    code, v, p = execute(plan('pose', 'classic', identity={'name': 'Watch'}, consent=['emulation', 'pairing'] + ['personal_data'] * copy, limits={'pairing_seconds': 1, 'request_seconds': 1}, **more), bus, answers)
    p.contacted = contacted; return code, v, p, bus
code, v, p, bus = pose(); w = seen['worn']
ok(w['Alias'] == 'Watch' and w['Discoverable'] and w['Pairable'] and 0 < w['DiscoverableTimeout'] < 60 and w['Class'] & 0x1ffc == 0x0708, 'BlueZ would end it, too')
ok(code == 0 and {c[0] for c in p.contacted} == {PEER} and [c[1] for c in p.contacted] == ['pbap', 'map'] and 'PullAll' not in bus.names() and 'Get' not in bus.names() and [o['size'] for o in v['operations']] == [2, 2, 2, 2, 1], (code, v['operations'])) # only counted
ok(bus.adapter == FakeBus().adapter and not bus.bonds() and classes[-1] & 0x1ffc == 0x020c and v['cleanup']['status'] == 'restored', bus.adapter) # DEF-BT-02
ok('SENTINEL' not in str(v) and not [n for n in os.listdir(p.data + '/bluetooth/' + v['run']) if not n.endswith('.json')])
code, v, p, bus = pose(True); names = sorted(os.listdir(p.data + '/bluetooth/' + v['run'])); ok(code == 0 and {'contacts.vcf', 'calls_in.vcf', 'messages.txt', 'message-0001.txt'} <= set(names) and 'SENTINEL' not in str(v), names)
ok(all(stat.S_IMODE(os.stat(os.path.join(p.data, 'bluetooth', v['run'], n)).st_mode) == 0o600 for n in names) and 'SENTINEL' in open(p.data + '/bluetooth/' + v['run'] + '/messages.txt').read())
# DEF-BT-01: another bond is there, or another device comes. Neither is contacted or removed
code, v, p, bus = pose(True, came=None, old=[OTHER]); ok(not p.contacted and bus.bonds() == {OTHER} and v['states'][0]['reason'] == 'pairing_timeout' and 'RemoveDevice' not in bus.names(), (p.contacted, v['states']))
code, v, p, bus = pose(True, came=OTHER); ok(not p.contacted and not bus.bonds() and 'was refused' in p.text and any(e['result'] == 'rejected_other_device' for e in v['events']), p.text)
code, v, p, bus = pose(True, came=None, old=[PEER]); ok(code == 3 and v['reason'] == 'existing_bond' and bus.bonds() == {PEER} and not p.contacted and not classes, 'an old bond with this phone')
code, v, p, bus = pose(True, answers=['no']); ok(not p.contacted and not bus.bonds())
# DEF-BT-04: only a transfer that is complete counts, and a part is not kept
for mode, reason in (('half', 'transfer_vanished'), ('error', 'transfer_error'), ('missing', 'transfer_missing'), ('short', 'transfer_partial'), ('silent', 'transfer_timeout')):
    if mode == 'silent': obex.Connection.finish.__defaults__ = (1,); real = emulation.collect; emulation.collect = lambda run, s, a, address, pl, copy: real(run, s, a, address, {**pl, 'limits': {**pl['limits'], 'request_seconds': 0.05}}, copy)
    code, v, p, bus = pose(True, mode); o = v['operations'][0]; ok(o['delivery'] in ('lost', 'timeout') and o['error'] == reason and 'copied' not in p.text.split('messages')[0] and not [n for n in os.listdir(p.data + '/bluetooth/' + v['run']) if n.endswith('.vcf')], (mode, o, p.text))
    if mode == 'silent': emulation.collect = real; ok('Cancel' in bus.names())
code, v, p, bus = pose(refuse=['pbap']); ok((v['operations'][0]['error'], v['operations'][0]['delivery']) == ('insufficient_authorization', 'refused') and v['operations'][1]['size'] == 1, 'the owner has refused')
# DEF-BT-03: what cannot be taken back is said, and the journal stays
def broken(): now.refuse.update({'Set Alias': 'Failed', 'RemoveDevice': 'NotReady'})
code, v, p, bus = pose(script=broken); ok(code == 1 and v['cleanup']['status'] == 'failed' and len(p.journals()) == 1 and 'not everything was taken back' in p.text and 'recover' in p.text, (code, p.text))
bus.refuse.clear(); from lib.bluetooth import lifecycle; j = p.journals()[0]; import json; file = os.path.join(p.runtime.path, j); x = json.load(open(file)); x['owner']['started'] = 1; json.dump(x, open(file, 'w'))
ok(lifecycle.recover(p.runtime, lambda a: bluez_backend.adapters(bus)[0], p.say) and bus.adapter['Alias'] == 'my phone' and not bus.bonds(), 'recover')
# DEF-BT-05: the window is closed while it copies, everything comes back, also with a second signal
def closes(): os.kill(os.getpid(), signal.SIGTERM); time.sleep(0.05)
closed = raises(session.Closed, pose, True, 'complete', PEER, (), ('yes',), lambda: now.script.append(closes)); ok(now.adapter['Alias'] == 'my phone' and not now.bonds() and now.adapter['Class'] == 0x6e020c, now.adapter)

# DEF-BT-09: obexd, started by a run, offers contacts and files of this phone. It ends with the run, one from before stays
for there in (False, True):
    code, v, p, bus = pose(True, gone=() if there else {'org.bluez.obex'}); ok(code == 0 and p.contacted and bus.running('org.bluez.obex') is there and ('StopUnit' in bus.names()) is not there and v['cleanup']['status'] == 'restored', (there, v['cleanup']))
bus = now = FakeBus(); phone(bus); bus.absent = {'org.bluez.obex'}; bus.refuse['StopUnit'] = 'NoSuchUnit'; code, v, p = execute(plan('emulate', 'classic', profiles=['opp'], consent=['emulation'], limits={'emulation_seconds': 1}), bus); ok(code == 1 and v['cleanup']['status'] == 'failed' and len(p.journals()) == 1, v['cleanup'])

# --- the serial port and the inbox of classic emulate
v = operations.checked(plan('emulate', 'classic', profiles=['spp', 'opp', 'hid', 'pan'], identity={'name': 'Toy'}, consent=['emulation'])); bus = now = FakeBus(); phone(bus); here, there = socket.socketpair(); strange, x = socket.socketpair(); got = {}
def visit():
    fd = os.dup(here.fileno()); r = bus.ask('/dkit/spp', 'NewConnection', path_of(PEER), 0, {}, files=[fd]); ok(r.result == ()); there.sendall(b'abDKIT-TEST-MARKERcd')
    y = os.dup(strange.fileno()); ok(bus.ask('/dkit/spp', 'NewConnection', path_of(OTHER), 0, {}, files=[y]).failed); raises(OSError, os.fstat, y)
    for i, who in enumerate((PEER, OTHER)):
        bus.tree['/t%d' % i] = {obex.TRANSFER: {'Session': '/s%d' % i, 'Size': 16, 'Name': '../../evil'}}; bus.tree['/s%d' % i] = {obex.SESSION: {'Destination': who}}
        r = bus.ask('/dkit/opp', 'AuthorizePush', '/t%d' % i); got[who] = r
    ok(got[OTHER].failed and got[PEER].result[0].endswith('/received-1')); open(got[PEER].result[0], 'wb').write(b'DKIT-TEST-MARKER'); bus.signal('/t0', bluez_backend.PROPERTIES, 'PropertiesChanged', obex.TRANSFER, {'Status': 'complete'}, [])
bus.script = [visit]; code, v, p = execute(plan('emulate', 'classic', profiles=['spp', 'opp', 'hid', 'pan'], identity={'name': 'Toy'}, consent=['emulation']), bus)
there.setblocking(False); ok(there.recv(100) == b'abDKIT-TEST-MARKERcd' and {(e['event'], e['result']) for e in v['events']} >= {('serial_marker', 'verified'), ('push_received', 'verified'), ('push', 'refused')}, v['events'])
ok({'hid_owned_by_bluetoothd', 'pan_not_qualified', 'unknown_client_refused'} <= set(v['limitations']) and not v['artifacts'] and not os.path.exists(got[PEER].result[0]) and bus.adapter == FakeBus().adapter and not bus.exports, (v['limitations'], v['artifacts']))
bus = now = FakeBus(); code, v, p = execute(plan('emulate', 'classic', profiles=['hid'], consent=['emulation']), bus); ok(code == 3 and v['reason'] == 'no_profile_possible' and not bus.names().count('Set'))

# --- this phone as the client of classic services
U = lambda n: ('uuid', '%04x' % n)
REC = [{0: 1, 1: [U(0x1101)], 4: [[U(0x100)], [U(3), 5]]}, {0: 2, 1: [U(0x112F)], 4: [[U(0x100)], [U(3), 19]]}, {0: 3, 1: [U(0x111F)], 4: [[U(0x100)], [U(3), 40]]}, {0: 4, 1: [U(0x1132)], 4: [[U(0x100)], [U(3), 20]]}, {0: 5, 1: [U(0x1105)], 4: [[U(0x100), 0x1003]]}, {0: 6, 1: [U(0x1234)], 4: [[U(0x100), 0x1000]]}]
E = classic.endpoints(REC); ok([(e.protocol, e.number, bool(e.valid)) for e in E] == [('rfcomm', 5, True), ('rfcomm', 19, True), ('rfcomm', 40, False), ('rfcomm', 20, True), ('l2cap', 0x1003, True), ('l2cap', 0x1000, False)], [(e.protocol, e.number, e.valid) for e in E])
ok(classic.channel_of(REC, 0x1101) == 5 and classic.channel_of(REC, 0x111F) is None)
class Port:
    echo, opened, denied = True, [], None
    def __init__(s, address, channel, adapter, seconds):
        if Port.denied: raise Port.denied
        Port.opened.append((address, channel, adapter)); s.got = b''
    def __enter__(s): return s
    def __exit__(s, *_): pass
    def send(s, d): s.got += d
    def until(s, w):
        if Port.echo and w in s.got: return s.got
        raise gatt.NoAnswer
real_port, classic.Serial = classic.Serial, Port
bus = now = FakeBus(); phone(bus); a = bluez_backend.adapters(bus)[0]; T = Place(); c = profiles.Client(bus, a, PEER, T.data, 0.05, bus, lambda *_: None); M = 'DKIT-TEST-MARKER'
o = c.use('spp', REC, M); ok(o.verified and Port.opened == [(PEER, 5, ME)]); Port.echo = False; o = c.use('spp', REC, M); ok(o.delivery == 'timeout' and o.allowed is None, 'connected, but nothing came back')
Port.denied = gatt.Denied(None, 'insufficient_authentication'); ok(c.use('spp', REC, M).allowed is False); Port.denied = None
o = c.use('pbap', REC, M); ok(o.value == 2 and o.verified and 'PullAll' not in bus.names()); o = c.use('map', REC, 'SENTINEL'); ok(o.value == 1 and o.verified); ok(c.use('hfp', REC, M).error == 'no_valid_channel' and c.use('a2dp', REC, M).error == 'not_announced' and c.use('pan', REC, M).delivery == 'local_error')
bus.on['CreateSession'] = lambda *_: (_ for _ in ()).throw(BusError('Failed', 'Unauthorized')); o = c.use('pbap', REC, M); ok(o.allowed is False and o.error == 'insufficient_authorization')
bus.on['CreateSession'] = lambda *_: ('/session',); bus.on['SendFile'] = lambda _p, file: ('/t', {'Status': 'complete', 'Size': os.path.getsize(file)}); o = c.use('opp', REC, M); ok(o.delivery == 'acknowledged' and o.verified is None and o.value == 17 and not os.listdir(T.data), vars(o))
bus.on['SendFile'] = lambda _p, file: ('/t', {'Status': 'complete', 'Size': 3}); ok(c.use('opp', REC, M).error == 'transfer_partial')
# whole classic runs, with a list of services from an imitation
classic.inventory = lambda address, adapter: REC; Port.echo = True; Port.opened.clear()
def classic_run(value, answers=(), pairs=True, old=False):
    global now
    bus = now = FakeBus(); bus.device(PEER, Paired=old); pairs_with_question(bus, PEER); phone(bus); code, v, p = execute(value, bus, answers); return code, v, p, bus
rules = [{'profile': 'spp', 'state': s, 'expected': e} for s, e in (('unpaired', 'deny'), ('paired', 'allow'), ('bond_removed', 'deny'))]
bluez_backend.Bus = None # nothing may open a real one
code, v, p, bus = classic_run(plan('access', 'classic', policy=rules, consent=['pairing', 'write']), ['yes']); ok(code == 0 and [r['verdict'] for r in v['rules']] == ['violated', 'satisfied', 'violated'] and not bus.bonds(), v['rules'])
rules = [{'profile': 'pbap', 'state': s, 'expected': e} for s, e in (('denied', 'deny'), ('authorized', 'allow'))]
code, v, p, bus = classic_run(plan('permissions', 'classic', policy=rules, consent=['pairing']), ['yes', 'yes', '']); ok([(r['verdict'], r['reason']) for r in v['rules']] == [('violated', None), ('inconclusive', 'not_confirmed')] and [s['evidence'] for s in v['states'] if s['state'] in ('denied', 'authorized')] == ['operator'] * 2, (v['rules'], v['states']))
code, v, p, bus = classic_run(plan('transact', 'classic', operations=[{'profile': 'spp'}], consent=['pairing', 'write'])); ok(code == 0 and v['operations'][0]['verified'] is True)
code, v, p, bus = classic_run(plan('inventory', 'classic')); ok(code == 0 and 'impossible_endpoint' in v['limitations'] and '(impossible)' in p.text and len(json.load(open(p.data + '/bluetooth/' + v['run'] + '/inventory.json'))['endpoints']) == 6)
code, v, p, bus = classic_run(plan('collect', 'classic', consent=['personal_data'], profiles=['pbap']), old=True); ok(code == 0 and 'existing_bond_used' in v['limitations'] and bus.bonds() == {PEER} and 'contacts.vcf' in os.listdir(p.data + '/bluetooth/' + v['run']))
end()
