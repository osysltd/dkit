# The commands and menus of the three Bluetooth tools, the recordings of a run, and the dongle with an imitation of WHAD
import contextlib, io, json, os, signal, stat, struct, subprocess, sys, time, types
from unittest.mock import patch
from fake_bluez import FakeBus, ME, OTHER, PEER, ROOT, SERVICE, Device, Place, Value, connect_to, end, long_uuid, ok, plan, raises
from lib import session, store
from lib.bluetooth import att, assessment, bluez_backend, capabilities, capture, cli, gatt, lifecycle, menus, operations, peripheral, port, privileged, radio, scenarios, whad_backend
from lib.bluetooth.problems import BUSY, DONE, FAILED, INVALID, UNAVAILABLE, Invalid, StorageFailed, Unavailable
P = Place(); bus = FakeBus(); bluez_backend.Bus = lambda session=False: bus; lifecycle.runtime_folder = lambda: P.runtime.path
operations.Pace.next = lambda s: None
class Input(io.StringIO):
    def isatty(s): return s.tty
def run(tool, *args, text='', tty=False):
    """(exit code, output, error output) of a command, as the program would do it"""
    o, e, i = io.StringIO(), io.StringIO(), Input(text); i.tty = tty; real, sys.stdin = sys.stdin, i
    try:
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e): code = cli.guarded(cli.command, tool, list(args), P.data)
    finally: sys.stdin = real
    return code, o.getvalue(), e.getvalue()
def runs(): return len(os.listdir(P.data + '/bluetooth')) if os.path.isdir(P.data + '/bluetooth') else 0
d = Device([Value(2, 2, b'free'), Value(4, 2, b'x', read=5)]); connect_to(d)
inventory = ('le', 'inventory', '--target', PEER, '--address-type', 'public')

# --- what is not clear stops before anything is done
for tool in cli.COMMANDS:
    code, o, e = run(tool, '--help'); ok(code == 0 and all(w in o for w in cli.COMMANDS[tool]) and 'recover' in o)
    for words in [*cli.COMMANDS[tool], *cli.SIMPLE]: ok(cli.parser(tool, words).format_help())
for args in (('nothing',), ('le',), ('le', 'inventory'), ('le', 'inventory', '--target', PEER), ('le', 'inventory', '--target', 'x', '--address-type', 'public'), (*inventory, '--timeout', '0'), (*inventory, '--timeout', 'x'), (*inventory, '--surprise'), ('le', 'inv', '--target', PEER),
             ('le', 'access'), ('le', 'access', '--plan', '/none'), (*inventory, '--allow', 'everything'), (*inventory, '--adap', 'hci0')):
    code, o, e = run('bt-audit', *args); ok(code == INVALID and not o and e, (args, code, o, e))
ok(runs() == 0 and not d.sent, 'nothing was done')

# --- a result for people, and one for programs
code, o, e = run('bt-audit', *inventory); ok(code == 0 and 'Saved:' in o and '2 values' in o and runs() == 1, (code, o, e))
code, o, e = run('bt-audit', *inventory, '--json', '--adapter', 'hci0'); v = json.loads(o); ok(code == 0 and assessment.check(v)['execution'] == 'completed' and 'Saved:' in e and v['targets'] == [{'address': PEER, 'address_type': 'public'}], (code, e))
code, o, e = run('bt-audit', *inventory, '--adapter', 'hci9'); ok(code == UNAVAILABLE and 'no adapter' in e); bus.adapter['Powered'] = False; ok(run('bt-audit', *inventory)[0] == UNAVAILABLE); bus.adapter['Powered'] = True
other = lifecycle.Runtime(P.runtime.path); other.lock((ME.replace(':', '').lower(), 'control')); code, o, e = run('bt-audit', *inventory); ok(code == BUSY and 'Another dkit tool' in e); other.unlock()
d.links = None; code, o, e = run('bt-audit', *inventory, '--json'); ok(code == FAILED and json.loads(o)['reason'] == 'no_connection'); d.links = 0
P2 = os.path.join(P.top, 'full'); os.mkdir(P2, 0o500)
n, recorded = len(d.sent), runs()
with patch.object(assessment.session, 'Session', side_effect=PermissionError('synthetic unavailable record directory')):
    failure = raises(StorageFailed, scenarios.execute, scenarios.Context('bt-audit', operations.checked(plan('inventory')), P2, P.say, bus=bus))
