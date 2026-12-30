"""Reported DESFire facts, explicit inventory gaps and non-secret comparison."""
import copy
import pathlib
import sys
import tempfile
import unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import capture, chameleon_capture, desfire


class Chip:
    def key_settings(self): return bytes((15, 1))
    def file_ids(self): return [1, 2]
    def file_settings(self, number):
        return {'type': 0, 'mode': 0, 'access': bytes((0xEE, 0xEE)), 'size': 0} if number == 1 else None
    def select(self, aid): return bytes(aid) != bytes((2, 0, 0))


class Metadata(unittest.TestCase):
    def test_read_value_requires_exact_native_width(self):
        for raw in (b'', bytes(3), bytes(5)):
            chip = desfire.Card(lambda ins, data: (raw, 0))
            with self.subTest(length=len(raw)):
                self.assertIsNone(chip.read_value(1))
        self.assertEqual(desfire.Card(lambda ins, data: (bytes(4), 0)).read_value(1), 0)
        self.assertEqual(desfire.Card(lambda ins, data: (b'\xff' * 4, 0)).read_value(1), -1)

    def test_reported_ev3_is_separate_from_emulator_subset(self):
        version = bytearray(28)
        version[3], version[5] = 0x33, 0x18
        value, _ = desfire.reveal(Chip(), version, b'\x03\x44', b'', [])
        self.assertEqual(value['generation'], 2)
        self.assertEqual(value['reported_generation'], 'ev3')
        self.assertEqual(value['generation_source'], 'get_version')
        self.assertEqual(value['emulator_subset'], 'desfire_ev2_subset')
        self.assertEqual(value['capacity_code'], 0x18)
        self.assertEqual(value['capacity_estimate_bytes'], 4096)
        value, _ = desfire.reveal(Chip(), b'', b'', b'', [])
        self.assertIsNone(value['reported_generation'])
        self.assertIsNone(value['capacity_estimate_bytes'])

    def test_failed_inventory_keeps_requested_identifiers(self):
        value, _ = desfire.reveal(Chip(), bytes(28), b'', b'', [bytes((1, 0, 0)), bytes((2, 0, 0))])
        self.assertEqual(value['requested_apps'], [(1, 0, 0), (2, 0, 0)])
        self.assertEqual(value['unavailable_apps'][0]['aid'], (2, 0, 0))
        app = value['apps'][0]
        self.assertEqual(app['requested_files'], [1, 2])
        self.assertEqual(app['unavailable_files'][0]['no'], 2)
        self.assertEqual(app['files'][0]['data'], b'')
        self.assertTrue(app['files'][0]['data_read'])

    def test_observed_file_data_compare_without_secret_values(self):
        value = {'reported_generation': 'ev3', 'generation': 2, 'emulator_subset': 'desfire_ev2_subset',
                 'apps': [{'aid': [1, 0, 0], 'keys_known': True, 'keys': 1, 'keytype': 0,
                           'keyvalues': [bytes.fromhex('0123456789abcdef')],
                           'files': [{'no': 1, 'type': 0, 'size': 1, 'data': b'A', 'data_read': True}]}]}
        with tempfile.TemporaryDirectory() as root:
            a, _ = chameleon_capture.preserve(root, 'desfire', value)
            changed = copy.deepcopy(value)
            changed['apps'][0]['files'][0]['data'] = b'B'
            b, _ = chameleon_capture.preserve(root, 'desfire', changed)
            first, second = capture.load(a), capture.load(b)
            self.assertIn('metadata.apps.0.files.0.data', capture.compare(first, second)['changed'])
            self.assertNotIn('0123456789abcdef', pathlib.Path(a).read_text())
            generation = next(obj for obj in first['objects'] if obj['id'] == 'metadata.generation')
            self.assertEqual(generation['origin'], 'generated')


if __name__ == '__main__':
    unittest.main()
