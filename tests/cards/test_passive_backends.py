"""PC/SC and Chameleon capability inspection never opens a device or card."""
import builtins
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import nfc_capabilities as capabilities


class Passive(unittest.TestCase):
    def collect(self, backend, root, versions=None):
        versions = versions or {'pyscard': '2.0', 'pyserial': '3.5', 'fido2': '1.2.0'}
        with mock.patch.object(capabilities, 'USB_ROOT', str(root), create=True), \
             mock.patch.object(capabilities, 'library_version', side_effect=lambda name: versions.get(name), create=True), \
             mock.patch.object(capabilities, 'reader', side_effect=AssertionError('D-Bus was accessed')), \
             mock.patch.object(capabilities, 'package_version', side_effect=AssertionError('unexpected package command')):
            value = capabilities.collect(backend=backend)
        capabilities.check(value)
        return value, {item['id']: item for item in value['capabilities']}

    def test_device_presence_is_not_hardware_qualification(self):
        with tempfile.TemporaryDirectory() as root:
            ccid = pathlib.Path(root) / 'reader:1.0'
            ccid.mkdir()
            (ccid / 'bInterfaceClass').write_text('0b\n')
            device = pathlib.Path(root) / 'chameleon'
            device.mkdir()
            (device / 'idVendor').write_text('16d0\n')
            (device / 'idProduct').write_text('04b2\n')
            (device / 'serial').write_text('SECRET-SERIAL')
            for backend in ('pcsc', 'chameleon'):
                value, items = self.collect(backend, root)
                self.assertEqual(value['backend'], backend)
                self.assertEqual(items['device_connected']['status'], 'supported')
                self.assertTrue(items['device_connected']['observed'])
                self.assertNotIn('SECRET-SERIAL', json.dumps(value))
                self.assertTrue(all(not item['qualified'] for item in items.values()))
                self.assertEqual(items['reader_nfc_b']['status'], 'unknown')
                self.assertEqual(items['emulation_nfc_b']['status'], 'unknown')
                self.assertEqual(items['extended_apdu']['status'], 'unsupported')
                self.assertEqual(items['exclusive_aid_routing']['status'], 'unknown')
                self.assertEqual(items['card_emulation']['status'], 'unknown')
                self.assertIsNone(items['uid_control']['max_command_bytes'])
                self.assertIsNone(items['reader']['device_version'])
                self.assertEqual(items['short_apdu']['status'], 'supported')
                if backend == 'chameleon':
                    self.assertEqual(items['inert_archive_storage']['status'], 'unknown')

    def test_missing_dependencies_and_inventory_are_explicit(self):
        with tempfile.TemporaryDirectory() as root:
            for backend in ('pcsc', 'chameleon'):
                _, items = self.collect(backend, root, {'unrelated': '1'})
                self.assertEqual(items['device_connected']['status'], 'unknown')
                self.assertEqual(items['short_apdu']['reason'], 'dependency_unavailable')
                self.assertEqual(items['short_apdu']['status'], 'unknown')
            _, items = self.collect('pcsc', pathlib.Path(root) / 'missing')
            self.assertEqual(items['device_connected']['reason'], 'device_inventory_unavailable')

    def test_application_functions_are_reported_without_hardware_claims(self):
        names = {profile + '_' + operation for profile in ('type4', 'emv', 'desfire', 'document')
                 for operation in ('inspect', 'read')}
        with tempfile.TemporaryDirectory() as root:
            for backend in ('pcsc', 'chameleon'):
                with self.subTest(backend=backend):
                    _, items = self.collect(backend, root, {'pyscard': '2.0', 'pyserial': '3.5', 'fido2': '2.2.1'})
                    self.assertTrue(names <= set(items))
                    for name in names:
                        self.assertEqual(items[name]['status'], 'supported')
                        self.assertEqual(items[name]['basis'], 'source_inspection')
                        self.assertEqual(items[name]['role'], 'reader')
                        self.assertFalse(items[name]['observed'])
                        self.assertFalse(items[name]['qualified'])
                    self.assertEqual(items['fido_client']['status'], 'supported' if backend == 'pcsc' else 'unsupported')
                    self.assertEqual(items['emv_read']['reason'], 'gpo_requires_explicit_consent')
                    self.assertEqual(items['desfire_read']['reason'], 'open_file_data_only')
                    self.assertEqual(items['document_read']['reason'], 'private_access_and_read_consent')
            _, missing = self.collect('pcsc', root, {'fido2': '2.2.1'})
            self.assertTrue(all(missing[name]['status'] == 'unknown' for name in names))
            self.assertEqual(missing['fido_client']['status'], 'unknown')
            _, old = self.collect('pcsc', root, {'pyscard': '2.0', 'fido2': '1.2.0'})
            self.assertEqual(old['fido_client']['status'], 'unsupported')
            self.assertEqual(old['fido_client']['reason'], 'fido2_version_unsupported')

    def test_inventory_is_bounded_and_unknown_backend_fails(self):
        with tempfile.TemporaryDirectory() as root:
            for index in range(513):
                (pathlib.Path(root) / str(index)).mkdir()
            _, items = self.collect('chameleon', root)
            self.assertEqual(items['device_connected']['reason'], 'device_inventory_limit')
        with self.assertRaises(ValueError):
            capabilities.collect(backend='unrecognized')

    def test_only_public_descriptors_are_opened_and_device_apis_are_not_imported(self):
        original_open, original_import = builtins.open, builtins.__import__
        opened = []
        with tempfile.TemporaryDirectory() as root:
            device = pathlib.Path(root) / 'device'
            device.mkdir()
            (device / 'idVendor').write_text('16d0\n')
            (device / 'idProduct').write_text('04b2\n')
            def open_descriptor(path, *args, **kwargs):
                if str(path).startswith(root):
                    opened.append(pathlib.Path(path).name)
                    self.assertIn(opened[-1], ('idVendor', 'idProduct', 'bInterfaceClass'))
                return original_open(path, *args, **kwargs)
            def import_module(name, *args, **kwargs):
                self.assertNotIn(name.split('.')[0], ('serial', 'smartcard', 'fido2', 'gi'))
                return original_import(name, *args, **kwargs)
            with mock.patch('builtins.open', side_effect=open_descriptor), \
                 mock.patch('builtins.__import__', side_effect=import_module):
                for backend in ('pcsc', 'chameleon'):
                    self.collect(backend, root)
            self.assertTrue(opened)

    def test_malformed_descriptors_cannot_establish_presence(self):
        with tempfile.TemporaryDirectory() as root:
            device = pathlib.Path(root) / 'device'
            device.mkdir()
            for value in ('0b garbage', '0b' * 100, 'gg'):
                (device / 'bInterfaceClass').write_text(value)
                _, items = self.collect('pcsc', root)
                self.assertEqual(items['device_connected']['status'], 'unknown')
                self.assertEqual(items['device_connected']['reason'], 'device_inventory_unavailable')


if __name__ == '__main__':
    unittest.main()
