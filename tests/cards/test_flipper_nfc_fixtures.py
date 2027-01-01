import contextlib
import io
import json
import tempfile
import unittest
from functools import reduce
from operator import xor
from pathlib import Path
from unittest.mock import patch

import flipper_nfc as nfc
from lib.cards import ndef, nfc_doctor_rf


FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
TYPE2 = {
    'mifare_ultralight': 16, 'mifare_ultralight_c': 48,
    'mifare_ultralight_ev1_mf0ul11': 20, 'mifare_ultralight_ev1_mf0ulh11': 20,
    'mifare_ultralight_ev1_mf0ul21': 41, 'mifare_ultralight_ev1_mf0ulh21': 41,
    'ntag_203': 42, 'ntag_213': 45, 'ntag_215': 135, 'ntag_216': 231,
    'ntag_i2c_1k': 231, 'ntag_i2c_2k': 485, 'ntag_i2c_plus_1k': 236, 'ntag_i2c_plus_2k': 492,
}
CLASSIC = {
    'mifare_classic_mini': ('MINI', 20, 4),
    'mifare_classic_1k_4b_uid': ('1K', 64, 4), 'mifare_classic_1k_7b_uid': ('1K', 64, 7),
    'mifare_classic_4k_4b_uid': ('4K', 256, 4), 'mifare_classic_4k_7b_uid': ('4K', 256, 7),
}
VICINITY = {
    'iso15693_3': ('ISO15693-3', 32, 0, 0), 'icode_slix': ('SLIX', 32, 1, 2),
    'icode_slix_2': ('SLIX', 80, 1, 1), 'icode_slix_s': ('SLIX', 40, 2, 0),
    'icode_slix_l': ('SLIX', 8, 3, 0),
}
FELICA = {'felica_lite': 0xF0, 'felica_lite_s': 0xF1, 'felica_link_lite_s_mode': 0xF2}


def fixture(name):
    return nfc.read_definition(FIXTURES / f'{name}.nfc')


