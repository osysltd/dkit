#!/usr/bin/env python3
"""Build a declared kernel profile on the host into a private workspace only."""
import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import inputs
from inputs import diffs, packages, require, verify


def config_values(text):
    values = {}
    for line in text.splitlines():
        match = re.fullmatch(r'(CONFIG_[A-Za-z0-9_]+)=(.+)', line)
        absent = re.fullmatch(r'# (CONFIG_[A-Za-z0-9_]+) is not set', line)
        if match:
            require(match[1] not in values, f'duplicate config symbol: {match[1]}')
            values[match[1]] = match[2]
        elif absent:
            require(absent[1] not in values, f'duplicate config symbol: {absent[1]}')
            values[absent[1]] = 'n'
        else:
            require(not line or line.startswith('#'), f'invalid config line: {line[:80]}')
    return values


def merged_config(original, fragment):
    before, changes = config_values(original), config_values(fragment)
    require(changes, 'empty kernel config fragment')
    lines = []
    for line in original.splitlines():
        match = re.match(r'(?:# )?(CONFIG_[A-Za-z0-9_]+)(?:=| is not set)', line)
        if not match or match[1] not in changes:
            lines.append(line)
    for key, value in changes.items():
        lines.append('# %s is not set' % key if value == 'n' else key + '=' + value)
    return '\n'.join(lines) + '\n', before, changes


