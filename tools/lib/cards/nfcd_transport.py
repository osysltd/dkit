# The phone D-Bus adapter: the system-bus service nfcd and neard, typed calls with the shared APDU
# deadline, the ISO-DEP exchange with its unsupported-length rejection, power restoration, the host
# application registration and the actual-mode readiness wait. GI is imported lazily so offline work
# neither starts GI nor touches the controller. Cards routes through these; it holds no bus itself.
import contextlib
import sys
import time

try:
    from gi.repository import Gio, GLib
    DBusError = GLib.Error
except ImportError:
    Gio = GLib = None

    class DBusError(Exception):
        pass

from lib.cards import apdu, nfc_host
from lib.cards.apdu import parse

NFCD = 'org.sailfishos.nfc.daemon'

bus = None


def call(path, interface, method, args=None, *, timeout_ms=None):
    global bus
    bus = bus or Gio.bus_get_sync(Gio.BusType.SYSTEM)
    timeout = apdu.remaining_ms()
    if timeout_ms is not None:
        timeout = min(timeout, max(1, timeout_ms))
    return bus.call_sync(NFCD, path, 'org.sailfishos.nfc.' + interface, method, args, None, 0, timeout, None).unpack()


def transmit(tag, cla, ins, p1, p2, data=b'', le=0):
    if le > 256 and 0 < len(data) < 256:  # nfcd would mix the two forms of the lengths
        raise apdu.Unsupported('nfcd cannot ask for a long answer to a command with short data')
    def send():
        reply, sw1, sw2 = call(tag, 'IsoDep', 'Transmit', GLib.Variant('(yyyyayu)', (cla, ins, p1, p2, data, le)))
        return bytes(reply) + bytes((sw1, sw2))
    response = apdu.exchange(apdu.encode(cla, ins, p1, p2, data, le), send)
    return response[:-2], int.from_bytes(response[-2:], 'big')


def sender(tag, *, logical=True):  # for the libraries: one APDU, the answer with its two status bytes
    def send(command):
        reply, status = transmit(tag, *parse(command.hex()))
        return reply + status.to_bytes(2, 'big')
    result = (lambda command: apdu.logical(command, send)) if logical else send
    result.exact = send  # A credential command must never be automatically retried.
    return result


def frame_sender(tag):
    """Use the frame interface and the same per-operation budget as APDUs."""
    budget = apdu.CURRENT_BUDGET.get() or apdu.Budget()

    def send(frame):
        if not isinstance(frame, bytes) or not 1 <= len(frame) <= 255:
            raise ValueError('invalid NFC frame size')
        budget.step('exchanges')
        response = call(tag, 'Tag', 'Transceive', GLib.Variant('(ay)', (frame,)), timeout_ms=1000)[0]
        budget.check()
        if len(response) > min(4096, budget.maximum('response_bytes')):
            raise apdu.MalformedResponse('NFC response exceeds the frame limit')
        return bytes(response)

    return send


@contextlib.contextmanager
def frame_sequence(tag):
    """Keep the same tag selected and suspend presence probes during a read."""
    call(tag, 'Tag', 'Acquire', GLib.Variant('(b)', (False,)), timeout_ms=1000)
    try:
        yield
    finally:
        token = apdu.CURRENT_BUDGET.set(None)
        try:
            call(tag, 'Tag', 'Release', timeout_ms=1000)
        except DBusError as error:
            if Gio.DBusError.get_remote_error(error) not in (
                    'org.freedesktop.DBus.Error.UnknownMethod', 'org.freedesktop.DBus.Error.UnknownObject'):
                raise
        finally:
            apdu.CURRENT_BUDGET.reset(token)


def power(value=None):
    global bus
    bus = bus or Gio.bus_get_sync(Gio.BusType.SYSTEM)
    args = GLib.Variant('(ss)', ('org.neard.Adapter', 'Powered')) if value is None else GLib.Variant(
        '(ssv)', ('org.neard.Adapter', 'Powered', GLib.Variant('b', value)))
    answer = bus.call_sync('org.neard', '/nfc0', 'org.freedesktop.DBus.Properties',
                           'Get' if value is None else 'Set', args, None, 0, apdu.remaining_ms(), None).unpack()
    if value is None:
        result = answer[0]
        return result.unpack() if hasattr(result, 'unpack') else result


