"""Private bounded PC/SC IPC and the sole process that loads the native library."""
import json
import os
import resource
import select
import socket
import struct
import sys
import time

MAX_BYTES = 65544
MAX_PACKET = MAX_BYTES * 4 + 4096 # worst-case decimal JSON byte vector
MAX_READERS = 128
MAX_INVENTORY = 65536
VERSION = 1


class ProtocolError(RuntimeError):
    pass


def integer(value, maximum=0xffffffff):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ProtocolError('invalid integer')
    return value


def name(value):
    if not isinstance(value, str) or not value or len(value.encode('utf-8')) > 1024 or '\0' in value:
        raise ProtocolError('invalid reader name')
    return value


def vector(value):
    if not isinstance(value, (list, tuple, bytes, bytearray)) or len(value) > MAX_BYTES:
        raise ProtocolError('invalid byte vector')
    return [integer(item, 255) for item in value]


def readers(value):
    if not isinstance(value, list) or len(value) > MAX_READERS:
        raise ProtocolError('invalid reader inventory')
    result = [name(item) for item in value]
    if len(set(result)) != len(result) or sum(len(item.encode('utf-8')) for item in result) > MAX_INVENTORY:
        raise ProtocolError('invalid reader inventory')
    return result


def transfer(sock, data=None, length=None, *, deadline=None, check=None):
    """One exact transfer, polling cancellation without unbounded socket operations."""
    result, offset = bytearray(), 0
    while offset < (len(data) if data is not None else length):
        if check:
            check()
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            raise TimeoutError('PC/SC IPC deadline expired')
        timeout = min(.05, remaining) if remaining is not None else .05
        ready = select.select([] if data is not None else [sock], [sock] if data is not None else [], [], timeout)
        if not (ready[1] if data is not None else ready[0]):
            continue
        try:
            if data is not None:
                count = sock.send(memoryview(data)[offset:])
            else:
                part = sock.recv(min(length - offset, 65536))
                count = len(part)
                result.extend(part)
        except BlockingIOError:
            continue
        if not count:
            raise EOFError('PC/SC IPC closed')
        offset += count
    return bytes(result)


