"""Owned Chameleon reader access shared by bounded application profiles."""
import contextlib
from pathlib import Path
import re
import sys
from lib.cards import apdu, chameleon_slots, iso_dep

CLEANUP_LIMITS = apdu.Limits(seconds=2, exchanges=1, response_bytes=258, frames=128, wtx=16)


def remaining(bounds):
    bounds.check()
    seconds = bounds.deadline - bounds.clock()
    while bounds.parent:
        bounds = bounds.parent
        seconds = min(seconds, bounds.deadline - bounds.clock())
    if seconds <= 0:
        raise TimeoutError('Chameleon UART deadline reached')
    return seconds


class SerialPort:
    """Keep one terminal reply intact across timeout and owned cleanup."""
    def __init__(self, port, fallback):
        self.port, self.fallback = port, fallback
        self.pending, self.next_command, self.line = None, None, bytearray()

    def budget(self):
        return apdu.CURRENT_BUDGET.get() or self.fallback

    def receive(self, size):
        self.port.timeout = remaining(self.budget())
        return self.port.read(size)

    def read(self, size=1):
        value = self.receive(size)
        remaining(self.budget())
        return value

    def readline(self, size=-1):
        limit = 4096 if size < 0 else min(size, 4096)
        while len(self.line) < limit:
            value = self.receive(1)
            if not value:
                raise TimeoutError('Chameleon UART reply did not complete')
            self.line.extend(value)
            remaining(self.budget())
            if value == b'\n':
                line, self.line = bytes(self.line), bytearray()
                self.received(line.strip())
                return line
        raise RuntimeError('Chameleon UART line exceeds the supported bound')

    def received(self, line):
        if self.pending is None:
            return
        phase, command = self.pending
        if phase == 'status':
            if not re.fullmatch(rb'[0-9]{3}:[^\r\n]*', line):
                raise RuntimeError('Chameleon terminal response boundary is invalid')
            self.pending = ('payload', command) if line[:3] == b'101' else None
        elif phase == 'payload':
            self.pending = (('bits', command) if command in ('SEND', 'SEND_RAW')
                            and re.fullmatch(rb'(?:[0-9A-F]{2})+', line) else None)
        elif phase == 'bits':
            if not re.fullmatch(rb'[0-9A-F]{4}', line):
                raise RuntimeError('Chameleon terminal bit count is invalid')
            self.pending = ('parity', command) if command == 'SEND' else None
        else:
            if line not in (b'PARITY OK', b'PARITY ERROR'):
                raise RuntimeError('Chameleon terminal parity status is invalid')
            self.pending = None

    def synchronize(self):
        while self.pending is not None:
            self.readline()

    def issue(self, text, function):
        self.synchronize()  # A late SEND reply must never acknowledge a new FIELD command.
        self.next_command = text.split(' ', 1)[0].split('=', 1)[0].rstrip('?')
        try:
            return function(text)
        finally:
            self.next_command = None

    def write(self, data):
        self.port.write_timeout = remaining(self.budget())
        if self.next_command is not None:
            self.pending, self.next_command = ('status', self.next_command), None
        result = self.port.write(data)
        remaining(self.budget())
        return result

    def reset_input_buffer(self):
        self.synchronize()
        self.line.clear()
        return self.port.reset_input_buffer()

    def __getattr__(self, name):
        return getattr(self.port, name)


def load(path):
    # The reader drives its own Device; it neither imports the application by path nor touches its
    # globals. The path only confirms the Chameleon tool is installed alongside this library.
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise RuntimeError('reader needs the installed Chameleon application; install the chameleon tool')
    try:
        from lib.cards import chameleon_device
    except ImportError as error:
        raise RuntimeError('reader needs the Chameleon dependencies, including python3-serial') from error
    return chameleon_device.Device()


def validate(path, port_name, module=None):
    module = module or load(path)
    matches = [port for port in module.list_ports.comports()
               if port.device == port_name and (port.vid, port.pid) == (0x16D0, 0x04B2)]
    if len(matches) != 1:
        raise ValueError('select one connected Chameleon USB 16d0:04b2 port explicitly')
    return module


def transport_failure(error, message):
    failure = RuntimeError(message)
    if isinstance(getattr(error, 'transport_reason', None), str):
        failure.transport_reason = apdu.error_code(error)
    for name in ('reader_cleanup', 'reader_cleanup_only', 'nfc_result'):
        if hasattr(error, name):
            setattr(failure, name, getattr(error, name))
    return failure


@contextlib.contextmanager
def open_device(path, port_name, folder, *, limits, module=None):
    """Lease the explicit USB device before serial; do not select a slot or RF mode."""
    module = validate(path, port_name, module)
    absent = object()
    previous_out, previous_port = module.OUT, getattr(module, 'port', absent)
    try:
        module.OUT = folder
        manager = module.slot_manager()
        with manager.lease():
            fallback = apdu.Budget(limits, parent=apdu.CURRENT_BUDGET.get())
            io_timeout = remaining(apdu.CURRENT_BUDGET.get() or fallback)
            primary, yielded = None, False
            try:
                with module.serial.Serial(port_name, 115200, timeout=io_timeout, write_timeout=io_timeout) as port:
                    module.port = SerialPort(port, fallback)
                    module.port.write(module.ESC)
                    yielded = True
                    try:
                        yield module, manager
                    except BaseException as error:
                        primary = error
                        raise
            except BaseException as error:
                if primary is not None and error is not primary:
                    primary.reader_cleanup = 'failed'
                    raise primary
                if primary is None and yielded:
                    error.reader_cleanup = 'failed'
                    error.reader_cleanup_only = True
                raise
    except module.Failed as error:
        if getattr(error, 'reason', None) == 'reader_busy':
            from lib.cards.nfc_lifecycle import Busy
            raise Busy('another Chameleon slot operation is active') from None
        raise transport_failure(error, 'Chameleon transport or cleanup failed') from error
    except module.serial.SerialException as error:
        raise transport_failure(error, 'Chameleon serial connection ended') from error
    finally:
        module.OUT = previous_out
        if previous_port is absent:
            if hasattr(module, 'port'):
                del module.port
        else:
            module.port = previous_port