ok(failure.reason == 'evidence_not_saved' and len(d.sent) == n and runs() == recorded and not P.runtime.locks and not os.listdir(P2), 'startup storage failure did work or leaked ownership')
real = store.replace
def full(path, *a): raise OSError(28, 'No space left on device')
store.replace = full; n = len(d.sent); code, o, e = run('bt-audit', *inventory); ok(code == FAILED and 'cannot be' in e and len(d.sent) == n and not P.runtime.locks, (code, e)); store.replace = real # without evidence it does not start

# --- consent: never from the end of the input, never from a file alone, only for what is needed
def file(value): f = os.path.join(P.top, 'plan.json'); json.dump(value, open(f, 'w')); return f
at = lambda n: {'service': SERVICE, 'characteristic': long_uuid(n)}
w = Device([Value(3, 8)]); connect_to(w); write = plan('transact', operations=[{'method': 'write', 'at': at(3), 'value': '01'}], consent=['write'])
for more, text, tty in (((), '', False), (('--allow', 'payload'), 'yes\n', False), ((), '', True), ((), 'no\n', True), ((), '\n', True), (('--json',), 'yes\n', True)):
    code, o, e = run('bt-audit', 'le', 'transact', '--plan', file(write), *more, text=text, tty=tty); ok(code == INVALID and not w.sent, (more, text, tty, code))
ok('--allow write' in run('bt-audit', 'le', 'transact', '--plan', file(write))[2])
code, o, e = run('bt-audit', 'le', 'transact', '--plan', file(write), text='yes\n', tty=True); ok(code == 0 and w.count(0x12) == 1 and 'To reset it' in o, (code, o, e)); code, o, e = run('bt-audit', 'le', 'transact', '--plan', file(write), '--allow', 'write'); ok(code == 0 and w.count(0x12) == 2)
for tool, words, value in (('bt-audit', ('le', 'access'), write), ('ble-radio', ('le', 'transact'), write)): ok(run(tool, *words, '--plan', file(value), '--allow', 'write')[0] == INVALID, 'a plan for something else')
ok(run('bt-audit', 'le', 'transact', '--plan', file({**write, 'adapter': 'hci1'}), '--adapter', 'hci0', '--allow', 'write')[0] == INVALID and run('bt-audit', 'le', 'inventory', '--plan', file(plan('inventory')), '--target', PEER)[0] == INVALID)
connect_to(d)

# --- capabilities and recover
code, o, e = run('bt-audit', 'capabilities', '--json'); rows = {(r['operation'], r['transport'], r['role']): r for r in json.loads(o)}
ok(code == 0 and rows['gatt_client_unpaired', 'le', 'client']['ready'] == 'yes' and rows['capture_classic_radio', 'classic', 'observer']['supported'] == 'no' and rows['capture_local_hci', 'both', 'observer']['permission'] == 'root' and all(r['reason'] for r in rows.values() if r['ready'] != 'yes'))
ok('docs/qualification.md' in run('bt-emulate', 'capabilities')[1]); bus.adapter['Roles'] = ['central']; ok(next(r for r in capabilities.bluez(bus, bluez_backend.adapters(bus)[0]) if r['operation'] == 'gatt_server')['reason'] == 'no_peripheral_role'); bus.adapter['Roles'] = ['central', 'peripheral']
# Interpreter paths and import availability are separate prerequisites.
radio.PYTHON = '/none'
with patch.object(capabilities, 'WHAD', '/none'):
    ok(run('ble-radio', 'capabilities')[0] == 0 and 'whad missing' in run('ble-radio', 'capabilities')[1])
