#!/usr/bin/env python3
"""Assemble a matched initrd offline into a new private directory; never install it."""
import argparse
import ctypes
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import sys
import tempfile

import inputs
from inputs import ancestry, diffs, require, verify
from ramdisk import MAX_ARCHIVE, LegacyLz4, cpio, identity

CONTRACT = Path(__file__).resolve().parent / 'boot/vidofnir.json'
MAX_JSON = 16 << 20
MAX_COMBINED = 768 << 20


def read(path, limit):
    path = ancestry(path)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size <= limit, 'expected bounded regular input: ' + str(path))
    with path.open('rb') as stream:
        value = stream.read(limit + 1)
    require(len(value) == info.st_size and len(value) <= limit, 'input changed size while reading')
    return value


def record(value, limit=MAX_ARCHIVE):
    require(isinstance(value, dict) and set(value) == {'bytes', 'sha256'} and type(value['bytes']) is int and
            0 < value['bytes'] <= limit, 'invalid input identity record')
    verify.sha(value['sha256'])
    return value


def checked_contract(path=CONTRACT):
    path = ancestry(path)
    manifest = json.loads(read(path, MAX_JSON))
    require(set(manifest) == {'format', 'profile', 'release', 'original', 'segments', 'patches', 'provenance'},
            'unexpected boot-input manifest fields')
    require(type(manifest['format']) is int and manifest['format'] == 1 and
            manifest['profile'] == 'vidofnir' and manifest['release'] == '5.10.168-dkit-volla-vidofnir',
            'unsupported boot-input profile/format')
    record(manifest['original'], MAX_COMBINED)
    require(isinstance(manifest['segments'], list) and len(manifest['segments']) == 3, 'expected three initrd segments')
    for item, name, encoding in zip(manifest['segments'], ('prefix', 'vendor', 'generic'), ('newc', 'lz4-legacy', 'lz4-legacy')):
        require(set(item) == {'name', 'encoding', 'stored', 'expanded'} and
                (item['name'], item['encoding']) == (name, encoding), 'unexpected initrd segment order/encoding')
        record(item['stored'])
        record(item['expanded'])
    require(sum(item['stored']['bytes'] for item in manifest['segments']) == manifest['original']['bytes'],
            'initrd segment lengths differ from original')
    require(manifest['segments'][0]['stored'] == manifest['segments'][0]['expanded'], 'prefix must be uncompressed')
    patches = verify.series(path.parent, manifest)
    require(len(patches) == 1 and len(manifest['patches'][0]['files']) == 1 and
            manifest['patches'][0]['files'][0]['path'] == 'scripts/dkit-start', 'expected only D55 prefix script patch')
    step = manifest['patches'][0]
    require(set(step) == {'path', 'bytes', 'sha256', 'files'} and type(step['bytes']) is int and
            set(step['files'][0]) == {'path', 'beforeSha256', 'afterSha256'}, 'unexpected prefix patch record fields')
    require(isinstance(manifest['provenance'], dict) and manifest['provenance'], 'boot-input provenance missing')
    return manifest, patches


def input_segments(data, manifest, codec):
    require(identity(data) == manifest['original'], 'original initrd identity differs')
    segments, offset = {}, 0
    for item in manifest['segments']:
        end = offset + item['stored']['bytes']
        stored = data[offset:end]
        require(identity(stored) == item['stored'], 'stored segment identity differs: ' + item['name'])
        expanded = stored if item['encoding'] == 'newc' else codec.decode(stored)
        require(identity(expanded) == item['expanded'], 'expanded segment identity differs: ' + item['name'])
        segments[item['name']] = (stored, cpio(expanded))
        offset = end
    require(offset == len(data), 'initrd input has unclaimed bytes')
    return segments


