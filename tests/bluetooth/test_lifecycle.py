# Locks, the journal of the changes on an adapter, taking them back, recover and signals
import json, os, signal, subprocess, sys, time
from fake_bluez import FakeBus, HCI, ME, OTHER, PEER, Place, end, ok, path_of, raises
from lib import session
from lib.bluetooth import bluez_backend, lifecycle, privileged
from lib.bluetooth.problems import Busy, Gone, Problem, StorageFailed, Unavailable

RUN = 'a' * 32
def start(**values):
    p, bus = Place(), FakeBus(**values)
    p.runtime.prepare()
    return p, bus, bluez_backend.adapters(bus)[0]
def class_of(bus):
    def change(_name, number): bus.adapter['Class'] = bus.adapter['Class'] & ~0x1ffc | number & 0x1ffc
    privileged.set_class = change

# --- locks: another process of this user, not another role, all or none
p, bus, a = start()
other = lifecycle.Runtime(p.runtime.path)
p.runtime.lock(('hci', 'control')); raises(Busy, other.lock, ('hci', 'control')); other.lock(('hci', 'capture')); other.unlock()
raises(Busy, other.lock, ('hci', 'capture'), ('hci', 'control')); ok(not other.locks, 'none of them stays')
p.runtime.lock(('hci', 'control')); p.runtime.unlock(); other.lock(('hci', 'control')); other.unlock(); raises(Problem, other.lock, ('../x', 'control'))
os.chmod(p.runtime.path, 0o755); raises(Unavailable, other.lock, ('hci', 'control')); os.chmod(p.runtime.path, 0o700)
raises(Unavailable, lifecycle.Runtime(p.top + '/not/there').lock, ('hci', 'control'))
os.symlink('/etc/hostname', p.runtime.path + '/lock-bad-control'); raises(Unavailable, other.lock, ('bad', 'control'))

# --- everything comes back, the kind of the device with its real bits (DEF-BT-02)
class_of(bus); j = lifecycle.Journal(p.runtime, RUN, 'bt-emulate', a); file = p.runtime.path + '/journal-%s.json' % RUN
ok(os.stat(file).st_mode & 0o777 == 0o600)
j.change_class(0x0708); ok(bus.adapter['Class'] == 0x6e0708 and json.load(open(file))['entries'][0]['before'] == 0x6e020c, 'the kind')
j.change('Alias', 'Fake'); j.change('Discoverable', True); j.change('Discoverable', True); ok(len(j.entries) == 3, 'only changes')
j.expect_bond(PEER); bus.device(PEER, Paired=True); bus.device(OTHER, Paired=True)
ok(j.restore() == 'restored' and bus.adapter['Class'] == 0x6e020c and bus.adapter['Alias'] == 'my phone' and not bus.adapter['Discoverable'], bus.adapter)
ok(bus.bonds() == {OTHER} and not os.path.exists(file), 'only the bond of the run goes (DEF-BT-01)')
ok([e['state'] for e in j.report()] == ['restored'] * 4 and PEER not in str(j.report()), j.report())

# --- an old bond is never expected, so it can never be removed (DEF-BT-01)
j = lifecycle.Journal(p.runtime, RUN, 'bt-emulate', a); ok(raises(Unavailable, j.expect_bond, OTHER).reason == 'existing_bond'); ok(j.restore() == 'not_required' and OTHER in bus.bonds())
j = lifecycle.Journal(p.runtime, RUN, 'bt-emulate', a); j.expect_bond(PEER); j.expect_bond(PEER); bus.device(PEER, Paired=True); j.keep_bond(PEER); ok(j.restore() == 'not_required' and PEER in bus.bonds(), 'kept')
del bus.tree[path_of(PEER)]

