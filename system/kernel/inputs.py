"""Private, verified host inputs for the common kernel recipe."""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'build'))
import diffs
import packages
import verify

require = diffs.require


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
            f'workspace directory must be owned and private: {path}')
    return path


def memory_available():
    text = Path('/proc/meminfo').read_text()
    found = re.search(r'^MemAvailable:\s+([0-9]+) kB$', text, re.M)
    require(found, 'Linux memory availability is unknown')
    return int(found[1]) << 10


@contextlib.contextmanager
def workspace(path, repository, prepare_only):
    require(Path(path).is_absolute(), '--work must be absolute')
    path = ancestry(path)
    repo = Path(repository).resolve()
    require(path != repo and repo not in path.parents, 'workspace must be outside the checkout')
    path = private(path, True)
    require(not path.stat().st_mode & 0o077, 'workspace root must be private to its owner')
    needed = (8 if prepare_only else 24) << 30
    require(shutil.disk_usage(path).free >= needed, f'workspace needs at least {needed >> 30} GiB free')
    if not prepare_only:
        require(memory_available() >= 8 << 30, 'full kernel build needs at least 8 GiB available memory before starting')
    lock = path / '.build.lock'
    require(not lock.is_symlink() and (not lock.exists() or lock.is_file()), 'unsafe build lock')
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        require(os.fstat(fd).st_uid == os.geteuid(), 'unowned build lock')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('another build owns this workspace') from error
        yield path
    finally:
        os.close(fd)


def command(args, *, log, cwd=None, env=None, capture=False, binary_output=None):
    """One owned process group; interruption kills/reaps only this command."""
    log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with log.open('ab') as output:
        output.write((json.dumps([str(value) for value in args]) + '\n').encode())
        output.flush()
        child = subprocess.Popen([str(value) for value in args], cwd=cwd, env=env,
                                 stdout=binary_output if binary_output is not None else subprocess.PIPE if capture else output,
                                 stderr=output, start_new_session=True)
        try:
            data, _ = child.communicate()
            if child.returncode:
                raise subprocess.CalledProcessError(child.returncode, args)
            if capture:
                output.write(data)
                return data.decode('utf-8', 'strict').strip()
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
    require(isinstance(name, str) and name and name.isprintable() and '\\' not in name and '\0' not in name, 'invalid relative path')
    path = PurePosixPath(name)
    require(not path.is_absolute() and all(part not in ('', '.', '..') for part in name.split('/')), f'unsafe relative path: {name}')
    return path


def inside(root, name):
    path = root.joinpath(*relative(name).parts)
    resolved = path.resolve()
    require(root.resolve() in resolved.parents, f'path escapes input root: {name}')
    return path


