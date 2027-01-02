"""Shared advertisement format hints on synthetic packets; no radio or third-party code."""
import json
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import advertisements as ads, ble, radio


def fields(*values):
    return b''.join(bytes([len(value) + 1, kind]) + value for kind, value in values)


class Advertisements(unittest.TestCase):
    def info(self, maker=None, value=b'', services=(), data=None):
        return {'makers': {} if maker is None else {maker: value}, 'services': list(services), 'data': data or {}}

    def test_normal_fast_pair_is_a_format_hint_not_a_spam_or_identity_verdict(self):
        result = ads.classify(self.info(data={0xFE2C: b'\x11\x22\x33'}))
        self.assertEqual([r['family'] for r in result], ['fast_pair'])
        self.assertIn('three-byte Model ID', result[0]['evidence'])
        self.assertNotIn('spam', json.dumps(result).lower())
        self.assertNotIn('attack', json.dumps(result).lower())
        hint = ads.classify(self.info(services=['0000fe2c-0000-1000-8000-00805f9b34fb']))[0]
        self.assertIn('not verified', hint['evidence'])

    def test_swift_pair_header_requires_vendor_framing_and_payload_bounds(self):
        self.assertEqual(ads.classify(self.info(6, b'\x03\x00\x80'))[0]['family'], 'swift_pair')
        for value in (b'', b'\x03', b'\x03\x00', b'\x03\x00\x7f', b'\x03\x03\x80', b'\x03\x01\x80'):
            self.assertEqual(ads.classify(self.info(6, value)), [], value)
        self.assertEqual(ads.classify(self.info(0x004C, b'\x03\x00\x80')), [])

    def test_apple_hint_needs_complete_known_tlv_frames(self):
        self.assertEqual(ads.classify(self.info(0x004C, b'\x10\x02ab'))[0]['family'], 'apple_continuity')
        for value in (b'\x10', b'\x10\x00', b'\x10\x03ab', b'\x10\x01a\x07', b'\x22\x01a'):
            self.assertEqual(ads.classify(self.info(0x004C, value)), [], value)

    def test_apple_type_hints_keep_the_family_and_do_not_decode_contents(self):
        value = b'\x05\x01a\x07\x01b\x0f\x01c\x10\x01d\x0f\x01e'
        result = ads.classify(self.info(0x004C, value))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['family'], 'apple_continuity')
        for name in ('AirDrop', 'Proximity Pair', 'Nearby Action', 'Nearby Info'):
            self.assertIn(name, result[0]['label'])
        self.assertEqual(result[0]['label'].count('Nearby Action'), 1)
        self.assertIn('contents not interpreted', result[0]['evidence'])
        self.assertEqual(ads.classify(self.info(0x004C, value + b'\x07')), [])
        self.assertEqual(ads.classify(self.info(0x0075, value)), [])

    def test_samsung_easysetup_hints_require_complete_distinct_framing(self):
        buds = bytes((0x42, 9, 0x81, 2, 0x14, 0x15, 3, 0x21, 1, 9,
                      0, 0, 1, 0, 6, 0x3C, 0x94, 0x8E, 0, 0, 0, 0, 0xC7, 0))
        watch = bytes((1, 0, 2, 0, 1, 1, 0xFF, 0, 0, 0x43, 0))
        for value, name, variable in ((buds, 'Buds', {10, 11, 13}), (watch, 'Watch', {10})):
            result = ads.classify(self.info(0x0075, value))
            self.assertEqual(result[0]['family'], 'samsung_easysetup')
            self.assertIn(name, result[0]['label'])
            self.assertIn('compatible', result[0]['label'])
            self.assertEqual(ads.classify(self.info(0x004C, value)), [])
            self.assertEqual(ads.classify(self.info(0x0075, value + b'\0')), [])
            for length in range(len(value)):
                self.assertEqual(ads.classify(self.info(0x0075, value[:length])), [], length)
            for offset in range(len(value)):
                changed = bytearray(value)
                changed[offset] ^= 0x80
                self.assertEqual(bool(ads.classify(self.info(0x0075, changed))), offset in variable, offset)

    def test_lovespouse_hint_checks_both_observed_frames_without_command_decoding(self):
        body = bytes((0x6D, 0xB6, 0x43, 0xCE, 0x97, 0xFE, 0x42, 0x7C)) + bytes(3)
        wrapped = bytes((0xFF, 0xFF, 0)) + body + bytes((3, 3, 0x8F, 0xAE))
        for value in (body, wrapped):
            result = ads.classify(self.info(0x00FF, value))
            self.assertEqual(result[0]['family'], 'lovespouse')
            self.assertEqual(result[0]['label'], 'LoveSpouse-compatible framing')
            self.assertIn('command not interpreted', result[0]['evidence'])
            for length in range(len(value)):
                self.assertEqual(ads.classify(self.info(0x00FF, value[:length])), [], length)
            self.assertEqual(ads.classify(self.info(0x00FF, value + b'\0')), [])
            self.assertEqual(ads.classify(self.info(0x0075, value)), [])
            changed = bytearray(value)
            changed[0] ^= 1
            self.assertEqual(ads.classify(self.info(0x00FF, changed)), [])

    def test_manufacturer_format_inputs_are_bounded_and_bytes_only(self):
        for value in (None, '100161', [0x10, 1, 0], 1, b'\x10\xfb' + bytes(251)):
            for maker in (0x004C, 0x0075, 0x00FF, 6):
                self.assertEqual(ads.classify(self.info(maker, value)), [], (maker, type(value)))
        result = ads.classify(self.info(0x004C, memoryview(b'\x10\x01a')))
        self.assertEqual(result[0]['family'], 'apple_continuity')

    def test_flipper_service_cannot_authenticate_a_sender(self):
        result = ads.classify(self.info(services=[0x3082]))[0]
        self.assertIn('unverified', result['evidence'])
        self.assertEqual(result['label'], 'Flipper-compatible service')

    def test_unknown_and_truncated_packets_remain_safe(self):
        self.assertEqual(ads.classify(self.info(0x0075, b'unknown')), [])
        rng = random.Random(7)
        for length in range(32):
            for _ in range(12):
                result = ads.classify(ble.advertised(rng.randbytes(length)))
                self.assertIsInstance(result, list)

    def test_shared_parser_labels_named_devices_in_both_tables_and_reports(self):
        samples = ((6, b'\x03\x00\x80', 'Microsoft Swift Pair'),
                   (0x004C, b'\x0f\x01a', 'Nearby Action'),
                   (0x0075, bytes((1, 0, 2, 0, 1, 1, 0xFF, 0, 0, 0x43, 0)), 'EasySetup-compatible (Watch)'),
                   (0x00FF, bytes((0x6D, 0xB6, 0x43, 0xCE, 0x97, 0xFE, 0x42, 0x7C)) + bytes(3), 'LoveSpouse'))
        for maker, body, label in samples:
            payload = fields((9, b'A'), (0xFF, maker.to_bytes(2, 'little') + body))
            info = ble.advertised(payload)
            table = ble.Table()
            key = ('00:00:5e:00:53:01', False)
            table.update(key, -40, info=info, now=1)
            self.assertIn(label, ble.label(table.devices[key]))
            packet = bytes([0, len(payload) + 6]) + bytes.fromhex('0153005e0000') + payload
            dongle = radio.Table()
            dongle.add(packet, -40, now=1)
            self.assertIn(label, ble.label(dongle.devices[key]))
            report = type('Report', (), {'add': lambda s, line: s.lines.append(line)})()
            report.lines = []
            ble.announced(report, info)
            self.assertIn(label, '\n'.join(report.lines))
            self.assertIn('not authenticate', '\n'.join(report.lines))

    def test_saved_scan_round_trip_retains_format_evidence_without_new_required_fields(self):
        info = self.info(6, b'\x03\x00\x80')
        restored = ble.unpack(json.loads(json.dumps(ble.pack(info))))
        self.assertEqual(ads.classify(info), ads.classify(restored))

    def test_malformed_service_and_top_level_fields_stay_unclassified(self):
        for value in (None, [], {'services': None}, {'makers': []}, {'data': []},
                      self.info(data={0xFE2C: None})):
            with self.subTest(value=value):
                result = ads.classify(value)
                self.assertIsInstance(result, list)
                if isinstance(value, dict) and value.get('data') == {0xFE2C: None}:
                    self.assertNotIn('three-byte Model ID', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
