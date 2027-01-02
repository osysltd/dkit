#!/usr/bin/env python3
"""Generate matching DFU files from a verified candidate, without compilation or devices."""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import firmware_inputs as firmware
import dfu
import inputs

ROOT = Path(__file__).resolve().parents[3]
OWNER = Path(__file__).resolve().parents[1]
PACKAGING_RECIPE_REVISION = 2


def acquire_tool(work, record, *, offline, imported=None):
    cache = inputs.private(work / 'downloads', True)
    item = record['input']
    if imported is not None:
        imported = inputs.ancestry(imported)
        inputs.verify.check_file(imported.parent, imported.name, item)
        target = cache / item['path']
        inputs.require(not target.is_symlink(), 'linked DFU tool cache')
        reusable = False
        if target.exists():
            try:
                inputs.verify.check_file(cache, item['path'], item)
                reusable = True
            except ValueError:
                pass
        if not reusable:
            with tempfile.TemporaryDirectory(prefix='tool-import-', dir=cache) as temporary:
                candidate = Path(temporary) / item['path']
                shutil.copyfile(imported, candidate)
                inputs.verify.check_file(candidate.parent, candidate.name, item)
                candidate.replace(target)
    # Caller qualified the single official release URL/bytes before opt-in.
    inputs.packages.acquire(cache, item, offline=offline, follow_redirects=True)
    inputs.verify.check_file(cache, item['path'], item)
    tool = cache / item['path']
    inputs.require(tool.stat().st_nlink == 1, 'shared DFU tool file')
    tool.chmod(0o700)
    return tool


def network_prefix():
    # No fallback to a network-enabled tool invocation. Non-root users require
    # an available unprivileged user/network namespace facility.
    return ['unshare', '--net', '--'] if os.geteuid() == 0 else ['unshare', '--user', '--map-root-user', '--net', '--']


def application(work, identifier, manifest):
    inputs.require(re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}', identifier), 'invalid application output identifier')
    folder = inputs.private(work / 'outputs' / identifier)
    receipt_path = inputs.verify.regular(folder, 'receipt.json')
    receipt = inputs.verify.read(receipt_path)
    coupling = firmware.compiled_input(receipt, manifest)
    for name in ('butterfly-candidate.bin', 'butterfly-candidate.hex'):
        inputs.verify.check_file(folder, name, receipt['files'][name])
    binary = (folder / 'butterfly-candidate.bin').read_bytes()
    firmware.vector(binary, manifest['build'])
    inputs.require(manifest['build']['identity']['url'].encode() in binary, 'application identity bytes are absent')
    inputs.require(firmware.hex_application(folder / 'butterfly-candidate.hex', 0x1000, len(binary)) == binary,
                   'verified HEX differs from compiled application bytes')
    return folder, receipt, coupling, binary


