"""Caller-only fixture: real PC/SC leases and Native dispatch, no worker process."""
import importlib.util
from pathlib import Path
import threading
import time
from lib.cards import apdu, pcsc_ownership as owned, pcsc_worker


def load_smart_card():
    """Import the application without invoking its CLI or sharing its globals between callers."""
    path = Path(__file__).resolve().parents[2] / 'tools/apps/cards/smart-card.py'
    spec = importlib.util.spec_from_file_location('smart_card', path)
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    return app


class Factory:
    def __init__(self, available, lock_dir):
        self.available, self.lock_dir = available, lock_dir

    def inventory(self, *, timeout=5, **unused):
        return pcsc_worker.readers([str(reader) for reader in self.available()])

    def __call__(self, reader, **options):
        return Connection(self, reader, **options)

    def recover(self, reader, *, timeout=5, **unused):
        with owned.Lease(reader, lock_dir=self.lock_dir):
            return {'state': 'no_pending_cleanup', 'cleanup': 'not_required'}


class Connection:
    def __init__(self, factory, reader, *, timeout=30, deadline=None, cancel=None, lock_dir=None, lease=None):
        pcsc_worker.name(reader)
        self.deadline, self.cancelled = deadline, cancel or threading.Event()
        self.cleanup, self.cleanup_errors = 'pending', ()
        self._released, self._owns_lease = False, lease is None
        self.lease = lease or owned.Lease(reader, lock_dir=lock_dir or factory.lock_dir)
        self.native = object.__new__(pcsc_worker.Native)
        self.native.available = factory.available
        self.native.exclusive, self.native.leave = 1, 0
        self.native.raw, self.native.connected = None, False
        self.native.uncertain = []
        try:
            self.lease.begin()
            self._call('open', [reader])
        except BaseException as error:
            self.__exit__(type(error), error, None)
            raise

    def _check(self):
        if self.cancelled.is_set():
            raise owned.Cancelled('fixture operation cancelled')
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise owned.Deadline('fixture deadline expired')
        budget = apdu.CURRENT_BUDGET.get()
        if budget:
            budget.check()

    def _call(self, operation, arguments, *, cleanup=False):
        if not cleanup:
            self._check()
        try:
            result = self.native.call(operation, arguments)
        except (owned.TransportError, owned.Busy, KeyboardInterrupt):
            raise
        except Exception as error:
            kind = {'busy': owned.Busy, 'no_card': owned.NoCard, 'transport': owned.TransportError}
            raise kind[pcsc_worker.error_code(error)]('fixture native operation failed') from None
        if not cleanup:
            self._check()
        return result

    def connect(self, protocol=None, mode=None, disposition=None):
        if mode not in (None, 1) or disposition not in (None, 0):
            raise ValueError('fixture requires exclusive/leave-card')
        return self._call('connect', [protocol])

    def reconnect(self, protocol=None, mode=None, disposition=None):
        if mode not in (None, 1) or disposition not in (None, 0):
            raise ValueError('fixture requires exclusive/leave-card')
        return self._call('reconnect', [protocol])

    def transmit(self, data, protocol=None):
        return tuple(self._call('transmit', [data, protocol]))

    def getProtocol(self):
        return self._call('getProtocol', [])

    def getATR(self):
        return self._call('getATR', [])

    def control(self, code, data):
        return self._call('control', [code, data])

    def disconnect(self):
        return self._call('disconnect', [], cleanup=True)

    def cancel(self):
        self.cancelled.set()

    def handoff(self):
        self.cleanup_errors = tuple(self.native.close())
        self.cleanup = 'failed' if self.cleanup_errors else 'restored'
        if self.cleanup_errors:
            error = owned.TransportError('fixture cleanup failed')
            error.pcsc_cleanup = {'status': 'failed', 'errors': self.cleanup_errors}
            raise error
        self.lease.confirmed_close()

    def release(self):
        if self._released:
            return
        self._released = True
        try:
            self.handoff()
        finally:
            if self._owns_lease:
                self.lease.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        try:
            self.release()
        except BaseException:
            if error is None:
                raise
            error.pcsc_cleanup = {'status': self.cleanup, 'errors': self.cleanup_errors}
        return False