def artifact_inputs(artifacts, manifest):
    artifacts = ancestry(artifacts)
    require(artifacts.is_dir(), 'kernel artifacts directory missing')
    build_data = read(artifacts / 'dkit-build.json', MAX_JSON)
    build = json.loads(build_data)
    require(build.get('phase') == 'built' and build.get('publication') == 'published' and
            build.get('profile') == manifest['profile'] and build.get('release') == manifest['release'],
            'selected kernel artifact receipt is not a matching published full build')
    require(build.get('paths', {}).get('artifacts') == str(artifacts), 'selected artifact canonical path differs')
    require(inputs.tree_digest(artifacts, exclude=('dkit-build.json',)) == build.get('artifacts'),
            'selected kernel artifact tree digest differs')
    early_data = {}
    for kind, filename, limit in (('archive', 'early.cpio', MAX_ARCHIVE), ('receipt', 'receipt.json', MAX_JSON)):
        declared = build.get('early_modules', {}).get(kind)
        require(isinstance(declared, dict) and set(declared) == {'path', 'bytes', 'sha256'} and
                declared['path'] == 'early/' + filename, 'build early input record missing/invalid')
        pin = record({key: declared[key] for key in ('bytes', 'sha256')}, limit)
        value = read(artifacts / declared['path'], limit)
        require(identity(value) == pin, 'early ' + kind + ' differs from selected build')
        early_data[kind] = value
    early_receipt = json.loads(early_data['receipt'])
    require(early_receipt.get('release') == manifest['release'] and early_receipt.get('format') == 'newc' and
            early_receipt.get('archive') == dict(path='early.cpio', **identity(early_data['archive'])),
            'early archive receipt identity/release differs')
    archive = cpio(early_data['archive'])
    members = archive.images()
    require({'lib', 'lib/modules'} <= set(members), 'early module directories missing')
    for name in ('lib', 'lib/modules'):
        require(stat.S_ISDIR(members[name].mode), 'early module ancestor is not a directory')
    files = {}
    for member in archive.members:
        if member.name in ('lib', 'lib/modules'):
            continue
        require(re.fullmatch(r'lib/modules/[A-Za-z0-9_][A-Za-z0-9_.-]{0,255}', member.name) and
                stat.S_ISREG(member.mode) and member.fields[4] == 1 and not member.mode & 0o7000,
                'unexpected nonflat/linked early payload')
        require(member.name.endswith('.ko') or re.fullmatch(r'lib/modules/modules\.[a-z.]+', member.name),
                'unexpected early payload filename')
        files[member.name] = identity(member.data)
    declared_files = early_receipt.get('files')
    require(isinstance(declared_files, list) and len(declared_files) == len(files), 'early file inventory differs')
    for item in declared_files:
        require(isinstance(item, dict) and set(item) == {'path', 'bytes', 'sha256'} and
                files.pop(item['path'], None) == {key: item[key] for key in ('bytes', 'sha256')},
                'early file identity differs')
    require(not files, 'early file inventory incomplete')
    declared_modules = early_receipt.get('modules')
    require(isinstance(declared_modules, list), 'early module source records missing')
    targets = set()
    for item in declared_modules:
        require(isinstance(item, dict) and set(item) == {'source', 'target', 'bytes', 'sha256'}, 'invalid module source record')
        source = inputs.relative(item['source'])
        target = item['target']
        pin = record({key: item[key] for key in ('bytes', 'sha256')})
        require(target not in targets and target == 'lib/modules/' + Path(source).name and
                target.endswith('.ko') and target in members and identity(members[target].data) == pin,
                'early module source/target differs')
        native = read(artifacts / 'root/lib/modules' / manifest['release'] / source, MAX_ARCHIVE)
        require(identity(native) == pin, 'early module differs from fresh installed build module')
        targets.add(target)
    require(targets == {name for name in members if name.endswith('.ko')}, 'early module inventory differs')
    for kind, filename in (('normal', 'modules.load'), ('recovery', 'modules.load.recovery')):
        item = early_receipt.get('lists', {}).get(kind)
        source = build.get('early_module_inputs', {}).get(kind)
        require(isinstance(item, dict) and isinstance(source, dict) and
                item.get('input') == {key: source.get(key) for key in ('bytes', 'sha256')},
                'early load-list input provenance differs')
        name = 'lib/modules/' + filename
        require(name in members and identity(members[name].data) == item.get('output'), 'generated early load list differs')
    require(inputs.tree_digest(artifacts, exclude=('dkit-build.json',)) == build['artifacts'] and
            read(artifacts / 'dkit-build.json', MAX_JSON) == build_data, 'selected artifacts changed during validation')
    return archive, {'build_receipt': identity(build_data), 'early_receipt': identity(early_data['receipt']),
                     'early_archive': identity(early_data['archive']), 'kernel': identity(read(artifacts / 'Image.gz', MAX_ARCHIVE))}