with patch.object(whad_backend, 'library', side_effect=Unavailable('Synthetic missing WHAD.', 'whad_missing')) as missing, \
     patch.object(whad_backend, 'open_device', side_effect=AssertionError('Negative WHAD case must not acquire a device.')) as unopened:
    unavailable = run('ble-radio', *inventory)[0]
    uncaptured = run('ble-radio', 'capture', 'radio', '--allow', 'payload')[0]
    ok(unavailable == UNAVAILABLE and uncaptured == UNAVAILABLE and missing.called and not unopened.called,
       (unavailable, uncaptured, missing.call_count, unopened.call_count))
ok(run('bt-audit', 'recover')[0] == 0); P.runtime.prepare(); open(P.runtime.path + '/journal-%s.json' % ('c' * 32), 'w').write('x'); code, o, e = run('bt-audit', 'recover'); ok(code == FAILED and 'cannot be used' in o, o); os.unlink(P.runtime.path + '/journal-%s.json' % ('c' * 32))

# --- the local recording: a program instead of sudo
class Recorder(subprocess.Popen): pass
def recorder(script): return lambda name, seconds, size: subprocess.Popen([sys.executable, '-c', script], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
entry = struct.pack('<IIII', 5, 0, 7, 7) + b'\0\0\0\2abc'
good = 'import sys; o = sys.stdout.buffer; o.write(%r); o.flush(); sys.stdin.read(); o.write(%r); o.flush()' % (privileged.PCAP + entry * 2, entry)
def start(f): capture.LocalRecorder.__init__.__defaults__ = (f,)
start(recorder(good)); code, o, e = run('bt-audit', *inventory, '--json', '--capture', '--allow', 'payload'); v = json.loads(o); f = P.data + '/bluetooth/' + v['run'] + '/local-hci.pcap'
ok(code == 0 and v['events'] == [{'event': 'local_hci', 'result': 'saved', 'packets': 3, 'size': 69}] and open(f, 'rb').read() == privileged.PCAP + entry * 3 and stat.S_IMODE(os.stat(f).st_mode) == 0o600, (code, v['events'], e))
ok(run('bt-audit', *inventory, '--capture')[0] == INVALID, 'without consent')
start(recorder('import sys; sys.exit(1)')); n = len(d.sent); code, o, e = run('bt-audit', *inventory, '--json', '--capture', '--allow', 'payload'); ok(code == UNAVAILABLE and json.loads(o)['reason'] == 'capture_not_started' and len(d.sent) == n, (code, e)) # sudo was refused
start(recorder('import sys; o = sys.stdout.buffer; o.write(%r)' % (privileged.PCAP + entry))); code, o, e = run('bt-audit', *inventory, '--json', '--capture', '--allow', 'payload'); ok('capture_ended_before_the_run' in json.loads(o)['limitations'] or json.loads(o)['events'])
code, o, e = run('bt-audit', 'capture', 'local', '--json', '--allow', 'payload'); v = json.loads(o); ok(code == 0 and 'capture_limit_reached' in v['limitations'] and v['cleanup']['status'] == 'restored' and v['artifacts'], (code, v))
start(recorder(good)); signal.signal(signal.SIGALRM, lambda *_: os.kill(os.getpid(), signal.SIGINT)); signal.setitimer(signal.ITIMER_REAL, 0.4); code, o, e = run('bt-audit', 'capture', 'local', '--json', '--allow', 'payload'); v = json.loads(o); ok(code == 0 and v['execution'] == 'completed' and v['events'][0]['packets'] == 3, (code, e))

# --- the recording of the radio: what the dongle has missed makes the result weaker
class R:
    def __init__(s): s.value, s.weak, s.said = {'events': []}, [], []
    def limit(s, x): s.weak.append(x)
    def say(s, x): s.said.append(x)
def conv(client, host, packets): return types.SimpleNamespace(client=client, host=host, packets=packets)
for talks, weak in (([], ['no_connection_heard']), ([conv(None, None, [1])], ['start_of_the_connection_missed']), ([conv('a', PEER.lower(), [])], ['connection_not_followed']), ([conv('a', PEER.lower(), [1])], []), ([conv('a', OTHER.lower(), [1])], ['start_of_the_connection_missed'])):
    capture.ble_record.evaluate = lambda data: (9, talks); r = R(); capture.judge(r, file({}), {PEER.lower()}); ok(r.weak == weak, (r.weak, weak))
fake = os.path.join(P.top, 'wsniff'); open(fake, 'w').write('#!/bin/sh\necho x > "$4"\ntrap "exit 0" INT\nwhile :; do sleep 0.05; done\n'); os.chmod(fake, 0o700)
v = operations.checked({**plan('capture', 'le', 'whad', peers=[], consent=['payload']), 'limits': {'capture_seconds': 1}}); r = R(); r.folder, r.close_with, r.artifact = P.top, lambda *_: None, lambda p: r.said.append(p); capture.radio(r, v, fake, lambda: True)
ok('capture_limit_reached' in r.weak and stat.S_IMODE(os.stat(P.top + '/radio.pcap').st_mode) == 0o600, r.weak)

# --- the menus make the same plans
def menu(tool, *typed, which=None):
    left = list(typed); o = io.StringIO()
    def typed_in(text=''):
        o.write(text)
        if not left: raise EOFError
        return left.pop(0)
    menus.input = cli.input = typed_in; real = sys.stdin; sys.stdin = Input(); sys.stdin.tty = True
    try:
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o): code = cli.guarded(menus.main, tool, P.data, which)
    finally: sys.stdin = real; del menus.input, cli.input
    return code, o.getvalue(), left
