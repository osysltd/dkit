"""Native import checks precede writes and preserve exact accepted image bytes."""
import json
import pathlib
import sys
import tempfile
import unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import capture, chameleon_import as native, desfire_image as df, emv_image as emv, origins


def classic():
    value = bytearray(1024)
    for offset in range(48, 1024, 64):
        value[offset:offset + 16] = bytes.fromhex('FFFFFFFFFFFFFF078069FFFFFFFFFFFF')
    return bytes(value)


def desfire():
    version = bytearray(28)
    version[3], version[5] = 1, 0x18
    return df.build({'version': version, 'generation': 1, 'picc': {'keys': 1, 'keyvalues': [bytes(16)]},
                     'apps': [{'aid': [1, 0, 0], 'keys': 1, 'files': [
                         {'no': 1, 'type': 0, 'mode': 0, 'size': 1, 'data': b'A', 'access': [0xEE, 0xEE]}]}]})


class Import(unittest.TestCase):
    def test_classic_provenance_and_damage(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / 'card.bin'
            path.write_bytes(classic())
            data, provenance = native.load(path, 'MF_CLASSIC_1K', 1024)
            self.assertEqual((data, provenance), (classic(), 'format_validated_origin_unknown'))
            bad = bytearray(data)
            bad[54] ^= 1
            path.write_bytes(bad)
            with self.assertRaises(ValueError): native.load(path, 'MF_CLASSIC_1K', 1024)
            kinds = ['read'] * 1024
            kinds[54:57] = ['unread'] * 3
            origins.save(str(path), bad, kinds, 'synthetic')
            self.assertEqual(native.load(path, 'MF_CLASSIC_1K', 1024)[1], 'origins_verified')
            meta = pathlib.Path(str(path) + '.meta.json')
            value = json.loads(meta.read_text())
            value['sha256'] = '0' * 64
            meta.write_text(json.dumps(value))
            with self.assertRaises(ValueError): native.load(path, 'MF_CLASSIC_1K', 1024)
            self.assertEqual(path.read_bytes(), bad)

    def test_capture_integrity_and_links(self):
        with tempfile.TemporaryDirectory() as root:
            record = capture.make('chameleon', 'mifare_classic', ['memory'], [capture.item('memory', data=classic())],
                                  discovered=['memory'], read=['memory'])
            manifest = capture.save(root, record, [('native_image', classic(), 'application/octet-stream')])
            saved = capture.load(manifest)
            path = pathlib.Path(manifest).parent / saved['artifacts'][0]['path']
            self.assertEqual(native.load(path, 'MF_CLASSIC_1K', 1024)[1], 'capture_verified')
            link = pathlib.Path(root) / 'link.bin'
            link.symlink_to(path)
            with self.assertRaises(ValueError): native.load(link, 'MF_CLASSIC_1K', 1024)
            path.write_bytes(bytes(1024))
            with self.assertRaises(ValueError): native.load(path, 'MF_CLASSIC_1K', 1024)

    def test_desfire_layout_is_not_silently_normalized(self):
        data = desfire()
        native.validate(data, 'MF_DESFIRE_4KEV1')
        for offset, value in ((0, 0), (32, 21), (df.APP_ADDR + 6, 0), (df.MAP_ADDR, 0), (55, 0)):
            bad = bytearray(data)
            bad[offset] = value
            with self.subTest(offset=offset), self.assertRaises(ValueError): native.validate(bad, 'MF_DESFIRE_4KEV1')
        app = df.APP_ADDR + df.APP_SIZE
        block = data[app + 7]
        address = df.HEAP_ADDR + (block - 1) * df.BLOCK_SIZE
        for offset, value in ((address, block), (address + 10, 1)):
            bad = bytearray(data)
            bad[offset] = value
            with self.assertRaises(ValueError): native.validate(bad, 'MF_DESFIRE_4KEV1')
        with self.assertRaises(ValueError): native.validate(data, 'MF_DESFIRE_4KEV2')

    def test_existing_native_file_types_remain_importable(self):
        version = bytearray(28)
        version[3], version[5] = 0x12, 0x18
        files = [{'no': 0, 'type': 0, 'size': 64, 'data': bytes(64)},
                 {'no': 1, 'type': 1, 'size': 33, 'data': bytes(33)},
                 {'no': 2, 'type': 2, 'value': {'current': 0, 'lower': -5, 'upper': 100, 'credit': 0, 'limited': 0}},
                 {'no': 3, 'type': 3, 'record': {'size': 4, 'max': 2, 'count': 1}},
                 {'no': 4, 'type': 4, 'record': {'size': 4, 'max': 3, 'count': 0}}]
        image = df.build({'version': version, 'generation': 2, 'picc': {'keys': 1},
                          'apps': [{'aid': [1, 0, 0], 'keys': 1, 'files': files}]})
        native.validate(image, 'MF_DESFIRE_4KEV2')

    def test_read_phase_bytes_and_type2_checks(self):
        image = emv.build([{'aid': 'A000000003', 'answer': '6F00', 'options': '7700', 'records': {'1.1': '7000'}}])
        native.validate(image, 'EMV_REPLAY')
        bad = bytearray(image)
        bad[emv.PPSE_OFFSET + 2] = 255
        with self.assertRaises(ValueError): native.validate(bad, 'EMV_REPLAY')
        tag = bytearray(540)
        tag[:9] = bytes.fromhex('041122BF3344556644')
        native.validate(tag, 'NTAG215')
        tag[3] ^= 1
        with self.assertRaises(ValueError): native.validate(tag, 'NTAG215')
        with self.assertRaises(ValueError): native.validate(bytes(32), 'UNRECOGNIZED')
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / 'emv.bin'
            path.write_bytes(image)
            self.assertEqual(native.load(path, 'EMV_REPLAY', 8192)[0], image)


if __name__ == '__main__':
    unittest.main()
