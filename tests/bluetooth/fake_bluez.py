"""Imitations for the Bluetooth tests: BlueZ and obexd on D-Bus, and an LE device that answers ATT requests.
Nothing here needs D-Bus, a radio or WHAD. All addresses and values are made up."""
import os
import socket
import struct
import sys
import tempfile
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
sys.path[:0] = [os.path.join(ROOT, 'tools', 'apps', 'bluetooth'), os.path.join(ROOT, 'tools')]
sys.dont_write_bytecode = True
for name, value in {'BDADDR_ANY': '00:00:00:00:00:00', 'AF_BLUETOOTH': 31, 'BTPROTO_L2CAP': 0, 'BTPROTO_RFCOMM': 3, 'SOCK_SEQPACKET': 5}.items():
    if not hasattr(socket, name):
        setattr(socket, name, value)
from lib.bluetooth import att, lifecycle, operations # pylint: disable=wrong-import-position
from lib.bluetooth.bluez_backend import ADAPTER, DEVICE, BusError, Pending # pylint: disable=wrong-import-position

HCI, ME = '/org/bluez/hci0', '00:00:5E:00:53:01'
PEER, OTHER = '00:00:5E:00:53:AA', '00:00:5E:00:53:BB'
checks = [0]


def ok(good, text=''):
    checks[0] += 1
    if not good:
        print('FAILED', sys._getframe(1).f_lineno, text)
        sys.exit(1)


def raises(kind, action, *args, **more):
    """The exception, or the end of the test"""
    try:
        action(*args, **more)
    except kind as e:
        ok(True)
        return e
    ok(False, 'no %s from line %d' % (kind, sys._getframe(1).f_lineno))
    return None


def path_of(address, adapter=HCI):
    return adapter + '/dev_' + address.replace(':', '_')


class FakeReply:
    def __init__(self, files=()):
        self.result, self.failed, self.files, self.then = None, None, files, lambda: None

    def value(self, _signature=None, *values):
        self.result = values
        self.then()

    def error(self, name):
        self.failed = name
        self.then()

    def file(self, index):
        return self.files[index]


class FakeBus:
    """What bluez_backend.Bus offers. on[method] = function(path, *values), refuse[method] = name of an error"""
    def __init__(self, **values):
        self.tree = {HCI: {ADAPTER: {'Address': ME, 'AddressType': 'public', 'Powered': True, 'Alias': 'my phone', 'Pairable': False, 'Discoverable': False,
                                     'DiscoverableTimeout': 0, 'PairableTimeout': 0, 'Class': 0x6e020c, 'Roles': ['central', 'peripheral'], **values},
                           'org.bluez.GattManager1': {}, 'org.bluez.LEAdvertisingManager1': {}}}
        self.absent = set() # programs that start when they are asked for something
        self.calls, self.on, self.refuse, self.exports, self.listeners, self.script, self.emitted = [], {}, {}, {}, [], [], []

    @property
    def adapter(self):
        return self.tree[HCI][ADAPTER]

    def device(self, address, **values):
        self.tree[path_of(address)] = {DEVICE: {'Address': address, 'Paired': False, 'Connected': False, 'ServicesResolved': True, **values}}

    def bonds(self):
        return {v[DEVICE]['Address'] for v in self.tree.values() if DEVICE in v and v[DEVICE]['Paired']}

    def variant(self, _signature, value):
        return value

    def call(self, name, path, interface, method, signature=None, *values, seconds=15):
        self.calls.append((method, path, *values))
        self.absent.discard(name)
        if method in self.refuse:
            raise BusError(self.refuse[method])
        if method in self.on:
            return self.on[method](path, *values)
        if method in ('RegisterAgent', 'UnregisterAgent') and path == '/org/bluez':
            self.adapter['Pairable'] = method == 'RegisterAgent' # the first agent and the last one switch it, without AlwaysPairable in main.conf
        if method == 'StopUnit':
            self.absent.add('org.bluez.obex')
        if method == 'RemoveDevice':
            del self.tree[values[0]]
        elif method == 'GetAll':
            return (dict(self.tree[path][values[0]]),)
        return ()

    def start(self, *args, seconds=15):
        out = Pending()
        out.done = True
        try:
            out.value = self.call(*args)
            if isinstance(out.value, Pending):
                return out.value
        except BusError as e:
            out.error = e
        return out

    def get(self, _name, path, interface, key):
        if 'Get' in self.refuse:
            raise BusError(self.refuse['Get'])
        try:
            return self.tree[path][interface][key]
        except KeyError:
            raise BusError('UnknownObject') from None

    def set(self, _name, path, interface, key, _signature, value):
        self.calls.append(('Set', path, key, value))
        if 'Set ' + key in self.refuse:
            raise BusError(self.refuse['Set ' + key])
        if path not in self.tree:
            raise BusError('UnknownObject')
        self.tree[path][interface][key] = value

    def objects(self, name=None):
        if 'GetManagedObjects' in self.refuse:
            raise BusError(self.refuse['GetManagedObjects'])
        return {p: {i: dict(v) for i, v in x.items()} for p, x in self.tree.items()}

    def owner(self, name=None):
        return ':1.1'

    def running(self, name):
        return name not in self.absent

    def listen(self, name, interface, member, action):
        entry = interface, member, action
        self.listeners.append(entry)
        return lambda: self.listeners.remove(entry)

    def signal(self, path, interface, member, *values):
        for i, m, action in list(self.listeners):
            if i == interface and m in (None, member):
                action(path, values)

    def step(self):
        if self.script:
            self.script.pop(0)()
        lifecycle.go_on()

    def wait(self, seconds, until=lambda: False):
        end = time.monotonic() + seconds
        while True:
            self.step()
            if until():
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.002)

    def later(self, _milliseconds, action):
        self.script.append(action)

    def export(self, path, _xml, method, get=None):
        self.exports[path] = method, get
        return lambda: self.exports.pop(path)

    def ask(self, path, name, *values, sender=':1.1', files=()):
        """BlueZ calls an object of the program"""
        reply = FakeReply(files)
        self.exports[path][0](sender, '', name, values, reply)
        return reply

    def emit(self, path, interface, name, _signature, *values):
        self.emitted.append((path, name, values))

    def names(self):
        return [c[0] for c in self.calls]


