"""System inventory, kernel crash diagnostics and confirmed data cleanup for Doctor."""

from contextlib import contextmanager
import gzip
import json
import hashlib
import os
from pathlib import Path, PurePosixPath
import pwd
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import unicodedata
import zlib


def read(path, limit=65536):
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            return stream.read(limit).strip()
    except OSError:
        return ""


def display(value):
    return "".join(char for char in value
                   if unicodedata.category(char)[0] != "C" and char not in "\u2028\u2029")


def entries(path):
    try:
        return sorted(path.iterdir(), key=natural_order)
    except OSError:
        return None


def natural_order(path):
    return [int(part) if part.isascii() and part.isdigit() else part
            for part in re.split(r"([0-9]+)", path.name)]


def resolve(path):
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None


def usb_inventory(root):
    paths = entries(root / "sys/bus/usb/devices")
    if paths is None:
        return None
    devices = {}
    for path in paths:
        if not re.fullmatch(r"[0-9]+-[0-9]+(?:\.[0-9]+)*", path.name):
            continue
        location = resolve(path)
        if location is None:
            continue
        vendor, product = (read(location / key, 16) for key in ("idVendor", "idProduct"))
        if re.fullmatch(r"[0-9A-Fa-f]{4}:[0-9A-Fa-f]{4}", f"{vendor}:{product}"):
            name = display(read(location / "product", 200)).strip() or "(no name)"
            devices[location] = (f"{vendor}:{product}", name, [])

    for kind, pattern in (("tty", r"tty(?:ACM|USB)[0-9]+"), ("block", r"[A-Za-z0-9_-]+")):
        for node in entries(root / "sys/class" / kind) or ():
            if not re.fullmatch(pattern, node.name) or (kind == "block" and (node / "partition").exists()):
                continue
            location = resolve(node / "device")
            if location is None:
                continue
            for parent in (location, *location.parents):
                if parent in devices:
                    devices[parent][2].append((kind, node.name))
                    break
    return list(devices.values())


def print_usb(devices, detailed):
    if devices is None:
        print("USB devices: unavailable")
        return 2
    if not detailed:
        print("USB devices:")
        for identifier, name, nodes in devices:
            paths = ", ".join(f"/dev/{node}" for _, node in nodes) or "no device path"
            print(f"  {name}  {identifier}  {paths}")
        if not devices:
            print("  none")
        return 0

    serial, other = [], []
    for identifier, name, nodes in devices:
        for kind, node in nodes:
            (serial if kind == "tty" else other).append((node, identifier, name))
        if not nodes:
            other.append(("-", identifier, name))
    serial.sort(key=lambda row: natural_order(Path(row[0])))
    for title, rows in (("Serial ports", serial), ("Other USB devices", other)):
        if title == "Other USB devices":
            print()
        print(f"{title}:")
        for node, identifier, name in rows:
            path = f"/dev/{node}" if node != "-" else node
            print(f"  {path:14} {identifier}  {name}")
        if not rows:
            print("  none")
    return 0


def os_name(root):
    for location in ("etc/os-release", "usr/lib/os-release"):
        for line in read(root / location).splitlines():
            if line.startswith("PRETTY_NAME="):
                try:
                    return display(" ".join(shlex.split(line.partition("=")[2]))) or "unknown OS"
                except ValueError:
                    return "unknown OS"
    return "unknown OS"


def gibibytes(count):
    return f"{count / (1024 ** 3):.1f} GiB"


def memory(root):
    values = {}
    for line in read(root / "proc/meminfo").splitlines():
        match = re.fullmatch(r"(MemTotal|MemAvailable):\s+([0-9]{1,14}) kB", line)
        if match:
            values[match[1]] = gibibytes(int(match[2]) * 1024)
    if len(values) == 2:
        return f"{values['MemAvailable']} available / {values['MemTotal']}"
    return "unavailable"


def batteries(root):
    result = []
    for supply in entries(root / "sys/class/power_supply") or ():
        if read(supply / "type", 32) != "Battery" or read(supply / "present", 8) == "0":
            continue
        capacity = read(supply / "capacity", 8)
        status = read(supply / "status", 32)
        charge = f"{capacity}%" if re.fullmatch(r"[0-9]{1,3}", capacity) and int(capacity) <= 100 else "unknown charge"
        if status in {"Charging", "Discharging", "Full", "Not charging"}:
            charge += f" ({status.lower()})"
        result.append(charge)
    return ", ".join(result) or "unavailable"