# --- a refused restoration is no success, and stays open (DEF-BT-03)
j = lifecycle.Journal(p.runtime, RUN, 'bt-emulate', a); j.change('Alias', 'Fake'); j.expect_bond(PEER); bus.device(PEER, Paired=True)
bus.refuse = {'Set Alias': 'Failed', 'RemoveDevice': 'NotReady'}
ok(j.restore() == 'failed' and os.path.exists(file) and {e['state'] for e in j.report()} == {'failed'}, j.report())
bus.refuse = {}; ok(j.restore() == 'restored' and bus.adapter['Alias'] == 'my phone' and PEER not in bus.bonds(), 'the second time')
# somebody else has changed it since: it stays
j = lifecycle.Journal(p.runtime, RUN, 'bt-emulate', a); j.change('Alias', 'Fake'); bus.adapter['Alias'] = 'by the user'
ok(j.restore() == 'failed' and bus.adapter['Alias'] == 'by the user' and j.report()[0]['state'] == 'conflict'); bus.adapter['Alias'] = 'my phone'; os.unlink(file)
# the adapter is gone
j = lifecycle.Journal(p.runtime, RUN, 'bt-emulate', a); j.change('Alias', 'Fake'); tree, bus.tree = bus.tree, {}
ok(j.restore() == 'unknown' and os.path.exists(file)); bus.tree = tree

# --- recover: only runs that have ended, only with a journal that is right
def recover(adapter_of=lambda address: a if address == ME else None):
    p.said.clear(); return lifecycle.recover(p.runtime, adapter_of, p.say)
value = json.load(open(file)); ok(not p.runtime.stale(), 'its own run is alive'); ok(recover() and bus.adapter['Alias'] == 'Fake', 'a running one is left alone')
def left(**more): json.dump({**value, 'owner': {**value['owner'], 'started': 1}, **more}, open(file, 'w')); os.chmod(file, 0o600)
left(); ok(len(p.runtime.stale()) == 1); other.lock((a.radio, 'control')); ok(not recover() and bus.adapter['Alias'] == 'Fake', 'busy'); other.unlock()
def gone(_): raise Gone()
ok(not recover(gone) and os.path.exists(file) and 'not there' in p.text, p.text)
ok(recover() and bus.adapter['Alias'] == 'my phone' and not os.path.exists(file) and 'as before' in p.text, p.text); ok(recover() and 'No run' in p.text)
bus.adapter['Alias'] = 'Fake'
bond = {'kind': 'bond', 'address': OTHER, 'state': 'pending'}
for bad in ({'entries': [{**value['entries'][0], 'name': 'Powered'}]}, {'entries': [{**value['entries'][0], 'before': 5}]}, {'schema_version': 2}, {'run': 'b' * 32}, {'uid': 1}, {'extra': 1},
            {'entries': [bond]}, {'adapter': '/etc'}, {'owner': {'pid': 1, 'started': 1, 'boot': 'other'}}, {'entries': 5}, {'bonds': None}):
    left(**bad); ok(not recover() and bus.adapter['Alias'] == 'Fake' and OTHER in bus.bonds() and os.path.exists(file) and 'cannot be used' in p.text, (bad, p.text))
for text in ('', '{', '[' * 5000, 'x' * (lifecycle.MOST + 5)):
    open(file, 'w').write(text); ok(not recover() and os.path.exists(file), 'damaged')
left(); os.chmod(file, 0o644); ok(not recover(), 'open for others'); os.unlink(file); os.symlink('/etc/hostname', file); ok(not recover(), 'a link'); os.unlink(file)
# a change that cannot be noted is not made
j = lifecycle.Journal(p.runtime, RUN, 'bt-emulate', a); bus.adapter['Alias'] = 'my phone'; real = lifecycle.store.replace
def full(*_): raise OSError(28, 'No space left')
lifecycle.store.replace = full; raises(StorageFailed, j.change, 'Alias', 'Fake'); ok(bus.adapter['Alias'] == 'my phone' and not j.entries); lifecycle.store.replace = real; j.forget()