def pairs_with_question(bus, address, kind='RequestConfirmation', values=(123456,)):
    """Pair() of BlueZ: it asks the agent, and there is a bond if the answer is no error"""
    def pair(path):
        call = Pending()

        def ask():
            reply = FakeReply()

            def then():
                call.done = True
                if reply.failed:
                    call.error = BusError('AuthenticationRejected')
                else:
                    bus.tree[path][DEVICE]['Paired'] = True
            reply.then = then
            bus.exports['/dkit/agent'][0](':1.1', 'org.bluez.Agent1', kind, (path, *values), reply)
        bus.script.append(ask)
        return call
    bus.on['Pair'] = pair


# --- an LE device behind a socket

def u(n):
    return struct.pack('<H', n)


SERVICE = '7d1d0001-5bd9-4f4a-9f0e-d1c7d1700000'


def long_uuid(n):
    return '7d1d%04x-5bd9-4f4a-9f0e-d1c7d1700000' % n


class Value:
    def __init__(self, number, rights, value=b'', read=0, write=0, action=None):
        self.uuid, self.rights, self.value, self.read, self.write, self.action, self.setting, self.handle = long_uuid(number), rights, value, read, write, action, b'\0\0', 0


class Device:
    """values: [[Value]], one list for each service, all services have the same UUID. silent, lost: codes of requests"""
    def __init__(self, *services, mtu=64):
        self.services, self.mtu, self.sent, self.silent, self.lost, self.links, self.first = services, mtu, [], set(), set(), 0, 1
        self.prepared, self.level, self.extra, self.now = [], 1, [], 23
        self.place()

    def place(self):
        at = self.first
        self.rows = [] # (handle, type, contents)
        for values in self.services:
            top, at = at, at + 1
            for v in values:
                v.handle = at + 1
                self.rows += [(at, 0x2803, bytes([v.rights]) + u(at + 1) + self.uuid(v.uuid)), (at + 1, v.uuid, v)]
                at += 2
                if v.rights & 48:
                    self.rows.append((at, 0x2902, v))
                    at += 1
            self.rows.append((top, 0x2800, u(at - 1)))
        self.rows.sort(key=lambda r: r[0])

    @staticmethod
    def uuid(text):
        return bytes.fromhex(text.replace('-', ''))[::-1]

    def count(self, code):
        return sum(d[0] == code for d in self.sent)

    def answer(self, d):
        self.sent.append(d)
        code = d[0]
        if code in self.silent:
            return []
        if code in self.lost:
            return [ConnectionResetError()]
        wrong = lambda number, handle=0: [bytes([1, code]) + u(handle) + bytes([number])]
        extra, self.extra = self.extra, []
        if code == 2:
            self.now = max(23, min(self.mtu, struct.unpack_from('<H', d, 1)[0]))
            return [b'\3' + u(self.mtu)]
        if code in (0x10, 8, 4):
            a, z = struct.unpack_from('<HH', d, 1)
            kind = {0x10: 0x2800, 8: 0x2803}.get(code)
            for handle, t, contents in self.rows:
                if a <= handle <= z and kind in (None, t):
                    if code == 4:
                        both = u(t) if isinstance(t, int) else self.uuid(t)
                        return [bytes([5, 1 if len(both) == 2 else 2]) + u(handle) + both]
                    entry = u(handle) + contents + (self.uuid(SERVICE) if code == 0x10 else b'')
                    return [bytes([code + 1, len(entry)]) + entry]
            return wrong(0x0A)
        if code == 0x18:
            for v, at, part in self.prepared if d[1] else ():
                v.value = v.value[:at] + part
            self.prepared = []
            return [b'\x19']
        if code == 0x1E:
            return []
        handle = struct.unpack_from('<H', d, 1)[0] if len(d) > 2 else 0
        found = next(((t, v) for h, t, v in self.rows if h == handle and isinstance(v, Value)), None)
        if not found:
            return [] if code == 0x52 else wrong(1, handle)
        t, v = found
        if t == 0x2902:
            if code == 0x12:
                v.setting = d[3:]
                return extra + [b'\x13'] + ([b'\x1b' + u(v.handle) + b'news'] if v.setting[0] else [])
            return [b'\x0b' + v.setting]
        if code in (0x0A, 0x0C):
            if v.read or not v.rights & 2:
                return wrong(v.read or 2, handle)
            at = struct.unpack_from('<H', d, 3)[0] if code == 0x0C else 0
            if at > len(v.value):
                return wrong(7, handle)
            return extra + [bytes([code + 1]) + v.value[at:at + self.now - 1]]
        if code in (0x12, 0x52, 0x16):
            if v.write or not v.rights & 12:
                return [] if code == 0x52 else wrong(v.write or 3, handle)
            if code == 0x16:
                self.prepared.append((v, struct.unpack_from('<H', d, 3)[0], d[5:]))
                return [b'\x17' + d[1:]]
            done = v.action(d[3:]) if v.action else None
            if done:
                return wrong(done, handle)
            v.value = v.value if v.action else d[3:]
            return extra + ([] if code == 0x52 else [b'\x13'])
        return wrong(6, handle)


