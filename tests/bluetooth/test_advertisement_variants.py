"""Explicit fixture commands and malformed advertising envelopes; no RF activity."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import advertisement_profiles as profiles, advertisements, ble, gatt
from lib.bluetooth.problems import Invalid

MARKER = '1234abcd'


def fixture(profile, **options):
    return profiles.checked({'profile': profile, **options})


class AdvertisementVariants(unittest.TestCase):
    def test_existing_profiles_remain_and_new_variants_are_explicit(self):
        existing = ('synthetic', 'swift-pair', 'fast-pair', 'apple-nearby-info',
                    'apple-proximity-pair', 'apple-nearby-action', 'samsung-buds', 'samsung-watch', 'name')
        self.assertEqual(profiles.PROFILES[:9], existing)
        self.assertEqual(set(profiles.PROFILES[9:]), {'lovespouse', 'apple-malformed'})

    def test_lovespouse_requires_exact_explicit_command_without_catalogue_default(self):
        for value in ({}, {'command': ''}, {'command': '01'}, {'command': '0102'},
                      {'command': '01020304'}, {'command': 'xx0000'}, {'command': b'\x01\x02\x03'},
                      {'command': '010203', 'envelope': 'unknown'}, {'command': '010203', 'mode': 1},
                      {'command': '010203', 'model': '0102'}, {'command': '010203', 'action': 1}):
            with self.subTest(value=value), self.assertRaises(Invalid):
                fixture('lovespouse', **value)
        for command in ('000000', '010203', 'ffffff', 'aBcDeF'):
            value = fixture('lovespouse', command=command)
            self.assertEqual(value['command'], command.lower())
            self.assertEqual(value['envelope'], 'extended')

    def test_compact_envelope_preserves_command_and_separate_service_and_marker(self):
        value = fixture('lovespouse', command='010203', envelope='compact')
        shown = profiles.frame(value, MARKER)
        self.assertEqual(shown['makers'][0x00FF], bytes.fromhex('6db643ce97fe427c010203'))
        self.assertEqual(shown['makers'][0xFFFF], bytes.fromhex(MARKER))
        self.assertEqual(shown['services'], [gatt.full('ae8f')])
        self.assertEqual(len(shown['primary']), 27)
        parsed = ble.advertised(shown['primary'])
        self.assertIn(0xAE8F, parsed['services'])
        self.assertIn('lovespouse', {row['family'] for row in advertisements.classify(parsed)})

    def test_extended_envelope_is_complete_and_stays_within_legacy_capacity(self):
        shown = profiles.frame(fixture('lovespouse', command='010203', envelope='extended'), MARKER)
        self.assertEqual(shown['makers'][0x00FF], bytes.fromhex('ffff006db643ce97fe427c01020303038fae'))
        self.assertEqual(shown['services'], [])
        self.assertEqual(len(shown['primary']), 30)
        parsed = ble.advertised(shown['primary'])
        self.assertIn('lovespouse', {row['family'] for row in advertisements.classify(parsed)})

    def test_run_marker_never_changes_explicit_fixture_command(self):
        value = fixture('lovespouse', command='010203')
        first, second = (profiles.frame(value, marker) for marker in (MARKER, 'aabbccdd'))
        self.assertEqual(first['makers'][0x00FF], second['makers'][0x00FF])
        self.assertNotEqual(first['makers'][0xFFFF], second['makers'][0xFFFF])
        self.assertNotEqual(first['label'], second['label'])

    def test_malformed_apple_requires_variant_action_and_flags_without_hidden_defaults(self):
        valid = {'variant': 'action-info-tail', 'action': 0, 'flags': 0}
        for value in ({}, {'variant': 'action-info-tail'}, {'variant': 'action-info-tail', 'action': 0},
                      {'action': 0, 'flags': 0}, {**valid, 'variant': 'crash'}, {**valid, 'action': True},
                      {**valid, 'flags': False}, {**valid, 'action': -1}, {**valid, 'action': 256},
                      {**valid, 'flags': 256}, {**valid, 'command': '010203'}, {**valid, 'status': 1}):
            with self.subTest(value=value), self.assertRaises(Invalid):
                fixture('apple-malformed', **value)
        for variant in ('action-info-tail', 'truncated-action'):
            value = fixture('apple-malformed', variant=variant, action=255, flags=255)
            self.assertEqual((value['variant'], value['action'], value['flags']), (variant, 255, 255))

    def test_action_info_tail_is_deliberately_malformed_not_a_crash_verdict(self):
        shown = profiles.frame(fixture('apple-malformed', variant='action-info-tail', action=0, flags=0), MARKER)
        data = shown['makers'][0x004C]
        self.assertEqual(data[:7], bytes.fromhex('0f0500001234ab'))
        self.assertEqual(data[7:11], bytes.fromhex('00001005'))
        self.assertEqual(data[11:], bytes.fromhex(MARKER))
        self.assertLessEqual(len(shown['primary']), 31)
        self.assertEqual(advertisements.classify(ble.advertised(shown['primary'])), [])

    def test_truncated_action_declares_more_than_available_and_keeps_full_marker(self):
        shown = profiles.frame(fixture('apple-malformed', variant='truncated-action', action=0, flags=0), MARKER)
        data = shown['makers'][0x004C]
        self.assertEqual(data[:4], bytes.fromhex('0f070000'))
        self.assertEqual(data[4:], bytes.fromhex(MARKER))
        self.assertEqual(data[1], len(data) - 1)
        self.assertEqual(advertisements.classify(ble.advertised(shown['primary'])), [])

    def test_consent_metadata_covers_single_profiles_and_mixed_playlists(self):
        ordinary = fixture('synthetic')
        special = fixture('lovespouse', command='010203')
        malformed = fixture('apple-malformed', variant='truncated-action', action=0, flags=0)
        self.assertEqual(profiles.required_consents(ordinary), {'emulation'})
        for value in (special, malformed, {'profiles': [ordinary, special]}, {'profiles': [ordinary, malformed]}):
            self.assertEqual(profiles.required_consents(value), {'emulation', 'robustness'})
        self.assertEqual(profiles.required_consents({'profiles': [ordinary, ordinary]}), {'emulation'})

    def test_raw_and_bluez_fields_encode_same_semantic_data(self):
        for value in (fixture('lovespouse', command='010203', envelope='compact'),
                      fixture('lovespouse', command='010203'),
                      fixture('apple-malformed', variant='action-info-tail', action=0, flags=0),
                      fixture('apple-malformed', variant='truncated-action', action=0, flags=0)):
            shown = profiles.frame(value, MARKER)
            properties = profiles.properties(value, 3, lambda signature, data: (signature, data), MARKER)
            parsed = ble.advertised(shown['primary'])
            self.assertEqual({key: data[1] for key, data in properties['ManufacturerData'][1].items()}, parsed['makers'])
            raw_services = {gatt.full('%04x' % service) if isinstance(service, int) else service for service in parsed['services']}
            self.assertEqual(set(properties['ServiceUUIDs'][1]), raw_services)
            self.assertEqual(properties['Type'], ('s', 'broadcast'))

    def test_new_profile_names_obey_existing_utf8_packet_limits(self):
        for name in ('12345678', 'éééé'):
            values = [fixture('lovespouse', command='010203', name=name),
                      fixture('apple-malformed', variant='truncated-action', action=0, flags=0, name=name)]
            for value in values:
                shown = profiles.frame(value, MARKER)
                self.assertLessEqual(len(shown['primary']), 31)
                self.assertLessEqual(len(shown['label'].encode()) + 2, 31)
        for name in ('123456789', 'ééééé'):
            with self.assertRaises(Invalid):
                fixture('lovespouse', command='010203', name=name)


if __name__ == '__main__':
    unittest.main()