# --- signals end a run as an exception, also one that was raised while GLib had the control, and not twice
def sends(number):
    with lifecycle.signals(): os.kill(os.getpid(), number); time.sleep(1)
raises(KeyboardInterrupt, sends, signal.SIGINT); raises(session.Closed, sends, signal.SIGTERM); raises(session.Closed, sends, signal.SIGHUP)
def swallowed():
    with lifecycle.signals():
        try: os.kill(os.getpid(), signal.SIGTERM); time.sleep(1)
        except BaseException: pass # what PyGObject does with an exception in a callback
        bus.wait(1)
raises(session.Closed, swallowed)
with lifecycle.signals(), lifecycle.undisturbed(): os.kill(os.getpid(), signal.SIGINT); time.sleep(0.05)
ok(signal.getsignal(signal.SIGTERM) == signal.SIG_DFL, 'as before')

# --- which adapter
two = FakeBus(); two.tree['/org/bluez/hci1'] = {'org.bluez.Adapter1': {'Address': OTHER, 'Powered': False}}
ok(raises(Problem, bluez_backend.choose_adapter, two).reason == 'ambiguous_adapter'); ok(bluez_backend.choose_adapter(two, 'hci0').address == ME and bluez_backend.choose_adapter(two, ME.lower()).name == 'hci0')
ok(raises(Unavailable, bluez_backend.choose_adapter, two, 'hci1').reason == 'adapter_off'); ok(raises(Unavailable, bluez_backend.choose_adapter, two, 'hci7').reason == 'no_adapter')
ok(bluez_backend.choose_adapter(two, ask=lambda names: names.index('hci0')).name == 'hci0'); two.refuse['GetManagedObjects'] = 'ServiceUnknown'; ok(raises(Unavailable, bluez_backend.choose_adapter, two).reason == 'no_bluez')
two.refuse = {}; two.tree = {}; ok(raises(Unavailable, bluez_backend.choose_adapter, two).reason == 'no_adapter')

# --- the program with root rights: only these arguments, the right message for the kernel
import struct
import importlib; importlib.reload(privileged)
class Link:
    def __init__(s, answer): s.answer, s.sent, s.fd = answer, [], os.pipe()
    def fileno(s): return s.fd[0]
    def send(s, d): s.sent.append(d); os.write(s.fd[1], b'x')
    def recv(s, _n): return s.answer
l = Link(struct.pack('<HHHHB', 1, 0, 6, 0x0E, 0)); ok(privileged.change_class('hci0', 7, 2, l) == 0 and l.sent == [bytes.fromhex('0e00000002000708')], l.sent)
ok(privileged.change_class('hci0', 7, 2, Link(struct.pack('<HHHHB', 2, 0, 3, 0x0E, 0x0D))) == 1, 'refused'); ok(privileged.change_class('hci0', 7, 2, Link(struct.pack('<HHHHB', 1, 1, 3, 0x0E, 0)), 0.1) == 1, 'an answer for another adapter')
for bad in ([], ['class', 'hci0', '7'], ['class', 'hci0;x', '7', '2'], ['class', 'hci0', '32', '0'], ['class', 'hci0', '1', '64'], ['capture', 'hci0', '9999', '5'], ['capture', 'hci0', '5', '-1'], ['shell', 'hci0', '1', '1']): ok(privileged.main(bad) == 2, bad)
m = struct.pack('<HHH', 2, 0, 3) + b'abc'; e = privileged.packet(m, 0, 5.5); ok(e == struct.pack('<IIII', 5, 500000, 7, 7) + b'\0\0\0\2abc', e)
ok(privileged.packet(m, 1, 5) is None and privileged.packet(struct.pack('<HHH', 13, 0, 1) + b'x', 0, 5) is None and privileged.packet(b'x', 0, 5) is None, 'others')
r = subprocess.run([sys.executable, '-I', '-B', privileged.__file__, 'class', 'hci0', 'x', '1'], capture_output=True); ok(r.returncode == 2 and not r.stdout, r)
end()
