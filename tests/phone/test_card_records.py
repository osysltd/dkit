"""Reports consume validated card records without exposing private values."""
import copy
import json
import pathlib
import sys
import tempfile
import unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import capture, profile
from lib.reports import results
from lib.session import Damaged


class Records(unittest.TestCase):
    def test_plus_inventory_is_not_reported_as_authenticated_sl3_read(self):
        with tempfile.TemporaryDirectory() as root:
            value = capture.make('proxmark', 'mifare_plus_inventory', ['version'],
                                 [capture.item('version', data=b'PRIVATE VERSION')],
                                 discovered=['version'], read=['version'])
            result = results.read(capture.save(root, value))
            self.assertEqual(result.application_results[0]['kind'], 'mifare_plus_inventory')
            public = json.dumps(result.application_results + result.observations)
            self.assertNotIn(b'PRIVATE VERSION'.hex(), public)
            self.assertNotIn('mifare_plus_sl3', public)

    def test_document_inspection_preserves_kind_and_only_publishes_aggregate(self):
        for state, read_count in (('complete', 3), ('partial', 2), ('unavailable', 0)):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as root:
                identifiers = ['application', 'card_access', 'access_variants']
                if state == 'unavailable':
                    objects = [capture.item(key, coverage='unavailable', origin='unread', reason='not_observed')
                               for key in identifiers]
                else:
                    objects = [capture.item('application', value={'icao': True, 'label': 'PRIVATE LABEL'}),
                               capture.item('card_access', data=b'PRIVATE METADATA',
                                            coverage='partial' if state == 'partial' else 'complete',
                                            reason='read_interrupted' if state == 'partial' else None),
                               capture.item('access_variants', value=['PRIVATE VARIANT']) if state == 'complete' else
                               capture.item('access_variants', coverage='unavailable', origin='unread', reason='not_parsed')]
                observed = identifiers[:read_count]
                value = capture.make('pcsc', 'document_inspection', identifiers, objects,
                                     discovered=observed, read=observed)
                result = results.read(capture.save(root, value))
                self.assertEqual(result.application_results, [{'alias': 'application_1', 'kind': 'document_inspection',
                                 'coverage': state, 'objects_read': read_count, 'objects_total': 3}])
                public = json.dumps(result.application_results + result.observations)
                for private in ('PRIVATE LABEL', 'PRIVATE METADATA', 'PRIVATE VARIANT', b'PRIVATE METADATA'.hex()):
                    self.assertNotIn(private, public)

    def test_application_details_use_safe_aliases(self):
        with tempfile.TemporaryDirectory() as root:
            first, second = 'application.a000000003', 'application.a000000004'
            value = capture.make('5555444433332222', 'card_inventory', [first, second], [
                capture.item(first, value={'number': '5555444433332222', 'label': 'PRIVATE NAME'}),
                capture.item(second, coverage='unavailable', origin='unread', reason='access_refused')],
                discovered=[first, second], read=[first])
            result = results.read(capture.save(root, value))
            self.assertIsNone(result.source)
            self.assertEqual(len(result.application_results), 2)
            self.assertEqual([item['coverage'] for item in result.application_results], ['complete', 'unavailable'])
            public = json.dumps(result.application_results + result.observations)
            for secret in ('5555444433332222', 'PRIVATE NAME', 'a000000003', 'a000000004'):
                self.assertNotIn(secret, public)
            scoped = [item for item in result.observations if item['code'] == 'application.objects_read']
            self.assertEqual([item['scope'] for item in scoped], ['application_1', 'application_2'])

    def test_capture_summary_comparison_and_catalog(self):
        with tempfile.TemporaryDirectory() as root:
            value = capture.make('pcsc', 'type4', ['message'], [capture.item('message', data=b'PRIVATE', stability='stable')],
                                 discovered=['message'], read=['message'])
            first = capture.save(pathlib.Path(root) / 'captures', value)
            changed = copy.deepcopy(value)
            changed['id'] = '1' * 32
            changed['objects'][0] = capture.item('message', data=b'CHANGED', stability='stable')
            second = capture.save(pathlib.Path(root) / 'captures', changed)
            a, b = results.read(first), results.read(second)
            self.assertEqual(a.format, 'card_capture')
            self.assertNotIn('PRIVATE', json.dumps(a.observations))
            self.assertNotIn(b'PRIVATE'.hex(), json.dumps(a.observations))
            self.assertEqual(results.compare(a, b).changed, ['message'])
            self.assertEqual(len([r for r, _ in results.catalog(root) if r.format == 'card_capture']), 2)
            changed['application']['kind'] = 'other'
            changed['id'] = '2' * 32
            third = capture.save(pathlib.Path(root) / 'captures', changed)
            with self.assertRaises(Damaged):
                results.compare(a, results.read(third))

    def test_profile_summary_and_invalid_version(self):
        with tempfile.TemporaryDirectory() as root:
            value = profile.synthetic('type4', [capture.item('message', data=b'PRIVATE', origin='generated')],
                                      commands=['read_binary'], requires=['short_apdu'])
            path = profile.save(pathlib.Path(root) / 'profiles', value)
            result = results.read(path)
            self.assertEqual(result.format, 'nfc_profile')
            self.assertNotIn(b'PRIVATE'.hex(), json.dumps(result.observations))
            self.assertEqual(len(results.catalog(root)), 1)
            value['schema_version'] = 999
            pathlib.Path(path).write_text(json.dumps(value))
            with self.assertRaises(Damaged):
                results.read(path)


if __name__ == '__main__':
    unittest.main()
