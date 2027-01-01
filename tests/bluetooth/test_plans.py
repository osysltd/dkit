# The plan of a test and the fixture in it: what is taken, what is refused, and which consent is needed
import copy, json, os, tempfile
from fake_bluez import ME, OTHER, PEER, ROOT, end, ok, plan, raises
from lib.bluetooth import gatt, operations, peripheral
from lib.bluetooth.problems import INVALID, Invalid
C = operations.checked
S, A = '180f', '7d1d0002-5bd9-4f4a-9f0e-d1c7d1700000'
AT = {'service': S, 'characteristic': A}
def no(value, words=''): e = raises(Invalid, C, value); ok(e.code == INVALID and words in str(e), (words, str(e)))
access = lambda *rules, **more: plan('access', policy=list(rules), **more)
read = {'at': AT, 'access': 'read', 'state': 'unpaired', 'expected': 'deny'}

# --- a good plan, its defaults
v = C(access(read)); ok(v['policy'][0]['at']['service'] == gatt.full('180f') and v['limits']['request_seconds'] == 15 and v['missing_consent'] == [] and v['pairing']['capability'] == 'DisplayYesNo', v)
ok(C({k: x for k, x in v.items() if k != 'missing_consent'})['policy'] == v['policy'], 'a checked plan can be checked again')
ok(C(plan('inventory', peers=[(PEER.lower(), 'random')]))['peers'] == [{'address': PEER, 'address_type': 'random'}])
for key in operations.NEEDED: no({k: x for k, x in access(read).items() if k != key}, key)
no({**access(read), 'surprise': 1}, 'unknown field'); no([], 'object'); no({**access(read), 'schema_version': 2}, 'version'); no({**access(read), 'schema_version': True}, 'version')
no({**access(read), 'format': 'x'}); no({**access(read), 'role': 'server'}, 'role'); no({**access(read), 'adapter': '../hci0'}, 'adapter'); no({**access(read), 'backend': 'magic'}, 'backend')
no(access(), 'policy'); no(plan('inventory', policy=[read]), 'policy'); no(plan('transact'), 'operations'); no(plan('inventory', peers=[]), 'exactly one'); no(plan('inventory', peers=[(PEER, 'public'), (OTHER, 'public')]), 'exactly one')
no(plan('inventory', peers=[(PEER, 'public')], limits={'request_seconds': 61}), '1 to 60'); no(plan('inventory', limits={'request_seconds': 0})); no(plan('inventory', limits={'speed': 1}), 'unknown'); no(plan('inventory', limits={'cases': True}))
for bad in ('', 'x', '00:00:00:00:00:00', 'ff:ff:ff:ff:ff:ff', PEER + ':00', 5): no(plan('inventory', peers=[(bad, 'public')]))
no(plan('inventory', 'classic', peers=[(PEER, 'random')]), 'address_type'); no(plan('inventory', 'classic', 'whad'), 'backend'); no(plan('pairing', 'le', 'whad'), 'backend'); ok(C(plan('capture', 'le', 'whad', peers=[]))['backend'] == 'whad')
for bad in ({**read, 'value': '00'}, {**read, 'access': 'write'}, {**read, 'access': 'steal'}, {**read, 'state': 'owned'}, {**read, 'expected': 'yes'}, {**read, 'at': {'service': S}}, {**read, 'at': {**AT, 'service': 'zz'}},
            {**read, 'at': {**AT, 'handle': 5}}, {**read, 'at': {**AT, 'service_instance': 0}}, {**read, 'profile': 'spp'}): no(access(bad))
o = {'method': 'write', 'at': AT, 'value': '00'}
for bad in ({**o, 'value': '0'}, {**o, 'value': '00' * 513}, {**o, 'offset': 1}, {**o, 'repeat': 101}, {'method': 'write', 'at': AT}, {'method': 'read', 'at': AT, 'value': '00'}, {'method': 'reconnect', 'at': AT}, {**o, 'seconds': 1},
            {**o, 'ignore_properties': False}, {**o, 'verify': {'at': AT}}, {**o, 'expected': 'maybe'}, {'method': 'sign', 'at': AT}): no(plan('transact', operations=[bad]))
