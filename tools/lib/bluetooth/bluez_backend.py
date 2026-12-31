"""BlueZ over D-Bus: the adapters, the pairing, and the client for a paired LE device.

Everything goes through Bus, so that nothing else needs GLib. BlueZ sends its questions and messages
while Bus.wait() runs. An error of BlueZ is a BusError with its name, never its text: that can hold
something from the device."""
import re
import select
import sys
import time

from lib.bluetooth import gatt, lifecycle, privileged
from lib.bluetooth.ble import clean
from lib.bluetooth.problems import Gone, Invalid, Problem, Unavailable

BLUEZ, ADAPTER, DEVICE = 'org.bluez', 'org.bluez.Adapter1', 'org.bluez.Device1'
PROPERTIES, OBJECTS = 'org.freedesktop.DBus.Properties', 'org.freedesktop.DBus.ObjectManager'
SERVICE, CHARACTERISTIC, DESCRIPTOR = 'org.bluez.GattService1', 'org.bluez.GattCharacteristic1', 'org.bluez.GattDescriptor1'
OBEXD = 'org.bluez.obex' # on the D-Bus of the user
SIGNATURES = {'Alias': 's', 'Pairable': 'b', 'Discoverable': 'b', 'DiscoverableTimeout': 'u', 'PairableTimeout': 'u'}
NOT_THERE = ('UnknownObject', 'UnknownMethod', 'UnknownInterface', 'DoesNotExist', 'ServiceUnknown', 'NameHasNoOwner', 'Disconnected')


class BusError(Exception):
    """name: the last part of the D-Bus name, for example NotPermitted. kind: a code for the record"""
    def __init__(self, name, text=''):
        super().__init__(name)
        self.name, self.text = name, text
        self.kind = re.sub('(?<=[a-z0-9])(?=[A-Z])', '_', name).lower() if re.fullmatch('[A-Za-z][A-Za-z0-9]{0,50}', name) else 'unknown_error'


class Pending:
    """A call whose answer comes later"""
    def __init__(self):
        self.done, self.value, self.error, self.cancel = False, None, None, lambda: None

    def result(self):
        if self.error:
            raise self.error
        return self.value