def extract_tar(archive, destination, selected=None):
    """Extract regular data and contained declared relative links; never follow archive parents."""
    destination.mkdir(mode=0o700, parents=True)
    links, hardlinks, seen = [], [], set()
    with tarfile.open(archive, 'r:') as source:
        for member in source:
            if member.name in ('.', './'):
                require(member.isdir() and '.' not in seen, 'invalid or duplicate archive root marker')
                # TarInfo removes directory trailing slashes; verify its unnormalized header.
                require(member.offset_data == member.offset + 512, 'extended archive root marker')
                position = source.fileobj.tell()
                source.fileobj.seek(member.offset)
                original = source.fileobj.read(100).split(b'\0', 1)[0]
                source.fileobj.seek(position)
                require(original in (b'.', b'./'), 'noncanonical archive root marker')
                seen.add('.')
                continue  # never apply archive mode/ownership to the private destination
            name = member.name.removeprefix('./').rstrip('/')
            relative(name)
            if selected is not None and name != selected:
                continue
            require(name not in seen, f'duplicate archive member: {name}')
            seen.add(name)
            target = inside(destination, name)
            for parent in target.parents:
                if parent == destination:
                    break
                require(not parent.is_symlink(), 'linked archive parent')
            if member.isdir():
                target.mkdir(mode=0o700, parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with source.extractfile(member) as content, target.open('xb') as output:
                    shutil.copyfileobj(content, output, 1 << 20)
                target.chmod(member.mode & 0o777 & ~0o022)
            elif member.issym():
                require(not PurePosixPath(member.linkname).is_absolute(), 'absolute archive link')
                links.append((target, member.linkname))
            elif member.islnk():
                link = member.linkname.removeprefix('./')
                relative(link)
                hardlinks.append((target, link))
            else:
                raise ValueError(f'unsupported archive entry: {name}')
    while hardlinks:
        remaining = []
        for target, link in hardlinks:
            original = inside(destination, link)
            if not original.is_file() or original.is_symlink():
                remaining.append((target, link))
                continue
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copyfile(original, target)  # independently backed; do not retain shared hardlinks
            target.chmod(original.stat().st_mode & 0o777)
        require(len(remaining) < len(hardlinks), 'unresolved archive hardlink')
        hardlinks = remaining
    for target, link in links:
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        resolved = (target.parent / link).resolve()
        require(destination.resolve() in resolved.parents, 'archive link escapes root')
        target.symlink_to(link)
    if selected is not None:
        require(inside(destination, selected).is_file(), f'missing selected archive file: {selected}')


def tree_digest(root, exclude=()):
    result = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        if path.relative_to(root).as_posix() in exclude:
            continue
        name = path.relative_to(root).as_posix().encode()
        if path.is_symlink():
            inside(root, path.relative_to(root).as_posix())
            data = b'L' + os.readlink(path).encode()
        elif path.is_file():
            data = b'F' + str(path.stat().st_mode & 0o777).encode() + b':'
            sha = hashlib.sha256()
            with path.open('rb') as stream:
                for block in iter(lambda: stream.read(1 << 20), b''):
                    sha.update(block)
            data += sha.digest()
        else:
            require(path.is_dir(), f'unsupported prepared entry: {path}')
            continue
        result.update(name + b'\0' + data + b'\0')
    return result.hexdigest()


def repository(cache, source, offline, log):
    verify.check_source(source)
    if cache.exists():
        private(cache)
        require(diffs.git(cache, 'rev-parse', '--is-bare-repository').strip() == b'true', 'source cache must be bare Git')
    else:
        require(not offline, f'missing offline source: {cache}')
        private(cache, True)
        command(['git', 'init', '--bare', str(cache)], log=log)
    try:
        require(diffs.git(cache, 'rev-parse', '--verify', source['commit'] + '^{tree}').decode().strip() == source['tree'], 'source tree differs')
    except subprocess.CalledProcessError:
        require(not offline, f'missing offline Git objects: {cache}')
        command(['git', '--no-replace-objects', '--no-lazy-fetch', '-C', cache,
                 'fetch', '--no-tags', '--depth=1', source['repository'], source['commit']], log=log)
        require(diffs.git(cache, 'rev-parse', '--verify', source['commit'] + '^{tree}').decode().strip() == source['tree'], 'source tree differs')
    return cache


def export_source(cache, source, destination, log, *, submodules=None):
    records = verify.kernel_submodules(cache, source)
    supplied = submodules or {}
    require(set(supplied) == {item['path'] for item in records}, 'submodule cache inventory differs')
    archive = destination.parent / (destination.name + '.tar')
    with archive.open('xb') as output:
        command(['git', '--no-replace-objects', '--no-lazy-fetch', '-C', cache, 'archive', '--format=tar', source['commit']],
                log=log, binary_output=output)
    extract_tar(archive, destination)
    expected = {}
    for entry in diffs.git(cache, 'ls-tree', '-r', '-z', source['commit']).split(b'\0'):
        if entry:
            metadata, name = entry.split(b'\t', 1)
            mode, kind, oid = metadata.split()
            if mode == b'160000' and kind == b'commit':
                continue  # independently checked/exported declared source below
            require(kind == b'blob' and mode in (b'100644', b'100755', b'120000'), 'unsupported Git source entry')
            expected[name.decode()] = (mode, oid)
    actual = {p.relative_to(destination).as_posix() for p in destination.rglob('*') if not p.is_dir() or p.is_symlink()}
    require(actual == set(expected), 'full source export file set differs')
    for name, (mode, oid) in expected.items():
        path = inside(destination, name)
        require(path.is_symlink() == (mode == b'120000'), 'source export mode differs')
        if mode != b'120000':
            require(path.stat().st_mode & 0o777 == (0o755 if mode == b'100755' else 0o644), 'source export permissions differ')
        data = os.readlink(path).encode() if path.is_symlink() else path.read_bytes()
        require(hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest().encode() == oid, f'source export differs: {name}')
    archive.unlink()  # only this completed private temporary archive
    for item in records:
        target = inside(destination, item['path'])
        require(target.is_dir() and not target.is_symlink() and not any(target.iterdir()), 'invalid gitlink export placeholder')
        target.rmdir()  # only the verified empty placeholder in this fresh stage
        child = {key: item[key] for key in ('repository', 'commit', 'tree')}
        child_cache = supplied[item['path']]
        require(diffs.git(child_cache, 'cat-file', '-t', child['commit']) == b'commit\n', 'submodule is not a commit')
        require(diffs.git(child_cache, 'rev-parse', '--verify', child['commit'] + '^{tree}').decode().strip() == child['tree'],
                'submodule source tree differs')
        export_source(child_cache, child, target, log)  # child gitlinks are rejected: no nested declarations


def apply_series(source, owner, manifest, *, prefix=''):
    for entry, (label, data) in zip(manifest['patches'], verify.series(owner, manifest)):
        base = source / prefix if prefix else source
        def load(name, created):
            path = inside(base, name)
            if created and not path.exists():
                return None
            return diffs.regular(base, name).read_bytes()
        _, images = diffs.apply_patch(label, data, load, expected=entry['files'])
        for name, data in images.items():
            path = inside(base, name)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.write_bytes(data)


def unpack_deb(archive, destination, log, selected=None):
    tar = destination.parent / (destination.name + '.tar')
    with tar.open('xb') as output:
        command(['dpkg-deb', '--fsys-tarfile', archive], log=log, binary_output=output)
    extract_tar(tar, destination, selected)
    tar.unlink()


def publish(work, generation, entries, finalize=None):
    """Replace only explicit owned canonical subdirs; retain previous generations and roll back failure."""
    require('/' not in diffs.safe(generation), 'invalid publication generation')
    previous = work / 'previous' / generation
    require(not previous.exists() and not previous.is_symlink(), 'publication generation already exists')
    previous = private(previous, True)
    moved = []
    try:
        for index, (candidate, target) in enumerate(entries):
            ancestry(target)
            private(target.parent, True)
            backup = previous / str(index)
            existed = target.exists()
            moved.append((candidate, target, backup, existed))
            if existed:
                private(target)
                target.rename(backup)
            candidate.rename(target)
        if finalize is not None:
            finalize()
    except BaseException:
        for candidate, target, backup, existed in reversed(moved):
            if backup.exists():
                if target.exists():
                    target.rename(candidate)
                backup.rename(target)
            elif not existed and target.exists():
                target.rename(candidate)
        raise


def checked_early_modules(manifest):
    if 'early_modules' not in manifest:
        return {}
    value = manifest['early_modules']
    require(isinstance(value, dict) and set(value) == {'normal', 'recovery'}, 'invalid early module list roles')
    paths = set()
    for record in value.values():
        require(isinstance(record, dict) and set(record) == {'path', 'bytes', 'sha256'}, 'invalid early module list fields')
        path = diffs.safe(record['path'])
        require(path not in paths, 'duplicate early module list path')
        require(type(record['bytes']) is int and record['bytes'] > 0, 'invalid early module list size')
        verify.sha(record['sha256'])
        paths.add(path)
    return value


def early_lists(source, manifest):
    result = {}
    for role, record in checked_early_modules(manifest).items():
        data = diffs.regular(source, record['path']).read_bytes()
        require(len(data) == record['bytes'] and diffs.digest(data) == record['sha256'],
                f'early module list source bytes differ: {record["path"]}')
        result[role] = data
    return result


def checked_profile(repository_root, profile):
    require(re.fullmatch(r'[a-z][a-z0-9_-]{0,39}', profile), 'invalid kernel profile name')
    component = 'system/kernel/devices/' + profile
    manifest = verify.read(diffs.regular(repository_root, component + '/' + verify.MANIFEST))
    verify.check_source(manifest['source'])
    checked_early_modules(manifest)
    value = manifest['build']
    fields = {'toolchain_component', 'compiler_archive', 'compiler_bin', 'config_archive', 'config_path', 'config_sha256',
              'config_fragment', 'release', 'make_variables', 'builtin_modules', 'required_modules', 'external_modules'}
    require(isinstance(value, dict) and set(value) == fields, 'invalid kernel build fields')
    require(value['toolchain_component'] == 'drivers/toolchain', 'unsupported kernel toolchain component')
    for key in ('compiler_archive', 'config_archive', 'config_fragment'):
        require('/' not in diffs.safe(value[key]), f'invalid {key}')
    relative(value['compiler_bin']); relative(value['config_path'])
    verify.sha(value['config_sha256'])
    require(re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-[a-zA-Z0-9_.+-]+', value['release']), 'invalid custom release')
    allowed = {'ARCH', 'LLVM', 'LLVM_IAS', 'CROSS_COMPILE', 'CLANG_TRIPLE', 'EXTRAVERSION', 'LOCALVERSION', 'PYTHON'}
    variables = value['make_variables']
    require(isinstance(variables, dict) and set(variables) == allowed and variables['ARCH'] == 'arm64'
            and variables['LLVM'] == variables['LLVM_IAS'] == '1'
            and variables['PYTHON'] == 'python3', 'invalid kernel make variables')
    require(all(isinstance(text, str) and re.fullmatch(r'[a-zA-Z0-9_./+-]+', text) for text in variables.values()), 'unsafe make variable')
    for key in ('builtin_modules', 'required_modules'):
        names = value[key]
        require(isinstance(names, list) and names and len(set(names)) == len(names)
                and all(isinstance(name, str) and re.fullmatch(r'[a-zA-Z0-9_-]+', name) for name in names), f'invalid {key}')
    require(not set(value['builtin_modules']).intersection(value['required_modules']), 'builtin/module sets overlap')
    require(isinstance(value['external_modules'], list), 'invalid external modules')
    seen = set()
    for external in value['external_modules']:
        require(isinstance(external, dict) and set(external) == {'component', 'module', 'make_variables'}, 'invalid external module fields')
        require(re.fullmatch(r'drivers/[a-zA-Z0-9_]+', external['component']) and
                re.fullmatch(r'[a-zA-Z0-9_-]+', external['module']) and external['module'] not in seen, 'invalid external component/module')
        seen.add(external['module'])
        require(isinstance(external['make_variables'], dict) and external['make_variables'] and
                all(re.fullmatch(r'CONFIG_[A-Z0-9_]+', key) and text == 'm' for key, text in external['make_variables'].items()),
                'external module variables must select modules')
    require(not seen.intersection(value['builtin_modules'] + value['required_modules']), 'external module overlaps native module contract')
    runtime = manifest.get('runtime_files', [])
    require(isinstance(runtime, list), 'runtime_files must be a list')
    origins, targets = set(), set()
    for item in runtime:
        require(isinstance(item, dict) and set(item) == {'path', 'target'}, 'invalid runtime file fields')
        relative(item['path']); relative(item['target'])
        require(item['path'] not in origins and item['target'] not in targets, 'duplicate runtime mapping')
        require(not any(item['target'].startswith(target + '/') or target.startswith(item['target'] + '/') for target in targets),
                'overlapping runtime targets')
        diffs.regular(repository_root, component + '/' + item['path'])
        origins.add(item['path']); targets.add(item['target'])
    return component, manifest
