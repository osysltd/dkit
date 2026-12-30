"""Private OpenSC configuration and exclusive PC/SC provider for one child."""
import ctypes as C
import os
from pathlib import Path
import platform
import re
import math
import selectors
import signal
import stat
import subprocess
import tempfile
import time

from . import pcsc_ownership

LIMIT = 1 << 20
OUTPUT_LIMIT = 1 << 20  # Independently for stdout and stderr, before decoding.
STOP_GRACE = .5
POLICY = {b'connect_exclusive': b'true', b'disconnect_action': b'leave',
          b'transaction_end_action': b'leave', b'reconnect_action': b'leave'}


class Error(RuntimeError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class List(C.Structure):
    pass


class Block(C.Structure):
    pass


class Item(C.Structure):
    pass


class Value(C.Union):
    _fields_ = [('comment', C.c_char_p), ('block', C.POINTER(Block)), ('list', C.POINTER(List))]


List._fields_ = [('next', C.POINTER(List)), ('data', C.c_char_p)]
Block._fields_ = [('parent', C.POINTER(Block)), ('name', C.POINTER(List)), ('items', C.POINTER(Item))]
Item._fields_ = [('next', C.POINTER(Item)), ('type', C.c_int), ('key', C.c_char_p), ('value', Value)]


class Context(C.Structure):
    _fields_ = [('filename', C.c_char_p), ('debug', C.c_int), ('root', C.POINTER(Block)), ('errmsg', C.c_char_p)]


def trusted_file(path, *, system=True):
    value = Path(path).resolve(strict=True)
    info = value.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or info.st_uid not in ((0,) if system else (0, os.getuid())):
        raise Error('untrusted_opensc_library')
    for parent in value.parents:
        info = parent.stat()
        owners = (0,) if system else (0, os.getuid())
        if info.st_uid not in owners or info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX):
            raise Error('untrusted_opensc_library_directory')
    return value


def library(name, symbol):
    # Validate before dlopen: even a rejected library constructor is executable code.
    if any(os.environ.get(key) for key in ('LD_LIBRARY_PATH', 'LD_PRELOAD', 'LD_AUDIT')):
        raise Error('unsafe_dynamic_loader_environment')
    try:
        linker = trusted_file('/sbin/ldconfig')
        result = subprocess.run([str(linker), '-p'], env={'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'},
                                capture_output=True, timeout=5, check=True)
        if len(result.stdout) > LIMIT:
            raise Error('opensc_library_path_unknown')
        machine = {'x86_64': 62, 'aarch64': 183}.get(platform.machine())
        choices = set()
        for line in result.stdout.decode('utf-8', 'strict').splitlines():
            match = re.fullmatch(r'\s+lib' + re.escape(name) + r'\.so\.[\w.]+\s+\([^)]*\) => (/[^\n]+)', line)
            if not match:
                continue
            path = trusted_file(match[1])
            with path.open('rb') as stream:
                header = stream.read(20)
            if (len(header) == 20 and header[:6] == b'\x7fELF\x02\x01'
                    and int.from_bytes(header[18:20], 'little') == machine):
                choices.add(path)
        if len(choices) != 1:
            raise Error('opensc_library_path_unknown')
        path = choices.pop()
        handle = C.CDLL(str(path))
        getattr(handle, symbol)
        return handle, path
    except (OSError, AttributeError, UnicodeError, subprocess.SubprocessError) as error:
        raise Error('opensc_library_unavailable') from error


def items(block):
    current, count = block.contents.items, 0
    while current:
        count += 1
        if count > 4096:
            raise Error('opensc_configuration_limit')
        yield current.contents
        current = current.contents.next


def values(head):
    result = []
    while head:
        if len(result) >= 256 or head.contents.data is None or len(head.contents.data) > 4096:
            raise Error('opensc_configuration_limit')
        result.append(head.contents.data)
        head = head.contents.next
    return tuple(result)


