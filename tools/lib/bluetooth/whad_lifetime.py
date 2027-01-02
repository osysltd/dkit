"""One WHAD owner, including a timed-out call and its eventual cleanup."""
import threading
from queue import Empty

from lib.bluetooth import gatt, port
from lib.bluetooth.problems import Busy, Problem, Unavailable

_lock = threading.Lock()
_active = None


def initialize(action, stage):
    """Classify known startup boundaries without private exception text.

    WHAD 1.2.18 wraps an open timeout in NotReady from Empty, and a UART
    write error in DeviceError from OSError. Retain those explicit causes.
    """
    if stage not in ('device_create', 'central_init', 'peripheral_init', 'scanner_init', 'advertiser_init', 'interference_init', 'rf_packets_init'):
        raise ValueError('invalid WHAD initialization stage')
    try:
        return action()
    except (Problem, EOFError):
        raise  # An interruption, Busy or unresolved cleanup retains its outcome.
    except Exception as error:
        causes, current = [], error
        for _ in range(4):
            if current is None or any(current is previous for previous in causes):
                break
            causes.append(current)
            current = current.__cause__
        names = {type(cause).__name__ for cause in causes}
        if 'WhadDeviceNotFound' in names:
            category = 'missing'
        elif names & {'WhadDeviceTimeout', 'SerialTimeoutException'} or any(isinstance(cause, (TimeoutError, Empty, gatt.NoAnswer)) for cause in causes):
            category = 'timeout'
        elif names & {'WhadDeviceAccessDenied', 'WhadDeviceDisconnected', 'SerialException'} or any(isinstance(cause, OSError) for cause in causes):
            category = 'serial_unavailable'
        elif names & {'UnsupportedCapability', 'UnsupportedDomain'}:
            category = 'unsupported'
        elif names & {'WhadDeviceNotReady', 'WhadDeviceError'}:
            category = 'protocol_failed'
        else:
            category = 'failed'
        failure = Unavailable('WHAD initialization failed at %s (%s).' % (stage, category),
                              'whad_%s_%s' % (stage, category))
        failure.stage, failure.failure = stage, category
        raise failure from None


class Owner:
    def __init__(self):
        global _active
        with _lock:
            if _active is not None:
                raise Busy('The previous dongle operation has not released its resources.', 'dongle_cleanup_pending')
            _active = self
        self.guard = threading.Lock()
        self.worker = self.closer = self.device = None
        self.failed = self.closed = False
        self.errors = []
        try:
            port.hold(self)
        except BaseException:
            with _lock:
                _active = None
            raise

    def call(self, action, seconds):
        with self.guard:
            if self.failed or self.closed or self.closer or (self.worker and self.worker.is_alive()):
                raise Busy('The dongle operation is still pending cleanup.', 'dongle_cleanup_pending')
            result = {}

            def work():
                try:
                    result['value'] = action()
                except BaseException as error:
                    result['error'] = error
            self.worker = thread = threading.Thread(target=work, daemon=True)
            try:
                thread.start()
            except BaseException:
                self.worker = None
                self.failed = True
                raise
        try:
            thread.join(seconds)
        except BaseException:
            self.failed = True
            raise
        if thread.is_alive():
            self.failed = True
            raise gatt.NoAnswer()
        if 'error' in result:
            raise result['error']
        return result['value']

    def create(self, factory, seconds):
        def acquire():
            self.device = factory()
            return self.device
        try:
            return self.call(acquire, seconds)
        except BaseException as primary:
            try:
                self.close()
            except Problem as cleanup:
                if not isinstance(primary, Exception) or isinstance(primary, EOFError):
                    primary.bluetooth_cleanup_failure = 'dongle'
                    raise primary from cleanup
                failed = Problem('%s; %s' % (type(primary).__name__, cleanup), 'dongle_cleanup_pending')
                failed.bluetooth_cleanup_failure = 'dongle'
                raise failed from primary
            raise

    def close(self, *before, seconds=4):
        """Never race cleanup against a call that can still touch this device."""
        with self.guard:
            if self.closed:
                return
            if self.closer is None:
                worker = self.worker

                def cleanup():
                    global _active
                    if worker:
                        worker.join()
                    actions = list(before) + [lambda: port.release(self)]
                    if self.device is not None:
                        actions.append(self.device.close)
                    for action in actions:
                        try:
                            if action() is False:
                                raise RuntimeError('The dongle refused to stop.')
                        except BaseException as error:
                            self.errors.append(type(error).__name__)
                    if not self.errors:
                        self.closed = True
                        with _lock:
                            _active = None
                self.closer = threading.Thread(target=cleanup, daemon=True)
                self.closer.start()
            closer = self.closer
        closer.join(seconds)
        if closer.is_alive():
            raise Problem('Dongle cleanup is pending; another operation cannot start.', 'dongle_cleanup_pending')
        if self.errors:
            raise Problem('Dongle cleanup failed: ' + '; '.join(self.errors), 'dongle_cleanup_failed')