class FlipperFixtures(unittest.TestCase):
    def test_inventory_and_unique_synthetic_uids(self):
        names = set(TYPE2) | set(CLASSIC) | set(VICINITY) | set(FELICA) | {'type_4_tag'}
        actual = {path.stem for path in FIXTURES.glob('*.nfc')}
        self.assertEqual(actual, names)
        uids = set()
        for path in FIXTURES.glob('*.nfc'):
            with self.subTest(path=path.name):
                self.assertRegex(path.stem, r'^[a-z0-9]+(?:_[a-z0-9]+)*$')
                self.assertNotIn(b'\r', path.read_bytes())
                uid = nfc.as_bytes(nfc.read_definition(path)['UID'])
                self.assertNotIn(uid, uids)
                uids.add(uid)

    def test_type2_pages_identity_and_ndef(self):
        for name, count in TYPE2.items():
            with self.subTest(name=name):
                fields = fixture(name)
                self.assertEqual(fields['Device type'], 'NTAG/Ultralight')
                self.assertEqual((int(fields['Pages total']), int(fields['Pages read'])), (count, count))
                self.assertEqual(len(nfc.as_bytes(fields['Signature'])), 32)
                self.assertEqual(len(nfc.as_bytes(fields['Mifare version'])), 8)
                uid = nfc.as_bytes(fields['UID'])
                memory = nfc.memory(fields, 'Page', count, 4)
                if name.startswith('ntag_i2c'):
                    self.assertEqual(memory[:7], uid)
                else:
                    self.assertEqual(memory[:3] + memory[4:8], uid)
                    self.assertEqual(memory[3], reduce(xor, uid[:3], 0x88))
                    self.assertEqual(memory[8], reduce(xor, uid[3:]))
                data = nfc.type2_expected(fields)
                self.assertEqual(data, memory[:len(data)])
                message = ndef.find(data[16:]).message
                self.assertIsNone(ndef.records(message)[1])

    def test_classic_blocks_and_uid(self):
        for name, (model, count, size) in CLASSIC.items():
            with self.subTest(name=name):
                fields = fixture(name)
                self.assertEqual(fields['Device type'], 'Mifare Classic')
                self.assertEqual(fields['Mifare Classic type'], model)
                uid = nfc.as_bytes(fields['UID'])
                self.assertEqual(len(uid), size)
                data = nfc.memory(fields, 'Block', count, 16)
                self.assertEqual(data[:size], uid)
                self.assertTrue(any(data[16:32]))
                if size == 4:
                    self.assertEqual(data[4], reduce(xor, uid))

    def test_vicinity_block_geometry_and_variant(self):
        for name, (protocol, count, variant, indicator) in VICINITY.items():
            with self.subTest(name=name):
                fields = fixture(name)
                self.assertEqual(fields['Device type'], protocol)
                size = nfc.as_bytes(fields['Block Size'])[0]
                self.assertEqual(int(fields['Block Count']), count)
                self.assertEqual(len(nfc.as_bytes(fields['Data Content'])), count * size)
                self.assertEqual(len(nfc.as_bytes(fields['Security Status'])), count)
                uid = nfc.as_bytes(fields['UID'])
                self.assertEqual((len(uid), uid[2], (uid[3] >> 3) & 3), (8, variant, indicator))

    def test_felica_uses_lite_layout(self):
        for name, ic_type in FELICA.items():
            with self.subTest(name=name):
                fields = fixture(name)
                self.assertEqual(fields['Device type'], 'FeliCa')
                self.assertEqual(fields['UID'], fields['Manufacture id'])
                self.assertEqual(nfc.as_bytes(fields['Manufacture parameter'])[1], ic_type)
                self.assertEqual((fields['Blocks total'], fields['Blocks read']), ('28', '28'))
                self.assertEqual(nfc.memory(fields, 'Block', 28, 18)[20 * 18 + 2:20 * 18 + 4], b'\x88\xb4')

    def test_type4_combines_all_ndef_lines(self):
        fields = fixture('type_4_tag')
        self.assertEqual(fields['Device type'], 'Type 4 Tag')
        self.assertEqual(nfc.as_bytes(fields['SAK']), b'\x20')
        message = nfc.type4_expected(fields)
        self.assertIsNone(ndef.records(message)[1])
        with self.assertRaisesRegex(ValueError, 'length disagrees'):
            nfc.type4_expected({**fields, 'NDEF Data Size': '1'})

    def test_readback_uses_selected_definition_and_rejects_mismatch(self):
        cases = {'ntag_213': 'Page 4', 'mifare_classic_mini': 'Block 1',
                 'iso15693_3': 'Data Content', 'felica_lite_s': 'Block 0', 'type_4_tag': 'NDEF Data'}
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            observed = Path(folder) / 'observed.json'
            for name, field in cases.items():
                with self.subTest(name=name):
                    path = FIXTURES / f'{name}.nfc'
                    definition = nfc.read_definition(path)
                    readback = {key: definition[key] for key in ('UID', field)}
                    observed.write_text(json.dumps(readback), encoding='ascii')
                    args = [str(path), '--observed', str(observed)]
                    self.assertEqual(nfc.main(args), 0)
                    value = nfc.as_bytes(readback[field])
                    readback[field] = (bytes([value[0] ^ 1]) + value[1:]).hex()
                    observed.write_text(json.dumps(readback), encoding='ascii')
                    self.assertEqual(nfc.main(args), 1)
        with self.assertRaisesRegex(ValueError, 'at least one other field'):
            nfc.compare_observations(definition, {'UID': definition['UID']})

    def test_live_reader_receives_bytes_from_the_definition(self):
        type2 = fixture('ntag_213')
        type4 = fixture('type_4_tag')
        with (
            patch.object(nfc_doctor_rf, 'read_phone_type2', return_value=None) as phone,
            patch.object(nfc_doctor_rf, 'proxmark_read', return_value='ndef_mismatch') as proxmark,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertIsNone(nfc.live_read(type2, 'phone', None, 15))
            self.assertEqual(phone.call_args.args[0], nfc.type2_expected(type2))
            with self.assertRaisesRegex(ValueError, 'NTAG I2C'):
                nfc.live_read(fixture('ntag_i2c_2k'), 'phone', None, 15)
            self.assertEqual(nfc.live_read(type4, 'proxmark', '/dev/fixture', 15), 'ndef_mismatch')
            self.assertEqual(proxmark.call_args.args[2], nfc.as_bytes(type4['NDEF Data']))

    def test_chameleon_type4_uses_cards_and_compares_fixture_bytes(self):
        fields = fixture('type_4_tag')
        with (
            patch.object(nfc.subprocess, 'run') as read,
            patch.object(nfc_doctor_rf, 'comparison', return_value=None) as compare,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertIsNone(nfc.live_read(fields, 'chameleon', '/dev/fixture', 10))
            self.assertEqual(read.call_args.args[0][3:], ['read', '--backend', 'chameleon', '--profile', 'type4',
                                                       '--seconds', '10', '--json', '--port', '/dev/fixture'])
            self.assertEqual(compare.call_args.args[2], nfc.as_bytes(fields['NDEF Data']))


if __name__ == '__main__':
    unittest.main()
