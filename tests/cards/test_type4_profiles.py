"""Immutable profile file operations and Type 4-only activation preparation."""
import copy
import json
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import capture, capabilities as card_capabilities, type4_profiles as catalog, profile


class Catalog(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = temp.name
        self.path, self.value = catalog.create(self.root, ['--text', 'Synthetic profile'])

    def capabilities(self):
        value = card_capabilities.collect(lambda *args: (_ for _ in ()).throw(RuntimeError()))
        for item in value['capabilities']:
            if item['id'] in self.value['requires']:
                item['status'] = 'supported'
        return value

    def test_create_and_list_without_device_access(self):
        rows = list(catalog.inventory(self.root))
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0][1]['synthetic'])
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        output = []
        self.assertEqual(catalog.manage(['list'], self.root, output.append), 0)
        self.assertNotIn('Synthetic profile', str(output))
        self.assertEqual(json.loads(output[0])[0]['id'], self.value['id'])

    def test_show_uses_explicit_text_preview(self):
        output = []
        catalog.manage(['show', self.value['id']], self.root, output.append)
        self.assertIn('Synthetic profile', '\n'.join(output))

    def test_latest_revision_does_not_change_previous_file(self):
        before = pathlib.Path(self.path).read_bytes()
        revised = copy.deepcopy(self.value)
        revised['revision'] = 2
        profile.save(catalog.folder(self.root), revised)
        self.assertEqual(catalog.load(self.root, self.value['id'])['revision'], 2)
        self.assertEqual(catalog.load(self.root, self.value['id'] + '@1')['revision'], 1)
        self.assertEqual(pathlib.Path(self.path).read_bytes(), before)
        for invalid in ['../bad', 'A' * 32, self.value['id'] + '@0']:
            with self.assertRaises(ValueError):
                catalog.load(self.root, invalid)

    def test_export_import_are_create_only(self):
        exported = os.path.join(self.root, 'out.json')
        catalog.manage(['export', self.value['id'], exported], self.root, lambda _: None)
        with self.assertRaises(FileExistsError):
            catalog.manage(['export', self.value['id'], exported], self.root, lambda _: None)
        other = os.path.join(self.root, 'other')
        catalog.manage(['import', exported], other, lambda _: None)
        self.assertEqual(catalog.load(other, self.value['id']), self.value)
        with self.assertRaises(FileExistsError):
            catalog.manage(['import', exported], other, lambda _: None)

    def test_selects_largest_schema_revision_and_rejects_larger_values(self):
        value = copy.deepcopy(self.value)
        value['revision'] = 1000000
        profile.save(catalog.folder(self.root), value)
        self.assertEqual(catalog.load(self.root, value['id'] + '@1000000'), value)
        with self.assertRaises(ValueError):
            catalog.load(self.root, value['id'] + '@1000001')

    def test_capture_is_not_imported_as_profile(self):
        raw = capture.make('nfcd', 'type4', ['ndef'], [capture.item('ndef', data=catalog.content(self.value)[0])],
                           discovered=['ndef'], read=['ndef'])
        source = capture.save(os.path.join(self.root, 'captures'), raw)
        with self.assertRaises(ValueError):
            catalog.manage(['import', source], self.root, lambda _: None)
        _, converted = catalog.create(self.root, ['--capture', source])
        self.assertFalse(converted['synthetic'])
        self.assertEqual(converted['sources'][0]['capture_id'], raw['id'])

    def test_writes_require_explicit_permission_for_each_activation(self):
        path, value = catalog.create(self.root, ['--text', 'Writable fixture', '--writable'])
        caps = self.capabilities()
        for item in caps['capabilities']:
            if item['id'] in value['requires']:
                item['status'] = 'supported'
        with self.assertRaisesRegex(ValueError, 'allow-write'):
            catalog.activation(self.root, value['id'], caps)
        active = catalog.activation(self.root, value['id'], caps, allow_write=True)
        self.assertTrue(active.writable)
        self.assertEqual(active.intent_path, path)

    def test_compatibility_and_duration_checked_before_activation(self):
        caps = card_capabilities.collect(lambda *args: (_ for _ in ()).throw(RuntimeError()))
        with self.assertRaisesRegex(ValueError, 'requirements'):
            catalog.activation(self.root, self.value['id'], caps)
        for seconds in (0, 1801, True, 1.5):
            with self.assertRaises(ValueError):
                catalog.activation(self.root, self.value['id'], self.capabilities(), seconds)

    def test_import_never_executes_declared_commands(self):
        value = copy.deepcopy(self.value)
        value['commands'] = ['arbitrary_code']
        with self.assertRaisesRegex(ValueError, 'unsupported'):
            catalog.content(value)
        value = copy.deepcopy(self.value)
        value['requires'] = []
        with self.assertRaisesRegex(ValueError, 'requirements'):
            catalog.content(value)
        value = copy.deepcopy(self.value)
        value['objects'][0]['ranges'][0]['offset'] = 1
        with self.assertRaises(ValueError):
            catalog.content(value)


if __name__ == '__main__':
    unittest.main()
