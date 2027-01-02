"""Explicit candidate-package selection; fake UART/bootloaders only."""
import contextlib
import copy
import hashlib
import io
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
OWNER = ROOT/'firmware/e104-bt5040u'
sys.path.insert(0, str(OWNER))
import test_dongle_dfu as transport
import firmware_inputs as firmware

flash = transport.flash


def integer(value):
    result = bytearray()
    while value > 127:
        result.append((value & 127)|128)
        value >>= 7
    result.append(value)
    return bytes(result)


def field(number, value):
    if isinstance(value, bytes):
        return integer(number*8+2)+integer(len(value))+value
    return integer(number*8)+integer(value)


def init_packet(application):
    values = {1: 0xFFFFFFFF, 2: 52, 3: b'\0', 4: 0, 5: 0, 6: 0, 7: len(application),
              8: field(1, 3)+field(2, hashlib.sha256(application).digest()[::-1]), 9: 1,
              10: field(1, 1)+field(2, b'')}
    return field(1, field(1, 1)+field(2, b''.join(field(key, value) for key, value in values.items())))


def ihex(application):
    result = []
    for offset in range(0, len(application), 16):
        payload = application[offset:offset+16]
        record = bytes((len(payload),))+struct.pack('>H', 0x1000+offset)+b'\0'+payload
        result.append(':'+record.hex().upper()+('%02X' % (-sum(record)&255)))
    return '\n'.join([*result, ':00000001FF'])+'\n'


def package_zip(path, application):
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('manifest.json', json.dumps({'manifest': {'application': {
            'bin_file': 'butterfly-candidate.bin', 'dat_file': 'butterfly-candidate.dat'}}}))
        archive.writestr('butterfly-candidate.bin', application)
        archive.writestr('butterfly-candidate.dat', init_packet(application))