def nfc_controller(root):
    # This driver identifies the controller family, but does not expose a part number.
    event = read(root / "sys/class/misc/st21nfc/device/uevent", 4096)
    if "DRIVER=st21nfc" in event.splitlines():
        return "STMicroelectronics ST21NFC family"
    return "unavailable"


def is_sd_backed(block, seen=frozenset()):
    if block is None or block in seen:
        return False
    if (block / "partition").exists():
        return is_sd_backed(block.parent, seen | {block})
    if read(block / "device/type", 16) == "SD":
        return True
    slaves = entries(block / "slaves")
    return bool(slaves) and all(is_sd_backed(resolve(slave), seen | {block}) for slave in slaves)


def storage(root):
    source = "unknown source"
    for line in reversed(read(root / "proc/self/mountinfo", 1024 * 1024).splitlines()):
        before, _, after = line.partition(" - ")
        mount, details = before.split(), after.split()
        if len(mount) < 6 or mount[4] != "/" or len(details) < 3:
            continue
        # A source is shown only when it is a device path, not a remote share or UUID.
        if re.fullmatch(r"/dev/[A-Za-z0-9_./-]+", details[1]):
            source = details[1]
        if re.fullmatch(r"[0-9]+:[0-9]+", mount[2]):
            block = resolve(root / "sys/dev/block" / mount[2])
            if is_sd_backed(block):
                source += " (SD card)"
        break
    try:
        fs = os.statvfs(root)
        space = f"{gibibytes(fs.f_bavail * fs.f_frsize)} free / {gibibytes(fs.f_blocks * fs.f_frsize)}"
    except OSError:
        space = "space unavailable"
    return f"{source}, {space}"


