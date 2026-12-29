# The unpaired LE client against an imitation of a device, what is known about each operation, and the
# rules of who may do what in each state of the pairing
import types
from fake_bluez import FakeBus, HCI, ME, OTHER, PEER, SERVICE, Device, Place, Value, connect_to, end, long_uuid, ok, pairs_with_question, path_of, plan, raises, u
from lib.bluetooth import access, att, bluez_backend, gatt, operations, robustness, scenarios
from lib.bluetooth.problems import Invalid
R, W, C, N, I = 2, 8, 4, 16, 32
def at(n, **more): return {'service': SERVICE, 'characteristic': long_uuid(n), **more}
def client(*services, **more):
    global d
    d = Device(*services, **more); connect_to(d); return att.RawClient(PEER, True, ME, 1)
clock = lambda: 0
def do(c, **o): return gatt.checked(c, gatt.Database(c), o, clock, lambda s: None)

# --- finding a value: never by a handle, and never by guessing
c = client([Value(2, R, b'one'), Value(3, R | N, b'x')], [Value(2, R, b'two'), Value(2, R, b'three')]); ok(d.last == (PEER, 2, ME) and c.mtu == 64, (d.last, c.mtu))
db = gatt.Database(c); ok([(a.instance, a.uuid[4:8], a.number) for a in db.attributes] == [(1, '0002', 1), (1, '0003', 1), (2, '0002', 1), (2, '0002', 2)] and db.attributes[1].descriptors == [(gatt.full('2902'), 6)], [vars(a) for a in db.attributes])
ok(raises(Invalid, db.find, at(2)).reason == 'ambiguous_selector'); raises(Invalid, db.find, at(2, service_instance=2)); ok(raises(gatt.Stale, db.find, at(9)).reason == 'attribute_not_there')
for (i, n), text in {(1, 1): b'one', (2, 1): b'two', (2, 2): b'three'}.items(): ok(c.read(db.find(at(2, service_instance=i, characteristic_instance=n))) == text)
# other handles after a new connection: asked for again, the old number is not used
d.first = 40; d.place(); c.reconnect(); a = db.find(at(3)); ok(a.handle == 44 and db.refreshed == 1 and c.read(a) == b'x', a.handle)
# Service Changed does the same without a new connection
c = client([Value(2, R, b'one')]); c.changed = 77; db = gatt.Database(c); c.changed = 77; d.extra = [b'\x1d' + u(77) + b'\1\0\xff\xff']; c.read(db.find(at(2))); ok(c.generation == 1 and d.count(0x1e) == 1); d.first = 9; d.place(); ok(db.find(at(2)).handle == 11)
d.services = ([Value(2, R)], [Value(2, R)]); d.place(); c.generation += 1; ok(raises(gatt.Stale, db.find, at(2)).reason == 'stale_attribute', 'two of them now')

# --- each operation, sent once
c = client([Value(2, R | W | C, b'a' * 100), Value(3, R | N, b'x'), Value(4, R, b'', read=5), Value(5, W, write=8), Value(6, C), Value(7, R | I, b'')])
o = do(c, method='read_long', at=at(2)); ok(o.delivery == 'acknowledged' and o.value == b'a' * 100 and o.allowed, o.value); ok(do(c, method='read', at=at(2)).value == b'a' * 63)
ok(do(c, method='read', at=at(2), offset=98).value == b'aa'); o = do(c, method='read', at=at(2), offset=101); ok((o.delivery, o.error, o.allowed) == ('refused', 'invalid_offset', None), 'no permission is in that')
o = do(c, method='read', at=at(4)); ok((o.error, o.number, o.allowed) == ('insufficient_authentication', 5, False)); ok(do(c, method='write', at=at(5), value='00').error == 'insufficient_authorization')
o = do(c, method='write', at=at(2), value='0102'); ok(o.delivery == 'acknowledged' and d.count(0x12) == 2 and d.services[0][0].value == b'\1\2')
n = len(d.sent); o = do(c, method='write', at=at(4), value='00'); ok(o.error == 'not_advertised' and d.count(0x12) == 2); ok(do(c, method='write', at=at(4), value='00', ignore_properties=True).error == 'write_not_permitted')
o = do(c, method='write_command', at=at(6), value='07'); ok((o.delivery, o.allowed, d.count(0x52)) == ('queued', None, 1), 'a command proves nothing'); ok(do(c, method='write_command', at=at(6), value='00' * 62).error == 'longer_than_mtu' and d.count(0x52) == 1)
ok(do(c, method='write', at=at(2), value='00' * 62).error == 'needs_long_write'); o = do(c, method='write_long', at=at(2), value='05' * 130); ok(o.delivery == 'acknowledged' and d.services[0][0].value == b'\5' * 130 and d.count(0x16) == 3 and d.sent[-1] == b'\x18\1')
o = do(c, method='subscribe', at=at(3), seconds=1); ok(o.value == [('notify', b'news')] and d.services[0][1].setting == b'\0\0', 'the setting is as before'); o = do(c, method='subscribe', at=at(7), seconds=1); ok(o.value == [] or o.value[0][0] == 'indicate')
# the parts of a long write have to come back right
real = d.answer; d.answer = lambda q: [b'\x17' + q[1:-1] + b'?'] if q[0] == 0x16 else real(q); o = do(c, method='write_long', at=at(2), value='06' * 130); ok(o.error == 'parts_came_back_wrong' and d.sent[-1] == b'\x18\0' and d.services[0][0].value == b'\5' * 130)
# no answer and a lost connection: not known, and the connection is not used any more, a late answer would be mistaken
for bad, delivery in ((lambda: d.silent.add(0x12), 'timeout'), (lambda: d.lost.add(0x12), 'lost')):
    c = client([Value(2, R | W, b'')]); bad(); o = do(c, method='write', at=at(2), value='01'); ok((o.delivery, o.allowed, d.count(0x12)) == (delivery, None, 1), o.delivery); raises(gatt.Lost, c.read, types.SimpleNamespace(handle=3))