ok(C(plan('transact', operations=[{'method': 'read', 'at': AT, 'offset': 5}, {'method': 'reconnect'}]))['operations'][1] == {'method': 'reconnect'})

# --- the consent follows from what the plan does, and is never put in silently
need = lambda v: C(v)['missing_consent']
ok(need(plan('transact', operations=[o])) == ['write'] and need(plan('transact', operations=[{**o, 'method': 'write_command'}], consent=['write'])) == [])
ok(need(access(read, {**read, 'state': 'paired'})) == ['pairing'] and need(plan('capture', peers=[])) == ['payload'] and need(plan('pairing')) == ['pairing'])
ok(need(plan('collect', 'classic')) == ['personal_data'] and need(plan('pose', 'classic', identity={'name': 'x'})) == ['emulation', 'pairing'])
ok(need(plan('transact', 'classic', operations=[{'profile': 'spp'}])) == ['pairing', 'write'] and need(plan('access', 'classic', policy=[{'profile': 'pbap', 'state': 'unpaired', 'expected': 'deny'}])) == ['pairing'])
ok(need(plan('inventory', capture=True)) == ['payload']); no(plan('capture', peers=[], capture=True), 'capture'); no(plan('inventory', 'le', 'whad', capture=True), 'capture'); no(plan('inventory', capture='yes'), 'capture')
no(plan('inventory', consent=['everything']), 'consent'); no(plan('inventory', pairing={'keep_bond': True}), 'pairing'); no(plan('pairing', pairing={'keep_bond': 1}), 'keep_bond'); ok(C(plan('pairing', pairing={'keep_bond': True}))['pairing']['keep_bond'])

# --- wrong data on purpose: only what is not about security
base = {'channel': 'gatt', 'seed': 1, 'mutations': ['length'], 'base': ['00'], 'at': AT, 'probe': {'at': AT}}
c = lambda transport='le', **more: plan('robustness', transport, campaign={k: x for k, x in {**base, **more}.items() if x is not None})
ok(C(c())['missing_consent'] == ['robustness']); ok(C(c('classic', channel='rfcomm', port=5, at=None, probe=None))); ok(C(c('classic', channel='l2cap', port=0x1001, at=None, probe=None)))
no(c(channel='smp')); no(c(channel='rfcomm', port=5)); no(c(mutations=[])); no(c(mutations=['length', 'length'])); no(c(mutations=['order'])); no(c(base=[])); no(c(seed=-1)); no(c(probe=None)); no(c(at=None)); no(c(count=1001)); no(c(port=5))
for signed in ('d2', '1e', '01', '03', 'ff'): no(c(channel='att', at=None, base=[signed + '00']), 'signatures')
ok(C(c(channel='att', at=None, base=['0a0100']))); no(c(channel='att', at=None, base=['0a'], mutations=['offset']), 'offset')
for port in (1, 3, 17, 19, 0x1000, 0x1101, 0xfff): no(c('classic', channel='l2cap', port=port, at=None, probe=None), 'port') # pairing, HID and all other known ones
for port in (0, 31): no(c('classic', channel='rfcomm', port=port, at=None, probe=None))

# --- files
T = tempfile.mkdtemp(); f = os.path.join(T, 'p.json')
def load(data): open(f, 'wb').write(data); return operations.load(f)
ok(load(json.dumps(access(read)).encode())['scenario'] == 'access')
for bad in (b'', b'{', b'\xff', b'[' * 100000, b'{"a": NaN}', b'{"a": 1, "a": 2}', b'"' + b'x' * operations.BIGGEST + b'"'): raises(Invalid, load, bad)
raises(Invalid, operations.load, T); raises(Invalid, operations.load, T + '/none')