class Bus:
    def __init__(self, session=False):
        try:
            from gi.repository import Gio, GLib
        except ImportError as e:
            raise Unavailable('The package python3-gi is missing. Run tools/install.sh again.', 'python3_gi_missing') from e
        self.Gio, self.GLib = Gio, GLib
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION if session else Gio.BusType.SYSTEM)
        except GLib.Error as e:
            raise Unavailable('The %s D-Bus cannot be reached.' % ('session' if session else 'system'), 'no_dbus') from e
        self.objects_there = {}

    def variant(self, signature, value):
        return self.GLib.Variant(signature, value)

    def failure(self, error):
        name = self.Gio.DBusError.get_remote_error(error) or ''
        if not name:
            name = 'NoReply' if error.matches(self.Gio.io_error_quark(), self.Gio.IOErrorEnum.TIMED_OUT) else \
                'Disconnected' if error.matches(self.Gio.io_error_quark(), self.Gio.IOErrorEnum.CLOSED) else 'Failed'
        text = error.message.partition(': ')[2] if error.message.startswith('GDBus.Error:') else error.message
        return BusError(name.rpartition('.')[2], text)

    def call(self, name, path, interface, method, signature=None, *values, seconds=15):
        try:
            return self.bus.call_sync(name, path, interface, method, self.GLib.Variant(signature, values) if signature else None, None,
                                      self.Gio.DBusCallFlags.NONE, int(seconds * 1000), None).unpack()
        except self.GLib.Error as e:
            raise self.failure(e) from e

    def start(self, name, path, interface, method, signature=None, *values, seconds=15):
        out, stop = Pending(), self.Gio.Cancellable()

        def answer(bus, result):
            try:
                out.value = bus.call_finish(result).unpack()
            except self.GLib.Error as e:
                out.error = self.failure(e)
            out.done = True
        self.bus.call(name, path, interface, method, self.GLib.Variant(signature, values) if signature else None, None,
                      self.Gio.DBusCallFlags.NONE, int(seconds * 1000), stop, answer)
        out.cancel = stop.cancel
        return out

    def get(self, name, path, interface, key):
        return self.call(name, path, PROPERTIES, 'Get', '(ss)', interface, key)[0]

    def set(self, name, path, interface, key, signature, value):
        self.call(name, path, PROPERTIES, 'Set', '(ssv)', interface, key, self.variant(signature, value))

    def objects(self, name=BLUEZ):
        return self.call(name, '/', OBJECTS, 'GetManagedObjects')[0]

    def owner(self, name=BLUEZ):
        return self.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', 'GetNameOwner', '(s)', name)[0]

    def running(self, name):
        """Is it there? This does not start it"""
        return self.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', 'NameHasOwner', '(s)', name)[0]

    def listen(self, name, interface, member, action):
        """action(path, values) for every signal. Returns what ends it"""
        number = self.bus.signal_subscribe(name, interface, member, None, None, self.Gio.DBusSignalFlags.NONE,
                                           lambda _bus, _sender, path, _interface, _member, values: action(path, values.unpack()))
        return lambda: self.bus.signal_unsubscribe(number)

    def step(self):
        while self.GLib.MainContext.default().iteration(False):
            pass
        lifecycle.go_on()

    def wait(self, seconds, until=lambda: False):
        """Works on messages until this is true or the time is over. Returns whether it is true"""
        end = time.monotonic() + seconds
        while True:
            self.step()
            if until():
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.03)

    def later(self, milliseconds, action):
        def once():
            action()
            return False
        self.GLib.timeout_add(milliseconds, once)

    def export(self, path, xml, method, get=None):
        """Offers an object. method(sender, interface, name, values, reply), get(interface, name) -> (signature, value).
        The errors of reply have the names of BlueZ"""
        info, numbers = self.Gio.DBusNodeInfo.new_for_xml(xml), []

        def called(_bus, sender, _path, interface, name, values, invocation):
            message = invocation.get_message()
            files = message.get_unix_fd_list()
            reply = Reply(self, invocation, files)
            try:
                method(sender, interface, name, values.unpack(), reply)
            except Exception: # pylint: disable=broad-except
                reply.error('org.bluez.Error.Failed') # an exception would leave BlueZ without an answer
                raise

        def read(_bus, _sender, _path, interface, name):
            return self.variant(*get(interface, name))
        for interface in info.interfaces:
            numbers.append(self.bus.register_object(path, interface, called, read if get else None, None))
        return lambda: [self.bus.unregister_object(n) for n in numbers]

    def emit(self, path, interface, name, signature, *values):
        self.bus.emit_signal(None, path, interface, name, self.GLib.Variant(signature, values))


class Reply:
    def __init__(self, bus, invocation, files=None):
        self.bus, self.invocation, self.files, self.done = bus, invocation, files, False

    def value(self, signature=None, *values):
        if not self.done:
            self.done = True
            self.invocation.return_value(self.bus.GLib.Variant(signature, values) if signature else None)

    def error(self, name):
        if not self.done:
            self.done = True
            self.invocation.return_dbus_error(name, name.rpartition('.')[2])

    def file(self, index):
        """The open file that came with the message"""
        return self.files.get(index)


# --- adapters