menus.Menu.nearby = lambda s, transport, seconds=8: s.open() or [(PEER, 'public', 'Demo', 0x1f00), (OTHER, 'random', '', 0)]
code, o, left = menu('bt-audit', 'x', '1', '', '7', '1'); ok(code == 0 and 'Type a number' in o and '2 values' in o and not left, (code, o))
code, o, left = menu('bt-audit', '2', '1', '1', '1', ''); ok(code == 0 and '2 satisfied' in o and not left, o) # value 1 for everybody, value 2 refused
code, o, left = menu('bt-audit', '2', '1', '1', '', '', ''); ok(code == 0 and '1 satisfied, 1 violated' in o, o)
connect_to(w); n = w.count(0x12); code, o, left = menu('bt-audit', '3', '1', '1', '1', '2', '05', '2', '', 'press the button', '', 'yes'); ok(code == 0 and w.count(0x12) == n + 2 and 'press the button' in o and not left, (code, o, left))
code, o, left = menu('bt-audit', '3', '1', '1', '1', '2', '05', '', '', 'x', '', 'no'); ok(code == INVALID and w.count(0x12) == n + 2); connect_to(d)
code, o, left = menu('bt-audit', '6', file(plan('inventory'))); ok(code == 0 and '2 values' in o, o)
for tool in ('bt-audit', 'bt-emulate', 'ble-radio'): ok(menu(tool)[0] == 0 and menu(tool, '')[0] == 0, 'the end of the input ends it')
made = []; real = cli.perform; cli.perform = lambda tool, value, *a: made.append(operations.checked(value)) or (0, None); radio.start_links = lambda s: None
menu('bt-emulate', '4', '1', '1', ''); menu('bt-emulate', '3', '1', 'n', 'TANK'); menu('bt-audit', '1', which='collect'); menu('bt-emulate', '1', '1'); menu('bt-emulate', '5', '1', 'n', ''); menu('bt-audit', which='capture')
ok([(m['scenario'], m['transport'], 'personal_data' in m['consent'] or 'personal_data' in m['missing_consent']) for m in made] == [('pose', 'classic', False), ('pose', 'classic', True), ('collect', 'classic', True), ('emulate', 'le', False), ('emulate', 'classic', False), ('capture', 'le', False)], [(m['scenario'], m['missing_consent']) for m in made])
ok(made[0]['identity']['name'] == menus.NAME and made[1]['identity']['name'] == 'TANK' and made[3]['fixture']['authorized'] == [PEER] and all(m['peers'] == [{'address': PEER, 'address_type': 'public'}] for m in made[:5]) and all(m['missing_consent'] for m in made))
cli.perform = real

