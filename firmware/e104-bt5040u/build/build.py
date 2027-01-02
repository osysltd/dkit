#!/usr/bin/env python3
"""Build a private PCA10059 candidate; never write maintained firmware or devices."""
import argparse
import datetime
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

import artifact
import inputs
import source

ROOT = Path(__file__).resolve().parents[3]
COMPONENT = Path(__file__).resolve().parents[1]
COMPILATION_RECIPE_REVISION = 1
sys.path.insert(0, str(ROOT / 'build'))
import verify


def licenses(sources, prepared, destination):
    destination.mkdir()
    selected = [('butterfly', sources / 'LICENSE'), ('whad-lib', sources / 'whad-lib/LICENSE'),
                ('nanopb', sources / 'whad-lib/nanopb/LICENSE.txt')]
    for kind, root in prepared.items():
        matches = [p for p in root.iterdir() if p.is_file() and 'license' in p.name.lower()]
        if kind == 'compiler':
            matches += [p for p in (root / 'share/doc').rglob('*') if p.is_file() and 'license' in p.name.lower()]
        verify.require(matches, 'input license record missing: ' + kind)
        selected.extend((kind + '-' + str(i), path) for i, path in enumerate(sorted(set(matches))))
    records = []
    for name, path in selected:
        verify.require(path.is_file() and not path.is_symlink(), 'source license missing: ' + name)
        target = destination / (name + '.txt')
        shutil.copyfile(path, target)
        records.append({'name': name, 'input_path': path.relative_to(sources).as_posix() if sources in path.parents else path.name,
                        'file': target.name, 'bytes': target.stat().st_size, 'sha256': inputs.digest(target)})
    return records


