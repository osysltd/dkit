"""Native descriptors consume heap but are not charged to DESFire card capacity."""
import copy
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import chameleon_import, desfire_image as image, profile_eligibility
from test_profile_eligibility import observed_desfire


def sized_files(*sizes):
    card = observed_desfire()
    app = card['apps'][0]
    template = app['files'][0]
    app['files'] = []
    app['requested_files'] = list(range(len(sizes)))
    for number, size in enumerate(sizes):
        file = copy.deepcopy(template)
        file.update(no=number, size=size, data=bytes(size),
                    settings_raw=bytes.fromhex('0000EEEE') + size.to_bytes(3, 'little'))
        app['files'].append(file)
    return card


class Accounting(unittest.TestCase):
    def test_descriptor_is_allocated_but_uncharged(self):
        data = image.build(sized_files(3))
        self.assertEqual(data[55], 2, 'only one app key block and one data block are charged')
        chameleon_import.validate(data, 'MF_DESFIRE_4KEV1')

    def test_complete_metadata_cannot_exceed_declared_capacity(self):
        card = sized_files(3000, 3000)
        self.assertFalse(profile_eligibility.desfire(card)['eligible'])
        with self.assertRaises(ValueError):
            image.build(card)

    def test_import_uses_firmware_descriptor_accounting(self):
        data = bytearray(image.build(sized_files(3)))
        data[55] = 2
        chameleon_import.validate(data, 'MF_DESFIRE_4KEV1')

    def test_exact_capacity_and_one_block_over(self):
        data = image.build(sized_files(151 * image.BLOCK_SIZE))
        self.assertEqual(data[55], data[54])
        chameleon_import.validate(data, 'MF_DESFIRE_4KEV1')
        with self.assertRaises(ValueError):
            image.build(sized_files(151 * image.BLOCK_SIZE + 1))


if __name__ == '__main__':
    unittest.main()