# --- the dongle
class Char:
    def __init__(s, uuid, handle, rights, value): s.uuid, s.value_handle, s.properties, s.value, s.gatt = uuid, handle, rights, value, G
    def descriptors(s): return [types.SimpleNamespace(type_uuid='2902', handle=s.value_handle + 1)] if s.properties & 48 else []
class G:
    cb = {}
    register_notification_callback = classmethod(lambda c, h, f: c.cb.__setitem__(h, f)); unregister_notification_callback = classmethod(lambda c, h: c.cb.pop(h))
class InsufficientAuthenticationError(Exception): pass
class GattTimeoutException(Exception): pass
class ConnectionLostException(Exception): pass
class Far:
    chars = [Char(long_uuid(2), 3, 2, b'free'), Char(long_uuid(3), 5, 2 | 8 | 4, b''), Char(long_uuid(4), 7, 16, b'')]; written = []; fail = None; setting = b'\0\0'
    def get_mtu(s): return 50
    def discover(s): pass
    def services(s): return [types.SimpleNamespace(uuid=SERVICE, characteristics=lambda: s.chars)]
    def read(s, h, offset=None, long=False):
        if Far.fail: raise Far.fail
        return s.setting if h == 8 else next(c.value for c in s.chars if c.value_handle == h)[offset or 0:]
    def write(s, h, v):
        if Far.fail: raise Far.fail
        s.written.append((h, v)); [f(h, b'news', indication=False) for f in [G.cb.get(7)] if f and v == b'\1\0']; return True
    def write_command(s, h, v): s.written.append((h, v))
    def disconnect(s): pass
class CommandResult: pass
class Success(CommandResult): pass
class BLE:
    def __init__(s, device): s.device, s.hub, s.started = device, device.hub, False
    def send_command(s, message, keep=None): return s.device.send_command(message, keep=keep)
    def start(s): s.started = True; return True
    def stop(s):
        if not s.started: return True
        accepted = isinstance(s.send_command('stop'), Success)
        if accepted: s.started = False
        return accepted
class Central(BLE):
    def stop(s): BLE.stop(s) # WHAD 1.2.18 drops the base return value.
    def connect(s, address, random=False, timeout=0): Central.to = address, random; return Far()
    can_be_central = can_be_peripheral = can_scan = lambda s: True
    can_send = support_raw_pdu = can_set_bd_address = can_reactive_jam = can_sniff_advertisements = lambda s: True
    can_sniff_new_connection = lambda s: False
port_order = []; port.hold, port.release, port.keep = (lambda owner: port_order.append('hold')), (lambda owner: port_order.append('release')), (lambda: None) # the real one is in test_port.py
whad, ble_ = types.ModuleType('whad'), types.ModuleType('whad.ble'); dev = types.ModuleType('whad.device'); ble_.Central, ble_.BLE, whad.ble = Central, BLE, ble_
firmware_info = types.SimpleNamespace(version_str='1.1.6', whad_version=2, fw_author='Romain Cayre', fw_url='https://github.com/whad-team/butterfly')
def stop_command(message, keep=None):
    assert message == 'stop'
    port_order.append('stop')
    return Success()