def send(sock, value, **limits):
    data = json.dumps(value, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')
    if len(data) > MAX_PACKET:
        raise ProtocolError('PC/SC IPC packet too large')
    transfer(sock, struct.pack('!I', len(data)) + data, **limits)


def receive(sock, **limits):
    length = struct.unpack('!I', transfer(sock, length=4, **limits))[0]
    if not 1 <= length <= MAX_PACKET:
        raise ProtocolError('invalid PC/SC IPC length')
    try:
        value = json.loads(transfer(sock, length=length, **limits))
    except (ValueError, UnicodeError, RecursionError):
        raise ProtocolError('invalid PC/SC IPC JSON') from None
    if not isinstance(value, dict):
        raise ProtocolError('invalid PC/SC IPC object')
    return value


class Native:
    def __init__(self):
        # Even inventory, module initialization and context creation stay in this process.
        from smartcard.System import readers as available
        from smartcard.scard import SCARD_SHARE_EXCLUSIVE, SCARD_LEAVE_CARD
        self.available = available
        self.exclusive, self.leave = SCARD_SHARE_EXCLUSIVE, SCARD_LEAVE_CARD
        self.raw, self.connected = None, False
        self.uncertain = []

    def inventory(self):
        try:
            return self.available()
        except Exception:
            # The library performs its own temporary-context cleanup. When it
            # raises, a failed ReleaseContext must not become confirmed clean.
            self.uncertain.append('InventoryCleanupUnconfirmed')
            raise

    def call(self, operation, args):
        if operation == 'inventory' and args == []:
            return readers([str(item) for item in self.inventory()])
        if operation == 'open' and len(args) == 1 and self.raw is None:
            selected = name(args[0])
            items = self.inventory()
            readers([str(item) for item in items])
            matches = [item for item in items if str(item) == selected]
            if len(matches) != 1:
                raise LookupError('selected reader unavailable')
            try:
                self.raw = matches[0].createConnection()
            except Exception:
                self.uncertain.append('OpenCleanupUnconfirmed')
                raise
            return None
        if self.raw is None:
            raise ProtocolError('connection not open')
        if operation in ('connect', 'reconnect') and len(args) == 1:
            protocol = None if args[0] is None else integer(args[0])
            if self.connected != (operation == 'reconnect'):
                raise ProtocolError('invalid connection state')
            self.connected = False
            getattr(self.raw, operation)(protocol=protocol, mode=self.exclusive, disposition=self.leave)
            self.connected = True
            return None
        if operation == 'disconnect' and args == []:
            if self.connected:
                self.raw.disconnect()
                self.connected = False
            return None
        if operation == 'transmit' and len(args) == 2 and self.connected:
            data, protocol = vector(args[0]), args[1]
            if protocol is not None:
                integer(protocol)
            response, sw1, sw2 = self.raw.transmit(data, protocol) if protocol is not None else self.raw.transmit(data)
            return [vector(response), integer(sw1, 255), integer(sw2, 255)]
        if operation == 'control' and len(args) == 2 and self.connected:
            return vector(self.raw.control(integer(args[0]), vector(args[1])))
        if operation in ('getATR', 'getProtocol') and args == [] and self.connected:
            value = getattr(self.raw, operation)()
            return vector(value) if operation == 'getATR' else integer(value)
        raise ProtocolError('unsupported PC/SC operation')

    def close(self):
        errors = list(self.uncertain)
        if self.raw is not None:
            if self.connected:
                try:
                    self.raw.disconnect()
                except BaseException:
                    errors.append('DisconnectFailed')
            try:
                self.raw.release()
            except BaseException:
                errors.append('ReleaseFailed')
        self.connected, self.raw = False, None
        return errors


def error_code(error):
    status = getattr(error, 'hresult', None)
    status = status & 0xffffffff if type(status) is int else None
    if status == 0x8010000b:
        return 'busy'
    if status in (0x8010000c, 0x80100069):
        return 'no_card'
    if isinstance(error, LookupError):
        return 'reader_unavailable'
    return 'transport'


def serve(sock, factory=Native):
    """The factory argument is used by inert child-process regression fixtures only."""
    native, sequence = None, 0
    try:
        while True:
            request = receive(sock)
            if (set(request) != {'v', 'seq', 'op', 'args'}
                    or type(request['v']) is not int or request['v'] != VERSION):
                raise ProtocolError('invalid request')
            if integer(request['seq']) != sequence + 1 or not isinstance(request['args'], list):
                raise ProtocolError('invalid request sequence')
            sequence += 1
            operation = request['op']
            if operation == 'close' and request['args'] == []:
                errors = native.close() if native else []
                native = None
                send(sock, {'v': VERSION, 'seq': sequence, 'ok': not errors, 'result': errors, 'error': None})
                return 0 if not errors else 1
            try:
                if native is None:
                    native = factory()
                result = native.call(operation, request['args'])
                reply = {'v': VERSION, 'seq': sequence, 'ok': True, 'result': result, 'error': None}
            except Exception as error:
                reply = {'v': VERSION, 'seq': sequence, 'ok': False, 'result': None, 'error': error_code(error)}
            send(sock, reply)
    except (EOFError, OSError, ProtocolError):
        return 1
    finally:
        if native is not None:
            native.close()
        sock.close()


if __name__ == '__main__':
    # Only descriptor numbers are public process arguments; commands and names use IPC.
    if len(sys.argv) != 3:
        raise SystemExit(2)
    descriptor, lease = (int(value) for value in sys.argv[1:])
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.fstat(lease)
    raise SystemExit(serve(socket.socket(fileno=descriptor)))