@contextlib.contextmanager
def open_reader(path, port_name, folder, record=None, *, limits, module=None, threshold=None):
    """Yield the owned ISO-DEP Card; ordinary calls are logical, .apdu is exact."""
    if not isinstance(limits, apdu.Limits):
        raise ValueError('reader requires explicit finite APDU limits')
    if threshold is not None and (type(threshold) is not int or not 1 <= threshold <= 4095):
        raise ValueError('reader threshold must be in 1..4095')
    current = apdu.CURRENT_BUDGET.get()
    if current:
        current.check()
    module = validate(path, port_name, module)
    command = module.command
    previous_cleanup = getattr(record, 'cleanup', None)
    cleanup_bounds, original_threshold = None, None

    def begin_cleanup():
        nonlocal cleanup_bounds
        if cleanup_bounds is None:
            cleanup_bounds = apdu.Budget(CLEANUP_LIMITS)

    def bounded_command(text):
        if cleanup_bounds is not None and not (text in ('SETTING?', 'CONFIG?', 'FIELD=0', 'CONFIG=' + chameleon_slots.READER)
                                              or original_threshold is not None and text in ('THRESHOLD?', 'THRESHOLD=' + original_threshold)
                                              or text.startswith('SETTING=') and text[8:].isdigit()):
            raise apdu.Cancelled('reader stopped; only slot cleanup remains')
        bounds = cleanup_bounds or apdu.CURRENT_BUDGET.get()
        token = apdu.CURRENT_BUDGET.set(bounds) if bounds is not None else None
        try:
            if bounds:
                bounds.check()
            reply = module.port.issue(text, command)
            if bounds:
                bounds.check()
            return reply
        except BaseException:
            begin_cleanup()
            raise
        finally:
            if token is not None:
                apdu.CURRENT_BUDGET.reset(token)

    try:
        with open_device(path, port_name, folder, limits=limits, module=module) as (_, manager):
            module.command = bounded_command
            with manager.reader(record):
                card = None
                try:
                    if threshold is not None:
                        original_threshold = bounded_command('THRESHOLD?')
                        if not str(original_threshold).isdigit() or not 1 <= int(original_threshold) <= 4095:
                            original_threshold = None
                            raise ValueError('original reader threshold could not be established')
                        bounded_command(f'THRESHOLD={threshold}')
                        if bounded_command('THRESHOLD?') != str(threshold):
                            raise RuntimeError('requested reader threshold did not take effect')
                    bounds = apdu.Budget(limits, parent=current)
                    budget = apdu.CURRENT_BUDGET.set(bounds)
                    active = apdu.ACTIVE.set(None)
                    try:
                        bounds.check()
                        card = iso_dep.Card(module.frame, module.select_card, module.Failed, limits)
                        bounds.check()
                    finally:
                        apdu.ACTIVE.reset(active)
                        apdu.CURRENT_BUDGET.reset(budget)
                    yield card
                finally:
                    begin_cleanup()
                    primary = sys.exc_info()[0]
                    try:
                        if card is not None:
                            card.close()
                    except Exception:
                        if record:
                            record.cleanup = 'failed'
                        if primary is None:
                            raise
                    finally:
                        if original_threshold is not None:
                            try:
                                bounded_command('THRESHOLD=' + original_threshold)
                                if bounded_command('THRESHOLD?') != original_threshold:
                                    raise RuntimeError('original Chameleon threshold could not be restored')
                            except Exception:
                                if record:
                                    record.cleanup = 'failed'
                                if primary is None:
                                    raise
    finally:
        module.command = command
        if previous_cleanup == 'pending' and record.cleanup == 'restored':
            record.cleanup = 'pending'


@contextlib.contextmanager
def recovery_device(path, port_name, folder, *, limits, module=None):
    """Use the existing identity-bound slot ledger, without enabling RF."""
    bounds = apdu.Budget(limits)
    cleanup = None
    with open_device(path, port_name, folder, limits=limits, module=module) as (module, manager):
        command, port = module.command, module.port
        def bounded(call, *args, **kwargs):
            nonlocal cleanup
            budget = cleanup or bounds
            token = apdu.CURRENT_BUDGET.set(budget)
            try:
                budget.check()
                reply = call(*args, **kwargs)
                budget.check()
                return reply
            except BaseException:
                if cleanup is None:
                    cleanup = apdu.Budget(CLEANUP_LIMITS)
                raise
            finally:
                apdu.CURRENT_BUDGET.reset(token)
        class Port:
            def __getattr__(self, name):
                value = getattr(port, name)
                if name in ('read', 'readline', 'write', 'reset_input_buffer'):
                    return lambda *args, **kwargs: bounded(value, *args, **kwargs)
                return value
        try:
            module.port = Port()
            module.command = lambda text: bounded(port.issue, text, command)
            yield manager
        finally:
            module.command, module.port = command, port