def fake_device(name):
    port_order.append('create')
    return types.SimpleNamespace(info=firmware_info, close=lambda: port_order.append('close'), send_command=stop_command,
                                 hub=types.SimpleNamespace(ble=types.SimpleNamespace(create_stop=lambda: 'stop')))
dev.WhadDevice = types.SimpleNamespace(create=fake_device)
helpers, results = types.ModuleType('whad.helpers'), types.ModuleType('whad.hub.generic.cmdresult')
helpers.message_filter = lambda result: result
results.CommandResult, results.Success = CommandResult, Success
sys.modules.update({'whad': whad, 'whad.ble': ble_, 'whad.device': dev,
                    'whad.helpers': helpers, 'whad.hub.generic.cmdresult': results})
code, o, e = run('ble-radio', *inventory, '--json'); v = json.loads(o); ok(code == 0 and v['backend'] == 'whad' and v['versions'] == {'whad': '1.2.18', 'mtu': '50'} and v['operations'][0]['size'] == 3 and Central.to == (PEER, False), (code, e, o))
A = lambda n, how, expected, **m: {'at': at(n), 'access': how, 'state': 'unpaired', 'expected': expected, **m}
code, o, e = run('ble-radio', 'le', 'access', '--plan', file(plan('access', 'le', 'whad', policy=[A(2, 'read', 'allow'), A(4, 'subscribe', 'allow'), {**A(2, 'read', 'allow'), 'state': 'paired'}])), '--allow', 'pairing', '--json'); v = json.loads(o); ok([(r['verdict'], r['reason']) for r in v['rules']] == [('satisfied', None), ('satisfied', None), ('inconclusive', 'not_supported_by_backend')] and Far.written[-2:] == [(8, b'\1\0'), (8, b'\0\0')], (v['rules'], Far.written))
for error, found in ((InsufficientAuthenticationError(), ('refused', 'insufficient_authentication')), (GattTimeoutException(), ('timeout', 'no_answer')), (ConnectionLostException(), ('lost', 'connection_lost'))):
    Far.fail = error; code, o, e = run('ble-radio', 'le', 'transact', '--plan', file(plan('transact', 'le', 'whad', operations=[{'method': 'read', 'at': at(2)}])), '--json'); x = json.loads(o)['operations'][0]; ok((x['delivery'], x['error']) == found, (x, found))
Far.fail = None; c = whad_backend.Client(PEER, False); a = c.attributes()[1]; raises(gatt.NotPossible, c.write_long, a, b'x' * 47); c.write_long(a, b'x' * 48); ok(Far.written[-1] == (5, b'x' * 48)); c.reconnect(); ok(c.generation == 1); c.close()
ok(whad_backend.abilities() == {'central', 'peripheral', 'scan', 'raw', 'advertise', 'interference', 'connection_probe'})
with patch.object(capabilities.os.path, 'exists', return_value=True):
    ok({(r['ready'], r['reason']) for r in capabilities.whad() if r['supported'] == 'yes'} <= {('no', 'no_dongle')})
    rows = {r['operation']: r for r in capabilities.whad({'central', 'scan'})}
    ok(rows['gatt_server']['reason'] == 'not_in_firmware' and rows['gatt_client_paired']['supported'] == 'no')
# the dongle as a test device: the same engine answers, a stranger is disconnected
class HookReturnValue(Exception): value = property(lambda s: s.args[0])
class HookReturnGattError(Exception): pass
class Characteristic:
    def __init__(s, uuid, value=b'', properties=0): s.uuid, s.value, s.properties = uuid, value, properties
class PrimaryService:
    def __init__(s, uuid, **chars): s.__dict__.update(chars); s.uuid = uuid
class GenericProfile:
    def __init__(s):
        n = 2
        for x in type(s).__dict__.values():
            for c in (vars(x).values() if isinstance(x, PrimaryService) else ()):
                if isinstance(c, Characteristic): c.value_handle = n; n += 2