def snapshot(block, depth=0):
    if depth > 32:
        raise Error('opensc_configuration_limit')
    result = []
    for item in items(block):
        if item.type == 1:
            result.append((item.key, values(item.value.block.contents.name), snapshot(item.value.block, depth + 1)))
        elif item.type == 2:
            result.append((item.key, values(item.value.list)))
        elif item.type != 0:
            raise Error('opensc_configuration_invalid')
    return tuple(result)


class Parser:
    """Use the upstream scconf ABI; never implement another configuration parser."""
    def __init__(self, lib):
        self.lib = lib
        declarations = {
            'scconf_new': ([C.c_char_p], C.POINTER(Context)),
            'scconf_free': ([C.POINTER(Context)], None),
            'scconf_parse_string': ([C.POINTER(Context), C.c_char_p], C.c_int),
            'scconf_write': ([C.POINTER(Context), C.c_char_p], C.c_int),
            'scconf_block_add': ([C.POINTER(Context), C.POINTER(Block), C.c_char_p, C.POINTER(List)], C.POINTER(Block)),
            'scconf_put_str': ([C.POINTER(Block), C.c_char_p, C.c_char_p], C.c_char_p),
            'scconf_list_destroy': ([C.POINTER(List)], None),
        }
        for name, (arguments, result) in declarations.items():
            function = getattr(lib, name)
            function.argtypes, function.restype = arguments, result

    def parse(self, data):
        if len(data) > LIMIT or b'\0' in data:
            raise Error('opensc_configuration_invalid')
        context = self.lib.scconf_new(None)
        if not context:
            raise Error('opensc_configuration_allocation_failed')
        if self.lib.scconf_parse_string(context, data) != 1:
            self.lib.scconf_free(context)
            raise Error('opensc_configuration_invalid')
        return context

    def add(self, context, parent, key, name):
        names = List(None, name)
        block = self.lib.scconf_block_add(context, parent, key, C.byref(names))
        if not block:
            raise Error('opensc_configuration_allocation_failed')
        return block

    def replace(self, block, key, value):
        for item in items(block):
            if item.type == 2 and item.key.lower() == key:
                previous = C.cast(item.value.list, C.c_void_p).value
                item.value.list = C.POINTER(List)()
                self.lib.scconf_list_destroy(C.cast(previous, C.POINTER(List)))
        self.lib.scconf_put_str(block, key, value)
        if not any(item.type == 2 and item.key.lower() == key and values(item.value.list) == (value,)
                   for item in items(block)):
            raise Error('opensc_configuration_allocation_failed')

    def prepare(self, data, target, provider):
        context = self.parse(data)
        try:
            snapshot(context.contents.root)
            apps = [item.value.block for item in items(context.contents.root)
                    if item.type == 1 and item.key.lower() == b'app']
            defaults = [app for app in apps if tuple(value.lower() for value in values(app.contents.name)[:1]) == (b'default',)]
            if not defaults:
                defaults = [self.add(context, context.contents.root, b'app', b'default')]
                apps += defaults
            blocks = []
            for app in apps:
                found = [item.value.block for item in items(app) if item.type == 1
                         and item.key.lower() == b'reader_driver'
                         and tuple(value.lower() for value in values(item.value.block.contents.name)[:1]) == (b'pcsc',)]
                # Do not add a reader block to other apps: that would shadow inherited settings.
                if not found and C.addressof(app.contents) == C.addressof(defaults[0].contents):
                    found = [self.add(context, app, b'reader_driver', b'pcsc')]
                blocks += found
            for block in blocks:
                for key, value in {**POLICY, b'provider_library': os.fsencode(provider)}.items():
                    self.replace(block, key, value)
            expected = snapshot(context.contents.root)
            if self.lib.scconf_write(context, os.fsencode(target)) != 0:
                raise Error('opensc_configuration_write_failed')
            output = Path(target).read_bytes()
            checked = self.parse(output)
            try:
                if snapshot(checked.contents.root) != expected:
                    raise Error('opensc_configuration_roundtrip_failed')
            finally:
                self.lib.scconf_free(checked)
        finally:
            self.lib.scconf_free(context)