def run(options):
    manifest_path = COMPONENT / 'source-manifest.json'
    manifest = verify.read(manifest_path)
    verify.require(1 <= options.jobs <= 32, 'jobs must be1..32')
    if options.expected_bin_sha256 is not None:
        verify.sha(options.expected_bin_sha256)
    verify.require(manifest['build']['board'] == 'BOARD_PCA10059' and manifest['build']['target'] == 'nrf52840_xxaa',
                   'only the qualified dongle build target is allowed')
    repos = {'butterfly': options.git, 'whad-lib': options.whad_lib, 'whad-lib/nanopb': options.nanopb}
    for repo in repos.values():
        verify.require(repo.is_dir(), 'local pinned Git object database is required')
    with inputs.workspace(options.work) as work:
        identifier = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:8]
        log = work / 'logs' / (identifier + '.log')
        # The common verifier runs before preparation or any compilation.
        inputs.command([sys.executable, ROOT / 'build/verify.py', 'firmware/e104-bt5040u', '--git', options.git], log=log)
        prepared = inputs.prepare(work, manifest, offline=not options.download)
        inputs.command([sys.executable, ROOT / 'build/verify.py', 'firmware/e104-bt5040u', '--git', options.git,
                        '--packages', work / 'downloads'], log=log)
        compiler = prepared['compiler']
        version = inputs.command([compiler / 'bin/arm-none-eabi-gcc', '-dumpfullversion'], log=log, capture=True).decode().strip()
        verify.require(version == '14.3.1', 'compiler version differs')
        output = inputs.private(work / 'outputs', True)
        with tempfile.TemporaryDirectory(prefix='build-', dir=work) as temporary:
            stage = Path(temporary)
            tree = stage / 'source'
            provenance = source.prepare(repos, tree, COMPONENT, manifest)
            if options.prepare_only:
                return {'status': 'prepared-verified', 'archives': manifest['archives'], 'sources': provenance}
            environment = dict(os.environ)
            for name in ('CFLAGS', 'CXXFLAGS', 'CPPFLAGS', 'LDFLAGS', 'MAKEFLAGS', 'GNUMAKEFLAGS', 'CPATH',
                         'C_INCLUDE_PATH', 'CPLUS_INCLUDE_PATH', 'LIBRARY_PATH', 'GCC_EXEC_PREFIX', 'COMPILER_PATH'):
                environment.pop(name, None)
            environment.update(SOURCE_DATE_EPOCH=str(provenance['source_date_epoch']), LC_ALL='C', TZ='UTC')
            flags = '-O3 -g3 -ffile-prefix-map=' + str(tree) + '=. -ffile-prefix-map=' + str(prepared['sdk']) + '=SDK'
            args = ['make', '-j' + str(options.jobs), 'VERBOSE=1', 'PLATFORM=BOARD_PCA10059',
                    'SDK_ROOT=' + str(prepared['sdk']), 'GNU_INSTALL_ROOT=' + str(compiler / 'bin') + '/',
                    'GNU_VERSION=14.3.1', 'GNU_PREFIX=arm-none-eabi', 'OPT=' + flags, 'nrf52840_xxaa']
            state = {'manifest_sha256': inputs.digest(manifest_path), 'source_files': source.inventory(tree),
                     'compiled': False, 'compile_log': log.name, 'command': args, 'source_path': str(tree),
                     'compilation_recipe_revision': COMPILATION_RECIPE_REVISION}
            (stage / 'build.json').write_text(json.dumps(state, indent=2) + '\n')
            compile_log = log
            try:
                if options.resume:
                    verify.require(re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}', options.resume), 'invalid failed-build identifier')
                    failed = inputs.private(work / 'failed' / options.resume)
                    old = verify.read(failed / 'build.json')
                    verify.require(old['compiled'] and old['manifest_sha256'] == state['manifest_sha256'],
                                   'only a completed binary with unchanged input manifest can resume validation')
                    verify.require(old['source_files'] == state['source_files'] == source.inventory(failed / 'source'),
                                   'failed-build source differs from fresh verified export')
                    shutil.rmtree(tree)
                    shutil.copytree(failed / 'source', tree, symlinks=True)
                    state = old
                    args = old['command']
                    verify.require(Path(old['compile_log']).name == old['compile_log'], 'invalid prior compile log')
                    compile_log = work / 'logs' / old['compile_log']
                    verify.require(compile_log.is_file() and not compile_log.is_symlink(), 'prior compile log missing')
                else:
                    inputs.command(args, log=log, cwd=tree, env=environment)
                    state['compiled'] = True
                (stage / 'build.json').write_text(json.dumps(state, indent=2) + '\n')
                result = artifact.collect(tree, stage / 'result', manifest, compiler, log)
                if options.expected_bin_sha256 is not None:
                    verify.require(result['files']['butterfly-candidate.bin']['sha256'] == options.expected_bin_sha256,
                                   'application differs from expected comparison hash')
                result['target_evidence'] = artifact.evidence(compiler, tree, compile_log, stage / 'result', repos, manifest)
                result['licenses'] = licenses(tree, prepared, stage / 'result/licenses')
                verify.require(inputs.digest(manifest_path) == state['manifest_sha256'], 'input manifest changed during build')
                verify.require(state['source_files'] == source.inventory(tree), 'build modified verified source files')
                for kind, root in prepared.items():
                    receipt = verify.read(root.parent / 'receipt.json')
                    verify.require(receipt['files'] == inputs.inventory(root), 'build modified immutable input: ' + kind)
                result.update(status='built-candidate-not-installed', dfu=manifest['build']['dfu'], sources=provenance,
                              archives=manifest['archives'], manifest_sha256=inputs.digest(manifest_path),
                              compiler_version=version, host={'platform': platform.platform(), 'python': sys.version.split()[0]},
                              verification={'full_frame_on_air': False, 'receiver_effect': False, 'device_cleanup': False})
                result['compilation'] = {'performed_this_invocation': not bool(options.resume),
                                         'recipe_revision': state.get('compilation_recipe_revision'),
                                         'original_compile_log': state['compile_log'], 'resumed_from': options.resume}
                result['post_validation'] = {'revision': artifact.POST_VALIDATOR_REVISION,
                                             'validated_at_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                             'fresh_source_match': True, 'manifest_match': True, 'immutable_inputs_checked': True,
                                             'expected_application_sha256': options.expected_bin_sha256}
                result['files'] = {item.relative_to(stage / 'result').as_posix():
                                   {'bytes': item.stat().st_size, 'sha256': inputs.digest(item)}
                                   for item in sorted((stage / 'result').rglob('*')) if item.is_file()}
                result['build_command'] = [str(x).replace(state['source_path'], 'SOURCE').replace(str(compiler), 'COMPILER')
                                           .replace(str(prepared['sdk']), 'SDK') for x in args]
                (stage / 'result/receipt.json').write_text(json.dumps(result, indent=2) + '\n')
                final = output / identifier
                verify.require(not final.exists() and not final.is_symlink(), 'output identifier already exists')
                (stage / 'result').replace(final)
                pointer = stage / 'latest.json'
                pointer.write_text(json.dumps({'directory': identifier, 'receipt_sha256': inputs.digest(final / 'receipt.json')}, indent=2) + '\n')
                verify.require(not (output / 'latest.json').is_symlink(), 'linked latest receipt')
                pointer.replace(output / 'latest.json')
                return {'status': result['status'], 'output': str(final), 'bin': result['files']['butterfly-candidate.bin'],
                        'target_evidence': result['target_evidence'], 'dfu_status': result['dfu']['status']}
            except BaseException:
                # The command helper has already reaped its process group.
                # Keep failed/private objects for diagnosis and validation-only
                # recovery; never publish them or replace the last valid result.
                failed_root = inputs.private(work / 'failed', True)
                failed = failed_root / identifier
                verify.require(not failed.exists(), 'failed build identifier exists')
                stage.replace(failed)
                print('private failed build retained: ' + str(failed), file=sys.stderr)
                raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--git', type=Path, required=True, help='local ButteRFly pinned objects')
    parser.add_argument('--whad-lib', type=Path, required=True, help='local whad-lib pinned objects')
    parser.add_argument('--nanopb', type=Path, required=True, help='local nanopb pinned objects')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--offline', action='store_true', help='verify local inputs only (default)')
    mode.add_argument('--download', action='store_true', help='acquire only missing/mismatched pinned archives')
    parser.add_argument('--prepare-only', action='store_true', help='verify/prepare inputs and sources without compiling')
    parser.add_argument('--resume', help='validate a retained completed build without recompiling; input manifest/source must match')
    parser.add_argument('--expected-bin-sha256', help='require this exact application hash before publishing a comparison build')
    parser.add_argument('--jobs', type=int, default=min(8, os.cpu_count() or 1))
    options = parser.parse_args(argv)
    print(json.dumps(run(options), indent=2))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        sys.exit('firmware build failed: ' + str(error))