class FakeSocket:
    def __init__(self, device):
        self.device, self.queue, self.closed = device, [], False

    def send(self, data):
        if self.closed:
            raise OSError(9, 'closed')
        self.queue += self.device.answer(data)

    def settimeout(self, seconds):
        assert seconds > 0

    def recv(self, _size):
        if not self.queue:
            raise TimeoutError
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def getsockopt(self, *_):
        return bytes([self.device.level])

    def close(self):
        self.closed = True


def connect_to(device):
    """All connections of att.py go to this device"""
    def link(self, address, port=0, channel=0, kind=0, adapter=None):
        if device is None or device.links is None:
            raise OSError(112, 'Host is down')
        device.links += 1
        device.now = 23
        device.last = address, kind, adapter
        self.socket = FakeSocket(device)
    att.Link.__init__ = link


# --- a place for a run

class Place:
    """A data folder, a runtime folder and what is said on the screen"""
    def __init__(self):
        self.top = tempfile.mkdtemp()
        os.chmod(self.top, 0o700)
        self.data, self.said, self.answers = os.path.join(self.top, 'data'), [], []
        os.mkdir(self.data, 0o700)
        self.runtime = lifecycle.Runtime(os.path.join(self.top, 'dkit-bluetooth'))

    def say(self, *text):
        self.said.append(' '.join(map(str, text)))

    @property
    def text(self):
        return '\n'.join(self.said)

    def question(self, _bus, text, _seconds=60, cancelled=lambda: False):
        self.said.append(text)
        return self.answers.pop(0) if self.answers else None

    def journals(self):
        return [n for n in os.listdir(self.runtime.path) if n.startswith('journal-')] if os.path.isdir(self.runtime.path) else []


def plan(scenario, transport='le', backend='bluez', peers=((PEER, 'public'),), consent=(), **more):
    value = operations.draft(scenario, transport, backend, list(peers), **more)
    value['consent'] = list(consent)
    return value


def end():
    print(checks[0], 'checks passed')