class Peripheral(BLE):
    def __init__(s, device, profile, adv_data, scan_data): BLE.__init__(s, device); s.profile, s.remote_peer, s.conn_handle, s.gone, s.shown = profile, None, 1, [], []; s.mode = 'device'; s.did = []; Peripheral.last = s
    def disconnect(s, handle): s.gone.append(handle)
    def send_command(s, message, keep=None): s.stopped = True; s.did.append('stop'); return s.device.send_command(message, keep=keep)
    def enable_peripheral_mode(s, adv_data, scan_data): s.shown.append((adv_data, scan_data)); s.mode = 'device'; return True
    def enable_scan_mode(s, active=False): s.mode = 'listen'; return not active
    def start(s):
        import threading
        s.did.append(s.mode)
        s.started = Peripheral.works if s.mode == 'listen' or len(s.shown) > 1 else True
        if s.mode == 'listen' or len(s.shown) > 1: return s.started
        threading.Thread(target=visit, args=(s,), daemon=True).start(); return True
    works = True
def hook(f, *a):
    try: f(*a); return None
    except HookReturnValue as e: return e.value
    except HookReturnGattError as e: return e.args # request, handle, error
def visit(s):
    p, c = s.profile, s.profile.service0; x = visits
    s.remote_peer = PEER.lower() + ' (public)'; p.on_connect(1); x.append(hook(p.on_characteristic_read, c, c.c000, 5, 20)); x.append(hook(p.on_characteristic_write, c, c.c001, 0, b'\1', False)); x.append(hook(p.on_characteristic_write, c, c.c001, 0, b'\1', False)); x.append(c.c002.value)
    p.on_characteristic_subscribed(c, c.c002, True, False); x.append(hook(p.on_characteristic_read, c, c.c004, 0, 20)); x.append(hook(p.on_characteristic_read, c, c.c004, 5, 20)); x.append(hook(p.on_characteristic_write, c, c.c004, 0, b'\1', True)); p.on_disconnect(1); s.remote_peer = OTHER.lower() + ' (random)'; p.on_connect(1); x.append(hook(p.on_characteristic_read, c, c.c000, 0, 20))
visits = []; ble_.Peripheral = Peripheral; field = lambda *a, **k: a
for name, parts in {'exceptions': {'HookReturnValue': HookReturnValue, 'HookReturnGattError': HookReturnGattError}, 'profile': {'Characteristic': Characteristic, 'GenericProfile': GenericProfile, 'PrimaryService': PrimaryService},
                    'profile.advdata': {n: field for n in ('AdvCompleteLocalName', 'AdvCompServiceUuid16List', 'AdvCompServiceUuid128List', 'AdvDataFieldList', 'AdvFlagsField')}, 'profile.attribute': {'UUID': str}}.items():
    m = types.ModuleType('whad.ble.' + name); m.__dict__.update(parts); sys.modules['whad.ble.' + name] = m
