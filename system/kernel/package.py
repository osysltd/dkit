#!/usr/bin/env python3
"""Copy verified kernel/initrd outputs and current runtime files into a NEW capsule.

Host packaging only: no compiler, installation, mount, device or boot selection.
The original build receipt does not attest a raw compilation-profile manifest.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import sys
import tempfile

import inputs
import initrd
from inputs import ancestry, diffs, require, verify

MAX_FILES, MAX_ENTRIES = 100000, 200000
MAX_FILE, MAX_TOTAL, MAX_JSON = 768 << 20, 8 << 30, 16 << 20
RUNTIME = {'android/init.wmt_drv.rc': 'vendor/etc/init/init.wmt_drv.rc',
           'android/init.wlan_drv.rc': 'vendor/etc/init/init.wlan_drv.rc',
           'runtime/mount_hook.py': 'mount_hook.py',
           'runtime/android.mount.conf': 'lxc/android.mount.conf'}


def pin(path, limit=None):
    limit = MAX_FILE if limit is None else limit
    path = ancestry(path)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o7000 and
            0 <= info.st_size <= limit, 'expected bounded regular file: ' + str(path))
    sha, size = hashlib.sha256(), 0
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            size += len(block)
            require(size <= limit, 'input exceeded file budget during read')
            sha.update(block)
    require(size == info.st_size, 'input changed size during read')
    return {'bytes': size, 'sha256': sha.hexdigest(), 'mode': stat.S_IMODE(info.st_mode)}


def identity(value):
    return {key: value[key] for key in ('bytes', 'sha256')}


def json_input(path):
    value = pin(path, MAX_JSON)
    raw = Path(path).read_bytes()
    require(initrd.identity(raw) == identity(value), 'JSON changed while reading')
    parsed = json.loads(raw)
    require(isinstance(parsed, dict), 'receipt/manifest must be an object')
    return parsed, raw, value


def inventory(root):
    root = ancestry(root)
    require(root.is_dir(), 'input tree missing')
    files, size, entries = {}, 0, 0
    for path in root.rglob('*'):
        entries += 1
        require(entries <= MAX_ENTRIES, 'tree entry budget exceeded')
        name = path.relative_to(root).as_posix()
        parts = inputs.relative(name).parts
        require(len(parts) <= 32 and len(name.encode()) <= 4096, 'tree path exceeds budget')
        info = path.lstat()
        require(not stat.S_ISLNK(info.st_mode), 'linked input tree entry')
        if stat.S_ISDIR(info.st_mode):
            continue
        require(len(files) < MAX_FILES, 'tree file budget exceeded')
        value = pin(path)
        size += value['bytes']
        require(size <= MAX_TOTAL, 'tree byte budget exceeded')
        files[name] = value
    require(files, 'empty input file tree')
    return dict(sorted(files.items()))


def runtime_inputs(repository_root, profile):
    component, manifest = inputs.checked_profile(repository_root, profile)
    mappings = manifest.get('runtime_files')
    require(len(mappings) == len(RUNTIME) and
            {item['path']: item['target'] for item in mappings} == RUNTIME,
            'capsule requires the exact four runtime mappings')
    folder = Path(repository_root) / component
    parsed, raw, value = json_input(folder / 'source-manifest.json')
    require(parsed == manifest, 'profile changed while reading')
    records = []
    for item in mappings:
        source = diffs.regular(folder, item['path'])
        value = pin(source, 65536)
        require(value['bytes'] > 0, 'empty runtime file')
        records.append({**item, **value, 'installed_mode': 0o755 if item['target'] == 'mount_hook.py' else 0o644})
    return manifest, raw, pin(folder / 'source-manifest.json', MAX_JSON), records


def assembled_contract(value, image, contract, early_archive):
    expected = {'format', 'profile', 'release', 'status', 'original', 'boot_input_manifest',
                'selected_artifacts', 'compression', 'segments', 'vendor_expanded',
                'removed_vendor_members', 'prefix_patch', 'output'}
    require(set(value) == expected, 'assembled initrd receipt fields differ')
    require(value['original'] == contract['original'] and value['prefix_patch'] == contract['patches'][0],
            'initrd original/prefix patch provenance differs')
    compression = value['compression']
    require(isinstance(compression, dict) and set(compression) == {'vendor', 'liblz4'} and
            compression['vendor'] == 'lz4-legacy' and isinstance(compression['liblz4'], str) and
            0 < len(compression['liblz4']) <= 100, 'initrd compression provenance differs')
    initrd.record(value['vendor_expanded'], MAX_FILE)
    removed = value['removed_vendor_members']
    require(isinstance(removed, list) and 0 < len(removed) <= MAX_FILES and
            all(isinstance(name, str) and (name == 'lib/modules' or name.startswith('lib/modules/'))
                for name in removed) and len(set(removed)) == len(removed), 'initrd removed-member inventory differs')
    for name in removed:
        inputs.relative(name)
    segments = value['segments']
    require(isinstance(segments, list) and len(segments) == 3, 'initrd segment inventory differs')
    codec = initrd.LegacyLz4()
    with image.open('rb') as stream:
        for item, name in zip(segments, ('prefix', 'vendor', 'generic')):
            require(isinstance(item, dict) and set(item) == {'name', 'bytes', 'sha256'} and item['name'] == name,
                    'initrd segment order/fields differ')
            declared = initrd.record({key: item[key] for key in ('bytes', 'sha256')}, MAX_FILE)
            data = stream.read(declared['bytes'])
            require(len(data) == declared['bytes'] and initrd.identity(data) == declared, 'initrd segment identity differs')
            if name == 'prefix':
                archive = initrd.cpio(data)
                script = archive.images().get('scripts/dkit-start')
                require(script is not None and stat.S_ISREG(script.mode) and script.fields[4] == 1 and
                        diffs.digest(script.data) == contract['patches'][0]['files'][0]['afterSha256'],
                        'assembled prefix guarded script differs')
            elif name == 'vendor':
                expanded = codec.decode(data)
                require(initrd.identity(expanded) == value['vendor_expanded'], 'expanded vendor identity differs')
                archive = initrd.cpio(expanded)
                normalized, _ = initrd.vendor_view(archive, early_archive)
                require(normalized == expanded, 'assembled vendor module view differs from selected early archive')
            else:
                require(declared == contract['segments'][2]['stored'], 'assembled generic differs from original boot contract')
                expanded = codec.decode(data)
                require(initrd.identity(expanded) == contract['segments'][2]['expanded'], 'expanded generic differs')
                initrd.generic_contract(initrd.cpio(expanded))
        require(not stream.read(1), 'initrd contains undeclared trailing bytes')


def selected_inputs(artifacts, initrd_output, profile, release, boot_contract):
    files = inventory(artifacts)  # Reject links/special/oversized entries before library traversal.
    build, build_raw, build_pin = json_input(artifacts / 'dkit-build.json')
    require(build.get('profile') == profile and build.get('release') == release and
            build.get('phase') == 'built' and build.get('publication') == 'published',
            'kernel receipt is not a matching published full build')
    require(build.get('paths', {}).get('artifacts') == str(artifacts), 'kernel canonical artifact path differs')
    require(build.get('config') == files.get('config', {}).get('sha256'), 'kernel config identity differs')
    require(inputs.tree_digest(artifacts, exclude=('dkit-build.json',)) == build.get('artifacts'),
            'complete kernel artifact tree differs')
    roots = artifacts / 'root/lib/modules'
    require(roots.is_dir() and sorted(path.name for path in roots.iterdir()) == [release],
            'installed module release set differs')
    modules = inventory(roots / release)
    require(any(name.endswith('.ko') for name in modules), 'fresh module tree has no modules')
    for name in ('modules.dep', 'modules.alias', 'modules.builtin', 'modules.builtin.modinfo', 'modules.order'):
        require(name in modules, 'fresh module metadata missing: ' + name)
    require(files.get('Image.gz', {}).get('bytes', 0) > 0 and files.get('Module.symvers', {}).get('bytes', 0) > 0,
            'kernel image or symbol metadata missing')
    early_archive, selected = initrd.artifact_inputs(artifacts, {'profile': profile, 'release': release})
    require(selected['build_receipt'] == identity(build_pin), 'build receipt changed during validation')
    init_files = inventory(initrd_output)
    require(set(init_files) == {'receipt.json', 'initrd.cpio.gz'}, 'completed initrd output layout differs')
    assembled, init_raw, init_pin = json_input(initrd_output / 'receipt.json')
    require(type(assembled.get('format')) is int and assembled['format'] == 1 and
            assembled.get('profile') == profile and assembled.get('release') == release and
            assembled.get('status') == 'assembled_offline', 'initrd receipt is not completed/matching')
    require(assembled.get('selected_artifacts') == selected, 'initrd selected build/early/kernel identities differ')
    require(assembled.get('output') == identity(init_files['initrd.cpio.gz']) and
            init_files['initrd.cpio.gz']['bytes'] > 0, 'assembled initrd identity differs')
    boot_manifest, _ = initrd.checked_contract(boot_contract)
    require(boot_manifest['profile'] == profile and boot_manifest['release'] == release and
            assembled.get('boot_input_manifest') == identity(pin(boot_contract, MAX_JSON)),
            'initrd boot-input contract differs')
    assembled_contract(assembled, initrd_output / 'initrd.cpio.gz', boot_manifest, early_archive)
    return {'build': build, 'build_raw': build_raw, 'build_pin': build_pin, 'files': files,
            'modules': modules, 'initrd': assembled, 'initrd_raw': init_raw, 'initrd_pin': init_pin,
            'initrd_files': init_files, 'selected': selected}


def copy_checked(source, target, expected, mode):
    require(pin(source) == expected, 'copy source identity changed before copy')
    target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    sha, size = hashlib.sha256(), 0
    with Path(source).open('rb') as incoming, target.open('xb') as outgoing:
        for block in iter(lambda: incoming.read(1 << 20), b''):
            size += len(block)
            require(size <= expected['bytes'], 'copy source grew')
            sha.update(block)
            outgoing.write(block)
        outgoing.flush()
        os.fsync(outgoing.fileno())
    require(size == expected['bytes'] and sha.hexdigest() == expected['sha256'], 'copy source bytes changed')
    target.chmod(mode)
    require(identity(pin(target)) == identity(expected), 'copied file identity differs')


def package(profile, artifacts, initrd_output, output, *, repository_root=inputs.REPO, boot_contract=initrd.CONTRACT):
    """Publish a copy-only capsule; never mutate/rebuild source artifacts."""
    repository_root = ancestry(repository_root)
    for value in (artifacts, initrd_output, output):
        require(Path(value).is_absolute() and '..' not in Path(value).parts, 'capsule paths must be absolute without traversal')
    artifacts, initrd_output, output = (ancestry(value) for value in (artifacts, initrd_output, output))
    require(not output.exists() and output.parent.is_dir(), 'capsule output must be new with an existing parent')
    require(output != repository_root and repository_root not in output.parents, 'capsule output must be outside checkout')
    for first, second in ((artifacts, initrd_output), (artifacts, output), (initrd_output, output)):
        require(first != second and first not in second.parents and second not in first.parents, 'capsule paths overlap')
    parent = output.parent.stat()
    require(parent.st_uid == os.geteuid() and not parent.st_mode & 0o077, 'capsule output parent must be owned and private')
    lock = os.open(output.parent / '.dkit-package.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(lock)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077,
                'invalid capsule lock')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('another capsule assembly owns this output parent') from error
        manifest, profile_raw, profile_pin, runtime = runtime_inputs(repository_root, profile)
        release = manifest['build']['release']
        selected = selected_inputs(artifacts, initrd_output, profile, release, boot_contract)
        require(selected['build'].get('early_module_inputs') == manifest.get('early_modules'),
                'current profile early-list inputs differ from compiled build')
        module_root = artifacts / 'root/lib/modules' / release
        jobs = [(artifacts / 'Image.gz', 'boot/Image.gz', selected['files']['Image.gz'], 0o644),
                (initrd_output / 'initrd.cpio.gz', 'boot/initrd.cpio.gz', selected['initrd_files']['initrd.cpio.gz'], 0o644),
                (artifacts / 'dkit-build.json', 'proofs/dkit-build.json', selected['build_pin'], 0o644),
                (initrd_output / 'receipt.json', 'proofs/initrd-receipt.json', selected['initrd_pin'], 0o644),
                (repository_root / 'system/kernel/devices' / profile / 'source-manifest.json',
                 'proofs/current-profile.json', profile_pin, 0o644)]
        jobs.extend((module_root / name, 'root/lib/modules/' + release + '/' + name, value, 0o644)
                    for name, value in selected['modules'].items())
        for value in runtime:
            source = repository_root / 'system/kernel/devices' / profile / value['path']
            jobs.append((source, 'root/usr/lib/dkit-kernel/' + release + '/' + value['target'],
                         {key: value[key] for key in ('bytes', 'sha256', 'mode')}, value['installed_mode']))
        require(len(jobs) <= MAX_FILES and len({name for _, name, _, _ in jobs}) == len(jobs), 'capsule file budget or overlap')
        total = sum(value['bytes'] for _, _, value, _ in jobs)
        require(total <= MAX_TOTAL and shutil.disk_usage(output.parent).free >= total + (32 << 20), 'capsule byte/space budget exceeded')
        with tempfile.TemporaryDirectory(prefix='.capsule-', dir=output.parent) as name:
            stage = Path(name) / 'publish'
            stage.mkdir(mode=0o700)
            for source, relative, value, mode in jobs:
                copy_checked(source, inputs.inside(stage, relative), value, mode)
            for directory in (path for path in stage.rglob('*') if path.is_dir()):
                directory.chmod(0o755)
            # Detect input drift even if it happens after a successful copy.
            require(selected_inputs(artifacts, initrd_output, profile, release, boot_contract) == selected, 'kernel/initrd inputs changed during packaging')
            require(runtime_inputs(repository_root, profile) == (manifest, profile_raw, profile_pin, runtime),
                    'runtime/profile inputs changed during packaging')
            files = inventory(stage)
            receipt = {'format': 1, 'profile': profile, 'release': release, 'status': 'packaged_offline',
                       'compilation': {'performed_this_invocation': False, 'original_generation': selected['build'].get('generation'),
                           'original_build_receipt': identity(selected['build_pin']),
                           'artifact_tree_sha256': selected['build']['artifacts'], 'config_sha256': selected['build']['config'],
                           'early_modules': selected['build']['early_modules'],
                           'provenance_limitation': 'original_build_has_no_raw_compilation_profile_manifest_hash'},
                       'initrd': {'receipt': identity(selected['initrd_pin']), 'output': selected['initrd']['output'],
                                  'selected_artifacts': selected['selected']},
                       'runtime': {'staged_after_compile': True, 'current_profile': identity(profile_pin), 'files': runtime},
                       'files': [{'path': path, **value} for path, value in files.items()],
                       'tree_sha256': inputs.tree_digest(stage), 'inventory_excludes': ['capsule.json'],
                       'installation_performed': False, 'boot_selection_performed': False}
            raw = (json.dumps(receipt, sort_keys=True, indent=1) + '\n').encode()
            require(len(raw) <= MAX_JSON, 'capsule receipt exceeds JSON budget')
            (stage / 'capsule.json').write_bytes(raw)
            (stage / 'capsule.json').chmod(0o644)
            require(not output.exists(), 'capsule output appeared during packaging')
            initrd.publish_new(stage, output)
        return receipt
    finally:
        os.close(lock)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', choices=('vidofnir',))
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--initrd', type=Path, required=True, dest='initrd_output')
    parser.add_argument('--output', type=Path, required=True)
    options = parser.parse_args(argv)
    def interrupted(*_):
        raise KeyboardInterrupt
    previous = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        receipt = package(options.profile, options.artifacts, options.initrd_output, options.output)
        print(json.dumps({'status': receipt['status'], 'output': str(options.output), 'files': len(receipt['files'])}))
        return 0
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit('Capsule assembly interrupted; existing inputs and outputs retained.')
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit('Capsule assembly failed: ' + str(error))
