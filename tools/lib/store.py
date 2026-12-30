# Saves files that can hold personal data: only for their owner, never over another file, and
# never half. Used by all tools that write to ~/dkit-data.
import ctypes, errno, os, secrets, shutil, weakref

LOW = 2000 # MiB, the same limit as in Doctor
STREAMS = weakref.WeakValueDictionary()

def folder(path): # makes what is missing of it, only for the owner. What is there stays as it is
    missing = []
    path = os.path.abspath(path)
    while not os.path.isdir(path):
        missing.append(path)
        path = os.path.dirname(path)
    for path in reversed(missing):
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            if not os.path.isdir(path):
                raise

def names(path): # the same name with a number, for two saves in the same second
    start, end = os.path.splitext(path)
    yield path
    for n in range(2, 1000):
        yield '%s-%d%s' % (start, n, end)

def taken(path, rename=True):
    return FileExistsError(errno.EEXIST, 'there are too many files with this name' if rename else 'there is already a file with this name', path)

def temporary(path): # (open file, its name) next to the later file, without its name in it
    name = os.path.join(os.path.dirname(path), '.dkit-%s.tmp' % secrets.token_hex(8))
    return os.fdopen(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb'), name

def write(f, data):
    with f:
        f.write(data.encode('utf-8') if isinstance(data, str) else data)
        f.flush()
        os.fsync(f.fileno())

def remove(path):
    try:
        os.unlink(path)
    except OSError:
        pass

def sync_folder(path):
    """Make a completed directory-entry change durable on supported filesystems."""
    descriptor = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)

def move_new(source, destination):
    """Publish without replacing anything, even when hard links are unavailable."""
    try:
        rename = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError:
        raise OSError(errno.EOPNOTSUPP, 'atomic no-overwrite publication is unavailable') from None
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1): # AT_FDCWD, RENAME_NOREPLACE
        number = ctypes.get_errno()
        if number in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
            raise OSError(errno.EOPNOTSUPP, 'atomic no-overwrite publication is unavailable')
        raise OSError(number, os.strerror(number), destination)

def save(path, data, rename=True): # a new file with all of the data or none. Returns the name it got
    folder(os.path.dirname(os.path.abspath(path)))
    f, temp = temporary(path)
    try:
        write(f, data)
        for name in names(path) if rename else [path]:
            try:
                try:
                    os.link(temp, name)
                except OSError as e:
                    if e.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS):
                        raise
                    move_new(temp, name)
                sync_folder(name)
                return name
            except FileExistsError:
                continue
        raise taken(path, rename)
    finally:
        remove(temp)

def replace(path, data): # a file of our own that changes, for example a counter
    folder(os.path.dirname(os.path.abspath(path)))
    f, temp = temporary(path)
    try:
        write(f, data)
        os.replace(temp, path)
        sync_folder(path)
    finally:
        remove(temp)

def stream(path): # a new file for a long recording: (open binary file, its name)
    folder(os.path.dirname(os.path.abspath(path)))
    for name in names(path):
        try:
            file = os.fdopen(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb')
            STREAMS[os.path.realpath(name)] = file
            return file, name
        except FileExistsError:
            continue
    raise taken(path)

def streaming(path):
    """An owned stream is unfinished until its handle has closed."""
    file = STREAMS.get(os.path.realpath(path))
    return file is not None and not file.closed

def low_space(path): # a warning before a long recording, or None
    path = os.path.abspath(path)
    while not os.path.isdir(path):
        path = os.path.dirname(path)
    free = shutil.disk_usage(path).free >> 20
    return 'Only %d MB are free where the recording goes.' % free if free < LOW else None