def run(options):
    manifest_path = OWNER / 'source-manifest.json'
    manifest = inputs.verify.read(manifest_path)
    manifest_sha256 = inputs.digest(manifest_path)
    record = dfu.tool_record(manifest, OWNER)
    policy = firmware.policy(manifest)
    firmware.build_identity(manifest)
    with inputs.workspace(options.work) as work:
        identifier = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:8]
        log = work / 'logs' / ('package-' + identifier + '.log')
        # Source/patch/archive records use the common verifier. The owning
        # checker separately qualifies the fixed standalone input and license.
        inputs.command([sys.executable, ROOT / 'build/verify.py', 'firmware/e104-bt5040u', '--git', options.git], log=log)
        folder, compiled, coupling, binary = application(work, options.application, manifest)
        tool = acquire_tool(work, record, offline=not options.download, imported=options.import_tool)
        output = inputs.private(work / 'packages', True)
        with tempfile.TemporaryDirectory(prefix='package-', dir=work) as temporary:
            stage = Path(temporary)
            for name in ('tmp', 'result'):
                (stage / name).mkdir(mode=0o700)
            result = stage / 'result'
            try:
                for name in ('butterfly-candidate.bin', 'butterfly-candidate.hex'):
                    shutil.copyfile(folder / name, result / name)
                shutil.copyfile(folder / 'receipt.json', result / 'application-receipt.json')
                shutil.copyfile(OWNER / record['license']['path'], result / 'LICENSE.nrfutil.txt')
                environment = dict(os.environ)
                for name in ('PYTHONPATH', 'PYTHONHOME', 'LD_PRELOAD', 'LD_LIBRARY_PATH'):
                    environment.pop(name, None)
                environment.update(TMPDIR=str(stage / 'tmp'), LC_ALL='C', TZ='UTC')
                prefix = network_prefix()
                inputs.verify.check_file(tool.parent, tool.name, record['input'])
                version = inputs.command([*prefix, tool, 'version'], log=log, cwd=stage, env=environment, capture=True).decode().strip()
                inputs.require(re.search(r'\b6\.1\.7\b', version), 'standalone packager version differs')
                archive = result / 'butterfly-matching.zip'
                command = [*prefix, tool, 'pkg', 'generate', '--hw-version', '52', '--sd-req', '0x00', '--debug-mode',
                           '--application', result / 'butterfly-candidate.hex', archive]
                inputs.verify.check_file(tool.parent, tool.name, record['input'])
                inputs.command(command, log=log, cwd=stage, env=environment)
                dat, metadata, members = firmware.verify_package(archive, binary)
                stock = firmware.metadata((OWNER / 'butterfly-1.1.6-dkit.dat').read_bytes(),
                                     (OWNER / 'butterfly-1.1.6-dkit.bin').read_bytes())
                changing = {'application_bytes', 'application_sha256', 'dat_bytes', 'dat_sha256'}
                inputs.require({k: v for k, v in stock.items() if k not in changing} ==
                               {k: v for k, v in metadata.items() if k not in changing}, 'delivered metadata contract changed')
                (result / 'butterfly-candidate.dat').write_bytes(dat)
                inputs.require(inputs.digest(manifest_path) == manifest_sha256, 'manifest changed during packaging')
                # The selected file-generation command uses its private cwd,
                # temp and explicit outputs while inheriting HOME unchanged.
                # Recheck original inputs and the tool before publication.
                for name in ('butterfly-candidate.bin', 'butterfly-candidate.hex'):
                    inputs.verify.check_file(folder, name, compiled['files'][name])
                inputs.verify.check_file(tool.parent, tool.name, record['input'])
                receipt = {'schema': 1, 'status': 'packaged-candidate-not-installed', 'application_output': options.application,
                           'packaging_recipe_revision': PACKAGING_RECIPE_REVISION,
                           'environment_policy': {'home': 'inherited-unchanged', 'cwd': 'private-stage',
                                                  'tmpdir': 'private-stage/tmp', 'outputs': 'explicit-private-stage/result'},
                           'application_receipt_sha256': inputs.digest(folder / 'receipt.json'),
                           'compilation_compatibility': coupling, 'original_compilation': compiled['compilation'],
                           'current_manifest_sha256': inputs.digest(manifest_path), 'application_identity': manifest['build']['identity'],
                           'tool': record, 'tool_version_output': version, 'policy': policy, 'metadata': metadata,
                           'members': members, 'network_isolation': 'dedicated child network namespace; no enabled fallback',
                           'zip_reproducibility': 'member bytes verified; container timestamps can differ',
                           'command': [str(x).replace(str(tool), 'NRFUTIL').replace(str(stage), 'STAGE') for x in command],
                           'verification': {'device_write': False, 'bootloader_acceptance': False, 'radio_qualification': False},
                           'files': {p.name: {'bytes': p.stat().st_size, 'sha256': inputs.digest(p)} for p in sorted(result.iterdir())}}
                (result / 'package-receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
                final = output / identifier
                inputs.require(not final.exists() and not final.is_symlink(), 'package output identifier exists')
                result.replace(final)
                pointer = stage / 'latest.json'
                pointer.write_text(json.dumps({'directory': identifier, 'receipt_sha256': inputs.digest(final / 'package-receipt.json')}, indent=2) + '\n')
                inputs.require(not (output / 'latest.json').is_symlink(), 'linked package pointer')
                pointer.replace(output / 'latest.json')
                return {'status': receipt['status'], 'output': str(final), 'application': members['butterfly-candidate.bin'],
                        'dat': members['butterfly-candidate.dat'], 'firmware_recompiled': False}
            except BaseException:
                failed_root = inputs.private(work / 'failed-packages', True)
                stage.replace(failed_root / identifier)
                print('private failed package retained: ' + str(failed_root / identifier), file=sys.stderr)
                raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--git', type=Path, required=True, help='local pinned ButteRFly object database')
    parser.add_argument('--application', required=True, help='verified directory name under work/outputs')
    parser.add_argument('--import-tool', type=Path, help='import only the exact pinned standalone bytes into its canonical cache')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--offline', action='store_true', help='use checked cache only (default)')
    mode.add_argument('--download', action='store_true', help='acquire only the pinned standalone asset if cache differs/missing')
    options = parser.parse_args(argv)
    print(json.dumps(run(options), indent=2))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        sys.exit('firmware packaging failed: ' + str(error))