class FlashPackage(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='firmware-flash-package-')
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.directory = self.area/'package'
        self.directory.mkdir()
        self.manifest_path = self.area/'source-manifest.json'
        self.manifest_path.write_bytes((OWNER/'source-manifest.json').read_bytes())
        self.manifest = json.loads(self.manifest_path.read_text())
        self.application = (struct.pack('<II', 0x2003FF08, 0x1009)+self.manifest['build']['identity']['url'].encode()).ljust(12288, b'\0')
        self.init = init_packet(self.application)
        self.app_receipt = {
            **firmware.vector(self.application, self.manifest['build']),
            'status': 'built-candidate-not-installed', 'dfu': self.manifest['build']['dfu'],
            'manifest_sha256': firmware.identity(self.manifest_path.read_bytes())['sha256'],
            'sources': {'source': {**self.manifest['source'], 'submodules': self.manifest['submodules']},
                        'submodules': self.manifest['build']['submoduleSources'], 'patches': self.manifest['patches'],
                        'identity': firmware.build_identity(self.manifest), 'source_date_epoch': 0},
            'archives': self.manifest['archives'], 'compiler_version': '14.3.1',
            'target_evidence': {'memory_map': {'__HeapBase': 0x20001000, '__HeapLimit': 0x20003000,
                                              '__StackLimit': 0x2003DF08, '__StackTop': 0x2003FF08}},
            'compilation': {'performed_this_invocation': True, 'recipe_revision': 1,
                            'original_compile_log': 'fixture.log', 'resumed_from': None},
            'files': {'butterfly-candidate.bin': firmware.identity(self.application),
                      'butterfly-candidate.hex': firmware.identity(ihex(self.application).encode())},
            'build_command': ['fixture'], 'host': {'platform': 'fixture'}, 'licenses': [],
            'post_validation': {'revision': 6}, 'verification': {}}
        (self.directory/'butterfly-candidate.bin').write_bytes(self.application)
        (self.directory/'butterfly-candidate.dat').write_bytes(self.init)
        (self.directory/'butterfly-candidate.hex').write_bytes(ihex(self.application).encode())
        (self.directory/'LICENSE.nrfutil.txt').write_bytes((OWNER/'LICENSE.nrfutil.txt').read_bytes())
        self.save_app()
        package_zip(self.directory/'butterfly-matching.zip', self.application)
        _, observed, members = firmware.verify_package(self.directory/'butterfly-matching.zip', self.application)
        self.receipt = {
            'schema': 1, 'status': 'packaged-candidate-not-installed', 'application_output': '20270101T000000Z-00000001',
            'packaging_recipe_revision': 2,
            'environment_policy': {'home': 'inherited-unchanged', 'cwd': 'private-stage',
                                   'tmpdir': 'private-stage/tmp', 'outputs': 'explicit-private-stage/result'},
            'application_receipt_sha256': firmware.identity((self.directory/'application-receipt.json').read_bytes())['sha256'],
            'compilation_compatibility': firmware.compiled_input(self.app_receipt, self.manifest),
            'original_compilation': self.app_receipt['compilation'],
            'current_manifest_sha256': firmware.identity(self.manifest_path.read_bytes())['sha256'],
            'application_identity': self.manifest['build']['identity'], 'tool': self.manifest['build']['dfu']['tool'],
            'tool_version_output': 'nrfutil version 6.1.7', 'policy': firmware.policy(self.manifest),
            'metadata': observed, 'members': members,
            'network_isolation': 'dedicated child network namespace; no enabled fallback',
            'zip_reproducibility': 'member bytes verified; container timestamps can differ',
            'command': ['fixture'], 'verification': {'device_write': False, 'bootloader_acceptance': False, 'radio_qualification': False},
            'files': {name: firmware.identity((self.directory/name).read_bytes()) for name in firmware.PACKAGE_FILES}}
        self.save_receipt()

    def save_app(self):
        (self.directory/'application-receipt.json').write_text(json.dumps(self.app_receipt))

    def save_receipt(self):
        (self.directory/'package-receipt.json').write_text(json.dumps(self.receipt))

    def refresh_file(self, name):
        self.receipt['files'][name] = firmware.identity((self.directory/name).read_bytes())
        if name == 'application-receipt.json':
            self.receipt['application_receipt_sha256'] = self.receipt['files'][name]['sha256']
        self.save_receipt()

    def run_main(self, args):
        with patch.object(flash, 'FOLDER', str(self.area)), patch.object(sys, 'argv', ['flash.py', *args]), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return flash.main()

    def assert_preflight_rejected(self):
        for route in ([], ['--port', 'fixture-port']):
            with self.subTest(route=route):
                with patch.object(flash, 'comports', side_effect=AssertionError('enumerated before admission')) as ports, \
                     patch.object(flash.serial, 'Serial', side_effect=AssertionError('UART before admission')) as uart, \
                     patch.object(flash, 'start_bootloader', side_effect=AssertionError('reset before admission')) as reset, \
                     self.assertRaises(SystemExit) as stopped:
                    self.run_main(['--package', str(self.directory), '--force', *route])
                self.assertEqual(stopped.exception.code, 2)
                ports.assert_not_called(); uart.assert_not_called(); reset.assert_not_called()

    def test_package_selector_is_listed_without_device_actions(self):
        output = io.StringIO()
        with patch.object(sys, 'argv', ['flash.py', '--help']), contextlib.redirect_stdout(output), \
             patch.object(flash, 'comports', side_effect=AssertionError('device enumeration during help')), \
             patch.object(flash.serial, 'Serial', side_effect=AssertionError('UART during help')), \
             self.assertRaises(SystemExit) as stopped:
            flash.main()
        self.assertEqual(stopped.exception.code, 0)
        self.assertIn('--package', output.getvalue())

    def test_selfcontained_current_package_loads_exact_pair_without_workspace(self):
        self.assertEqual(firmware.load_package(self.directory, self.manifest_path), (self.init, self.application))
        # Provenance records may name private build paths; none is followed.
        self.app_receipt['build_command'] = ['/nonexistent/private-workspace/build']
        self.app_receipt['compilation']['original_compile_log'] = '/nonexistent/private-workspace/log'
        self.receipt['original_compilation'] = self.app_receipt['compilation']
        self.save_app(); self.refresh_file('application-receipt.json')
        self.assertEqual(firmware.load_package(self.directory, self.manifest_path), (self.init, self.application))

    def test_same_selected_pair_reaches_nordic_and_adafruit_normal_paths(self):
        for vid, pid, port in ((flash.NORDIC[0], flash.NORDIC[1], 'fixture-nordic'),
                               (flash.ADAFRUIT, 1, 'fixture-adafruit')):
            dongle = SimpleNamespace(vid=vid, pid=pid, device=port)
            with self.subTest(vid=vid), patch.object(flash, 'load', side_effect=AssertionError('legacy pair selected')), \
                 patch.object(flash, 'find', return_value=dongle), patch.object(flash, 'in_bootloader', return_value=True), \
                 patch.object(flash, 'wait_for', return_value=SimpleNamespace(device='fixture-return')), \
                 patch.object(flash, 'flash_nordic') as nordic, patch.object(flash, 'flash_adafruit') as adafruit:
                self.run_main(['--package', str(self.directory), '--force'])
                if vid == flash.NORDIC[0]:
                    nordic.assert_called_once_with(port, self.init, self.application); adafruit.assert_not_called()
                else:
                    adafruit.assert_called_once_with(self.application); nordic.assert_not_called()

    def test_explicit_nordic_port_selects_package_before_opening(self):
        with patch.object(flash, 'find', side_effect=AssertionError('explicit port enumerated')), \
             patch.object(flash, 'flash_nordic') as nordic, patch.object(flash, 'wait_for', return_value=SimpleNamespace(device='fixture-return')):
            self.run_main(['--package', str(self.directory), '--port', 'selected-nordic'])
        nordic.assert_called_once_with('selected-nordic', self.init, self.application)

    def test_original_default_pair_and_force_skip_semantics_remain(self):
        running = SimpleNamespace(vid=flash.BUTTERFLY[0], pid=flash.BUTTERFLY[1], device='owned-running')
        with patch.object(flash, 'find', return_value=running), patch.object(flash, 'load', side_effect=[b'I', b'A']) as load, \
             patch.object(flash.firmware_inputs, 'load_package', side_effect=AssertionError('candidate selected by default')), \
             patch.object(flash, 'start_bootloader', side_effect=AssertionError('no-force reset')):
            self.run_main([])
        self.assertEqual(load.call_args_list, [unittest.mock.call(*flash.INIT), unittest.mock.call(*flash.APP)])
        with patch.object(flash, 'find', return_value=running), patch.object(flash, 'start_bootloader', side_effect=AssertionError('no-force reset')):
            self.run_main(['--package', str(self.directory)])

    def test_missing_unknown_or_mismatched_receipt_fails_before_any_device(self):
        original = copy.deepcopy(self.receipt)
        for change in (lambda value: value.update(extra='unknown'), lambda value: value.update(schema=True),
                       lambda value: value.update(status='preparing'), lambda value: value.update(current_manifest_sha256='0'*64),
                       lambda value: value['application_identity'].update(url='https://invalid.example/'),
                       lambda value: value['files']['butterfly-candidate.bin'].update(sha256='0'*64),
                       lambda value: value['files']['butterfly-candidate.dat'].update(extra='unknown')):
            self.receipt = copy.deepcopy(original); change(self.receipt); self.save_receipt()
            self.assert_preflight_rejected()
        self.receipt = original; self.save_receipt()
        (self.directory/'package-receipt.json').unlink()
        self.assert_preflight_rejected()

    def test_wrong_board_or_compilation_source_is_rejected(self):
        self.app_receipt['sources']['patches'] = []
        self.save_app(); self.refresh_file('application-receipt.json')
        self.assert_preflight_rejected()
        self.manifest['build']['board'] = 'another-board'
        self.manifest_path.write_text(json.dumps(self.manifest))
        self.assert_preflight_rejected()

    def test_unknown_manifest_field_and_unbacked_uf2_input_refuse_before_device(self):
        self.manifest['unknown_field'] = 'not a current manifest'
        self.manifest_path.write_text(json.dumps(self.manifest))
        self.assert_preflight_rejected()
        with patch.object(flash.firmware_inputs, 'load_package', return_value=(b'I', bytes(8))):
            self.assert_preflight_rejected()

    def test_selfconsistent_mismatched_init_and_bad_vector_are_rejected(self):
        wrong = init_packet(b'wrong application')
        (self.directory/'butterfly-candidate.dat').write_bytes(wrong)
        self.refresh_file('butterfly-candidate.dat')
        self.assert_preflight_rejected()
        (self.directory/'butterfly-candidate.dat').write_bytes(self.init); self.refresh_file('butterfly-candidate.dat')
        bad = struct.pack('<II', 0, 0)+self.application[8:]
        (self.directory/'butterfly-candidate.bin').write_bytes(bad)
        self.refresh_file('butterfly-candidate.bin')
        self.app_receipt['files']['butterfly-candidate.bin'] = firmware.identity(bad)
        self.save_app(); self.refresh_file('application-receipt.json')
        self.assert_preflight_rejected()

    def test_symlink_oversize_unknown_entry_duplicate_json_and_nonfinite_refuse(self):
        path = self.directory/'butterfly-candidate.bin'
        path.unlink(); path.symlink_to(self.manifest_path)
        self.assert_preflight_rejected()
        path.unlink()
        with path.open('wb') as stream: stream.truncate(0xDF001)
        self.assert_preflight_rejected()
        path.write_bytes(self.application)
        (self.directory/'unexpected').write_bytes(b'extra')
        self.assert_preflight_rejected(); (self.directory/'unexpected').unlink()
        (self.directory/'package-receipt.json').write_text('{"schema":1,"schema":1}')
        self.assert_preflight_rejected()
        (self.directory/'package-receipt.json').write_text('{"schema":NaN}')
        self.assert_preflight_rejected()

    def test_cancel_during_preflight_never_enumerates_or_resets(self):
        with patch.object(flash.firmware_inputs, 'load_package', side_effect=KeyboardInterrupt), \
             patch.object(flash, 'find', side_effect=AssertionError('enumerated after cancel')), \
             patch.object(flash, 'start_bootloader', side_effect=AssertionError('reset after cancel')), self.assertRaises(KeyboardInterrupt):
            self.run_main(['--package', str(self.directory), '--force'])

    def test_selfconsistent_bad_zip_and_unknown_application_field_are_rejected(self):
        package_zip(self.directory/'butterfly-matching.zip', b'wrong application')
        self.refresh_file('butterfly-matching.zip')
        self.assert_preflight_rejected()
        package_zip(self.directory/'butterfly-matching.zip', self.application)
        self.refresh_file('butterfly-matching.zip')
        self.app_receipt['unknown_field'] = 'not a current build receipt'
        self.save_app(); self.refresh_file('application-receipt.json')
        self.assert_preflight_rejected()

    def test_malformed_zip_is_a_controlled_preflight_error(self):
        (self.directory/'butterfly-matching.zip').write_bytes(b'not a ZIP file')
        self.refresh_file('butterfly-matching.zip')
        self.assert_preflight_rejected()

    def test_package_directory_link_manifest_link_and_receipt_budget_refuse(self):
        link = self.area/'package-link'
        link.symlink_to(self.directory, target_is_directory=True)
        with patch.object(flash, 'comports', side_effect=AssertionError('enumerated linked package')), self.assertRaises(SystemExit) as stopped:
            self.run_main(['--package', str(link), '--force'])
        self.assertEqual(stopped.exception.code, 2)
        self.manifest_path.unlink(); self.manifest_path.symlink_to(OWNER/'source-manifest.json')
        self.assert_preflight_rejected()
        self.manifest_path.unlink(); self.manifest_path.write_bytes((OWNER/'source-manifest.json').read_bytes())
        with (self.directory/'package-receipt.json').open('wb') as stream:
            stream.truncate(firmware.MAX_JSON+1)
        self.assert_preflight_rejected()


if __name__ == '__main__':
    unittest.main()