connect_to(None); raises(gatt.Lost, att.RawClient, PEER, True)

# --- the effect, looked at independently
def lamp(effect=True, start=b'\0', answer=None):
    state = Value(4, R, start)
    def act(value):
        if effect: state.value = value[:1]
        return answer
    return client([Value(3, W | C, action=act), state])
look = {'at': at(4), 'value': '05', 'wait_ms': 0}
w = lambda c, method='write': do(c, method=method, at=at(3), value='05', verify=look)
o = w(lamp()); ok(o.verified is True and o.allowed); o = w(lamp(False)); ok(o.delivery == 'acknowledged' and o.verified is False and o.allowed is False, 'acknowledged, but nothing happened')
o = w(lamp(), 'write_command'); ok(o.delivery == 'queued' and o.allowed is True); o = w(lamp(False), 'write_command'); ok(o.allowed is False)
o = w(lamp(start=b'\5')); ok(o.verified is None and o.note == 'effect_was_there_before'); o = w(lamp(answer=3)); ok(o.delivery == 'refused' and o.allowed is True, 'refused, but it did it')
ok(access.verdict('deny', True) == 'violated' and access.verdict('allow', None) == 'inconclusive' and access.verdict('deny', False) == 'satisfied' and access.verdict('allow', False) == 'violated')

# --- whole runs through scenarios.execute, as the commands do it
def execute(value, bus=None, answers=(), dev=None):
    p = Place(); p.answers = list(answers); bus = bus or FakeBus(); connect_to(dev or d)
    code, v = scenarios.execute(scenarios.Context('bluetooth', operations.checked(value), p.data, p.say, p.question, bus, bus, p.runtime)); p.bus = bus
    ok(not p.journals() and not p.runtime.locks, 'nothing is left'); return code, v, p
rule = lambda n, how, state, expected, **more: {'at': at(n), 'access': how, 'state': state, 'expected': expected, **more}
d = Device([Value(2, R, b'free'), Value(4, R, b'hidden', read=5), Value(3, W | C)])
code, v, p = execute(plan('access', policy=[rule(2, 'read', 'unpaired', 'allow'), rule(4, 'read', 'unpaired', 'deny'), rule(2, 'read', 'unpaired', 'deny'), rule(3, 'write_command', 'unpaired', 'deny', value='00')], consent=['write'], limits={'per_second': 20}))
ok(code == 0 and [r['verdict'] for r in v['rules']] == ['satisfied', 'satisfied', 'violated', 'inconclusive'] and v['coverage'] == 'partial' and 'free' not in str(v) and b'free'.hex() not in str(v), (code, v['rules']))
# a bond of the user: the test without a pairing cannot be made, and the bond is not touched
bus = FakeBus(); bus.device(PEER, Paired=True); code, v, p = execute(plan('access', policy=[rule(2, 'read', 'unpaired', 'allow')]), bus); ok(v['rules'][0]['verdict'] == 'inconclusive' and v['states'][0]['reason'] == 'existing_bond' and PEER in bus.bonds() and 'RemoveDevice' not in bus.names())
d.level = 2; code, v, p = execute(plan('access', policy=[rule(2, 'read', 'unpaired', 'allow')])); ok(v['states'][0]['reason'] == 'link_already_encrypted'); d.level = 1

