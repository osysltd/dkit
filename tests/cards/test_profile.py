"""Profiles are explicit emulator intent, never implicit upgrades of partial captures."""
import copy
import pathlib
import sys
import tempfile
import unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import capture, profile, capabilities as card_capabilities


class Profile(unittest.TestCase):
    def captured(self):
        return capture.make('nfcd', 'type4', ['message'], [capture.item('message', data=b'abc')],
                            discovered=['message'], read=['message'])

    def test_capture_is_not_a_profile(self):
        value = self.captured()
        with self.assertRaises(capture.Invalid):
            profile.check(value)
        result = profile.from_capture(value, ['message'], commands=['select', 'read_binary'], requires=['short_apdu'])
        self.assertEqual(result['format'], 'dkit-nfc-profile')
        self.assertFalse(result['synthetic'])
        self.assertEqual(result['sources'][0]['capture_id'], value['id'])
        self.assertIn('only_declared_commands', result['limitations'])
        with tempfile.TemporaryDirectory() as root:
            path = profile.save(root, result)
            self.assertEqual(profile.load(path), result)
            with self.assertRaises(FileExistsError):
                profile.save(root, result)

    def test_missing_and_generated_content(self):
        value = self.captured()
        with self.assertRaises(capture.Invalid):
            profile.from_capture(value, ['message', 'secret'], commands=['read_binary'], requires=[])
        limited = profile.from_capture(value, ['message', 'secret'], commands=['read_binary'], requires=[], limited=True)
        self.assertEqual(limited['missing'], ['secret'])
        self.assertEqual(limited['subset'], 'limited')
        self.assertIn('unimplemented_operations_refused', limited['limitations'])
        value['objects'][0]['origin'] = 'reconstructed'
        value['read'] = []
        value['coverage'] = 'unavailable'
        with self.assertRaises(capture.Invalid):
            profile.from_capture(value, ['message'], commands=['read_binary'], requires=[])
        synthetic = profile.synthetic('type4', [capture.item('message', data=b'test', origin='generated')],
                                      commands=['read_binary'], requires=['short_apdu'])
        self.assertTrue(synthetic['synthetic'])
        self.assertEqual(synthetic['sources'], [])
        self.assertEqual(synthetic['objects'][0]['origin'], 'generated')

    def test_capability_gate_and_strict_validation(self):
        value = profile.from_capture(self.captured(), ['message'], commands=['read_binary'], requires=['short_apdu'])
        capabilities = card_capabilities.collect(lambda *args: (_ for _ in ()).throw(RuntimeError()))
        self.assertTrue(profile.compatibility(value, capabilities)['compatible'])
        self.assertFalse(profile.compatibility(value, capabilities)['qualified'])
        value['requires'] = ['uid_control']
        self.assertFalse(profile.compatibility(value, capabilities)['compatible'])
        for field, invalid in [('schema_version', 2), ('revision', True), ('credentials', ['../key']), ('extra', 1)]:
            altered = copy.deepcopy(value)
            altered[field] = invalid
            with self.subTest(field=field), self.assertRaises(capture.Invalid):
                profile.check(altered)
        capabilities['capabilities'][0]['extra'] = 1
        with self.assertRaises(ValueError):
            card_capabilities.check(capabilities)


if __name__ == '__main__':
    unittest.main()