def guarded_prefix(archive, manifest, patches):
    images = archive.images()
    before = images.get('scripts/dkit-start')
    require(before is not None, 'prefix script missing')
    step = manifest['patches'][0]
    records, changed = diffs.apply_patch(step['path'], patches[0][1], lambda name, created: images[name].data,
                                         expected=step['files'])
    require(records == step['files'] and set(changed) == {'scripts/dkit-start'}, 'prefix patch scope differs')
    result = archive.joined(member.replace(changed[member.name]) if member.name in changed else member.raw
                            for member in archive.members)
    after = cpio(result).images()
    require(set(after) == set(images), 'prefix member inventory changed')
    for name, old in images.items():
        if name != 'scripts/dkit-start':
            require(after[name].raw == old.raw, 'unrelated prefix member changed')
    return result


def vendor_view(vendor, early):
    def module_path(name):
        return name == 'lib/modules' or name.startswith('lib/modules/')
    kept = [member for member in vendor.members if not module_path(member.name)]
    require('lib' in {member.name for member in kept} and
            all(stat.S_ISDIR(member.mode) for member in kept if member.name in ('.', 'lib')),
            'vendor module ancestor differs')
    removed = [member for member in vendor.members if module_path(member.name)]
    require(removed, 'original vendor module view missing')
    groups = {}
    for member in vendor.members:
        if stat.S_ISREG(member.mode) and member.fields[4] > 1:
            groups.setdefault((member.fields[7], member.fields[8], member.fields[0]), set()).add(module_path(member.name))
    require(all(len(values) == 1 for values in groups.values()), 'vendor hardlinks cross the replaced module view')
    added = [member for member in early.members if member.name != 'lib']
    result = vendor.joined(member.raw for member in [*kept, *added])
    after = cpio(result).images()
    for member in kept:
        require(after[member.name].raw == member.raw, 'unrelated vendor member metadata/data changed')
    require({name for name in after if module_path(name)} == {member.name for member in added},
            'generated vendor module inventory differs')
    return result, [member.name for member in removed]


def generic_contract(archive):
    for member in archive.members:
        name = member.name
        require(not name.startswith('override/modules.load'), 'generic override load list would replace the selected list')
        if name in ('lib', 'lib/modules'):
            require(stat.S_ISDIR(member.mode), 'generic module ancestor differs')
        if name.startswith('lib/modules/'):
            require(name == 'lib/modules/halium-generic' and stat.S_ISDIR(member.mode),
                    'generic ramdisk would overwrite fresh modules')
        require(name != 'scripts/dkit-start', 'generic ramdisk would overwrite the guarded prefix hook')


def publish_new(stage, output):
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, 'renameat2', None)
    require(rename is not None, 'atomic no-replace directory publication unavailable')
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(stage), -100, os.fsencode(output), 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(output))


