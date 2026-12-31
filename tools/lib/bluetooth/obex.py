"""Contacts, calls, messages and files over OBEX, through obexd on the D-Bus of the user.

A transfer only counts if obexd has said "complete" and the file is there with the size it told. The
object of a transfer disappears after success and after an error alike, so that alone means nothing."""
import os
import stat

from lib.bluetooth import gatt
from lib.bluetooth.bluez_backend import PROPERTIES, BusError
from lib.bluetooth.problems import Problem

OBEX, CLIENT, TRANSFER = 'org.bluez.obex', 'org.bluez.obex.Client1', 'org.bluez.obex.Transfer1'
SESSION, BOOK, MESSAGES = 'org.bluez.obex.Session1', 'org.bluez.obex.PhonebookAccess1', 'org.bluez.obex.MessageAccess1'
BOOKS = (('pb', 'contacts'), ('ich', 'calls_in'), ('och', 'calls_out'), ('mch', 'calls_missed'))
BIGGEST = 64 << 20


class Failed(Exception):
    """A transfer did not end with success: error, vanished, timeout, partial or missing"""
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def translated(e):
    if e.name in ('NotAuthorized', 'Forbidden', 'NotPermitted', 'AuthenticationFailed', 'Rejected'):
        return gatt.Denied(None, 'insufficient_authorization')
    if e.name in ('NoReply', 'Timeout', 'TimedOut'):
        return gatt.NoAnswer()
    text = e.text.lower() # obexd gives most refusals of the device the name "Failed"
    if any(word in text for word in ('forbidden', 'unauthorized', 'not authorized', 'permission denied', 'refused')):
        return gatt.Denied(None, 'connection_refused' if 'refused' in text else 'insufficient_authorization')
    if e.name in ('NotSupported', 'UnknownMethod', 'UnknownObject', 'ServiceUnknown', 'InvalidArguments'):
        return gatt.NotPossible('obex_' + e.kind)
    return gatt.Lost()


class Connection:
    """with Connection(bus, address, 'pbap', adapter) as c: ..."""
    def __init__(self, bus, address, target, adapter=None, seconds=60):
        self.bus, self.address, self.target, self.adapter, self.seconds, self.path = bus, address, target, adapter, seconds, None
        self.seen = {} # path of a transfer: what was last heard of it

    def call(self, path, interface, method, signature=None, *values, seconds=None):
        try:
            return self.bus.call(OBEX, path, interface, method, signature, *values, seconds=seconds or self.seconds)
        except BusError as e:
            raise translated(e) from e

    def __enter__(self):
        options = {'Target': self.bus.variant('s', self.target)}
        if self.adapter:
            options['Source'] = self.bus.variant('s', self.adapter)
        self.stop = self.bus.listen(OBEX, PROPERTIES, 'PropertiesChanged', self.changed)
        try:
            call = self.bus.start(OBEX, '/org/bluez/obex', CLIENT, 'CreateSession', '(sa{sv})', self.address, options, seconds=self.seconds)
            if not self.bus.wait(self.seconds, lambda: call.done):
                call.cancel()
                raise gatt.NoAnswer
            self.path = call.result()[0]
        except BaseException as primary:
            try:
                self.stop()
            except Exception as cleanup:
                if not isinstance(primary, Exception) or isinstance(primary, EOFError):
                    primary.bluetooth_cleanup_failure = 'obex_session'
                    raise primary from cleanup
                failed = Problem('The failed OBEX session could not be released.', 'obex_cleanup_failed')
                failed.bluetooth_cleanup_failure = 'obex_session'
                raise failed from primary
            if isinstance(primary, BusError):
                raise translated(primary) from primary
            raise
        return self

    def __exit__(self, _kind, primary, _trace):
        cleanup = None
        try:
            self.stop()
        except Exception as error:
            cleanup = error
        try:
            self.bus.call(OBEX, '/org/bluez/obex', CLIENT, 'RemoveSession', '(o)', self.path)
        except BusError as error:
            if error.name not in ('DoesNotExist', 'UnknownObject', 'ServiceUnknown', 'NameHasNoOwner'):
                cleanup = cleanup or error
        except Exception as error:
            cleanup = cleanup or error
        if cleanup is not None:
            if primary is not None and (not isinstance(primary, Exception) or isinstance(primary, EOFError)):
                primary.bluetooth_cleanup_failure = 'obex_session'
                raise primary from cleanup
            failed = Problem('The OBEX session could not be released.', 'obex_cleanup_failed')
            failed.bluetooth_cleanup_failure = 'obex_session'
            cause = primary if primary is not None else cleanup
            raise failed from cause

    def changed(self, path, values):
        if values[0] == TRANSFER:
            self.seen.setdefault(path, {}).update(values[1])

    def finish(self, path, first, seconds=60):
        """Waits for the end of a transfer. first: its properties from the call that has started it. Returns the bytes"""
        state = dict(first)

        def ended():
            state.update(self.seen.get(path, {}))
            if state.get('Status') in ('complete', 'error'):
                return True
            try: # the message can have come before somebody listened
                state.update(self.bus.call(OBEX, path, PROPERTIES, 'GetAll', '(s)', TRANSFER)[0])
            except BusError:
                self.bus.step()
                state.update(self.seen.get(path, {}))
                if state.get('Status') not in ('complete', 'error'):
                    state['Status'] = 'vanished'
            return state.get('Status') in ('complete', 'error', 'vanished')
        if not self.bus.wait(seconds, ended):
            try:
                self.bus.call(OBEX, path, TRANSFER, 'Cancel')
            except BusError:
                pass
            raise Failed('timeout')
        if state['Status'] != 'complete':
            raise Failed({'error': 'transfer_error'}.get(state['Status'], state['Status']))
        return state.get('Size', state.get('Transferred'))

    def fetch(self, path, interface, method, signature, file, *values, seconds=60):
        """A file from the device. Without a complete one there is none afterwards"""
        try:
            transfer, first = self.call(path, interface, method, signature, file, *values)
            size = self.finish(transfer, first, seconds)
            return verified(file, size)
        except BaseException:
            remove(file)
            raise


