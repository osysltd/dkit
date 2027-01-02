"""Offline firmware recipe boundaries; no dongle, compiler download or flash."""
import importlib.util
import ast
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OWNER = ROOT / 'firmware/e104-bt5040u'
sys.dont_write_bytecode = True
sys.path.insert(0, str(OWNER / 'build'))
sys.path.insert(0, str(OWNER))
import firmware_inputs as firmware
import artifact
import inputs
import source

spec = importlib.util.spec_from_file_location('e104_recipe', OWNER / 'build/build.py')
recipe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recipe)


class FirmwareBuild(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.work = Path(area.name)
        self.manifest = inputs.verify.read(OWNER / 'source-manifest.json')

    def sdk(self):
        downloads = self.work / 'downloads'
        downloads.mkdir()
        path = downloads / 'nRF5_SDK_17.1.0_ddde560.zip'
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('sdk/file.txt', 'verified input')
        record = dict(self.manifest['archives'][0], bytes=path.stat().st_size, sha256=inputs.digest(path))
        return {'archives': [record]}, path

    def test_existing_six_and_exact_new_series(self):
        entries = self.manifest['patches']
        self.assertEqual(len(entries), 14)
        self.assertEqual([x['sha256'] for x in entries[:6]], [
            '88bcb355bc74db3a4d25388914fd27e4a85bcb5ebe5164fc94952398e9c8ca06',
            '0560e35dc3ed45289159cc79615232f581ab7dc591905c816aa30af9e2e12eca',
            'dfafb8c03e53c82fefc3ae517bd57b08ff89645f2e46607a795646e6f1c431ca',
            '2ea352e66a6e7eace0bb8ff8fe19caac68890ecd7e9e17137d251dd467088122',
            '0292c1ed6a725e6fd26af53e67056210e8959052217b45dcd8cfcd7e1fe1e115',
            '7543b10ac8909c9727c230e2d2c263e6530b494cbdf81d254cca8aa7934ccab2'])
        self.assertEqual(len(inputs.verify.series(OWNER, self.manifest)), 14)
        records = self.manifest['build']['submoduleSources']
        self.assertEqual(records[0]['commit'], self.manifest['submodules']['whad-lib'])
        self.assertEqual(records[1]['commit'], records[0]['submodules']['nanopb'])
        self.assertIn('#dkit-', firmware.build_identity(self.manifest)['url'])

    def test_identity_fails_if_inputs_change_without_metadata_patch(self):
        self.manifest['archives'][0]['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'build identity differs'):
            firmware.build_identity(self.manifest)

    def test_runtime_accepts_exact_declared_build_identity_without_import(self):
        tree = ast.parse((ROOT / 'tools/lib/bluetooth/advertisement_backend.py').read_text())
        values = [node.value for node in tree.body if isinstance(node, ast.Assign) and
                  any(isinstance(target, ast.Name) and target.id == 'DKIT_FIRMWARE_URL' for target in node.targets)]
        self.assertEqual(len(values), 1)
        self.assertIsInstance(values[0], ast.Constant)
        self.assertEqual(values[0].value, self.manifest['build']['identity']['url'])

    def test_offline_missing_does_not_fetch(self):
        with patch.object(inputs.packages.subprocess, 'run', side_effect=AssertionError('network/command forbidden')) as run:
            with self.assertRaisesRegex(ValueError, 'offline input missing'):
                inputs.prepare(self.work, self.manifest, offline=True)
        run.assert_not_called()

    def test_verified_input_reuse_and_tamper_refusal(self):
        manifest, archive = self.sdk()
        first = inputs.prepare(self.work, manifest)
        with patch.object(inputs, 'extract', side_effect=AssertionError('must reuse verified complete cache')):
            self.assertEqual(inputs.prepare(self.work, manifest), first)
        original = (first['sdk'] / 'file.txt').read_bytes()
        archive.write_bytes(b'wrong replacement')
        with self.assertRaisesRegex(ValueError, 'offline input differs'):
            inputs.prepare(self.work, manifest)
        self.assertEqual((first['sdk'] / 'file.txt').read_bytes(), original)

    def test_modified_prepared_tree_is_not_reused(self):
        manifest, _ = self.sdk()
        first = inputs.prepare(self.work, manifest)
        (first['sdk'] / 'file.txt').write_text('tamper')
        with self.assertRaisesRegex(ValueError, 'prepared input differs'):
            inputs.prepare(self.work, manifest)

    def test_failed_extraction_preserves_completed_cache(self):
        manifest, _ = self.sdk()
        first = inputs.prepare(self.work, manifest)
        other = dict(manifest['archives'][0], version='17.1.1',
                     path='nRF5_SDK_17.1.1_ddde560.zip',
                     url=manifest['archives'][0]['url'].replace('17.1.0', '17.1.1'))
        candidate = self.work / 'downloads' / other['path']
        with zipfile.ZipFile(candidate, 'w') as archive:
            archive.writestr('sdk/file.txt', 'new approved input')
        other.update(bytes=candidate.stat().st_size, sha256=inputs.digest(candidate))
        with patch.object(inputs, 'extract', side_effect=OSError('interrupted preparation')):
            with self.assertRaisesRegex(OSError, 'interrupted'):
                inputs.prepare(self.work, {'archives': [other]})
        self.assertTrue((first['sdk'] / 'file.txt').is_file())
        self.assertFalse(any((self.work / 'prepared').glob('prepare-*')))

    def test_archive_traversal_and_hardlink_escape_refused(self):
        bad_zip = self.work / 'bad.zip'
        with zipfile.ZipFile(bad_zip, 'w') as archive:
            archive.writestr('../outside', 'bad')
        with self.assertRaisesRegex(ValueError, 'unsafe archive path'):
            inputs.extract(bad_zip, self.work / 'zip-out')
        bad_tar = self.work / 'bad.tar'
        with tarfile.open(bad_tar, 'w') as archive:
            item = tarfile.TarInfo('root/link')
            item.type, item.linkname = tarfile.LNKTYPE, '../outside'
            archive.addfile(item)
        with self.assertRaisesRegex(ValueError, 'unsafe archive path'):
            inputs.extract(bad_tar, self.work / 'tar-out')
        self.assertFalse((self.work / 'outside').exists())

    def test_valid_tar_hardlink_copied_with_independent_backing(self):
        path = self.work / 'input.tar'
        with tarfile.open(path, 'w') as archive:
            item = tarfile.TarInfo('root/tool')
            item.size, item.mode = 4, 0o755
            archive.addfile(item, io.BytesIO(b'tool'))
            item = tarfile.TarInfo('root/alias')
            item.type, item.linkname = tarfile.LNKTYPE, 'root/tool'
            archive.addfile(item)
        result = inputs.extract(path, self.work / 'out')
        self.assertEqual((result / 'root/alias').read_bytes(), b'tool')
        self.assertEqual((result / 'root/alias').stat().st_nlink, 1)
        self.assertTrue((result / 'root/alias').stat().st_mode & 0o111)

    def test_exact_context_and_file_digest_before_write(self):
        component, tree = self.work / 'component', self.work / 'tree'
        (component / 'patches').mkdir(parents=True)
        tree.mkdir()
        before, after = b'one\ntwo\n', b'one\nthree\n'
        data = b'--- a/file.c\n+++ b/file.c\n@@ -1,2 +1,2 @@\n one\n-two\n+three\n'
        (component / 'patches/fix.patch').write_bytes(data)
        step = {'path': 'patches/fix.patch', 'bytes': len(data), 'sha256': source.diffs.digest(data), 'files': [
            {'path': 'file.c', 'beforeSha256': source.diffs.digest(before), 'afterSha256': source.diffs.digest(after)}]}
        (tree / 'file.c').write_bytes(b'wrong\ntwo\n')
        with self.assertRaises(ValueError):
            source.apply(tree, component, {'patches': [step]})
        self.assertEqual((tree / 'file.c').read_bytes(), b'wrong\ntwo\n')
        (tree / 'file.c').write_bytes(before)
        source.apply(tree, component, {'patches': [step]})
        self.assertEqual((tree / 'file.c').read_bytes(), after)
        with self.assertRaises(ValueError):
            source.apply(tree, component, {'patches': [step]})

    def test_source_reference_mismatch_rejected(self):
        record = {'commit': 'a' * 40, 'tree': 'b' * 40, 'submodules': {'nested': 'c' * 40}}
        def fake(repo, *args):
            if args[0] == 'cat-file': return b'commit\n'
            if args[0] == 'rev-parse': return ('b' * 40 + '\n').encode()
            return ('160000 commit ' + 'd' * 40 + '\tnested\0').encode()
        with patch.object(source.diffs, 'git', side_effect=fake):
            with self.assertRaisesRegex(ValueError, 'submodule set differs'):
                source.identity(self.work, record)

    def test_only_declared_in_root_source_symlinks_are_accepted(self):
        record = {'commit': 'a' * 40, 'tree': 'b' * 40, 'submodules': {},
                  'symlinks': {'headers/alias.h': '../real.h'}}
        link = '../real.h'
        def fake(repo, *args):
            if args[0] == 'cat-file' and args[1] == '-t': return b'commit\n'
            if args[0] == 'cat-file': return link.encode()
            if args[0] == 'rev-parse': return ('b' * 40 + '\n').encode()
            return (('100644 blob ' + 'c' * 40 + '\treal.h\0') +
                    ('120000 blob ' + 'd' * 40 + '\theaders/alias.h\0')).encode()
        with patch.object(source.diffs, 'git', side_effect=fake):
            self.assertIn('headers/alias.h', source.identity(self.work, record))
            with self.assertRaisesRegex(ValueError, 'symlink set differs'):
                source.identity(self.work, {**record, 'symlinks': {}})
            link = '../../outside'
            with self.assertRaisesRegex(ValueError, 'unsafe archive path'):
                source.identity(self.work, {**record, 'symlinks': {'headers/alias.h': link}})

    def test_workspace_lock_excludes_another_build_and_releases(self):
        with patch.object(inputs.shutil, 'disk_usage', return_value=SimpleNamespace(free=8 << 30)):
            with inputs.workspace(self.work):
                with self.assertRaisesRegex(ValueError, 'another build owns'):
                    with inputs.workspace(self.work):
                        self.fail('second build acquired lock')
            with inputs.workspace(self.work) as work:
                self.assertEqual(work, self.work)

    def test_vector_bounds_and_thumb_entry(self):
        data = struct.pack('<II', 0x2003FF00, 0x1009) + bytes(24)
        self.assertEqual(firmware.vector(data, self.manifest['build'])['application_start'], 0x1000)
        for stack, reset in ((0x1000, 0x1009), (0x2003FF01, 0x1009), (0x2003FF00, 0x1008), (0x2003FF00, 0x1021)):
            with self.assertRaises(ValueError):
                firmware.vector(struct.pack('<II', stack, reset) + bytes(24), self.manifest['build'])

    def test_compile_probe_uses_pinned_cxx_alias(self):
        compiler = self.work / 'compiler'
        (compiler / 'bin').mkdir(parents=True)
        for name in ('arm-none-eabi-g++', 'arm-none-eabi-c++'):
            (compiler / 'bin' / name).write_bytes(b'same approved compiler bytes')
        tree, result = self.work / 'source', self.work / 'result'
        tree.mkdir()
        result.mkdir()
        log = self.work / 'compile.log'
        log.write_text("'" + str(compiler / 'bin/arm-none-eabi-c++') +
                       "' -MP -MD -c -o build/genericcontroller.cpp.o src/controllers/genericcontroller.cpp -fshort-enums\n")
        def execute(args, **kw):
            if '--dump-section' in args:
                path = Path(args[args.index('--dump-section') + 1].split('=', 1)[1])
                path.write_bytes(struct.pack('<6I', 1, 500, 700, 800, 4, 4))
        with patch.object(artifact, 'command', side_effect=execute) as run:
            measured = artifact.probe_compile(compiler, tree, log, result)
        self.assertEqual(measured['state_bytes'], 1)
        self.assertEqual(Path(run.call_args_list[0].args[0][0]).name, 'arm-none-eabi-c++')
        self.assertIn('-fshort-enums', run.call_args_list[0].args[0])
        (compiler / 'bin/arm-none-eabi-c++').write_bytes(b'unapproved alias')
        with patch.object(artifact, 'command', side_effect=AssertionError('no compile after alias mismatch')):
            with self.assertRaisesRegex(ValueError, 'alias differs'):
                artifact.probe_compile(compiler, tree, log, result)

    def test_target_inline_state_store_and_raw_symbol_filter(self):
        symbols = ('_ZN5Radio7disableEv', '_ZN5Radio4sendEPhiih', '_ZN5Radio8getStateEv',
                   '_ZN17GenericController4sendEPhj', '_ZN13ESBController4sendEPhji')
        baseline = {'state_bytes': 1, 'generic_bytes': 500, 'esb_bytes': 600}
        actual = {'state_bytes': 1, 'generic_bytes': 756, 'esb_bytes': 856}
        def execute(args, **kw):
            if Path(args[0]).name.endswith('nm'):
                # Actual gc-sections output: no separate setter remains.
                return (''.join('00001000 T ' + name + '\n' for name in symbols) +
                        '20001000 N __HeapBase\n20003000 N __HeapLimit\n'
                        '2003df08 A __StackLimit\n2003ff08 B __StackTop\n').encode()
            name = next(arg.split('=', 1)[1] for arg in args if str(arg).startswith('--disassemble='))
            if '--demangle' in args:
                return b'file format elf32-littlearm\nDisassembly of section .text:\n'
            instruction = ('ldrb.w r0, [r0, #290]' if 'getState' in name else
                           'strb.w r2, [ip, #290]' if 'Radio4send' in name else 'dmb sy')
            return ('00001000 <' + name + '>:\n1000: ' + instruction + '\n').encode()
        with patch.object(artifact, 'export'), patch.object(artifact, 'probe_compile', side_effect=[baseline, actual]), \
             patch.object(artifact, 'command', side_effect=execute):
            result = artifact.evidence(self.work, self.work, self.work / 'compile.log', self.work,
                                       {'butterfly': self.work}, self.manifest)
        self.assertEqual(result['state_access']['offset'], 290)
        self.assertEqual(result['state_access']['bytes'], 1)

    def test_state_access_requires_matching_byte_offset(self):
        load = '1000: ldrb.w r0, [r0, #290]'
        self.assertEqual(artifact.state_access(load, '1010: strb.w r2, [ip, #290]')['offset'], 290)
        for store in ('strh r2, [ip, #290]', 'strb r2, [ip, #291]'):
            with self.assertRaises(ValueError):
                artifact.state_access(load, store)

    def test_target_heap_stack_extent_and_nonoverlap(self):
        symbols = ('20001000 N __HeapBase\n20003000 N __HeapLimit\n'
                   '2003df08 A __StackLimit\n2003ff08 B __StackTop\n')
        self.assertEqual(firmware.memory_map(symbols, self.manifest['build'])['__HeapBase'], 0x20001000)
        for bad in (symbols.replace('20003000', '20003004'),
                    symbols.replace('2003df08', '2003df00'),
                    symbols.replace('20001000', '2003e000').replace('20003000', '20040000')):
            with self.assertRaises(ValueError):
                firmware.memory_map(bad, self.manifest['build'])

    def test_interruption_reaps_only_owned_process(self):
        child = SimpleNamespace(pid=123, returncode=None, communicate=lambda: (_ for _ in ()).throw(KeyboardInterrupt()),
                                poll=lambda: None)
        events = []
        child.wait = lambda timeout=None: events.append(('wait', timeout))
        with patch.object(inputs.subprocess, 'Popen', return_value=child), \
             patch.object(inputs.os, 'killpg', side_effect=lambda *x: events.append(('kill', *x))):
            with self.assertRaises(KeyboardInterrupt):
                inputs.command(['owned-build'], log=self.work / 'run.log')
        self.assertEqual(events[0][0:2], ('kill', 123))
        self.assertEqual(events[1], ('wait', 10))

    def test_failed_build_preserves_previous_output(self):
        (self.work / 'outputs').mkdir()
        prior = self.work / 'outputs/latest.json'
        prior.write_text('prior verified result')
        options = SimpleNamespace(jobs=1, git=self.work, whad_lib=self.work, nanopb=self.work,
                                  work=self.work, download=False, prepare_only=False, resume=None, expected_bin_sha256=None)
        def execute(args, **kw):
            kw['log'].parent.mkdir(parents=True, exist_ok=True)
            with kw['log'].open('ab') as stream:
                stream.write(b'fixture command\n')
            return b'14.3.1\n' if '-dumpfullversion' in args else b''
        def prepare(repos, tree, *args):
            tree.mkdir()
            (tree / 'owned.c').write_text('verified source')
            return {'source_date_epoch': 1}
        with patch.object(inputs, 'prepare', return_value={'compiler': self.work, 'sdk': self.work}), \
             patch.object(inputs, 'command', side_effect=execute), \
             patch.object(source, 'prepare', side_effect=prepare), \
             patch.object(artifact, 'collect', side_effect=ValueError('bad candidate image')):
            with self.assertRaisesRegex(ValueError, 'bad candidate image'):
                recipe.run(options)
        self.assertEqual(prior.read_text(), 'prior verified result')
        self.assertFalse(any(self.work.glob('build-*')))
        failed = next((self.work / 'failed').iterdir())
        self.assertTrue(json.loads((failed / 'build.json').read_text())['compiled'])
        options.resume = failed.name
        with patch.object(inputs, 'prepare', return_value={'compiler': self.work, 'sdk': self.work}), \
             patch.object(inputs, 'command', side_effect=execute) as run, \
             patch.object(source, 'prepare', side_effect=prepare), \
             patch.object(artifact, 'collect', side_effect=ValueError('validation still fails')):
            with self.assertRaisesRegex(ValueError, 'validation still fails'):
                recipe.run(options)
        self.assertFalse(any(call.args[0][0] == 'make' for call in run.call_args_list))
        self.assertTrue((failed / 'source/owned.c').is_file())
        self.assertEqual(prior.read_text(), 'prior verified result')

    def test_comparison_mismatch_never_publishes_or_continues_validation(self):
        (self.work / 'outputs').mkdir()
        pointer = self.work / 'outputs/latest.json'
        pointer.write_text('prior comparison')
        options = SimpleNamespace(jobs=1, git=self.work, whad_lib=self.work, nanopb=self.work,
                                  work=self.work, download=False, prepare_only=False, resume=None,
                                  expected_bin_sha256='b' * 64)
        def prepare(repos, tree, *args):
            tree.mkdir()
            return {'source_date_epoch': 1}
        def execute(args, **kw):
            kw['log'].parent.mkdir(parents=True, exist_ok=True)
            kw['log'].write_bytes(b'isolated command')
            return b'14.3.1\n' if '-dumpfullversion' in args else b''
        def collect(tree, folder, *args):
            folder.mkdir()
            return {'files': {'butterfly-candidate.bin': {'sha256': 'a' * 64}}}
        with patch.object(inputs, 'prepare', return_value={'compiler': self.work, 'sdk': self.work}), \
             patch.object(inputs, 'command', side_effect=execute), patch.object(source, 'prepare', side_effect=prepare), \
             patch.object(artifact, 'collect', side_effect=collect), \
             patch.object(artifact, 'evidence', side_effect=AssertionError('comparison failure continued')):
            with self.assertRaisesRegex(ValueError, 'differs from expected'):
                recipe.run(options)
        self.assertEqual(pointer.read_text(), 'prior comparison')
        self.assertFalse(any(self.work.glob('build-*')))
        failed = next((self.work / 'failed').iterdir())
        self.assertTrue(json.loads((failed / 'build.json').read_text())['compiled'])

    def test_passive_help(self):
        result = subprocess.run([sys.executable, OWNER / 'build/build.py', '--help'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--offline', result.stdout)


if __name__ == '__main__':
    unittest.main()