# --- the states of a pairing, with BlueZ as the client for the paired ones
def paired(yes=True, remove=True, **device):
    bus = FakeBus(); bus.device(PEER, **device); pairs_with_question(bus, PEER)
    top = path_of(PEER) + '/service0001'; bus.tree[top] = {bluez_backend.SERVICE: {'UUID': SERVICE}}; char = {'UUID': long_uuid(4), 'Flags': ['read'], 'MTU': 100}
    bus.tree[top + '/char0002'] = {bluez_backend.CHARACTERISTIC: char}
    bus.on['ReadValue'] = lambda path, options: (b'hidden',)
    if not remove: bus.refuse['RemoveDevice'] = 'NotReady'
    return bus
policy = [rule(4, 'read', s, e) for s, e in (('unpaired', 'deny'), ('paired', 'allow'), ('reconnected', 'allow'), ('bond_removed', 'deny'))]
code, v, p = execute(plan('access', policy=policy, consent=['pairing']), paired(), ['yes'])
ok(code == 0 and [r['verdict'] for r in v['rules']] == ['satisfied'] * 4 and all(s['available'] for s in v['states']) and 'peer_side_bond_not_known' in v['limitations'] and not p.bus.bonds() and v['cleanup']['status'] == 'restored', (v['rules'], v['states'], v['cleanup']))
ok('123456' in p.text and '123456' not in str(v), 'the number is shown and not saved')
for answers in (['no'], []):
    code, v, p = execute(plan('access', policy=policy, consent=['pairing']), paired(), answers); ok([r['verdict'] for r in v['rules']] == ['satisfied'] + ['inconclusive'] * 3 and v['states'][1]['reason'] == 'pairing_authentication_rejected' and not p.bus.bonds(), v['rules'])
code, v, p = Place(), None, None
def refused():
    p = Place(); p.answers = ['yes']; bus = paired(remove=False); connect_to(d)
    code, v = scenarios.execute(scenarios.Context('bluetooth', operations.checked(plan('pairing', consent=['pairing'])), p.data, p.say, p.question, bus, bus, p.runtime)); return code, v, p, bus
code, v, p, bus = refused(); ok(code == 1 and v['cleanup']['status'] == 'failed' and p.journals() and 'not everything was taken back' in p.text and 'recover' in p.text, (code, v['cleanup'], p.text)) # DEF-BT-03
code, v, p = execute(plan('pairing', consent=['pairing'], pairing={'keep_bond': True}), paired(), ['yes']); ok(p.bus.bonds() == {PEER} and 'bond_kept' in v['limitations'] and [s['available'] for s in v['states']] == [True, True], v['states'])
code, v, p = execute(plan('pairing', consent=['pairing']), paired(), ['yes']); ok(not p.bus.bonds() and code == 0)
bus = paired(Paired=True); code, v, p = execute(plan('pairing', consent=['pairing']), bus); ok(code == 3 and v['reason'] == 'existing_bond' and bus.bonds() == {PEER} and 'Pair' not in bus.names(), code)
# the agent: other devices, other programs and other services get nothing
bus = paired(); a = bluez_backend.adapters(bus)[0]; g = bluez_backend.Agent(bus, a, [PEER], services=['1101'], incoming=True, say=lambda *_: None)
with g:
    ok(bus.ask('/dkit/agent', 'RequestConfirmation', path_of(OTHER), 1).failed and bus.ask('/dkit/agent', 'RequestConfirmation', path_of(PEER, '/org/bluez/hci1'), 1).failed and bus.ask('/dkit/agent', 'RequestConfirmation', path_of(PEER), 1, sender=':1.9').failed)
    ok(bus.ask('/dkit/agent', 'AuthorizeService', path_of(PEER), gatt.full('1101')).result == () and bus.ask('/dkit/agent', 'AuthorizeService', path_of(PEER), gatt.full('111f')).failed)
    r = bus.ask('/dkit/agent', 'RequestPasskey', path_of(PEER)); ok(not r.failed and r.result is None); g.question = lambda *a, **k: '1234'; g.serve(); ok(r.result == (1234,))
    r = bus.ask('/dkit/agent', 'RequestPinCode', path_of(PEER)); g.question = lambda *a, **k: ''; g.serve(); ok(r.failed); r = bus.ask('/dkit/agent', 'RequestConfirmation', path_of(PEER), 5); bus.ask('/dkit/agent', 'Cancel'); g.serve(); ok(r.result is None and not r.failed)
ok('/dkit/agent' not in bus.exports and '1234' not in str(g.events))

# --- operations in an order: the counter of the fixture tells if a repeated command was taken
def counting(fresh): # fresh: refuses a number that is not higher
    seen, state = [-1], Value(4, R, b'\0')
    def act(value):
        if fresh and value[0] <= seen[0]: return 0x80
        seen[0] = value[0]; state.value = bytes([state.value[0] + 1])
    return Device([Value(3, W | C, action=act), state])