def verified(file, size):
    """The contents of a file that obexd has written, or Failed"""
    try:
        with open(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC), 'rb') as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise Failed('missing')
            os.fchmod(f.fileno(), 0o600)
            data = f.read(BIGGEST + 1)
    except OSError as e:
        raise Failed('missing') from e
    if len(data) > BIGGEST:
        raise Failed('too_big')
    if size is not None and size and len(data) != size:
        raise Failed('partial')
    return data


def remove(file):
    try:
        os.unlink(file)
    except OSError:
        pass


def cards(data):
    """How many complete entries a phone book has. A cut one is an error"""
    begun, ended = data.upper().count(b'BEGIN:VCARD'), data.upper().count(b'END:VCARD')
    if begun != ended:
        raise Failed('partial')
    return begun


def book_size(c, book):
    """How many entries are there. This does not transfer one"""
    c.call(c.path, BOOK, 'Select', '(ss)', 'int', book)
    return c.call(c.path, BOOK, 'GetSize')[0]


def book_has(c, book, marker):
    """Does the test entry with this name exist? Only the entries that fit are named by the device"""
    c.call(c.path, BOOK, 'Select', '(ss)', 'int', book)
    found = c.call(c.path, BOOK, 'Search', '(ssa{sv})', 'name', marker, {})[0]
    return any(marker in name for _, name in found)


def book_copy(c, book, file, most, seconds=60):
    c.call(c.path, BOOK, 'Select', '(ss)', 'int', book)
    return cards(c.fetch(c.path, BOOK, 'PullAll', '(sa{sv})', file, {'MaxCount': c.bus.variant('q', most)}, seconds=seconds))


def inbox(c, most):
    """{path: properties} of the newest messages"""
    for step in ('telecom', 'msg', 'inbox'):
        c.call(c.path, MESSAGES, 'SetFolder', '(s)', step)
    return c.call(c.path, MESSAGES, 'ListMessages', '(sa{sv})', '', {'MaxCount': c.bus.variant('q', most)})[0]


def message_copy(c, path, file, seconds=60):
    return c.fetch(path, 'org.bluez.obex.Message1', 'Get', '(sb)', file, False, seconds=seconds)


def send(c, file, seconds=60):
    """Gives a file to the device. Returns the bytes"""
    transfer, first = c.call(c.path, 'org.bluez.obex.ObjectPush1', 'SendFile', '(s)', file)
    sent = c.finish(transfer, first, seconds)
    if sent is not None and sent != os.path.getsize(file):
        raise Failed('partial')
    return sent