def system_info(root, model):
    kernel = os.uname()
    uptime = re.match(r"[0-9]{1,12}(?=[.\s]|$)", read(root / "proc/uptime", 100))
    elapsed = "uptime unavailable"
    if uptime:
        hours, minutes = divmod(int(uptime[0]) // 60, 60)
        elapsed = f"up {hours}h {minutes:02}m"
    print(f"{display(model)} | {os_name(root)} | {kernel.machine}")
    print(f"Kernel {kernel.release} | {elapsed}")
    print(f"Battery: {batteries(root)} | RAM: {memory(root)}")
    print(f"Root: {storage(root)}")
    print(f"NFC controller: {nfc_controller(root)}")
    print()


# Keeps the traces of kernel crashes, before the next crash or start overwrites them.
#
#   doctor.py crash save   looks for crashes and saves the new ones (dkit-crash.service, each start)
#   doctor.py crash new    prints how many saved crashes nobody has looked at yet
#   doctor.py crash   lists the saved crashes and shows one
#
# A phone can crash a second time while it starts again. pstore then only has the second
# crash. MediaTek phones still have the first one in the partition expdb: CRASH_PARTITION
# names it, and it is only read here.
CRASH_ROOT = os.environ.get('DKIT_TEST_ROOT', '')
CRASH_DIR = CRASH_ROOT + '/var/lib/dkit/crash'
CRASH_PARTITION = os.environ.get('CRASH_PARTITION')
CRASH_PSTORE = [CRASH_ROOT + '/sys/fs/pstore', CRASH_ROOT + '/var/lib/systemd/pstore']
CRASH_KEEP = 10
CRASH_BEFORE, CRASH_AFTER = 48 * 1024, 48 * 1024  # bytes of log around a crash
CRASH_MARK = re.compile(rb'Unable to handle kernel [^\n\0]{0,60}?(?:at virtual address [0-9a-f]{16}|dereference)|'
                  rb'Internal error: [^\n\0]{0,40}|Kernel panic - not syncing[^\n\0]{0,80}|'
                  rb'kernel BUG at [^\n\0]{0,80}|CFI failure [^\n\0]{0,80}')


def crash_clean(line):
    return ''.join(c if ' ' <= c <= '~' or c == '\t' else '' for c in line.decode('latin-1'))


# expdb holds logs in two forms. One is plain text.
def crash_text_around(data, at):
    first, last = max(0, at - CRASH_BEFORE), min(len(data), at + CRASH_AFTER)
    hole = data.rfind(b'\0' * 32, first, at)
    first = first if hole < 0 else hole + 32
    hole = data.find(b'\0' * 32, at, last)
    last = last if hole < 0 else hole
    return [crash_clean(x) for x in data[first:last].split(b'\n')], last


# The other is the memory of the kernel log: a number of 8 bytes, the text, filled up to
# 8 bytes with what was there before. So a line can end with a few wrong characters.
def crash_number(data, at):
    return struct.unpack_from('<Q', data, at)[0] if 0 <= at <= len(data) - 8 else 0


def crash_is_record(data, at):
    n = crash_number(data, at)
    return n >> 32 in (1, 0xffffffff) and crash_next_record(data, at) is not None


def crash_next_record(data, at):
    n = crash_number(data, at)
    for p in range(at + 8, min(at + 1100, len(data) - 7), 8):
        if crash_number(data, p) in (n + 1, n + 2):
            return p


def crash_previous_record(data, at):
    n = crash_number(data, at)
    for p in range(at - 8, max(at - 1100, -1), -8):
        if crash_number(data, p) in (n - 1, n - 2):
            return p


def crash_records_around(data, at):
    places, p = [at], at
    while len(places) < 400 and (p := crash_previous_record(data, p)) is not None:
        places.insert(0, p)
    p = at
    while p - at < CRASH_AFTER * 2 and (p := crash_next_record(data, p)) is not None:
        places.append(p)
        if len(places) > 1200:
            break
    lines = [crash_clean(data[a + 8:b].split(b'\0')[0]) for a, b in zip(places, places[1:])]
    lines.append(crash_clean(re.match(rb'[ -~]*', data[places[-1] + 8:places[-1] + 1100])[0]))  # its end is unknown
    return lines, places[-1] + 1100


def crash_crashes(data):
    """yields (what happened, text) for each crash in a log or partition"""
    done = 0
    for m in CRASH_MARK.finditer(data):
        if m.start() < done:
            continue  # the same crash goes on
        at = m.start() - 8
        if at >= 0 and crash_is_record(data, at):
            lines, done = crash_records_around(data, at)
        else:
            lines, done = crash_text_around(data, m.start())
        yield ' '.join(crash_clean(m.group()).split()), '\n'.join(lines)


def crash_identity(message, text):
    """the same for one crash in every place where it was logged"""
    rest = text[max(0, text.find(message)):]
    offset = re.search(r'Kernel Offset: (0x[0-9a-f]+)', rest)
    stack = re.search(r'\bsp : ([0-9a-f]{16})', rest)
    if stack:
        key = [stack[1], offset[1] if offset else '']
    else:
        key = [message, rest[:300]]
    return hashlib.sha256('|'.join(key).encode()).hexdigest()[:8]


def crash_sources():
    for folder in CRASH_PSTORE:
        for path, _, names in sorted(os.walk(folder)):
            for name in sorted(names):
                yield os.path.join(path, name)
    if CRASH_PARTITION:
        yield CRASH_ROOT + '/dev/disk/by-partlabel/' + CRASH_PARTITION


def crash_read(path):
    with open(path, 'rb') as f:
        return f.read()


def crash_names_in(name):
    try:
        with open(os.path.join(CRASH_DIR, name)) as f:
            return f.read().split()
    except FileNotFoundError:
        return []


def crash_write(name, text):
    path = os.path.join(CRASH_DIR, name)
    with open(path + '.new', 'w', newline='\n') as f:
        f.write(text)
    os.replace(path + '.new', path)


def crash_saved():
    return sorted(x for x in os.listdir(CRASH_DIR) if x.endswith('.txt')) if os.path.isdir(CRASH_DIR) else []


def crash_save():
    os.umask(0o077)
    os.makedirs(CRASH_DIR, exist_ok=True)
    os.chmod(CRASH_DIR, 0o700)
    previous = crash_names_in('seen')
    seen, new = previous.copy(), 0
    for path in crash_sources():
        try:
            data = crash_read(path)
        except OSError as e:
            if not isinstance(e, FileNotFoundError):
                print('%s: %s' % (path, e.strerror))
            continue
        for message, text in crash_crashes(data):
            key = crash_identity(message, text)
            if key in seen:
                continue
            seen.append(key)
            new += 1
            rest = text[max(0, text.find(message)):]
            place = re.search(r'\bpc : (?:\[0x[0-9a-f]+\] )?([\w.]+\+0x[0-9a-f]+/0x[0-9a-f]+(?: \[\w+\])?)', rest)
            crash_write('%s-%s.txt' % (time.strftime('%Y%m%d-%H%M%S'), key),
                  'Crash:  %s\nPlace:  %s\nFound:  %s in %s\n\n%s\n' % (
                      message, place[1] if place else 'unknown', time.strftime('%Y-%m-%d %H:%M'),
                      path[len(CRASH_ROOT):], text))
    if seen[-200:] != previous:
        crash_write('seen', '\n'.join(seen[-200:]) + '\n')
    for old in crash_saved()[:-CRASH_KEEP]:
        os.remove(os.path.join(CRASH_DIR, old))
    print('%d new crashes, %d saved in %s' % (new, len(crash_saved()), CRASH_DIR))


def crash_unread():
    return [x for x in crash_saved() if x not in crash_names_in('viewed')]


def crash_show():
    names = crash_saved()[::-1]
    if not names:
        print('No kernel crash was found since this tool was installed.')
        return
    fresh = crash_unread()
    for i, name in enumerate(names, 1):
        with open(os.path.join(CRASH_DIR, name)) as f:
            head = [f.readline().rstrip()[8:] for _ in range(3)]
        print('%2d %s %s\n     %s\n     %s' % (i, 'NEW' if name in fresh else '   ', head[2], head[0], head[1]))
    crash_write('viewed', '\n'.join(names) + '\n')
    try:
        print('\nSelect a saved kernel crash log to read.')
        answer = input('Crash number (Enter = cancel): ').strip()
    except EOFError:
        return
    if answer.isdigit() and 0 < int(answer) <= len(names):
        path = os.path.join(CRASH_DIR, names[int(answer) - 1])
        with open(path, errors='replace') as f:
            line = next((n for n, x in enumerate(f, 1) if n > 4 and CRASH_MARK.search(x.encode())), 1)
        subprocess.run(['less', '-S', '+%dg' % max(1, line - 5), path])
        print('The file: ' + path)
    elif answer:
        print('There is no such number.')



# Cleanup uses directory descriptors so links cannot redirect a recursive delete.
def cleanup_mounts():
    mounts = Path('/proc/self/mountinfo').read_text().splitlines()
    return {re.sub(r'\\([0-7]{3})', lambda match: chr(int(match[1], 8)), line.split()[4])
            for line in mounts}


def cleanup_tree(fd, device, delete=False):
    for name in os.listdir(fd):
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            try:
                opened = os.fstat(child)
                if opened.st_dev != device or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                    raise OSError('A directory changed or crosses a filesystem boundary; cleanup refused')
                cleanup_tree(child, device, delete)
            finally:
                os.close(child)
            if delete:
                os.rmdir(name, dir_fd=fd)
        elif delete:
            os.unlink(name, dir_fd=fd)


def cleanup_data():
    if os.geteuid() == 0:
        print('Run dkit doctor cleanup without sudo.', file=sys.stderr)
        return 1
    fd = None
    try:
        home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(strict=True)
        target = home / 'dkit-data'
        parent = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
        try:
            try:
                fd = os.open('dkit-data', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            except FileNotFoundError:
                print('There is no dkit-data directory to clean.')
                return 0
        finally:
            os.close(parent)
        info = os.fstat(fd)
        if info.st_uid != os.getuid():
            raise OSError('The dkit-data directory is not owned by the current user')
        if not os.listdir(fd):
            print('The dkit-data directory is already empty.')
            return 0
        # A bind mount can have the same device number as its parent.
        def preflight():
            if any(path == str(target) or path.startswith(str(target) + '/') for path in cleanup_mounts()):
                raise OSError('A mount is present in dkit-data; unmount it before cleanup')
            cleanup_tree(fd, info.st_dev)
            # Reuse the session writer identity check; stale records can be removed.
            sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
            from lib import session
            for manifest in (target / 'sessions').glob('*/manifest.json'):
                if manifest.is_symlink() or manifest.parent.is_symlink():
                    continue
                with manifest.open() as stream:
                    record = json.load(stream)
                if not isinstance(record, dict):
                    raise ValueError('A session record is not a JSON object; review it before cleanup')
                if record.get('execution') == 'running' and session.alive(record.get('writer')):
                    raise OSError('A recorded dkit operation is still running; stop it before cleanup')
        preflight()
        print(f'Delete ALL contents of {display(str(target))}, including hidden files and session records.')
        print('Stop all tools and recordings first. This cannot be undone. The directory itself stays.')
        try:
            answer = input('Delete these files? [y/N]: ')
        except (EOFError, KeyboardInterrupt):
            answer = ''
        if answer.lower() != 'y':
            print('Cleanup cancelled; no files were deleted.')
            return 0
        current = target.lstat()
        if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
            raise OSError('The dkit-data directory changed; cleanup refused')
        preflight()
        cleanup_tree(fd, info.st_dev, delete=True)
        if os.listdir(fd):
            raise OSError('New files appeared during cleanup; stop all tools and retry')
        print('The dkit-data directory is now empty.')
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'Cleanup failed: {display(str(error))}. Some files may remain.', file=sys.stderr)
        return 1
    finally:
        if fd is not None:
            os.close(fd)


# Boot Manager SD checks and recovery.

STATE = Path('/var/lib/dkit/abm-settings')
CHUNK = 1024 * 1024
ENTRY_DIR = '/db/entries'
SAFE_PATH = re.compile(r'[A-Za-z0-9._/-]+')


class Fault(ValueError):
    """The target or backup failed a required check."""


class Unavailable(ValueError):
    """There is insufficient evidence to complete a check."""


def run(args, fd=None, **options):
    return subprocess.run(args, timeout=120, pass_fds=() if fd is None else (fd,), **options)


def fd_path(fd):
    return f'/proc/self/fd/{fd}'


def transfer(source, size, target=None):
    digest = hashlib.sha256()
    while size:
        data = source.read(min(size, CHUNK))
        if not data:
            raise OSError('Incomplete partition or image read.')
        if target is not None and target.write(data) != len(data):
            raise OSError('Incomplete image or partition write.')
        digest.update(data)
        size -= len(data)
    return digest.hexdigest()


def block_field(fd, field):
    result = run(['blkid', '-p', '-s', field, '-o', 'value', fd_path(fd)], fd,
                 capture_output=True, text=True)
    if result.returncode or not result.stdout.strip():
        raise Unavailable('The SD partition identity could not be verified.')
    return result.stdout.strip()


@contextmanager
def partition(name, writing):
    if name != 'mmcblk0p1':
        raise Unavailable('No supported Boot Manager partition for this phone.')
    parent = Path('/sys/class/block/mmcblk0')
    if (parent / 'device/type').read_text().strip() != 'SD':
        raise Unavailable('The expected storage device is not an SD card.')
    node = Path('/sys/class/block') / name
    link = Path('/dev/disk/by-partlabel/abm_settings')
    if link.resolve(strict=True) != Path('/dev') / name:
        raise Unavailable('abm_settings does not identify the expected partition.')
    flags = os.O_RDWR if writing else os.O_RDONLY
    fd = os.open(Path('/dev') / name, flags | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, 'r+b' if writing else 'rb') as disk:
        info = os.fstat(fd)
        major, minor = (int(value) for value in (node / 'dev').read_text().strip().split(':'))
        if not stat.S_ISBLK(info.st_mode) or info.st_rdev != os.makedev(major, minor):
            raise Unavailable('The opened device does not match the confirmed SD partition.')
        start = int((node / 'start').read_text())
        size = int((node / 'size').read_text()) * 512
        if start <= 0 or not 0 < size < (int((parent / 'size').read_text()) - start) * 512:
            raise Unavailable('The SD partition geometry is invalid.')
        if block_field(fd, 'PART_ENTRY_NAME') != 'abm_settings':
            raise Unavailable('The opened partition has a different GPT name.')
        part = block_field(fd, 'PART_ENTRY_UUID').lower()
        card = (parent / 'device/cid').read_text().strip().lower()
        serial = run(['/usr/local/sbin/dkit-backup', 'identity'], capture_output=True, text=True)
        if (serial.returncode or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', serial.stdout.strip())
                or not re.fullmatch(r'[0-9a-f]{32}', card) or not re.fullmatch(r'[0-9a-f-]{36}', part)):
            raise Unavailable('The phone, SD card or partition identity is unavailable.')
        identity = hashlib.sha256(f'{serial.stdout.strip()}\n{card}\n{part}\n{start}\n{size}'.encode()).hexdigest()
        yield disk, size, identity


def fsck(fd):
    result = run(['e2fsck', '-fn', fd_path(fd)], fd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode == 4:
        raise Fault('The abm_settings ext4 filesystem has errors.')
    if result.returncode:
        raise Unavailable('The abm_settings ext4 check could not complete.')


def debugfs(fd, command, limit, binary=False, output=None):
    # Bound output on damaged filesystems. stderr is private and may include the loader's banner.
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(['timeout', '60', 'debugfs', '-R', command, fd_path(fd)],
                              pass_fds=(fd,), stdout=subprocess.PIPE, stderr=errors) as process:
            try:
                if binary:
                    digest, total = hashlib.sha256(), 0
                    while data := process.stdout.read(CHUNK):
                        total += len(data)
                        if total > limit:
                            raise Fault('A Boot Manager file exceeds the supported size.')
                        digest.update(data)
                        if output is not None:
                            output.write(data)
                    if not total:
                        raise Fault('A Boot Manager file is empty or unreadable.')
                    answer = digest.hexdigest()
                else:
                    answer = process.stdout.read(limit + 1)
                    if len(answer) > limit:
                        raise Fault('Boot Manager configuration exceeds the supported size.')
            finally:
                if sys.exc_info()[0] is not None:
                    process.kill()
            status = process.wait()
        errors.seek(0)
        messages = errors.read(4096).splitlines()
    if status in (124, 126, 127):
        raise Unavailable('The Boot Manager file check could not run.')
    if status or any(line for line in messages if not line.startswith(b'debugfs ')):
        raise Fault('Boot Manager files could not be read.')
    return answer


def entry_assets(fd):
    listing = debugfs(fd, f'ls -p {ENTRY_DIR}', 65536).decode('ascii')
    choices = []
    for row in listing.splitlines():
        fields = row.split('/')
        if len(fields) < 6 or not re.fullmatch(r'rom[0-9]+\.conf', fields[5]):
            continue
        name = fields[5]
        entry = debugfs(fd, f'cat {ENTRY_DIR}/{name}', 16384)
        lines = [line.split(maxsplit=1) for line in entry.decode('ascii').splitlines()]
        if ['title', 'Droidian'] in lines:
            choices.append((name.removesuffix('.conf'), entry, lines))
    if len(choices) != 1:
        raise Fault('Exactly one Droidian entry was not found in Boot Manager.')
    name, entry, lines = choices[0]
    paths = {}
    for key in ('linux', 'initrd'):
        values = [value[1] for value in lines if len(value) == 2 and value[0] == key]
        if len(values) != 1 or not SAFE_PATH.fullmatch(values[0]):
            raise Fault('The Droidian boot entry contains an invalid asset path.')
        path = PurePosixPath(values[0])
        if path.parts[:1] != (name,) or '..' in path.parts or len(path.parts) < 2:
            raise Fault('The Droidian boot asset is outside its entry directory.')
        paths[key] = path
    return hashlib.sha256(entry).hexdigest(), paths


def assets(fd):
    entry, paths = entry_assets(fd)
    result = {'entry': entry}
    for key, limit in (('linux', 64 * CHUNK), ('initrd', 128 * CHUNK)):
        result[key] = debugfs(fd, f'cat /{paths[key]}', limit, binary=True)
    return result


def generation(fd):
    entry, paths = entry_assets(fd)
    values = [entry]
    for path in paths.values():
        details = debugfs(fd, f'stat /{path}', 8192)
        fields = [line for line in details.splitlines() if re.search(rb'Inode:|Size:|[cm]time:', line)]
        if len(fields) < 3:
            raise Fault('The Boot Manager asset metadata is incomplete.')
        values.extend(line.decode('ascii') for line in fields)
    return hashlib.sha256('\n'.join(values).encode()).hexdigest()


def damaged_gzip_kernel(fd, path):
    with tempfile.TemporaryFile() as compressed:
        debugfs(fd, f'cat /{path}', 64 * CHUNK, binary=True, output=compressed)
        compressed.seek(0)
        if compressed.read(2) != b'\x1f\x8b':
            return False  # an alternate image format is not evidence of corruption
        compressed.seek(0)
        try:
            with gzip.GzipFile(fileobj=compressed) as stream:
                expanded = 0
                while data := stream.read(CHUNK):
                    expanded += len(data)
                    if expanded > 256 * CHUNK:
                        return False
        except (gzip.BadGzipFile, EOFError, zlib.error):
            return True
    return False


def inspect(fd, expected_kernel):
    fsck(fd)
    result = assets(fd)
    if result['linux'] != expected_kernel:
        raise Fault('The Droidian kernel SHA-256 differs from the supported installer kernel.')
    return result


def private_directory(identity):
    base = STATE.parent
    base.mkdir(exist_ok=True, mode=0o755)
    for path in (base, STATE, STATE / identity):
        path.mkdir(exist_ok=True, mode=0o700)
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise Unavailable('The ABM backup directory is not safely owned by root.')
    return STATE / identity


def sync_folder(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def snapshot(disk, size, raw):
    if shutil.disk_usage(raw.parent).free < size:
        raise Unavailable('Insufficient space to save the complete SD partition.')
    disk.seek(0)
    with raw.open('xb') as output:
        digest = transfer(disk, size, output)
        output.flush()
        os.fsync(output.fileno())
    return digest


def publish(raw, path, manifest):
    temporary = raw.parent / 'archive.tmp'
    metadata = raw.parent / 'manifest.json'
    metadata.write_text(json.dumps(manifest, sort_keys=True) + '\n')
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        with tarfile.open(fileobj=stream, mode='w:gz', compresslevel=1) as archive:
            archive.add(metadata, arcname='manifest.json')
            archive.add(raw, arcname='abm_settings.img')
        stream.flush()
        os.fsync(stream.fileno())
    verify_archive(temporary, manifest['target'], manifest['size'])
    os.replace(temporary, path)
    sync_folder(path.parent)


def manifest_from(archive, identity, size):
    member = archive.next()
    if member is None or member.name != 'manifest.json' or not member.isfile() or not 0 < member.size <= 4096:
        raise Fault('The ABM archive has no supported inventory.')
    with archive.extractfile(member) as stream:
        manifest = json.load(stream)
    if (not isinstance(manifest, dict) or manifest.get('version') != 1
            or manifest.get('target') != identity or manifest.get('size') != size):
        raise Fault('The ABM backup belongs to a different or unsupported target.')
    return manifest


@contextmanager
def open_archive(path, complete=True):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise Fault('The ABM backup is not a private regular file owned by root.')
        with gzip.GzipFile(fileobj=stream) as compressed:
            with tarfile.open(fileobj=compressed, mode='r|') as archive:
                yield archive
            if complete:
                while compressed.read(CHUNK):  # also verify the gzip footer
                    pass


def verify_archive(path, identity, size, output=None):
    with open_archive(path) as archive:
        manifest = manifest_from(archive, identity, size)
        member = archive.next()
        if member is None or member.name != 'abm_settings.img' or not member.isfile() or member.size != size:
            raise Fault('The ABM backup does not contain the expected image.')
        with archive.extractfile(member) as source:
            digest = transfer(source, size, output)
        if digest != manifest.get('sha256') or archive.next() is not None:
            raise Fault('The ABM backup failed its integrity check.')
    return manifest


def saved_metadata(path, identity, size):
    try:
        with open_archive(path, complete=False) as archive:
            return manifest_from(archive, identity, size)
    except FileNotFoundError:
        return None


def check(disk, path, identity, size, kernel):
    problems = []
    try:
        fsck(disk.fileno())
        print('OK: abm_settings passed the read-only ext4 check.')
    except Fault as error:
        problems.append(str(error))
    try:
        current = assets(disk.fileno())
        if current['linux'] != kernel:
            problems.append('The Droidian kernel SHA-256 differs from the supported installer kernel.')
        else:
            print('OK: Droidian kernel SHA-256 matches; initramfs is readable.')
    except Fault as error:
        problems.append(str(error))
    if problems:
        raise Fault('\n'.join(problems))
    saved = saved_metadata(path, identity, size)
    if saved is not None and current != saved.get('assets'):
        raise Unavailable('Droidian boot assets differ from the saved generation. Review the change before backing it up.')
    print('OK: Boot Manager SD checks passed.')


def backup(disk, path, identity, size, kernel, work):
    raw = work / 'partition.img'
    digest = snapshot(disk, size, raw)
    with raw.open('rb') as stream:
        current = inspect(stream.fileno(), kernel)
        stamp = generation(stream.fileno())
    publish(raw, path, dict(version=1, target=identity, size=size, sha256=digest, assets=current, generation=stamp))
    print(f'Verified ABM backup saved at {path}.')


def restore(disk, path, identity, size, kernel, work, confirm):
    raw = work / 'restore.img'
    if shutil.disk_usage(work).free < size:
        raise Unavailable('Insufficient space to verify the restore image.')
    with raw.open('xb') as output:
        manifest = verify_archive(path, identity, size, output)
    with raw.open('rb') as source:
        saved = inspect(source.fileno(), kernel)
        if saved != manifest.get('assets'):
            raise Fault('The ABM archive inventory does not match its boot files.')
        current = {}
        try:
            current['entry'], paths = entry_assets(disk.fileno())
            if current['entry'] != saved['entry']:
                raise Unavailable('The readable boot entry is from a different generation; restore is blocked.')
            current['initrd'] = debugfs(disk.fileno(), f'cat /{paths["initrd"]}', 128 * CHUNK, binary=True)
            if current['initrd'] != saved['initrd']:
                raise Unavailable('The readable initramfs is from a different generation; restore is blocked.')
            current['linux'] = debugfs(disk.fileno(), f'cat /{paths["linux"]}', 64 * CHUNK, binary=True)
        except Fault:
            pass
        try:
            fsck(disk.fileno())
        except Fault:
            pass
        else:
            if current == saved:
                print('Boot assets and ext4 are already healthy.')
                return
        if current.get('linux') not in (None, saved['linux']) and not damaged_gzip_kernel(disk.fileno(), paths['linux']):
            raise Unavailable('The readable kernel differs without confirmed gzip damage; verify the installed generation before restoring.')
        recovery = path.with_name('before-restore.tar.gz')
        if os.path.lexists(recovery):
            raise Unavailable('A previous restore recovery image exists. Preserve it for review before retrying.')
        if not confirm():
            raise Unavailable('Restore canceled; the SD partition was not written.')
        previous = work / 'before.img'
        digest = snapshot(disk, size, previous)
        publish(previous, recovery, dict(version=1, target=identity, size=size, sha256=digest))
        print(f'Pre-restore image saved at {recovery}.', flush=True)
        disk.seek(0)
        transfer(source, size, disk)
        disk.flush()
        os.fsync(disk.fileno())
        disk.seek(0)
        if transfer(disk, size) != manifest['sha256']:
            raise Fault('Restore readback differs; the pre-restore image is retained.')
        fsck(disk.fileno())
    recovery.unlink()
    sync_folder(recovery.parent)
    print('ABM restore verified against the complete saved image.')


def confirm_restore():
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        return False
    print('This will replace abm_settings with the verified backup. Type RESTORE ABM to continue: ',
          end='', file=sys.stderr, flush=True)
    return sys.stdin.readline().rstrip('\n') == 'RESTORE ABM'


def sd_main(args):
    if len(args) != 3 or args[2] not in ('check', '--backup-status', '--backup', '--auto-backup', '--restore') or os.geteuid() != 0:
        return 2
    name, kernel, mode = args
    os.umask(0o077)
    try:
        if os.environ.get('DKIT_TEST_ROOT'):
            raise Unavailable('Live SD operations are disabled with a test root.')
        with partition(name, mode == '--restore') as (disk, size, identity):
            path = STATE / identity / 'backup.tar.gz'
            if mode == 'check':
                check(disk, path, identity, size, kernel)
            elif mode == '--backup-status':
                try:
                    verified = verify_archive(path, identity, size)
                except FileNotFoundError:
                    raise Fault('The ABM backup is missing. Run dkit doctor sd --backup.') from None
                if not isinstance(verified.get('assets'), dict) or verified['assets'].get('linux') != kernel:
                    raise Fault('The ABM archive inventory does not identify a supported kernel.')
                print('OK: the ABM archive is verified for this phone and SD partition.')
            else:
                directory = private_directory(identity)
                if mode == '--auto-backup':
                    saved = saved_metadata(path, identity, size)
                    if saved and saved.get('generation') == generation(disk.fileno()):
                        print('Boot assets are unchanged; keeping the existing ABM archive.')
                        return 0
                # The exclusive SD claim also excludes a running operation for this target.
                for pending in directory.glob('.pending-*'):
                    info = pending.lstat()
                    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0:
                        raise Unavailable('An unexpected object occupies the ABM staging area.')
                    shutil.rmtree(pending)
                with tempfile.TemporaryDirectory(dir=directory, prefix='.pending-') as work:
                    if mode in ('--backup', '--auto-backup'):
                        backup(disk, path, identity, size, kernel, Path(work))
                    else:
                        restore(disk, path, identity, size, kernel, Path(work), confirm_restore)
    except (Fault, tarfile.TarError, EOFError, gzip.BadGzipFile, zlib.error, json.JSONDecodeError, UnicodeError) as error:
        print(f'FAIL: {error}', file=sys.stderr)
        return 1
    except (Unavailable, OSError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        print(f'UNKNOWN: SD operation did not complete: {error}', file=sys.stderr)
        return 2
    return 0


def main(arguments):
    if arguments[:1] == ['sd']:
        return sd_main(arguments[1:])
    if arguments == ['cleanup']:
        return cleanup_data()
    if arguments in (['crash'], ['crash', 'save'], ['crash', 'new']):
        if arguments == ['crash', 'save']:
            crash_save()
        elif arguments == ['crash', 'new']:
            print(len(crash_unread()))
        else:
            crash_show()
        return 0
    if len(arguments) == 2 and arguments[0] in ('info', 'usb'):
        mode, model = arguments
        root = Path(os.environ.get('DKIT_TEST_ROOT') or '/')
        if mode == 'info':
            system_info(root, model)
        return print_usb(usb_inventory(root), detailed=(mode == 'usb'))
    print('Use: dkit doctor [status|crash|bluetooth|bt|nfc|info|usb|sd|backup|cleanup]', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
