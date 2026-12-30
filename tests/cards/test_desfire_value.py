"""DESFire value bounds and live credit occupy different native fields."""
import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import desfire_image as image
from test_profile_eligibility import observed_desfire


VALUE = {'lower': -100, 'upper': 2000, 'current': 750, 'credit': 80, 'limited': 1}


def addresses(data):
    descriptor = image.HEAP_ADDR + (data[image.APP_ADDR + image.APP_SIZE + 7] - 1) * image.BLOCK_SIZE
    payload = image.HEAP_ADDR + (data[descriptor + 8] - 1) * image.BLOCK_SIZE
    return descriptor, payload


class ValueLayout(unittest.TestCase):
    def card(self):
        card = observed_desfire(2)
        card['apps'][0]['files'][0]['value'] = dict(VALUE)
        return card

    def test_descriptor_bounds_are_not_current_value_or_credit(self):
        data = image.build(self.card())
        descriptor, payload = addresses(data)
        self.assertEqual(struct.unpack_from('<iiB', data, descriptor + 11), (-100, 2000, 1))
        self.assertEqual(struct.unpack_from('<iiiii', data, payload), (750, 80, 750, 80, 0))

    def test_parse_reads_current_value_from_data_block_and_preserves_input(self):
        data = bytearray(image.build(self.card()))
        descriptor, payload = addresses(data)
        struct.pack_into('<iiB', data, descriptor + 11, -100, 2000, 1)
        struct.pack_into('<iiiii', data, payload, 750, 80, 999, 44, 12)
        before = bytes(data)
        value = image.parse(data)['apps'][0]['files'][0]['value']
        self.assertEqual(value, VALUE)
        self.assertEqual(bytes(data), before)

    def test_incomplete_legacy_and_invalid_fields_are_rejected(self):
        for value in ({'value': 750, 'limit': 80}, {k: v for k, v in VALUE.items() if k != 'credit'},
                      dict(VALUE, current=None), dict(VALUE, current=True), dict(VALUE, current=2001),
                      dict(VALUE, credit=1 << 31), dict(VALUE, limited=4)):
            card = self.card()
            card['apps'][0]['files'][0]['value'] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                image.build(card)

    def test_signed_boundaries_and_negative_current(self):
        card = self.card()
        value = {'lower': -(1 << 31), 'upper': (1 << 31) - 1, 'current': -37, 'credit': 12, 'limited': 3}
        card['apps'][0]['files'][0]['value'] = value
        self.assertEqual(image.parse(image.build(card))['apps'][0]['files'][0]['value'], value)

    def test_actual_acquisition_exposes_distinct_fields(self):
        from lib.cards import desfire
        raw = bytes.fromhex('0200EEEE') + struct.pack('<iiiB', -100, 2000, 80, 1)
        chip = desfire.Card(lambda ins, data: (raw, 0))
        settings = chip.file_settings(1)
        fake = type('Chip', (), {'key_settings': lambda _: bytes((15, 1)), 'file_ids': lambda _: [1],
                                'file_settings': lambda _, number: settings, 'read_value': lambda _, number: 750})()
        app, _, _ = desfire.app_description(fake, bytes((1, 0, 0)))
        self.assertEqual(app['files'][0]['value'], VALUE)


if __name__ == '__main__':
    unittest.main()