class Adapter:
    """One adapter of BlueZ, as lifecycle.Journal needs it"""
    def __init__(self, bus, path, values):
        self.bus, self.path, self.name = bus, path, path.rpartition('/')[2]
        self.address, self.values = values['Address'].upper(), values
        self.random = values.get('AddressType') == 'random'

    @property
    def radio(self):
        return self.address.replace(':', '').lower()

    def failed(self, error, what):
        if error.name in NOT_THERE:
            return Gone()
        return Problem('BlueZ did not do it (%s): %s.' % (error.name, what), 'bluez_' + error.kind)

    def get(self, name):
        try:
            return self.bus.get(BLUEZ, self.path, ADAPTER, name)
        except BusError as e:
            raise self.failed(e, 'reading ' + name) from e

    def set(self, name, value):
        try:
            self.bus.set(BLUEZ, self.path, ADAPTER, name, SIGNATURES[name], value)
        except BusError as e:
            raise self.failed(e, 'changing ' + name) from e

    def set_class(self, number):
        privileged.set_class(self.name, number)

    def obexd(self):
        try:
            return Bus(session=True).running(OBEXD)
        except BusError as e:
            raise self.failed(e, 'looking for obexd') from e

    def stop_obexd(self):
        try:
            Bus(session=True).call('org.freedesktop.systemd1', '/org/freedesktop/systemd1', 'org.freedesktop.systemd1.Manager', 'StopUnit', '(ss)', 'obex.service', 'replace')
        except BusError as e:
            raise self.failed(e, 'stopping obexd') from e

    def devices(self):
        """{address: (path, properties)} of what BlueZ knows on this adapter"""
        try:
            found = self.bus.objects()
        except BusError as e:
            raise self.failed(e, 'listing the devices') from e
        if self.path not in found:
            raise Gone()
        return {v[DEVICE]['Address'].upper(): (path, v[DEVICE]) for path, v in found.items()
                if path.startswith(self.path + '/') and DEVICE in v and 'Address' in v[DEVICE]}

    def bonds(self):
        return {a for a, (_, d) in self.devices().items() if d.get('Paired') or d.get('Bonded')}

    def remove_bond(self, address):
        found = self.devices().get(address)
        if found:
            try:
                self.bus.call(BLUEZ, self.path, ADAPTER, 'RemoveDevice', '(o)', found[0])
            except BusError as e:
                raise self.failed(e, 'removing the test bond') from e


def adapters(bus):
    try:
        found = bus.objects()
    except BusError as e:
        raise Unavailable('BlueZ does not answer. Is Bluetooth switched on?', 'no_bluez') from e
    return [Adapter(bus, path, v[ADAPTER]) for path, v in sorted(found.items()) if ADAPTER in v]


def choose_adapter(bus, wanted=None, ask=None, powered=True):
    """The adapter with this name or address. Without one there must be no doubt which it is"""
    found = adapters(bus)
    if not found:
        raise Unavailable('There is no Bluetooth adapter.', 'no_adapter')
    if wanted:
        found = [a for a in found if wanted.lower() in (a.name, a.address.lower())]
        if not found:
            raise Unavailable('There is no adapter %s.' % wanted, 'no_adapter')
    if len(found) > 1:
        if not ask:
            raise Invalid('There are several adapters: %s. Choose one with --adapter.' % ', '.join(a.name for a in found), 'ambiguous_adapter')
        found = [found[ask([a.name for a in found])]]
    if powered and not found[0].values.get('Powered'):
        raise Unavailable('Bluetooth is off. Switch it on in the settings and start again.', 'adapter_off')
    return found[0]


