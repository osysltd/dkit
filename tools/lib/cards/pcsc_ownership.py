"""Exact-reader leases and bounded, isolated native PC/SC connections.

A killed process is not proof of native cleanup. An unfinished private lease
record prevents implicit reuse until an explicit, successful recovery probe.
"""
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import signal
import socket
import stat
import subprocess
import sys
import threading
import time

from lib import session, store
from lib.cards import apdu, pcsc_worker as ipc

STOP_GRACE = .5
INVENTORY = 'dkit:pcsc-inventory'


class Busy(RuntimeError):
    reason = 'reader_busy'


class Quarantined(Busy):
    reason = 'reader_quarantined'


class TransportError(RuntimeError):
    reason = 'reader_transport_failed'


class NoCard(TransportError):
    reason = 'no_card'


class ReaderUnavailable(TransportError):
    reason = 'reader_unavailable'


class Cancelled(apdu.Cancelled):
    reason = 'cancelled'


class Deadline(TimeoutError):
    reason = 'timeout'


def _timeout(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= 3600:
        raise ValueError('PC/SC timeout must be positive and at most one hour')
    return value


def _private(info, kind):
    if not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Busy('PC/SC state is not privately owned')


def _live(identity):
    if not session.alive(identity):
        return False
    try:
        state = Path('/proc/%d/stat' % identity['pid']).read_text().rpartition(')')[2].split()[0]
        return state != 'Z'
    except (OSError, IndexError):
        return True # uncertain process state never authorizes recovery


class Lease:
    """Inherited flock and durable marker for unconfirmed native lifetime.

    External native children use begin(), inherit fd, and call confirmed_close()
    only after verified cleanup and reaping. close() never clears a marker.
    """
    def __init__(self, reader, *, lock_dir=None, _recover=False):
        self.reader = ipc.name(reader)
        self.fd, self.owner, self._active = None, secrets.token_hex(16), False
        self.key = hashlib.sha256(reader.encode('utf-8')).hexdigest()
        folder = Path(lock_dir) if lock_dir is not None else Path.home() / '.local/state/dkit/pcsc'
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _private(folder.lstat(), stat.S_ISDIR)
        self.path = folder / (self.key + '.json')
        self.fd = os.open(folder / (self.key + '.lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(self.fd)
            _private(info, stat.S_ISREG)
            if info.st_nlink != 1:
                raise Busy('PC/SC lock has multiple links')
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Busy('another dkit operation owns the selected reader') from None
            previous = self._read()
            if previous is not None:
                if _live(previous['holder']) or (previous['worker'] and _live(previous['worker'])):
                    raise Busy('an unfinished PC/SC owner is still alive')
                if not _recover:
                    raise Quarantined('PC/SC cleanup is unconfirmed; explicit recovery is required')
            self.previous = previous
            self._recovery = bool(previous is not None and _recover)
        except BaseException:
            self.close()
            raise

    def _read(self):
        try:
            descriptor = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        try:
            info = os.fstat(descriptor)
            _private(info, stat.S_ISREG)
            if info.st_nlink != 1 or info.st_size > 8192:
                raise ValueError()
            value = json.loads(os.read(descriptor, 8193))
            if (not isinstance(value, dict) or set(value) != {'v', 'uid', 'reader', 'owner', 'holder', 'worker'}
                    or type(value['v']) is not int or value['v'] != 1
                    or type(value['uid']) is not int or value['uid'] != os.getuid() or value['reader'] != self.key
                    or not isinstance(value['owner'], str) or len(value['owner']) != 32
                    or any(char not in '0123456789abcdef' for char in value['owner'])):
                raise ValueError()
            for identity in (value['holder'], value['worker']):
                if identity is not None and (not isinstance(identity, dict) or set(identity) != {'pid', 'started', 'boot', 'monotonic'}
                        or type(identity['pid']) is not int or identity['pid'] <= 0
                        or type(identity['started']) is not int or identity['started'] < 0
                        or type(identity['monotonic']) not in (int, float)
                        or not math.isfinite(identity['monotonic']) or identity['monotonic'] < 0
                        or not isinstance(identity['boot'], str) or not identity['boot']):
                    raise ValueError()
            if value['holder'] is None:
                raise ValueError()
            return value
        except (ValueError, UnicodeError, RecursionError):
            raise Quarantined('invalid PC/SC recovery record') from None
        finally:
            os.close(descriptor)

    def begin(self, pid=None):
        if self.fd is None:
            raise RuntimeError('PC/SC lease is closed')
        if self._active:
            value = self._owned()
        else:
            if self._read() != self.previous:
                raise Quarantined('PC/SC recovery record changed')
            value = {'v': 1, 'uid': os.getuid(), 'reader': self.key, 'owner': self.owner,
                     'holder': session.writer(), 'worker': None}
            if value['holder']['started'] is None or not value['holder']['boot']:
                raise Quarantined('PC/SC owner identity is unavailable')
        if pid is not None:
            value['worker'] = session.writer(pid)
            if value['worker']['started'] is None:
                # The inherited flock covers a short child exit race; keep
                # the durable holder record until its cleanup is verified.
                return False
        store.replace(str(self.path), json.dumps(value, separators=(',', ':')))
        self._active = True
        return True

    def _owned(self):
        value = self._read()
        if value is None or value['owner'] != self.owner:
            raise Quarantined('PC/SC recovery ownership changed')
        return value

    def confirmed_close(self, *, recovered=False):
        if self._recovery and not recovered:
            return # a clean failed probe does not resolve an earlier unknown state
        if self._active:
            value = self._owned()
            self.path.unlink()
            try:
                store.sync_folder(str(self.path))
            except BaseException:
                store.replace(str(self.path), json.dumps(value, separators=(',', ':')))
                raise
            self._active, self.previous = False, None

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        try:
            self.close()
        except BaseException:
            if error is None:
                raise
            error.pcsc_cleanup = {'status': 'failed', 'errors': ('LeaseCloseFailed',)}


def _spawn_worker(descriptor, lease):
    return subprocess.Popen([sys.executable, '-I', str(Path(ipc.__file__).resolve()), str(descriptor), str(lease)],
                            pass_fds=(descriptor, lease), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)


class _Channel:
    def __init__(self, lease, timeout, deadline, cancel):
        self.lease, self.timeout = lease, _timeout(timeout)
        if deadline is not None and (type(deadline) not in (int, float) or not math.isfinite(deadline)):
            raise ValueError('invalid PC/SC deadline')
        self.deadline = deadline
        self.cancelled = cancel if cancel is not None else threading.Event()
        if not callable(getattr(self.cancelled, 'is_set', None)):
            raise ValueError('PC/SC cancellation requires an event')
        self.sequence, self.broken, self.closed, self.clean = 0, False, False, False
        self.errors, self.process, self.socket = (), None, None
        self.mutex = threading.Lock()
        self._check()
        parent, child = socket.socketpair()
        try:
            parent.setblocking(False)
            lease.begin()
            self.process = _spawn_worker(child.fileno(), lease.fd)
            self.socket = parent
            lease.begin(self.process.pid)
        except BaseException:
            parent.close()
            if self.process is None:
                lease.confirmed_close()
            else:
                self.stop()
            raise
        finally:
            child.close()

    def _check(self):
        if self.cancelled.is_set():
            raise Cancelled('PC/SC operation cancelled')
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise Deadline('PC/SC operation deadline expired')
        budget = apdu.CURRENT_BUDGET.get()
        if budget:
            budget.check()

    def _end(self):
        self._check()
        end = time.monotonic() + self.timeout
        if self.deadline is not None:
            end = min(end, self.deadline)
        if apdu.CURRENT_BUDGET.get():
            end = min(end, time.monotonic() + apdu.remaining_ms() / 1000)
        return end

    @staticmethod
    def _reply(value, sequence):
        if (set(value) != {'v', 'seq', 'ok', 'result', 'error'}
                or type(value['v']) is not int or value['v'] != ipc.VERSION
                or type(value['seq']) is not int or value['seq'] != sequence or type(value['ok']) is not bool):
            raise ipc.ProtocolError('invalid PC/SC reply')
        return value

    def request(self, operation, args):
        if self.closed or self.broken:
            raise TransportError('PC/SC connection is no longer usable')
        locked = False
        try:
            end = self._end()
            while not locked:
                self._check()
                locked = self.mutex.acquire(timeout=max(0, min(.05, end - time.monotonic())))
                if time.monotonic() >= end:
                    raise Deadline('PC/SC operation deadline expired')
            if self.closed or self.broken:
                raise TransportError('PC/SC connection is no longer usable')
            self.sequence += 1
            ipc.send(self.socket, {'v': ipc.VERSION, 'seq': self.sequence, 'op': operation, 'args': args},
                     deadline=end, check=self._check)
            value = self._reply(ipc.receive(self.socket, deadline=end, check=self._check), self.sequence)
            self._check()
            if time.monotonic() >= end:
                raise Deadline('PC/SC operation deadline expired')
            if not value['ok']:
                code = value['error']
                if value['result'] is not None or code not in ('busy', 'no_card', 'reader_unavailable', 'transport'):
                    raise ipc.ProtocolError('invalid native error')
                kind = {'busy': Busy, 'no_card': NoCard, 'reader_unavailable': ReaderUnavailable,
                        'transport': TransportError}[code]
                raise kind('PC/SC native operation failed')
            if value['error'] is not None:
                raise ipc.ProtocolError('invalid native success')
            return value['result']
        except BaseException as error:
            self.broken = True
            if locked:
                self.stop()
            else:
                self.cancelled.set()
                if self.mutex.acquire(blocking=False):
                    try:
                        self.stop()
                    finally:
                        self.mutex.release()
            if isinstance(error, (EOFError, OSError, ipc.ProtocolError)) and not isinstance(error, TimeoutError):
                error = TransportError('PC/SC worker communication failed')
            elif isinstance(error, TimeoutError) and not isinstance(error, Deadline):
                error = Deadline('PC/SC operation deadline expired')
            if not self.clean:
                error.pcsc_cleanup = {'status': 'failed', 'errors': self.errors or ('UnconfirmedCleanup',)}
            raise error from None
        finally:
            if locked:
                self.mutex.release()

    def stop(self):
        if self.closed:
            return self.clean
        self.closed = True
        errors, acknowledged = [], False
        process, sock = self.process, self.socket
        try:
            if process is not None and sock is not None:
                end = time.monotonic() + STOP_GRACE
                self.sequence += 1
                ipc.send(sock, {'v': ipc.VERSION, 'seq': self.sequence, 'op': 'close', 'args': []}, deadline=end)
                while True:
                    value = ipc.receive(sock, deadline=end)
                    if type(value.get('seq')) is int and value['seq'] < self.sequence:
                        continue
                    value = self._reply(value, self.sequence)
                    acknowledged = value['ok'] and value['result'] == [] and value['error'] is None
                    if not acknowledged:
                        errors.append('NativeCleanupFailed')
                    break
                process.wait(timeout=max(.001, end - time.monotonic()))
                acknowledged = acknowledged and process.returncode == 0
        except BaseException:
            errors.append('UnconfirmedCleanup')
        finally:
            if sock is not None:
                try:
                    sock.close()
                except BaseException:
                    errors.append('IPCCloseFailed')
            if process is not None and process.poll() is None:
                for action in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(process.pid, action)
                    except OSError:
                        if process.poll() is None:
                            errors.append('WorkerSignalFailed')
                    try:
                        process.wait(timeout=STOP_GRACE)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    except OSError:
                        errors.append('WorkerWaitFailed')
                if process.poll() is None:
                    errors.append('WorkerStillAlive')
            self.clean = acknowledged and not errors
            if self.clean:
                try:
                    self.lease.confirmed_close()
                except BaseException:
                    errors.append('RecoveryRecordFailed')
                    self.clean = False
            self.errors = tuple(errors)
        return self.clean

    def close(self):
        """Never race disconnect against a native call owned by another thread."""
        if not self.mutex.acquire(blocking=False):
            self.cancelled.set()
            if not self.mutex.acquire(timeout=3 * STOP_GRACE + .2):
                self.errors = ('ConcurrentCleanupUnconfirmed',)
                return False
        try:
            return self.stop()
        finally:
            self.mutex.release()


class Connection:
    """One persistent native worker. Only explicit, bounded methods are exposed."""
    def __init__(self, reader, *, timeout=30, deadline=None, cancel=None, lock_dir=None, lease=None):
        ipc.name(reader)
        if reader == INVENTORY:
            raise ValueError('reserved PC/SC inventory selector')
        self.cleanup, self.cleanup_errors = 'pending', ()
        self._released, self._connected, self._channel = False, False, None
        self._owns_lease = lease is None
        self.lease = Lease(reader, lock_dir=lock_dir) if lease is None else lease
        if self.lease.reader != reader or self.lease.fd is None:
            raise ValueError('PC/SC lease does not match the reader')
        try:
            self._channel = _Channel(self.lease, timeout, deadline, cancel)
            self._request('open', [reader])
        except BaseException as error:
            try:
                self.release()
            except BaseException:
                error.pcsc_cleanup = {'status': self.cleanup, 'errors': self.cleanup_errors}
            raise

    def _active(self):
        if self._released:
            raise TransportError('PC/SC connection has been released')

    def _request(self, operation, args):
        self._active()
        return self._channel.request(operation, args)

    def _connect(self, operation, protocol, mode, disposition):
        if (mode is not None and (type(mode) is not int or mode != 1)
                or disposition is not None and (type(disposition) is not int or disposition != 0)):
            raise ValueError('PC/SC requires exclusive access and leave-card cleanup')
        if protocol is not None:
            ipc.integer(protocol)
        if self._connected != (operation == 'reconnect'):
            raise TransportError('invalid PC/SC connection state')
        self._connected = False
        result = self._request(operation, [protocol])
        self._connected = True
        return result

    def connect(self, protocol=None, mode=None, disposition=None):
        return self._connect('connect', protocol, mode, disposition)

    def reconnect(self, protocol=None, mode=None, disposition=None):
        return self._connect('reconnect', protocol, mode, disposition)

    def transmit(self, data, protocol=None):
        if not self._connected:
            raise TransportError('PC/SC connection is not connected')
        value = self._request('transmit', [ipc.vector(data), None if protocol is None else ipc.integer(protocol)])
        try:
            if not isinstance(value, list) or len(value) != 3:
                raise ipc.ProtocolError('invalid transmit reply')
            return ipc.vector(value[0]), ipc.integer(value[1], 255), ipc.integer(value[2], 255)
        except ipc.ProtocolError:
            self._channel.broken = True
            self._channel.close()
            raise TransportError('invalid PC/SC transmit reply') from None

    def getATR(self):
        return ipc.vector(self._request('getATR', []))

    def getProtocol(self):
        return ipc.integer(self._request('getProtocol', []))

    def control(self, code, data):
        return ipc.vector(self._request('control', [ipc.integer(code), ipc.vector(data)]))

    def disconnect(self):
        self._active()
        if self._connected:
            self._request('disconnect', [])
            self._connected = False

    def cancel(self):
        self._channel.cancelled.set()

    def handoff(self):
        """Close/reap native worker but retain the lease for an explicit next owner."""
        self._active()
        if not self._channel.close():
            self.cleanup, self.cleanup_errors = 'failed', self._channel.errors
            error = TransportError('PC/SC cleanup failed')
            error.pcsc_cleanup = {'status': self.cleanup, 'errors': self.cleanup_errors}
            raise error
        self._connected, self.cleanup = False, 'restored'

    def release(self):
        if self._released:
            return
        self._released = True
        clean = self._channel.close() if self._channel is not None else not self.lease._active
        if self._channel is not None and self._channel.clean and self.lease._active and not self.lease._recovery:
            clean = False # an external handoff started but did not prove cleanup
        self.cleanup = 'restored' if clean else 'failed'
        self.cleanup_errors = self._channel.errors if self._channel is not None else (() if clean else ('UnconfirmedCleanup',))
        if not clean and not self.cleanup_errors:
            self.cleanup_errors = ('UnconfirmedCleanup',)
        if self._owns_lease:
            try:
                self.lease.close()
            except BaseException:
                clean, self.cleanup = False, 'failed'
                self.cleanup_errors += ('LeaseCloseFailed',)
        if not clean:
            error = TransportError('PC/SC cleanup failed')
            error.pcsc_cleanup = {'status': self.cleanup, 'errors': self.cleanup_errors}
            raise error

    def __enter__(self):
        self._active()
        return self

    def __exit__(self, kind, error, trace):
        try:
            self.release()
        except BaseException:
            if error is None:
                raise
            error.pcsc_cleanup = {'status': self.cleanup, 'errors': self.cleanup_errors}
            if hasattr(error, 'add_note'):
                error.add_note('PC/SC cleanup failed; see pcsc_cleanup for sanitized outcomes.')
        return False


def inventory(*, timeout=5, lock_dir=None):
    with Lease(INVENTORY, lock_dir=lock_dir) as lease:
        channel = _Channel(lease, timeout, None, None)
        try:
            result = ipc.readers(channel.request('inventory', []))
        finally:
            clean = channel.close()
        if not clean:
            raise TransportError('PC/SC inventory cleanup failed')
        return result


def select(readers, reader):
    """Inventory entries whose name exactly equals the selected reader; the caller decides on the count.

    Shared by acquisition (reader.prepare) and the smart-card tool so reader selection stays an exact,
    never a fuzzy or implicit, match. Each caller keeps its own refusal message for zero or several.
    """
    return [found for found in readers if str(found) == reader]


def recover(reader, *, allow_state_change=False, timeout=5, lock_dir=None):
    """Probe only a dead owned record, exclusive and LEAVE_CARD, never reset."""
    _timeout(timeout)
    with Lease(reader, lock_dir=lock_dir, _recover=True) as lease:
        if lease.previous is None:
            return {'state': 'no_pending_cleanup', 'cleanup': 'not_required'}
        if not allow_state_change:
            return {'state': 'quarantined', 'cleanup': 'unknown'}
        try:
            if reader == INVENTORY:
                channel = _Channel(lease, timeout, None, None)
                try:
                    ipc.readers(channel.request('inventory', []))
                finally:
                    clean = channel.close()
                if not clean:
                    raise TransportError('PC/SC recovery cleanup failed')
            else:
                with Connection(reader, timeout=timeout, lease=lease) as connection:
                    connection.connect()
        except BaseException as error:
            if not getattr(error, 'pcsc_cleanup', None):
                error.pcsc_cleanup = {'status': 'failed', 'errors': ('PriorCleanupUnconfirmed',)}
            raise
        lease.confirmed_close(recovered=True)
        return {'state': 'recovered', 'cleanup': 'restored'}
