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
        payload = fields((9, b'Test device'), (0xFF, b'\x06\x00\x03\x00\x80'))
        info = ble.advertised(payload)
        table = ble.Table()
        key = ('00:00:5e:00:53:01', False)
        table.update(key, -40, info=info, now=1)
        self.assertIn('Swift Pair', ble.label(table.devices[key]))
        packet = bytes([0, len(payload) + 6]) + bytes.fromhex('0153005e0000') + payload
        dongle = radio.Table()
        dongle.add(packet, -40, now=1)
        self.assertIn('Swift Pair', ble.label(dongle.devices[key]))
        report = type('Report', (), {'add': lambda s, line: s.lines.append(line)})()
        report.lines = []
        ble.announced(report, info)
        self.assertIn('Microsoft Swift Pair', '\n'.join(report.lines))
        self.assertIn('not authenticate', '\n'.join(report.lines))

    def test_saved_scan_round_trip_retains_format_evidence_without_new_required_fields(self):
        info = self.info(6, b'\x03\x00\x80')
        restored = ble.unpack(json.loads(json.dumps(ble.pack(info))))
        self.assertEqual(ads.classify(info), ads.classify(restored))


if __name__ == '__main__':
    unittest.main()