def identity():
    global bus
    bus = bus or Gio.bus_get_sync(Gio.BusType.SYSTEM)
    return '|'.join(bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                                 'org.freedesktop.DBus', 'GetNameOwner', GLib.Variant('(s)', (name,)),
                                 None, 0, apdu.remaining_ms(), None).unpack()[0] for name in ('org.neard', NFCD))


def host_application(tag, lease, *, aid=None, label='dkit Type 4'):
    owner = bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                          'org.freedesktop.DBus', 'GetNameOwner', GLib.Variant('(s)', (NFCD,)),
                          None, 0, 3000, None).unpack()[0]
    application = nfc_host.Application(bus, owner, tag, aid=aid, label=label)
    lease.defer(application.close)
    return application


def wait_host_ready():
    # neard Powered is the requested value; this interface reports actual state.
    deadline = time.monotonic() + 5
    loop, connection = GLib.MainLoop(), bus
    ready, failure, timer, subscription = False, None, None, None

    def expired():
        nonlocal failure, timer
        timer = None
        failure = RuntimeError('NFC adapter was not ready before the deadline')
        loop.quit()
        return False

    def check(*unused):
        nonlocal ready, failure
        try:
            remaining = int((deadline - time.monotonic()) * 1000)
            if remaining <= 0:
                raise RuntimeError('NFC adapter was not ready before the deadline')
            state = call('/nfc0', 'Adapter', 'GetAll', timeout_ms=remaining)
            if time.monotonic() >= deadline:
                raise RuntimeError('NFC adapter was not ready before the deadline')
            if len(state) < 5 or type(state[1]) is not bool or type(state[2]) is not bool or type(state[4]) is not int:
                raise RuntimeError('NFC returned an invalid adapter state')
            if not state[1]:
                raise RuntimeError('NFC adapter is disabled')
            ready = state[2] and state[4] == 8
        except Exception as error:
            failure = error
        if ready or failure is not None:
            loop.quit()

    try:
        subscription = connection.signal_subscribe(NFCD, 'org.sailfishos.nfc.Adapter', None,
                                                   '/nfc0', None, Gio.DBusSignalFlags.NONE, check)
        timer = GLib.timeout_add(5000, expired)
        check()
        if not ready and failure is None:
            loop.run()
    except BaseException as error:
        failure = error
    finally:
        cleanup_errors = []
        try:
            if timer is not None:
                GLib.source_remove(timer)
        except Exception as error:
            cleanup_errors.append('timer: ' + str(error))
        try:
            if subscription is not None:
                connection.signal_unsubscribe(subscription)
        except Exception as error:
            cleanup_errors.append('subscription: ' + str(error))
        if cleanup_errors:
            if failure is None:
                failure = RuntimeError('NFC readiness cleanup failed')
                failure.reader_cleanup_only = True
            failure.reader_cleanup = 'failed'
            try:
                print('NFC readiness cleanup failed: ' + '; '.join(cleanup_errors), file=sys.stderr)
            except Exception:
                pass  # The operation retains both outcomes even if stderr is unavailable.
    if failure is not None:
        raise failure
    if not ready:
        raise RuntimeError('NFC adapter readiness wait ended before completion')


def host_mode(lease):
    mode = call('/', 'Daemon', 'RequestMode', GLib.Variant('(uu)', (8, 7)))[0]
    lease.defer(lambda: call('/', 'Daemon', 'ReleaseMode', GLib.Variant('(u)', (mode,))))
    technology = call('/', 'Daemon', 'RequestTechs', GLib.Variant('(uu)', (1, 6)))[0]
    lease.defer(lambda: call('/', 'Daemon', 'ReleaseTechs', GLib.Variant('(u)', (technology,))))
    wait_host_ready()