def _close_stream(selector, stream):
    try:
        selector.unregister(stream)
    except KeyError:
        pass
    stream.close()


def _stop(process, selector):
    """Stop only this child's process group; never wait without a deadline."""
    if process.stdin and not process.stdin.closed:
        _close_stream(selector, process.stdin)
    start = time.monotonic()
    for action, until in ((signal.SIGTERM, start + STOP_GRACE / 2), (signal.SIGKILL, start + STOP_GRACE)):
        try:
            os.killpg(process.pid, action)
        except ProcessLookupError:
            pass
        while time.monotonic() < until:
            if process.poll() is not None and not selector.get_map():
                return True
            ready = selector.select(min(.02, max(0, until - time.monotonic())))
            for key, _ in ready:
                try:
                    data = os.read(key.fd, 8192)
                except OSError:
                    data = b''
                if not data:
                    _close_stream(selector, key.fileobj)
            if not selector.get_map() and process.poll() is None:
                time.sleep(.005)
    return process.poll() is not None


def _child(command, environment, descriptors, deadline, seconds, lease, *, capture_output=True,
           text=False, input=None, encoding=None, errors=None):
    encoding, errors = encoding or 'utf-8', errors or 'strict'
    payload = input or b''
    output = {'out': bytearray(), 'err': bytearray()}
    process, selector = None, selectors.DefaultSelector()
    try:
        process = subprocess.Popen(command, env=environment, pass_fds=descriptors,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
        lease.begin(process.pid)
        for stream, label in ((process.stdout, 'out'), (process.stderr, 'err')):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, label)
        if payload:
            os.set_blocking(process.stdin.fileno(), False)
            selector.register(process.stdin, selectors.EVENT_WRITE, 'in')
        else:
            process.stdin.close()
        position = 0
        while selector.get_map() or process.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, seconds, bytes(output['out']), bytes(output['err']))
            ready = selector.select(min(remaining, .05))
            for key, _ in ready:
                if key.data == 'in':
                    try:
                        position += os.write(key.fd, payload[position:position + 8192])
                    except BrokenPipeError:
                        position = len(payload)
                    if position == len(payload):
                        _close_stream(selector, key.fileobj)
                else:
                    data = os.read(key.fd, 8192)
                    if not data:
                        _close_stream(selector, key.fileobj)
                    else:
                        if len(output[key.data]) + len(data) > OUTPUT_LIMIT:
                            raise Error('opensc_output_limit')
                        output[key.data].extend(data)
            if not selector.get_map() and process.poll() is None:
                time.sleep(min(.005, remaining))
        code = process.returncode
        stdout, stderr = bytes(output['out']), bytes(output['err'])
        if text:
            stdout, stderr = stdout.decode(encoding, errors), stderr.decode(encoding, errors)
        result = subprocess.CompletedProcess(command, code, stdout if capture_output else None,
                                             stderr if capture_output else None)
        return result
    except BaseException as error:
        if process is not None:
            try:
                error.opensc_child_reaped = _stop(process, selector)
            except BaseException:
                error.opensc_child_reaped = process.poll() is not None
        raise
    finally:
        selector.close()
        if process is not None:
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None and not stream.closed:
                    stream.close()