code, o, e = run('ble-radio', 'le', 'emulate', '--target', PEER, '--address-type', 'public', '--timeout', '1', '--allow', 'emulation', '--json'); v = json.loads(o)
ok(code == 0 and visits == [b'TEST-MARKER', None, (0x12, None, 3), b'\1', (0x0a, None, 8), (0x0c, None, 8), None, (0x0a, None, 8)] and Peripheral.last.gone == [1] and len(Peripheral.last.shown) == 2 and Peripheral.last.did[:8] == ['stop', 'listen', 'stop', 'device'] * 2 and Peripheral.last.stopped and 'unknown_client_refused' in v['limitations'] and ('notified', 'accepted') in [(e['event'], e['result']) for e in v['events']] and OTHER not in o and v['cleanup']['status'] == 'restored', (code, visits, v['limitations'], e))
visits.clear(); Peripheral.works = False; code, o, e = run('ble-radio', 'le', 'emulate', '--target', PEER, '--address-type', 'public', '--timeout', '3', '--allow', 'emulation', '--json'); ok(code == FAILED and json.loads(o)['reason'] == 'dongle_lost', (code, o)); Peripheral.works = True
ok(port_order[:2] == ['hold', 'create'] and port_order[-3:] == ['stop', 'release', 'close'] and port_order.count('hold') == port_order.count('release') == port_order.count('close'), port_order) # otherwise the dongle restarts at each end
class WhadDeviceTimeout(Exception): pass
def init_timeout(*args, **kwargs): raise WhadDeviceTimeout('/dev/PRIVATE-DEVICE PRIVATE-SERIAL')
ble_.Peripheral = init_timeout
code, o, e = run('ble-radio', 'le', 'emulate', '--target', PEER, '--address-type', 'public', '--timeout', '1', '--allow', 'emulation', '--json')
ok(code == UNAVAILABLE and json.loads(o)['reason'] == 'whad_peripheral_init_timeout' and 'PRIVATE' not in o + e, (code, o, e))
ble_.Peripheral = Peripheral
ok(port_order[-5:] == ['hold', 'create', 'stop', 'release', 'close'] and port_order.count('hold') == port_order.count('release') == port_order.count('close'), port_order) # owned-device Stop is required even if construction returned no connector
def busy(name): raise OSError('busy')
dev.WhadDevice.create = busy; code, o, e = run('ble-radio', *inventory, '--json'); ok(code == UNAVAILABLE and json.loads(o)['reason'] == 'whad_device_create_serial_unavailable', (code, o))

# --- the table: what was there before is noted before BlueZ switches Pairable on for the agent (DEF-BT-08)
sys.path.insert(0, os.path.join(ROOT, 'tools', 'apps', 'bluetooth'))
import importlib.util
spec = importlib.util.spec_from_file_location('bluetooth_app', os.path.join(ROOT, 'tools', 'apps', 'bluetooth', 'bt-audit.py'))
bluetooth = importlib.util.module_from_spec(spec); spec.loader.exec_module(bluetooth)
for before in (False, True):
    bus.adapter['Pairable'] = before; v = bluetooth.Devices(bus); v.start(); ok(bus.adapter['Pairable'] is False, 'nobody can pair while it looks')
    ok([(e['before'], e['after']) for e in v.journal.entries] == ([(True, False)] if before else []), v.journal.entries); v.close(); ok(bus.adapter['Pairable'] is before)

# --- the programs themselves: exit codes, and no icon of an app is lost
for name in ('bt-audit', 'bt-emulate', 'ble-radio'):
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'apps', 'bluetooth', name + '.py'), 'nothing'], capture_output=True, text=True, timeout=60); ok(r.returncode == INVALID and 'use: dkit ' + name in r.stderr and 'Traceback' not in r.stderr, r)
    env = {**os.environ, 'APP': os.path.join(ROOT, 'tools', 'apps', 'bluetooth', name + '.sh'), 'APP_DIR': os.path.join(ROOT, 'tools', 'apps', 'bluetooth'), 'DIR': os.path.join(ROOT, 'tools'), 'OUT': P.data}
    r = subprocess.run(['bash', '-c', '. "$APP"; run --help'], capture_output=True, text=True, timeout=60, env=env); ok(r.returncode == 0 and 'use: dkit ' + name in r.stdout, r)
missing_whad = '''. "$APP"
function [ {
    if [[ $# == 3 && $1 == -x && $2 == /opt/whad/bin/wsniff && $3 == ']' ]]; then return 1; fi
    builtin [ "$@"
}
run le inventory
'''
r = subprocess.run(['bash', '-c', missing_whad], capture_output=True, text=True, timeout=60, env=env); ok(r.returncode == UNAVAILABLE and 'WHAD is not installed' in r.stdout, r)
end()
