"""Private host workspace and immutable Nordic/Arm archive preparation."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / 'build'))
import packages
import verify

require = verify.require


def ancestry(path):
    path = Path(os.path.abspath(path))
    for item in (path, *path.parents):
        require(not item.is_symlink(), f'linked path: {item}')
    return path


def private(path, create=False):
    path = ancestry(path)
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(path.is_dir() and path.stat().st_uid == os.geteuid() and not path.stat().st_mode & 0o022,
            f'workspace must be owned and not group/world writable: {path}')
    return path


@contextlib.contextmanager
def workspace(path):
    require(platform.system() == 'Linux' and platform.machine() == 'x86_64', 'Linux x86_64 host required')
    require(Path(path).is_absolute(), '--work must be absolute')
    path = private(path, True)
    require(path != REPO and REPO not in path.parents, 'workspace must be outside the checkout')
    require(shutil.disk_usage(path).free >= 4 << 30, 'workspace needs at least4GiB free')
    lock = path / '.build.lock'
    require(not lock.is_symlink() and (not lock.exists() or lock.is_file()), 'unsafe build lock')
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        require(os.fstat(fd).st_uid == os.geteuid() and os.fstat(fd).st_nlink == 1, 'unowned/shared build lock')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('another build owns this workspace') from error
        yield path
    finally:
        os.close(fd)


def command(args, *, log, cwd=None, env=None, capture=False):
    """Cancel/reap only this command's process group before stage cleanup."""
    log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with log.open('ab') as output:
        output.write((json.dumps([str(value) for value in args]) + '\n').encode())
        output.flush()
        child = subprocess.Popen([str(value) for value in args], cwd=cwd, env=env,
                                 stdout=subprocess.PIPE if capture else output,
                                 stderr=output, start_new_session=True)
        try:
            data, _ = child.communicate()
            if child.returncode:
                raise subprocess.CalledProcessError(child.returncode, args)
            if capture:
                output.write(data)
                return data
        except BaseException:
            if child.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(child.pid, signal.SIGKILL)
                    child.wait()
            raise


def relative(name):
    require(isinstance(name, str) and name and '\\' not in name and '\0' not in name, 'invalid archive path')
    path = PurePosixPath(name)
    require(not path.is_absolute() and all(part not in ('', '.', '..') for part in name.split('/')),
            f'unsafe archive path: {name}')
    return path


def extract(archive, destination):
    """Only directories, regular files and copied in-root tar hardlinks."""
    destination.mkdir(mode=0o700)
    seen, expanded = set(), 0

    def target(name, size, directory):
        nonlocal expanded
        path = relative(name.rstrip('/'))
        require(path.as_posix() not in seen, 'duplicate archive member')
        seen.add(path.as_posix())
        require(type(size) is int and size >= 0, 'invalid member size')
        expanded += size
        require(expanded <= 3 << 30 and len(seen) <= 100000, 'archive exceeds prepared-input budget')
        item = destination.joinpath(*path.parts)
        require(not item.is_symlink(), 'linked archive destination')
        if directory:
            item.mkdir(parents=True, exist_ok=True)
        else:
            item.parent.mkdir(parents=True, exist_ok=True)
            require(not item.exists(), 'archive destination exists')
        return item

    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as source:
            for entry in source.infolist():
                mode = entry.external_attr >> 16
                require(not stat.S_ISLNK(mode), 'archive symlink refused')
                require(entry.is_dir() or stat.S_IFMT(mode) in (0, stat.S_IFREG), 'special ZIP member refused')
                item = target(entry.filename, entry.file_size, entry.is_dir())
                if not entry.is_dir():
                    with source.open(entry) as incoming, item.open('xb') as outgoing:
                        shutil.copyfileobj(incoming, outgoing)
                    require(item.stat().st_size == entry.file_size, 'archive member size differs')
                    item.chmod(0o755 if mode & 0o111 else 0o644)
    else:
        links = []
        with tarfile.open(archive, 'r:*') as source:
            for entry in source:
                require(entry.isdir() or entry.isfile() or entry.islnk(), 'non-regular tar member refused')
                item = target(entry.name, entry.size, entry.isdir())
                if entry.islnk():
                    links.append((item, relative(entry.linkname)))
                elif entry.isfile():
                    with source.extractfile(entry) as incoming, item.open('xb') as outgoing:
                        shutil.copyfileobj(incoming, outgoing)
                    require(item.stat().st_size == entry.size, 'archive member size differs')
                    item.chmod(0o755 if entry.mode & 0o111 else 0o644)
        for item, name in links:
            original = destination.joinpath(*name.parts)
            require(original.is_file() and not original.is_symlink() and not item.exists(), 'invalid archive hardlink')
            shutil.copyfile(original, item)
            item.chmod(stat.S_IMODE(original.stat().st_mode))
    return destination


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def inventory(folder):
    entries = []
    for path in sorted(folder.rglob('*')):
        require(not path.is_symlink(), 'linked prepared input')
        if path.is_file():
            require(path.stat().st_nlink == 1, 'shared prepared file')
            entries.append([path.relative_to(folder).as_posix(), stat.S_IMODE(path.stat().st_mode),
                            path.stat().st_size, digest(path)])
        else:
            require(path.is_dir(), 'special prepared entry')
    return entries


def prepare(work, manifest, offline=True):
    downloads = private(work / 'downloads', True)
    prepared = private(work / 'prepared', True)
    # Validate all approved input identities before fetching or extracting any.
    verify.check_archives(manifest)
    for record in manifest['archives']:
        packages.acquire(downloads, record, offline=offline)
    result = {}
    for record in manifest['archives']:
        kind = 'sdk' if record['path'].endswith('.zip') else 'compiler'
        installed = prepared / (kind + '-' + record['sha256'][:16])
        receipt = installed / 'receipt.json'
        require(not installed.is_symlink() and not receipt.is_symlink(), 'linked input cache')
        if installed.exists():
            require(receipt.is_file(), 'prepared input has no completed receipt')
            saved = verify.read(receipt)
            require({p.name for p in installed.iterdir()} == {'tree', 'receipt.json'}, 'prepared input layout differs')
            require(saved['archive'] == record and saved['files'] == inventory(installed / 'tree'), 'prepared input differs')
        else:
            require(not receipt.exists(), 'orphan prepared input receipt')
            with tempfile.TemporaryDirectory(prefix='prepare-', dir=prepared) as temporary:
                stage = Path(temporary) / 'tree'
                extract(downloads / record['path'], stage)
                roots = list(stage.iterdir())
                require(len(roots) == 1 and roots[0].is_dir(), 'archive must contain one root directory')
                files = inventory(roots[0])
                candidate = Path(temporary) / 'complete'
                candidate.mkdir(mode=0o700)
                (candidate / 'receipt.json').write_text(json.dumps({'archive': record, 'files': files}, indent=2) + '\n')
                roots[0].replace(candidate / 'tree')
                candidate.replace(installed)
        result[kind] = installed / 'tree'
    return result
