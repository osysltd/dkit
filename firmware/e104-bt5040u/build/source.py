"""Export exact local Git objects and apply the owning verified patch series."""
import hashlib
import io
from pathlib import Path
import posixpath
import shutil
import subprocess
import sys
import tarfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import firmware_inputs as firmware

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'build'))
import diffs
import verify
from inputs import relative

require = diffs.require


def identity(repo, record):
    require(diffs.git(repo, 'cat-file', '-t', record['commit']) == b'commit\n', 'expected pinned commit')
    require(diffs.git(repo, 'rev-parse', '--verify', record['commit'] + '^{tree}').strip().decode() == record['tree'],
            'source tree differs')
    links, symlinks = {}, {}
    entries = diffs.git(repo, 'ls-tree', '-r', '-z', record['tree']).split(b'\0')
    files = {}
    for entry in filter(None, entries):
        info, path = entry.split(b'\t', 1)
        mode, kind, oid = info.split()
        name = path.decode('utf-8', 'strict')
        relative(name)
        if mode == b'160000' and kind == b'commit':
            links[name] = oid.decode()
        else:
            require(mode in (b'100644', b'100755', b'120000') and kind == b'blob', 'unsupported source entry')
            if mode == b'120000':
                value = diffs.git(repo, 'cat-file', 'blob', oid.decode()).decode('utf-8', 'strict')
                require(value and not value.startswith('/') and '\\' not in value and '\0' not in value, 'unsafe source symlink')
                target = posixpath.normpath(posixpath.join(posixpath.dirname(name), value))
                relative(target)
                symlinks[name] = value
            files[name] = (mode, oid)
    require(links == record.get('submodules', {}), 'source submodule set differs')
    require(symlinks == record.get('symlinks', {}), 'source symlink set differs')
    for name, value in symlinks.items():
        target = posixpath.normpath(posixpath.join(posixpath.dirname(name), value))
        require(target in files and files[target][0] != b'120000', 'source link must target a regular in-root file')
        require(not any(path.startswith(name + '/') for path in files), 'source link cannot contain other entries')
    return files


def export(repo, record, destination):
    files = identity(repo, record)
    require(not destination.is_symlink() and (not destination.exists() or not any(destination.iterdir())),
            'source destination must be absent or empty')
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = diffs.git(repo, 'archive', '--format=tar', record['commit'])
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for entry in archive:
            path = relative(entry.name.rstrip('/'))
            target = destination.joinpath(*path.parts)
            require(entry.isdir() or entry.isfile() or entry.issym(), 'non-regular source export')
            if entry.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif entry.issym():
                require(record.get('symlinks', {}).get(path.as_posix()) == entry.linkname, 'undeclared source symlink')
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(entry.linkname)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(entry) as incoming, target.open('xb') as outgoing:
                    shutil.copyfileobj(incoming, outgoing)
                target.chmod(0o755 if entry.mode & 0o111 else 0o644)
    actual = {p.relative_to(destination).as_posix() for p in destination.rglob('*') if p.is_file() or p.is_symlink()}
    require(actual == set(files), 'export file set differs')
    for name, (mode, oid) in files.items():
        path = destination / name
        if mode == b'120000':
            require(path.is_symlink(), 'source symlink missing')
            raw = str(path.readlink()).encode()
        else:
            require(path.stat().st_nlink == 1 and not path.is_symlink(), 'shared source file')
            raw = path.read_bytes()
        require(hashlib.sha1(f'blob {len(raw)}\0'.encode() + raw).hexdigest().encode() == oid,
                'source blob differs: ' + name)
        if mode != b'120000':
            require(bool(path.stat().st_mode & 0o111) == (mode == b'100755'), 'source mode differs')


def apply(destination, component, manifest):
    for entry in manifest['patches']:
        data = diffs.regular(component, entry['path']).read_bytes()
        require(len(data) == entry['bytes'] and diffs.digest(data) == entry['sha256'], 'patch differs')
        def load(name, created):
            path = destination / name
            if created:
                require(not path.exists() and not path.is_symlink(), 'created source path exists')
                return None
            return diffs.regular(destination, name).read_bytes()
        _, images = diffs.apply_patch(entry['path'], data, load, expected=entry['files'])
        for name, raw in images.items():
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
    verify.check_images(destination, manifest, True)


def prepare(repos, destination, component, manifest):
    expected_identity = firmware.build_identity(manifest)
    patches = verify.series(component, manifest)
    verify.check_git(repos['butterfly'], manifest['source'], manifest, patches)
    main = {**manifest['source'], 'submodules': manifest['submodules']}
    records = manifest['build']['submoduleSources']
    require([item['path'] for item in records] == ['whad-lib', 'whad-lib/nanopb'], 'unexpected nested source layout')
    require(records[0]['commit'] == manifest['submodules']['whad-lib'] and
            records[1]['commit'] == records[0]['submodules']['nanopb'], 'nested source reference differs')
    # All local objects are qualified before creating any export.
    identity(repos['butterfly'], main)
    for record in records:
        identity(repos[record['path']], record)
    export(repos['butterfly'], main, destination)
    for record in records:
        export(repos[record['path']], record, destination / record['path'])
    apply(destination, component, manifest)
    version = (destination / 'src/version.h').read_text()
    require('#define FIRMWARE_AUTHOR "' + expected_identity['author'] + '"' in version and
            '#define FIRMWARE_URL    "' + expected_identity['url'] + '"' in version, 'exported device identity differs')
    epoch = int(diffs.git(repos['butterfly'], 'show', '-s', '--format=%ct', manifest['source']['commit']).strip())
    return {'source': main, 'submodules': records, 'patches': manifest['patches'],
            'identity': expected_identity, 'source_date_epoch': epoch}


def inventory(folder):
    result = []
    for path in sorted(folder.rglob('*')):
        name = path.relative_to(folder).as_posix()
        if name == 'build' or name.startswith('build/'):
            continue
        if path.is_symlink():
            result.append([name, 'link', str(path.readlink())])
        elif path.is_file():
            result.append([name, 'file', path.stat().st_mode & 0o777, diffs.digest(path.read_bytes())])
        else:
            require(path.is_dir(), 'special prepared source entry')
    return result
