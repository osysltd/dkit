"""Synthetic DFU packaging/receipt boundaries; no real packager, network or device."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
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
import dfu
import inputs
import source

spec = importlib.util.spec_from_file_location('e104_package', OWNER / 'build/package.py')
packager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packager)


def varint(value):
    data = bytearray()
    while value >= 128:
        data.append((value & 127) | 128)
        value >>= 7
    return bytes(data + bytes([value]))


def field(number, value):
    return (varint(number * 8 + 2) + varint(len(value)) + value if isinstance(value, bytes)
            else varint(number * 8) + varint(value))


def init_packet(application):
    digest = field(1, 3) + field(2, hashlib.sha256(application).digest()[::-1])
    values = (0xFFFFFFFF, 52, b'\x00', 0, 0, 0, len(application), digest, 1, field(1, 1) + field(2, b''))
    init = b''.join(field(index, value) for index, value in enumerate(values, 1))
    return field(1, field(1, 1) + field(2, init))


def ihex(application):
    def line(kind, address, data):
        raw = bytes([len(data)]) + address.to_bytes(2, 'big') + bytes([kind]) + data
        return ':' + (raw + bytes([-sum(raw) & 255])).hex().upper()
    return '\n'.join([line(0, 0x1000 + offset, application[offset:offset + 16])
                      for offset in range(0, len(application), 16)] + [line(1, 0, b'')]) + '\n'


def package_zip(path, application):
    declaration = {'manifest': {'application': {'bin_file': 'butterfly-candidate.bin', 'dat_file': 'butterfly-candidate.dat'}}}
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('manifest.json', json.dumps(declaration))
        archive.writestr('butterfly-candidate.bin', application)
        archive.writestr('butterfly-candidate.dat', init_packet(application))


class FirmwarePackage(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.work = Path(area.name)
        self.manifest = inputs.verify.read(OWNER / 'source-manifest.json')

    def candidate(self):
        identifier = '20270101T000000Z-00000001'
        folder = self.work / 'outputs' / identifier
        folder.mkdir(parents=True, mode=0o700)
        application = (struct.pack('<II', 0x2003FF08, 0x1009) + self.manifest['build']['identity']['url'].encode()).ljust(256, b'\0')
        (folder / 'butterfly-candidate.bin').write_bytes(application)
        (folder / 'butterfly-candidate.hex').write_text(ihex(application))
        old_dfu = {'status': 'packager-pin-pending', 'provider': 'Nordic nrfutil nrf5sdk-tools',
                   'command': self.manifest['build']['dfu']['command']}
        previous = copy.deepcopy(self.manifest)
        previous['build']['dfu'] = old_dfu
        receipt = {'status': 'built-candidate-not-installed', 'dfu': old_dfu,
                   'manifest_sha256': hashlib.sha256((json.dumps(previous, indent=2) + '\n').encode()).hexdigest(),
                   'sources': {'source': {**self.manifest['source'], 'submodules': self.manifest['submodules']},
                               'submodules': self.manifest['build']['submoduleSources'], 'patches': self.manifest['patches'],
                               'identity': firmware.build_identity(self.manifest)},
                   'archives': self.manifest['archives'], 'compiler_version': '14.3.1', 'application_start': 0x1000,
                   'target_evidence': {'memory_map': {'__HeapBase': 0x20001000, '__HeapLimit': 0x20003000,
                                                      '__StackLimit': 0x2003DF08, '__StackTop': 0x2003FF08}},
                   'compilation': {'performed_this_invocation': True, 'recipe_revision': 1},
                   'files': {p.name: {'bytes': p.stat().st_size, 'sha256': inputs.digest(p)} for p in folder.iterdir()}}
        (folder / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
        return identifier, folder, receipt, application

    def test_strict_official_tool_pin_license_policy_before_acquisition(self):
        dfu.tool_record(self.manifest, OWNER)
        firmware.policy(self.manifest)
        changes = [('version', '6.1.8'), ('input.url', 'https://example.invalid/nrfutil-linux'),
                   ('input.sha256', '0' * 64), ('input.bytes', 1), ('source.commit', '0' * 40),
                   ('license.path', '../LICENSE')]
        with patch.object(inputs.packages, 'acquire', side_effect=AssertionError('invalid record acquired')):
            for name, value in changes:
                candidate = copy.deepcopy(self.manifest)
                node = candidate['build']['dfu']['tool']
                keys = name.split('.')
                if len(keys) == 2:
                    node = node[keys[0]]
                node[keys[-1]] = value
                with self.subTest(field=name), self.assertRaises(ValueError):
                    dfu.tool_record(candidate, OWNER)
        self.manifest['build']['dfu']['policy']['debugMode'] = 1
        with self.assertRaises(ValueError):
            firmware.policy(self.manifest)

    def test_offline_missing_and_wrong_import_refuse_without_execution(self):
        record = dfu.tool_record(self.manifest, OWNER)
        with patch.object(inputs.packages.subprocess, 'run', side_effect=AssertionError('offline network')):
            with self.assertRaisesRegex(ValueError, 'offline input missing'):
                packager.acquire_tool(self.work, record, offline=True)
            wrong = self.work / 'wrong-tool'
            wrong.write_bytes(b'wrong input')
            with self.assertRaises(ValueError):
                packager.acquire_tool(self.work, record, offline=True, imported=wrong)
        self.assertEqual(list((self.work / 'downloads').iterdir()), [])
        self.assertEqual(wrong.read_bytes(), b'wrong input')

    def test_compilation_manifest_difference_is_confined_to_packager(self):
        identifier, _, receipt, _ = self.candidate()
        observed = firmware.compiled_input(receipt, self.manifest)
        self.assertFalse(observed['firmware_recompiled'])
        self.assertEqual(observed['application_inputs_sha256'], self.manifest['build']['identity']['inputsSha256'])
        changed = copy.deepcopy(self.manifest)
        changed['build']['heap'] += 1
        with self.assertRaisesRegex(ValueError, 'changed beyond DFU'):
            firmware.compiled_input(receipt, changed)
        _, _, _, binary = packager.application(self.work, identifier, self.manifest)
        self.assertEqual(len(binary), 256)

    def test_metadata_exact_coupling_and_truncation_boundaries(self):
        application = b'isolated application'
        data = init_packet(application)
        self.assertEqual(firmware.metadata(data, application)['hardware_version'], 52)
        for bad in (b'', data[:-1], data + b'\x80', b'\x08\x01', bytes(513)):
            with self.subTest(data=bad[:8]), self.assertRaises(ValueError):
                firmware.metadata(bad, application)
        with self.assertRaisesRegex(ValueError, 'hash differs'):
            firmware.metadata(data, b'changed application!')
        with self.assertRaises(ValueError):
            firmware.fields(b'\x08\x01\x08\x01')

    def test_hex_checksum_span_and_zip_members_are_checked(self):
        _, folder, _, application = self.candidate()
        text = folder / 'butterfly-candidate.hex'
        self.assertEqual(firmware.hex_application(text, 0x1000, len(application)), application)
        with self.assertRaises(ValueError):
            firmware.hex_application(text, 0x1001, len(application))
        text.write_text(text.read_text()[:-3])
        with self.assertRaises(ValueError):
            firmware.hex_application(text, 0x1000, len(application))
        archive = self.work / 'package.zip'
        package_zip(archive, application)
        self.assertEqual(firmware.verify_package(archive, application)[1]['application_bytes'], len(application))
        with self.assertRaisesRegex(ValueError, 'different application'):
            firmware.verify_package(archive, b'x' * len(application))
        with self.assertRaisesRegex(ValueError, 'bounds/type differ'):
            firmware.verify_package(archive, b'other')
        with zipfile.ZipFile(archive, 'a') as extra:
            extra.writestr('../outside', b'bad')
        with self.assertRaisesRegex(ValueError, 'members differ'):
            firmware.verify_package(archive, application)
        self.assertFalse((self.work / 'outside').exists())

    def pipeline(self, corrupt=False):
        identifier, _, _, application = self.candidate()
        record = copy.deepcopy(dfu.tool_record(self.manifest, OWNER))
        (self.work / 'downloads').mkdir()
        tool = self.work / 'downloads' / record['input']['path']
        tool.write_bytes(b'isolated tool fixture')
        record['input'].update(bytes=tool.stat().st_size, sha256=inputs.digest(tool))
        calls = []
        def execute(args, **kw):
            calls.append(args)
            kw['log'].parent.mkdir(parents=True, exist_ok=True)
            with kw['log'].open('ab') as stream:
                stream.write(b'isolated command\n')
            if 'version' in args:
                self.assertIn('--net', args)
                return b'nrfutil version 6.1.7\n'
            if 'generate' in args:
                self.assertIn('--debug-mode', args)
                self.assertIn('--net', args)
                self.assertEqual(args[args.index('--application') + 1].name, 'butterfly-candidate.hex')
                package_zip(Path(args[-1]), b'wrong app' if corrupt else application)
            return b''
        options = SimpleNamespace(work=self.work, git=self.work, application=identifier,
                                  download=False, import_tool=None)
        return record, execute, calls, options, application

    def test_complete_packaging_uses_no_compiler_and_preserves_input(self):
        record, execute, calls, options, application = self.pipeline()
        with patch.object(dfu, 'tool_record', return_value=record), patch.object(inputs, 'command', side_effect=execute), \
             patch.object(inputs.packages.subprocess, 'run', side_effect=AssertionError('unexpected network/process')):
            result = packager.run(options)
        self.assertFalse(result['firmware_recompiled'])
        folder = Path(result['output'])
        self.assertEqual((folder / 'butterfly-candidate.bin').read_bytes(), application)
        self.assertEqual(firmware.metadata((folder / 'butterfly-candidate.dat').read_bytes(), application)['application_bytes'], 256)
        receipt = json.loads((folder / 'package-receipt.json').read_text())
        self.assertFalse(receipt['verification']['device_write'])
        self.assertFalse(receipt['compilation_compatibility']['firmware_recompiled'])
        self.assertTrue(all(call[0] in (sys.executable, 'unshare') for call in calls))

    def test_packaging_preserves_home_and_uses_only_private_cwd_tmp_outputs(self):
        record, execute, calls, options, _ = self.pipeline()
        inherited = dict(packager.os.environ)
        children = []
        def preserving(args, **kw):
            if 'env' in kw:
                child = kw['env']
                self.assertEqual(('HOME' in child, child.get('HOME')),
                                 ('HOME' in inherited, inherited.get('HOME')), 'HOME was repurposed for the child')
                self.assertFalse((kw['cwd'] / 'home').exists(), 'unused replacement home directory was created')
                self.assertEqual(child['TMPDIR'], str(kw['cwd'] / 'tmp'))
                self.assertTrue((kw['cwd'] / 'result').is_dir())
                children.append(args)
            return execute(args, **kw)
        with patch.object(dfu, 'tool_record', return_value=record), patch.object(inputs, 'command', side_effect=preserving):
            result = packager.run(options)
        self.assertEqual(len(children), 2)
        self.assertEqual(dict(packager.os.environ), inherited)
        receipt = json.loads((Path(result['output']) / 'package-receipt.json').read_text())
        self.assertEqual(receipt['packaging_recipe_revision'], 2)
        self.assertEqual(receipt['environment_policy']['home'], 'inherited-unchanged')

    def test_bad_package_preserves_prior_publication_and_retains_failure(self):
        record, execute, calls, options, _ = self.pipeline(corrupt=True)
        (self.work / 'packages').mkdir()
        prior = self.work / 'packages/latest.json'
        prior.write_text('prior checked package')
        with patch.object(dfu, 'tool_record', return_value=record), patch.object(inputs, 'command', side_effect=execute):
            with self.assertRaisesRegex(ValueError, 'different application'):
                packager.run(options)
        self.assertEqual(prior.read_text(), 'prior checked package')
        self.assertEqual(len(list((self.work / 'failed-packages').iterdir())), 1)
        self.assertFalse(any(self.work.glob('package-*')))


if __name__ == '__main__':
    unittest.main()