# --- the fixture
F = lambda value, backend='bluez': C(plan('emulate', 'le', backend, fixture=value))
demo = lambda **more: {**copy.deepcopy(peripheral.DEMO), **more}
v = F(demo()); ok(v['fixture']['advertise'] == [v['fixture']['services'][0]['uuid']] and v['missing_consent'] == ['emulation']); ok(F(demo(), 'whad'))
one = lambda **more: demo(rules=[], services=[{'uuid': S, 'characteristics': [{'id': 'a', 'uuid': A, 'properties': ['read'], **more}]}])
ok(F(one(read='paired'))['missing_consent'] == ['emulation', 'pairing'], 'a value that needs a pairing')
def nf(value, words='', backend='bluez'): e = raises(Invalid, F, value, backend); ok(words in str(e), (words, str(e)))
nf(None); nf(demo(services=[]), 'service'); nf(demo(name='x' * 21)); nf(demo(name='a\nb')); nf(one(properties=[])); nf(one(properties=['read', 'read'])); nf(one(value='00' * 5, most=4), 'longer'); nf(one(read='secret')); nf(one(uuid='2902'), 'belongs')
nf(one(read='paired'), 'dongle', 'whad'); nf(one(descriptors=[{'uuid': '2901', 'value': '00'}]), 'descriptors', 'whad'); ok(F(one(descriptors=[{'uuid': '2901', 'value': '00'}]))); nf(one(descriptors=[{'uuid': '2902', 'value': '00'}]), 'belongs')
for tag in ('fd5a', 'feed', 'fcb2', 'feaa', '1800'): nf(demo(rules=[], services=[{'uuid': tag, 'characteristics': [{'id': 'a', 'uuid': A, 'properties': ['read']}]}]), 'cannot be part')
nf(demo(advertise=['1234']), 'advertise'); nf(demo(authorized=['x'])); twice = demo(); twice['services'][0]['characteristics'][1]['id'] = 'info'; nf(twice, 'twice')
for r in ({'on': 'write', 'id': 'none'}, {'on': 'read', 'id': 'info', 'value': '00'}, {'on': 'write', 'id': 'command', 'set': 'accepted'}, {'on': 'write', 'id': 'command', 'set': 'accepted', 'to': '01', 'error': 'unlikely_error'},
          {'on': 'read', 'id': 'info', 'set': 'accepted', 'to': 'same'}, {'on': 'write', 'id': 'command', 'error': 'explode'}, {'on': 'write', 'id': 'command', 'delay_ms': 10001}, {'on': 'write', 'id': 'command', 'run': 'sh'}): nf(demo(rules=[r]))
both = demo(); both['services'][0]['characteristics'][1]['properties'].append('write-without-response'); no(plan('emulate', fixture=both), 'BlueZ confirms'); ok(F(both, 'whad'), 'BlueZ would confirm a refused write')
no(plan('emulate', peers=[], fixture=demo()), 'peer'); no(plan('emulate', 'classic', profiles=[]), 'profiles'); no(plan('emulate', 'classic', profiles=['spp', 'spp'])); no(plan('emulate', 'classic', profiles=['spp'], fixture=demo()), 'fixture'); no(plan('inventory', fixture=demo()))
no(plan('pose', 'classic'), 'identity'); no(plan('pose', 'classic', identity={'name': 'x', 'class': 1 << 24})); no(plan('inventory', identity={'name': 'x'}))

# --- the pace
class Clock:
    def __init__(s): s.t = 0
    def __call__(s): return s.t
    def sleep(s, n): s.t += n
c = Clock(); p = operations.Pace(5, 1, c, c.sleep); n = 0
try:
    while True: p.next(); n += 1
except operations.Expired: pass
ok(4 <= n <= 6 and c.t <= 1.21, (n, c.t))
# --- the plan in the guide is one that works
with open(os.path.join(ROOT, 'tools', 'apps', 'bluetooth', 'README.md'), encoding='utf-8') as guide:
    example = json.loads(guide.read().split('```json\n', 1)[1].split('```', 1)[0])
plan = operations.checked(example)
ok(plan['scenario'] == 'access' and not plan['missing_consent'], plan)
end()