again = [{'method': 'write', 'at': at(3), 'value': '01', 'verify': {'at': at(4), 'value': '01'}, 'expected': 'accepted'}, {'method': 'reconnect'},
         {'method': 'write', 'at': at(3), 'value': '01', 'verify': {'at': at(4), 'value': '02'}, 'expected': 'rejected'}]
for fresh, found in ((True, 'satisfied'), (False, 'violated')):
    dev = counting(fresh); code, v, p = execute(plan('transact', operations=again, consent=['write'], limits={'per_second': 20}), dev=dev); ok([r['verdict'] for r in v['rules']] == ['satisfied', found] and dev.links == 2 and dev.count(0x12) == 2 and code == 0, (fresh, v['rules'], dev.links))
dev = Device([Value(3, W), Value(4, R)]); dev.silent.add(0x12); code, v, p = execute(plan('transact', operations=again, consent=['write']), dev=dev); ok(dev.count(0x12) == 1 and len(v['operations']) == 1 and 'unconfirmed_write' in v['limitations'], 'nothing is sent again after an unknown result')
code, v, p = execute(plan('transact', operations=[{'method': 'read', 'at': at(2)}], consent=['payload'])); ok([a['path'].rpartition('/')[2] for a in v['artifacts']] == ['values.json'] and b'free'.hex() in open(p.data + '/bluetooth/' + v['run'] + '/values.json').read())
code, v, p = execute(plan('transact', operations=[{'method': 'read', 'at': at(9)}])); ok(code == 1 and v['execution'] == 'failed' and v['reason'] == 'attribute_not_there')
code, v, p = execute(plan('inventory')); ok(code == 0 and v['operations'][0]['size'] == 3 and v['versions']['mtu'] == '64'); connect_to(None)

# --- wrong data: the same for the same seed, stops at the first trouble
camp = {'channel': 'gatt', 'seed': 5, 'mutations': ['length', 'value', 'offset', 'disconnect'], 'base': ['01020304'], 'at': at(2), 'probe': {'at': at(4), 'value': '2a'}, 'count': 40}
def cp(**more): return plan('robustness', campaign={**camp, **more}, consent=['robustness'], limits={'per_second': 20, 'cases': 40})
one = [c.plain() for c in robustness.cases(operations.checked(cp())['campaign'], 200)]; ok(one == [c.plain() for c in robustness.cases(operations.checked(cp())['campaign'], 200)] and one != [c.plain() for c in robustness.cases(operations.checked(cp(seed=6))['campaign'], 200)])
raw = operations.checked(plan('robustness', campaign={'channel': 'att', 'seed': 1, 'mutations': ['length', 'value', 'order'], 'base': ['0a0300', '120300ff'], 'probe': {'at': at(4)}}, consent=['robustness']))
ok(all(s[1][:2] in ('0a', '12') for c in robustness.cases(raw['campaign'], 500) for s in c.plain()['steps'] if s[0] == 'send'), 'the kind of a request stays, so nothing about security is made')
operations.Pace.next = lambda s: None # no waiting here, the pace has its own test
dev = Device([Value(2, R | W), Value(4, R, b'\x2a')]); code, v, p = execute(cp(), dev=dev); k = v['campaign']; ok(code == 0 and (k['attempted'], k['reason']) == (40, 'all_cases_done') and k['probes'] <= 40, k)
def fragile(after, how):
    n = [0]; state = Value(4, R, b'\x2a')
    def act(value):
        n[0] += 1
        if n[0] >= after: how(dev, state)
    dev = Device([Value(2, R | W, action=act), state]); return dev
for how, reason, again_ in ((lambda x, s: setattr(s, 'value', b'\0'), 'probe_with_other_value', False), (lambda x, s: x.silent.add(0x0a), 'probe_without_answer', False), (lambda x, s: x.lost.add(0x12), 'connection_lost', True)):
    dev = fragile(5, how); code, v, p = execute(cp(mutations=['value']), dev=dev); k = v['campaign']; ok(k['reason'] == reason and k['attempted'] < 8 and k['answers_again'] is again_ and v['limitations'] == ['campaign_ended_early'] and 'case.json' in __import__('os').listdir(p.data + '/bluetooth/' + v['run']), (reason, k, v['limitations']))
dev = Device([Value(2, R | W), Value(4, R, b'\0')]); code, v, p = execute(cp(), dev=dev); ok(v['campaign']['reason'] == 'not_healthy_at_the_start' and dev.count(0x12) == 0 and 'nothing_was_sent' in v['limitations'])
end()