def assemble(original: Path, artifacts: Path, output: Path, *, contract=CONTRACT):
    """Return receipt after publishing initrd.cpio.gz + receipt.json in a NEW output directory."""
    for value in (original, artifacts, output):
        require(Path(value).is_absolute() and '..' not in Path(value).parts, 'initrd paths must be absolute without traversal')
    original, artifacts, output = (ancestry(value) for value in (original, artifacts, output))
    require(not output.exists() and output.parent.is_dir(), 'initrd output must be new with an existing parent')
    require(output != artifacts and artifacts not in output.parents and output not in artifacts.parents and
            original != output and output not in original.parents, 'initrd output overlaps inputs')
    require(inputs.REPO not in output.parents and output != inputs.REPO, 'initrd output must be outside the checkout')
    parent = output.parent.stat()
    require(parent.st_uid == os.geteuid() and not parent.st_mode & 0o077, 'initrd output parent must be owned and private')
    lock = os.open(output.parent / '.dkit-initrd.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(lock)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077,
                'invalid initrd assembly lock')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('another initrd assembly owns this output parent') from error
        contract_data = read(Path(contract), MAX_JSON)
        manifest, patches = checked_contract(contract)
        require(read(Path(contract), MAX_JSON) == contract_data, 'boot-input manifest changed during validation')
        data = read(original, MAX_COMBINED)
        codec = LegacyLz4()
        segments = input_segments(data, manifest, codec)
        early, selected = artifact_inputs(artifacts, manifest)
        generic_contract(segments['generic'][1])
        prefix = guarded_prefix(segments['prefix'][1], manifest, patches)
        expanded, removed = vendor_view(segments['vendor'][1], early)
        vendor = codec.encode(expanded)
        generic = segments['generic'][0]
        require(len(prefix) + len(vendor) + len(generic) <= MAX_COMBINED, 'assembled initrd exceeds budget')
        require(shutil.disk_usage(output.parent).free >= len(prefix) + len(vendor) + len(generic) + (1 << 20),
                'insufficient private output space for assembled initrd')
        receipt = {'format': 1, 'profile': manifest['profile'], 'release': manifest['release'],
                   'original': identity(data), 'boot_input_manifest': identity(contract_data),
                   'selected_artifacts': selected, 'compression': {'vendor': 'lz4-legacy', 'liblz4': codec.version},
                   'segments': [{'name': name, **identity(value)} for name, value in
                                (('prefix', prefix), ('vendor', vendor), ('generic', generic))],
                   'vendor_expanded': identity(expanded), 'removed_vendor_members': removed,
                   'prefix_patch': manifest['patches'][0], 'status': 'assembled_offline'}
        with tempfile.TemporaryDirectory(prefix='.initrd-', dir=output.parent) as name:
            stage = Path(name) / 'publish'
            stage.mkdir(mode=0o700)
            image = stage / 'initrd.cpio.gz'
            with image.open('wb') as stream:
                for value in (prefix, vendor, generic):
                    stream.write(value)
                stream.flush()
                os.fsync(stream.fileno())
            receipt['output'] = identity(read(image, MAX_COMBINED))
            (stage / 'receipt.json').write_text(json.dumps(receipt, sort_keys=True, indent=1) + '\n')
            require(not output.exists(), 'initrd output appeared during assembly')
            publish_new(stage, output)
        return receipt
    finally:
        os.close(lock)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--original', type=Path, required=True, help='exact original concatenated Boot Manager initrd')
    parser.add_argument('--artifacts', type=Path, required=True, help='matching published kernel artifacts directory')
    parser.add_argument('--output', type=Path, required=True, help='new directory under an owned private parent')
    options = parser.parse_args(argv)
    def interrupted(*_):
        raise KeyboardInterrupt
    previous = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        receipt = assemble(options.original, options.artifacts, options.output)
        print(json.dumps({'status': receipt['status'], 'output': str(options.output), **receipt['output']}))
        return 0
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit('Initrd assembly interrupted; existing inputs and outputs retained.')
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit('Initrd assembly failed: ' + str(error))