def build(profile, work, jobs, offline, prepare_only, *, repository_root=inputs.REPO):
    require(type(jobs) is int and 1 <= jobs <= 64, 'jobs must be from 1 through 64')
    component, manifest = inputs.checked_profile(repository_root, profile)
    contract = manifest['build']
    for tool in ('git', 'dpkg-deb', 'make', 'python3', *(() if prepare_only else ('modinfo',))):
        require(shutil.which(tool), f'missing host tool: {tool}')
    if not prepare_only and 'early_modules' in manifest:
        require(shutil.which('depmod'), 'missing host tool: depmod')
    with inputs.workspace(work, repository_root, prepare_only) as work:
        generation = profile + '-' + secrets.token_hex(8)
        staging = inputs.private(work / '.staging' / generation, True)
        logs = inputs.private(work / 'logs' / generation, True)
        receipt = {'profile': profile, 'release': contract['release'], 'phase': 'preparing', 'generation': generation}
        def save():
            (logs / 'receipt.json').write_text(json.dumps(receipt, indent=1) + '\n')
        def command(args, name, **more):
            return inputs.command(args, log=logs / (name + '.log'), **more)
        try:
            downloads = inputs.private(work / 'downloads', True)
            sources = inputs.private(work / 'sources', True)
            toolchain = repository_root / contract['toolchain_component']
            tc = verify.read(diffs.regular(toolchain, verify.MANIFEST))
            verify.check_kernel(toolchain, tc, None)
            require(all(manifest['source'][key] == tc['source'][key] for key in ('repository', 'commit', 'tree')),
                    'kernel profile/toolchain source differs')
            named = {item['path']: item for item in tc['packages']}
            for name in (contract['compiler_archive'], contract['config_archive']):
                require(name in named, f'undeclared kernel input: {name}')
                packages.acquire(downloads, named[name], offline=offline)
            verify.check_kernel(toolchain, tc, downloads)
            source_repo = inputs.repository(sources / 'kernel.git', manifest['source'], offline, logs / 'source-input.log')
            args = argparse.Namespace(git=source_repo, before=None, after=None, packages=None, export=None)
            verify.verify(repository_root, component, args)
            submodule_caches = {}
            submodules = verify.kernel_submodules(source_repo, manifest['source'])
            for item in submodules:
                cache = inputs.private(sources / 'submodules', True) / (diffs.digest(item['path'].encode()) + '.git')
                child = {key: item[key] for key in ('repository', 'commit', 'tree')}
                submodule_caches[item['path']] = inputs.repository(cache, child, offline, logs / 'submodule-input.log')
                require(not verify.kernel_submodules(submodule_caches[item['path']], child), 'nested source submodule')
            receipt['submodules'] = submodules
            external_inputs = []
            if not prepare_only:
                for external in contract['external_modules']:
                    ref = external['component']
                    meta = verify.read(diffs.regular(repository_root, ref + '/' + verify.MANIFEST))
                    require(isinstance(meta['source'], dict), 'external source must be independently pinned')
                    cache = inputs.repository(sources / (Path(ref).name + '.git'), meta['source'], offline, logs / 'external-input.log')
                    external_args = argparse.Namespace(git=cache, before=None, after=None, packages=None, export=None)
                    verify.verify(repository_root, ref, external_args)
                    external_inputs.append((external, meta, cache))
            source, compiler, headers = (staging / name for name in ('source', 'compiler', 'headers'))
            inputs.export_source(source_repo, manifest['source'], source, logs / 'export.log', submodules=submodule_caches)
            own = verify.series(repository_root / component, manifest)
            for ref, dependency, _ in verify.patch_dependencies(repository_root, component, manifest, own):
                inputs.apply_series(source, repository_root / ref, dependency, prefix=dependency['subdir'])
            args.git, args.before = None, source
            verify.verify(repository_root, component, args)
            inputs.apply_series(source, repository_root / component, manifest)
            args.before, args.after = None, source
            verify.verify(repository_root, component, args)
            checked_early_lists = inputs.early_lists(source, manifest)
            if checked_early_lists:
                receipt['early_module_inputs'] = manifest['early_modules']
            inputs.unpack_deb(downloads / contract['compiler_archive'], compiler, logs / 'compiler-unpack.log')
            inputs.unpack_deb(downloads / contract['config_archive'], headers, logs / 'headers-unpack.log', contract['config_path'])
            configuration = inputs.inside(headers, contract['config_path'])
            require(diffs.digest(configuration.read_bytes()) == contract['config_sha256'], 'baseline config SHA-256 differs')
            fragment = diffs.regular(repository_root / component, contract['config_fragment']).read_text()
            text, baseline, changes = merged_config(configuration.read_text(), fragment)
            obj, artifacts = staging / 'kernel', staging / 'artifacts'
            obj.mkdir(mode=0o700)
            artifacts.mkdir(mode=0o700)
            (obj / '.config').write_text(text)
            binary = inputs.inside(compiler, contract['compiler_bin']).resolve()
            require(binary.is_dir(), 'compiler bin directory missing')
            controlled = {'MAKEFLAGS', 'MFLAGS', 'GNUMAKEFLAGS', 'KBUILD_EXTMOD', 'KBUILD_OUTPUT', 'KBUILD_SRC', 'KERNELRELEASE',
                          'KCONFIG_ALLCONFIG', 'KCONFIG_CONFIG', 'CC', 'LD', 'AR', 'NM', 'STRIP', 'OBJCOPY', 'OBJDUMP',
                          'HOSTCC', 'HOSTCXX', 'HOSTLD', 'INSTALL_MOD_PATH'}
            temporary = inputs.private(staging / 'tmp', True)
            env = dict({key: value for key, value in os.environ.items() if key not in controlled},
                       PATH=str(binary) + os.pathsep + os.environ.get('PATH', ''), TMPDIR=str(temporary),
                       LC_ALL='C', TZ='UTC', KCONFIG_NOTIMESTAMP='1', KCONFIG_CONFIG=str(obj / '.config'),
                       KBUILD_BUILD_USER='dkit', KBUILD_BUILD_HOST='builder', KBUILD_BUILD_VERSION='1')
            epoch = command(['git', '--no-replace-objects', '--no-lazy-fetch', '-C', source_repo,
                             'show', '-s', '--format=%ct', manifest['source']['commit']], 'epoch', capture=True)
            require(epoch.isdecimal(), 'invalid source timestamp')
            env['SOURCE_DATE_EPOCH'] = epoch
            env['KBUILD_BUILD_TIMESTAMP'] = command(['date', '-u', '-d', '@' + epoch, '+%a %b %d %T UTC %Y'], 'timestamp', env=env, capture=True)
            version_lines = command([binary / 'clang', '--version'], 'compiler-version', env=env, capture=True).splitlines()
            require(version_lines, 'compiler returned no identity')
            version = version_lines[0]
            require(baseline.get('CONFIG_CC_VERSION_TEXT') == json.dumps(version), 'compiler identity differs from baseline config')
            variables = [key + '=' + value for key, value in contract['make_variables'].items()]
            base_make = ['make', '-C', source, 'O=' + str(obj), *variables]
            command([*base_make, 'olddefconfig', 'prepare', 'scripts', '-j' + str(jobs)], 'configure', env=env)
            normalized = config_values((obj / '.config').read_text())
            require(all(normalized.get(key, 'n') == value for key, value in changes.items()), 'normalized config does not satisfy fragment')
            for key in ('CONFIG_CFI_CLANG', 'CONFIG_MODVERSIONS', 'CONFIG_LTO_CLANG', 'CONFIG_LTO_CLANG_THIN'):
                require(normalized.get(key) == baseline.get(key), f'baseline build security/ABI option changed: {key}')
            releases = command([*base_make, '-s', 'kernelrelease'], 'release', env=env, capture=True).splitlines()
            require(releases, 'kernelrelease returned no value')
            release = releases[-1]
            require(release == contract['release'], 'kernel release differs')
            receipt.update(compiler=version, source=inputs.tree_digest(source), compiler_tree=inputs.tree_digest(compiler),
                           headers_tree=inputs.tree_digest(headers), config=diffs.digest((obj / '.config').read_bytes()))
            if not prepare_only:
                command([*base_make, '-j' + str(jobs), 'Image.gz', 'modules'], 'kernel-build', env=env)
                image = obj / 'arch/arm64/boot/Image.gz'
                require(image.is_file() and image.stat().st_size > 0, 'kernel Image.gz missing')
                require((obj / 'Module.symvers').is_file() and (obj / 'Module.symvers').stat().st_size > 0, 'full Module.symvers missing')
                builtin = (obj / 'modules.builtin').read_text().splitlines()
                builtin_names = {Path(name).stem for name in builtin}
                require(set(contract['builtin_modules']) <= builtin_names, 'required builtin modules missing')
                module_files = list(obj.rglob('*.ko'))
                require(not {path.stem for path in module_files}.intersection(contract['builtin_modules']), 'builtin driver also emitted as module')
                require(set(contract['required_modules']) <= {path.stem for path in module_files}, 'required native modules missing')
                install = artifacts / 'root'
                install.mkdir(mode=0o700)
                install_arg = 'INSTALL_MOD_PATH=' + str(install)
                command([*base_make, install_arg, 'INSTALL_MOD_STRIP=1', 'modules_install'], 'native-install', env=env)
                for external, meta, cache in external_inputs:
                    ref = external['component']
                    ext = staging / ('external-' + external['module'])
                    inputs.export_source(cache, meta['source'], ext, logs / 'external-export.log')
                    inputs.apply_series(ext, repository_root / ref, meta)
                    args = argparse.Namespace(git=None, before=None, after=ext, packages=None, export=None)
                    verify.verify(repository_root, ref, args)
                    ext_make = [*base_make, 'M=' + str(ext), *[key + '=' + value for key, value in external['make_variables'].items()]]
                    command([*ext_make, '-j' + str(jobs), 'modules'], 'external-build', env=env)
                    require((ext / (external['module'] + '.ko')).is_file(), 'external module missing')
                    command([*ext_make, install_arg, 'INSTALL_MOD_STRIP=1', 'modules_install'], 'external-install', env=env)
                    module_files += list(ext.rglob('*.ko'))
                installed = install / 'lib/modules' / release
                require(installed.is_dir(), 'private module installation missing')
                for module in [*module_files, *installed.rglob('*.ko')]:
                    vermagic = command(['modinfo', '-F', 'vermagic', module], 'module-metadata', env=env, capture=True)
                    require(vermagic.split() and vermagic.split()[0] == release, 'module vermagic differs')
                    if normalized.get('CONFIG_CFI_CLANG') == 'y':
                        symbols = command([binary / 'llvm-nm', '--defined-only', module], 'module-cfi', env=env, capture=True)
                        require(any(line.split()[-1:] == ['__cfi_check'] for line in symbols.splitlines()), 'module CFI entry missing')
                expected_modules = set(contract['required_modules']) | {item['module'] for item in contract['external_modules']}
                require(expected_modules <= {p.stem for p in installed.rglob('*.ko')}, 'private installed modules missing')
                require(not {p.stem for p in installed.rglob('*.ko')}.intersection(contract['builtin_modules']), 'builtin driver installed as module')
                for name, expected in (('build', obj), ('source', source)):
                    link = installed / name
                    if link.is_symlink():
                        require(link.resolve() == expected.resolve(), 'unexpected installed module link')
                        link.unlink()
                shutil.copyfile(image, artifacts / 'Image.gz')
                shutil.copyfile(obj / '.config', artifacts / 'config')
                shutil.copyfile(obj / 'Module.symvers', artifacts / 'Module.symvers')
                runtime = []
                for item in manifest.get('runtime_files', []):
                    data = diffs.regular(repository_root, component + '/' + item['path']).read_bytes()
                    target = inputs.inside(artifacts / 'runtime', item['target'])
                    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    target.write_bytes(data)
                    runtime.append({**item, 'bytes': len(data), 'sha256': diffs.digest(data)})
                (artifacts / 'runtime-files.json').write_text(json.dumps({'files': runtime}, indent=1) + '\n')
                if checked_early_lists:
                    import early
                    def early_command(args, name, **more):
                        return command(args, 'early-' + name, env=env, **more)
                    early_output = artifacts / 'early'
                    early_receipt = early.stage(installed, release, checked_early_lists, early_output, command=early_command)
                    identities = {}
                    for kind, name in (('receipt', 'receipt.json'), ('archive', 'early.cpio')):
                        path = diffs.regular(early_output, name)
                        size = path.stat().st_size
                        require(size > 0, f'empty early module {kind}')
                        if kind == 'receipt':
                            require(verify.read(path) == early_receipt, 'early module receipt differs from producer result')
                        digest = hashlib.sha256()
                        with path.open('rb') as stream:
                            for block in iter(lambda: stream.read(1 << 20), b''):
                                digest.update(block)
                        identities[kind] = {'path': 'early/' + name, 'bytes': size, 'sha256': digest.hexdigest()}
                    receipt['early_modules'] = identities
                receipt['artifacts'] = inputs.tree_digest(artifacts)
            receipt['phase'] = 'prepared' if prepare_only else 'built'
            receipt['publication'] = 'staged'
            save()
            (obj / 'dkit-build.json').write_text(json.dumps(receipt, indent=1) + '\n')
            if not prepare_only:
                (artifacts / 'dkit-build.json').write_text(json.dumps(receipt, indent=1) + '\n')
            prepared = work / 'prepared' / profile
            outputs = work / 'outputs' / profile
            entries = [(source, prepared / 'source'), (compiler, prepared / 'compiler'), (headers, prepared / 'headers'),
                       (obj, outputs / 'kernel')]
            if not prepare_only:
                entries.append((artifacts, outputs / 'artifacts'))
            def finalized():
                canonical_source, canonical_obj = prepared / 'source', outputs / 'kernel'
                canonical_compiler = prepared / 'compiler'
                canonical_bin = inputs.inside(canonical_compiler, contract['compiler_bin']).resolve()
                require((canonical_obj / 'source').is_symlink() and
                        (canonical_obj / 'source').resolve() == source, 'unexpected generated Kbuild source link')
                require((canonical_obj / 'Makefile').is_file() and not (canonical_obj / 'Makefile').is_symlink(),
                        'generated Kbuild Makefile missing')
                debugger = canonical_obj / 'vmlinux-gdb.py'
                if debugger.is_symlink():
                    require(debugger.resolve() == source / 'scripts/gdb/vmlinux-gdb.py', 'unexpected generated GDB link')
                    debugger.unlink()
                    debugger.symlink_to(canonical_source / 'scripts/gdb/vmlinux-gdb.py')
                elif debugger.exists():
                    raise ValueError('unexpected generated GDB entry')
                canonical_env = dict(env, PATH=str(canonical_bin) + os.pathsep + os.environ.get('PATH', ''),
                                     KCONFIG_CONFIG=str(canonical_obj / '.config'))
                command(['make', '-C', canonical_source, 'O=' + str(canonical_obj), *variables, 'outputmakefile'],
                        'publication-outputmakefile', env=canonical_env)
                require((canonical_obj / 'source').is_symlink() and
                        (canonical_obj / 'source').resolve() == canonical_source, 'canonical Kbuild source link differs')
                for path in canonical_obj.rglob('*'):
                    if path.is_symlink():
                        target = path.resolve()
                        require(target != staging and staging not in target.parents, 'generated link retains staging path')
                canonical_release = command(['make', '-C', canonical_obj, *variables, '-s', 'kernelrelease'],
                                            'publication-release', env=canonical_env, capture=True).splitlines()
                require(canonical_release and canonical_release[-1] == release, 'published kernel release differs')
                require(diffs.digest((canonical_obj / '.config').read_bytes()) == receipt['config'],
                        'publication changed normalized config')
                canonical_version = command([canonical_bin / 'clang', '--version'], 'publication-compiler',
                                            env=canonical_env, capture=True).splitlines()
                require(canonical_version and canonical_version[0] == version, 'published compiler identity differs')
                receipt['paths'] = {'source': str(canonical_source), 'compiler': str(canonical_compiler),
                                    'headers': str(prepared / 'headers'), 'kernel': str(canonical_obj)}
                if not prepare_only:
                    receipt['paths']['artifacts'] = str(outputs / 'artifacts')
                receipt['publication'] = 'published'
                save()
                (outputs / 'kernel/dkit-build.json').write_text(json.dumps(receipt, indent=1) + '\n')
                if not prepare_only:
                    (outputs / 'artifacts/dkit-build.json').write_text(json.dumps(receipt, indent=1) + '\n')
            inputs.publish(work, generation, entries, finalized)
            print('%s: %s; private outputs: %s; logs: %s' % (profile, receipt['phase'], outputs, logs))
            return receipt
        except BaseException as error:
            receipt.update(phase='interrupted' if isinstance(error, (KeyboardInterrupt, SystemExit)) else 'failed', error=type(error).__name__)
            receipt['publication'] = 'not_published'
            save()
            raise


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile')
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=min(os.cpu_count() or 1, 12))
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--prepare-only', action='store_true')
    options = parser.parse_args(args)
    require(1 <= options.jobs <= 64, 'jobs must be from 1 through 64')
    def interrupted(*_):
        raise KeyboardInterrupt
    previous = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        return build(options.profile, options.work, options.jobs, options.offline, options.prepare_only)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('Kernel build interrupted; previous outputs retained; inspect the private log receipt.', file=sys.stderr)
        sys.exit(130)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        sys.exit('Kernel build failed: ' + str(error))