def run(command, *, selected, lease=None, env=None, **options):
    """Use one reader lease; cap each output at 1 MiB and cleanup at 0.5 s.

    Only a normally reaped child with valid provider finalization clears the
    pending marker. Forced termination cannot prove the card state restored.
    """
    if not isinstance(selected, str) or not selected or '\0' in selected or len(selected.encode()) > 1024:
        raise Error('invalid_opensc_reader')
    seconds = options.pop('timeout', 60)
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or not 0 < seconds <= 3600:
        raise Error('invalid_opensc_timeout')
    deadline = time.monotonic() + seconds
    check = options.pop('check', False)
    if set(options) - {'capture_output', 'text', 'input', 'encoding', 'errors'}:
        raise TypeError('unsupported OpenSC subprocess option')
    payload = options.get('input')
    if isinstance(payload, str):
        payload = payload.encode(options.get('encoding') or 'utf-8', options.get('errors') or 'strict')
    if payload is not None and (not isinstance(payload, bytes) or len(payload) > LIMIT):
        raise Error('opensc_input_limit')
    if 'input' in options:
        options['input'] = payload
    lib, _ = library('opensc', 'sc_get_version')
    lib.sc_get_version.restype = C.c_char_p
    if lib.sc_get_version() != b'0.27.1':
        raise Error('unsupported_opensc_version')
    _, native = library('pcsclite', 'SCardEstablishContext')
    provider = trusted_file(Path(__file__).with_name('pcsc_provider.so'), system=False)
    if native.samefile(provider):
        raise Error('recursive_opensc_provider')
    environment = dict(os.environ if env is None else env)
    source = Path(environment.get('OPENSC_CONF', '/etc/opensc/opensc.conf'))
    descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT or info.st_uid not in (0, os.getuid())
                or info.st_mode & 0o022):
            raise Error('opensc_configuration_invalid')
        data = stream.read(LIMIT + 1)
        after = os.fstat(stream.fileno())
        if (info.st_ino, info.st_size, info.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
            raise Error('opensc_configuration_changed')
    owned = lease is None
    active = pcsc_ownership.Lease(selected) if owned else lease
    if active.reader != selected or active.fd is None:
        if owned: active.close()
        raise Error('invalid_opensc_lease')
    try:
        with tempfile.TemporaryDirectory(prefix='dkit-opensc-') as folder:
            target = Path(folder) / 'opensc.conf'
            Parser(lib).prepare(data, target, provider)
            target.chmod(0o600)
            read, write = os.pipe()
            os.set_blocking(read, False)
            environment.update(OPENSC_CONF=str(target), DKIT_PCSC_NATIVE=str(native),
                               DKIT_PCSC_READER=selected, DKIT_PCSC_STATUS_FD=str(write))
            primary, begun = None, False
            try:
                try:
                    if time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired(command, seconds)
                    active.begin()
                    begun = True
                    result = _child(command, environment, (write, active.fd), deadline, seconds, active, **options)
                except BaseException as error:
                    primary = error
                    raise
                finally:
                    os.close(write)
                    try:
                        status = os.read(read, 16)
                    except BlockingIOError:
                        status = b''
                    os.close(read)
                    if primary is not None and begun:
                        reason = 'native_cleanup_failed' if b'C' in status else 'native_cleanup_unverified'
                        primary.pcsc_cleanup = {'status': 'failed', 'errors': (reason,)}
                if b'C' in status:
                    error = Error('opensc_operation_failed' if result.returncode else 'pcsc_cleanup_failed')
                    error.returncode = result.returncode
                    error.pcsc_cleanup = {'status': 'failed', 'errors': ('native_cleanup_failed',)}
                    raise error
                valid = (status.startswith(b'I') and status.endswith(b'F') and b'E' not in status
                         and len(set(status)) == len(status) and all(value in b'IBF' for value in status))
                if not valid:
                    error = Error('pcsc_cleanup_unverified' if b'F' not in status else 'opensc_provider_not_loaded')
                    error.pcsc_cleanup = {'status': 'failed', 'errors': ('native_cleanup_unverified',)}
                    raise error
                active.confirmed_close()
                if b'B' in status:
                    raise pcsc_ownership.Busy('the selected reader is in use')
                if check and result.returncode:
                    raise subprocess.CalledProcessError(result.returncode, command, result.stdout, result.stderr)
                return result
            finally:
                environment.pop('DKIT_PIN', None)
    finally:
        if owned:
            active.close()