def version(bus):
    """The version of the running bluetoothd is not on D-Bus, so it is that of the installed package"""
    del bus
    import subprocess
    try:
        out = subprocess.run(['dpkg-query', '-W', '-f', '${Version}', 'bluez'], capture_output=True, text=True, timeout=10, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return out if re.fullmatch('[A-Za-z0-9.:~+-]{1,40}', out) else None


# --- questions to the operator, while BlueZ still can say something

def ask(bus, text, seconds=60, cancelled=lambda: False):
    """A line typed by the operator, or None if there is none in time, the input has ended or BlueZ has taken the question back"""
    print(text, end='', flush=True)
    end = time.monotonic() + seconds
    while time.monotonic() < end and not cancelled():
        bus.wait(0.05)
        if select.select([sys.stdin], [], [], 0.05)[0]:
            line = sys.stdin.readline()
            return line.strip() if line else None
    print()
    return None


AGENT_XML = '''<node><interface name="org.bluez.Agent1">
<method name="Release"/><method name="Cancel"/>
<method name="RequestPinCode"><arg type="o" direction="in"/><arg type="s" direction="out"/></method>
<method name="DisplayPinCode"><arg type="o" direction="in"/><arg type="s" direction="in"/></method>
<method name="RequestPasskey"><arg type="o" direction="in"/><arg type="u" direction="out"/></method>
<method name="DisplayPasskey"><arg type="o" direction="in"/><arg type="u" direction="in"/><arg type="q" direction="in"/></method>
<method name="RequestConfirmation"><arg type="o" direction="in"/><arg type="u" direction="in"/></method>
<method name="RequestAuthorization"><arg type="o" direction="in"/></method>
<method name="AuthorizeService"><arg type="o" direction="in"/><arg type="s" direction="in"/></method>
</interface></node>'''
REJECTED = 'org.bluez.Error.Rejected'


class Agent:
    """Answers BlueZ during a pairing, only for the devices of the plan. Every confirmation is asked from the operator: a
    pairing that nobody has looked at would prove nothing. The numbers are shown, and never saved."""
    PATH = '/dkit/agent'

    def __init__(self, bus, adapter, allowed, capability='DisplayYesNo', services=(), incoming=False, say=print, question=ask):
        self.bus, self.adapter, self.capability, self.say, self.question = bus, adapter, capability, say, question
        self.allowed = {a.upper() for a in allowed}
        self.services = {gatt.full(s) for s in services}
        self.incoming, self.events, self.waiting, self.cancelled, self.end = incoming, [], None, False, None

    def __enter__(self):
        self.sender = self.bus.owner()
        self.end = self.bus.export(self.PATH, AGENT_XML, self.asked)
        try:
            self.bus.call(BLUEZ, '/org/bluez', 'org.bluez.AgentManager1', 'RegisterAgent', '(os)', self.PATH, self.capability)
            if self.incoming: # BlueZ asks the default agent about devices that begin by themselves. It goes with this program
                self.bus.call(BLUEZ, '/org/bluez', 'org.bluez.AgentManager1', 'RequestDefaultAgent', '(o)', self.PATH)
        except BusError as e:
            self.close()
            raise Unavailable('BlueZ does not take the pairing agent (%s).' % e.name, 'agent_' + e.kind) from e
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.waiting:
            self.waiting[2].error(REJECTED)
            self.waiting = None
        try:
            self.bus.call(BLUEZ, '/org/bluez', 'org.bluez.AgentManager1', 'UnregisterAgent', '(o)', self.PATH)
        except BusError:
            pass # it was not registered, or BlueZ has gone
        if self.end:
            self.end()
            self.end = None

    def note(self, what, result):
        if len(self.events) < 200:
            self.events.append({'event': what, 'result': result})

    def address(self, path):
        """The address belongs to the path, but only below the adapter of this run"""
        found = re.fullmatch(re.escape(self.adapter.path) + '/dev_((?:[0-9A-F]{2}_){5}[0-9A-F]{2})', path)
        return found[1].replace('_', ':') if found else None

    def asked(self, sender, _interface, name, values, reply):
        if sender != self.sender:
            reply.error(REJECTED)
            return
        if name in ('Cancel', 'Release'):
            self.cancelled = True
            self.waiting = None
            self.note(name.lower(), 'observed')
            reply.value()
            return
        kind = re.sub('(?<=[a-z])(?=[A-Z])', '_', name).lower()
        if self.address(values[0]) not in self.allowed:
            self.note(kind, 'rejected_other_device')
            self.stranger(values[0])
            reply.error(REJECTED)
        elif name in ('DisplayPinCode', 'DisplayPasskey'):
            if name == 'DisplayPinCode' or not values[2]: # once, not for each digit that is typed over there
                self.say('  Type this on the device: %s' % (clean(values[1].encode()) if name == 'DisplayPinCode' else '%06d' % values[1]))
                self.note(kind, 'shown')
            reply.value()
        elif name == 'AuthorizeService':
            good = gatt.full(values[1]) in self.services
            self.note(kind, 'accepted' if good else 'rejected_service')
            reply.value() if good else reply.error(REJECTED)
        else:
            self.cancelled = False
            self.waiting = kind, values, reply # answered in serve(), not while BlueZ waits for this function

    def stranger(self, path):
        """Another device wants something. It gets nothing"""

    def serve(self):
        """Asks the operator what BlueZ wants to know, if there is something"""
        if not self.waiting:
            return
        kind, values, reply = self.waiting
        gone = lambda: self.cancelled
        if kind == 'request_confirmation':
            answer = self.question(self.bus, '  Does the device show the number %06d? Type yes: ' % values[1], cancelled=gone)
        elif kind == 'request_authorization':
            answer = self.question(self.bus, '  The device wants to pair without a number. Allow it? Type yes: ', cancelled=gone)
        else:
            answer = self.question(self.bus, '  The number or PIN that the device shows, Enter = cancel: ', cancelled=gone)
        self.waiting = None
        if self.cancelled:
            self.say('  The pairing was cancelled.')
            return
        if kind in ('request_confirmation', 'request_authorization'):
            good = (answer or '').lower() in ('yes', 'y')
            self.note(kind, 'accepted' if good else 'rejected_by_operator')
            reply.value() if good else reply.error(REJECTED)
            return
        limit = '[0-9]{1,6}' if kind == 'request_passkey' else '[ -~]{1,16}'
        good = bool(re.fullmatch(limit, answer or ''))
        self.note(kind, 'answered' if good else 'cancelled_by_operator')
        if good:
            reply.value('(u)' if kind == 'request_passkey' else '(s)', int(answer) if kind == 'request_passkey' else answer)
        else:
            reply.error('org.bluez.Error.Canceled')


def find(bus, adapter, address, seconds=20, transport='auto'):
    """The path of a device, after a search if BlueZ does not know it yet"""
    found = adapter.devices().get(address)
    if found:
        return found[0]
    try:
        bus.call(BLUEZ, adapter.path, ADAPTER, 'SetDiscoveryFilter', '(a{sv})', {'Transport': bus.variant('s', transport)})
        bus.call(BLUEZ, adapter.path, ADAPTER, 'StartDiscovery')
    except BusError as e:
        raise adapter.failed(e, 'searching') from e
    try:
        bus.wait(seconds, lambda: address in adapter.devices())
    finally:
        try:
            bus.call(BLUEZ, adapter.path, ADAPTER, 'StopDiscovery')
        except BusError:
            pass
    found = adapter.devices().get(address)
    if not found:
        raise Unavailable('The device %s was not found. Is it near, awake and visible?' % address, 'target_not_found')
    return found[0]


def pair(bus, adapter, journal, address, agent, seconds, transport='auto'):
    """Pairs with one device, after noting that the bond belongs to this run. Returns None, or a code why not"""
    path = find(bus, adapter, address, transport=transport)
    journal.expect_bond(address)
    call = bus.start(BLUEZ, path, DEVICE, 'Pair', seconds=seconds + 10)
    end = time.monotonic() + seconds
    while not call.done and time.monotonic() < end:
        bus.wait(0.1, lambda: call.done or agent.waiting)
        agent.serve()
    if not call.done:
        try:
            bus.call(BLUEZ, path, DEVICE, 'CancelPairing')
        except BusError:
            pass
        bus.wait(5, lambda: call.done)
        return 'pairing_timeout'
    if call.error:
        return 'pairing_' + call.error.kind
    return None if bus.wait(3, lambda: address in adapter.bonds()) else 'pairing_without_bond'


class PairedClient:
    """A paired LE device through BlueZ, which encrypts the link by itself. Long values are cut by BlueZ, too"""
    supports = {'read', 'read_long', 'write', 'write_long', 'write_command', 'subscribe'}
    name = 'bluez'

    def __init__(self, bus, adapter, address, patience=15):
        self.bus, self.adapter, self.address, self.patience = bus, adapter, address, patience
        self.generation, self.mtu, self.path = 0, 23, find(bus, adapter, address)
        self.stop = bus.listen(BLUEZ, OBJECTS, None, self.moved)
        try:
            self.connect()
        except BaseException as primary:
            try:
                self.close()
            except Exception as cleanup:
                if not isinstance(primary, Exception) or isinstance(primary, EOFError):
                    primary.bluetooth_cleanup_failure = 'connection'
                    raise primary from cleanup
                failed = Problem('The failed Bluetooth connection could not be released.', 'connection_cleanup_failed')
                failed.bluetooth_cleanup_failure = 'connection'
                raise failed from primary
            raise

    def moved(self, _path, values):
        if isinstance(values[0], str) and values[0].startswith(self.path + '/service'):
            self.generation += 1 # BlueZ has read the services again

    def device(self, name):
        try:
            return self.bus.get(BLUEZ, self.path, DEVICE, name)
        except BusError as e:
            raise gatt.Lost from e

    def connect(self):
        call = self.bus.start(BLUEZ, self.path, DEVICE, 'Connect', seconds=self.patience + 10)
        self.bus.wait(self.patience + 10, lambda: call.done)
        if not call.done or call.error and call.error.name != 'AlreadyConnected':
            raise gatt.Lost
        if not self.bus.wait(self.patience, lambda: self.device('ServicesResolved')):
            raise gatt.Lost

    def reconnect(self):
        self.disconnect()
        self.generation += 1
        self.connect()

    def disconnect(self):
        try:
            self.bus.call(BLUEZ, self.path, DEVICE, 'Disconnect')
        except BusError:
            return
        self.bus.wait(5, lambda: not self.device('Connected'))

    def close(self):
        try:
            self.stop()
        finally:
            try:
                self.disconnect()
            except gatt.Lost:
                pass # the device is not known any more

    def attributes(self):
        found, services, values = self.bus.objects(), {}, {}
        for path, interfaces in sorted(found.items()):
            if not path.startswith(self.path + '/'):
                continue
            parent = path.rpartition('/')[0]
            if SERVICE in interfaces:
                services[path] = interfaces[SERVICE]['UUID'], []
            elif CHARACTERISTIC in interfaces and parent in services:
                c = interfaces[CHARACTERISTIC]
                self.mtu = max(self.mtu, c.get('MTU', 23))
                rights = sum(bit for name, bit in gatt.RIGHTS.items() if name in c.get('Flags', ()))
                number = re.search('/char([0-9a-f]{4})$', path)
                values[path] = []
                services[parent][1].append((c['UUID'], int(number[1], 16) + 1 if number else 0, rights, values[path], path))
            elif DESCRIPTOR in interfaces and parent in values:
                values[parent].append((gatt.full(interfaces[DESCRIPTOR]['UUID']), path))
        return gatt.numbered(list(services.values()))

    def ask(self, path, method, signature, *values):
        try:
            return self.bus.call(BLUEZ, path, CHARACTERISTIC, method, signature, *values, seconds=self.patience)
        except BusError as e:
            raise self.translated(e) from e

    @staticmethod
    def translated(e):
        """BlueZ has names for some answers, and hides others in a text of its own"""
        number = re.search('ATT error: 0x([0-9a-fA-F]{2})', e.text)
        if number:
            return gatt.Denied(int(number[1], 16))
        if e.name == 'NotPermitted':
            text = e.text.lower()
            return gatt.Denied(None, 'write_not_permitted' if 'write' in text else 'read_not_permitted' if 'read' in text else 'insufficient_authentication')
        if e.name == 'NotAuthorized':
            return gatt.Denied(None, 'insufficient_authorization')
        if e.name in ('InvalidArguments', 'InvalidOffset', 'InvalidValueLength'):
            return gatt.Denied(None, 'invalid_offset' if 'ffset' in e.name + e.text else 'invalid_value_length')
        if e.name in ('NotSupported', 'InProgress'):
            return gatt.NotPossible('refused_by_bluez')
        if e.name == 'NoReply':
            return gatt.NoAnswer()
        return gatt.Lost()

    def read(self, attribute, offset=0, long=False):
        del long # BlueZ always reads all of it
        return bytes(self.ask(attribute.path, 'ReadValue', '(a{sv})', {'offset': self.bus.variant('q', offset)})[0])

    def send(self, attribute, value, how):
        self.ask(attribute.path, 'WriteValue', '(aya{sv})', value, {'type': self.bus.variant('s', how)})

    def write(self, attribute, value):
        self.send(attribute, value, 'request')

    write_long = write

    def command(self, attribute, value):
        self.send(attribute, value, 'command')

    def subscribe(self, attribute, seconds):
        """BlueZ counts who listens, so the subscription of another program stays"""
        out = []

        def changed(path, values):
            if path == attribute.path and values[0] == CHARACTERISTIC and 'Value' in values[1] and len(out) < 1000:
                out.append(('notify' if attribute.properties & 16 else 'indicate', bytes(values[1]['Value'])))
        stop = self.bus.listen(BLUEZ, PROPERTIES, 'PropertiesChanged', changed)
        try:
            self.ask(attribute.path, 'StartNotify', None)
            try:
                self.bus.wait(seconds)
            finally:
                self.ask(attribute.path, 'StopNotify', None)
        finally:
            stop()
        return out

    def security(self):
        """BlueZ does not tell if the link is encrypted, only that there is a bond"""
        return 'unknown'
