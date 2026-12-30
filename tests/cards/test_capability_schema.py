"""Per-function evidence, limits and passive-query provenance are explicit."""
import copy
import json
import pathlib
import sys
import unittest
from unittest import mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import capabilities as card_capabilities


def query(path, interface, method):
    return {'Daemon': {'GetInterfaceVersion': (5,), 'GetDaemonVersion': (10206,), 'GetAdapters': (['/nfc0'],)},
            'Adapter': {'GetInterfaceVersion': (4,), 'GetSupportedModes': (15,), 'GetSupportedTechs': (3,)}}[interface][method]


class Evidence(unittest.TestCase):
    def test_function_dimensions_and_query_provenance(self):
        value = card_capabilities.collect(query)
        card_capabilities.check(value)
        self.assertEqual(value['schema_version'], 2)
        items = {item['id']: item for item in value['capabilities']}
        card = items['card_emulation']
        self.assertEqual((card['role'], card['technology']), ('listener', 'unknown'))
        self.assertEqual(card['evidence'], 'documented')
        self.assertEqual(card['basis'], 'passive_query')
        self.assertTrue(card['observed'])
        self.assertEqual(card['software_version'], '10206')
        self.assertFalse(card['qualified'])
        self.assertIsNone(card['qualification_reference'])
        self.assertEqual(items['short_apdu']['max_command_bytes'], 261)
        self.assertEqual(items['type4_readonly']['max_application_bytes'], 32765)
        self.assertEqual(items['type4_readonly']['evidence'], 'source')
        for name in ('emulation_nfc_b', 'uid_control', 'ats_control', 'preselection_commands'):
            self.assertEqual(items[name]['status'], 'unknown')
            self.assertIsNone(items[name]['max_command_bytes'])

    def test_unknown_versions_and_private_identity(self):
        facts = {'device_profile': ('DEVICE-SERIAL-1234', 'test'), 'os_build': ('test os', 'test'), 'kernel': ('test kernel', 'test')}
        with mock.patch.object(card_capabilities.session, 'system_facts', return_value=facts):
            value = card_capabilities.collect(lambda *args: (_ for _ in ()).throw(RuntimeError()))
        self.assertNotIn('DEVICE-SERIAL-1234', json.dumps(value))
        self.assertEqual(value['fixture_alias'], 'local_device')
        item = next(item for item in value['capabilities'] if item['id'] == 'card_emulation')
        self.assertFalse(item['observed'])
        self.assertIsNone(item['software_version'])

    def test_strict_evidence_and_qualification(self):
        original = card_capabilities.collect(query)
        for field, value in [('evidence', 'runtime'), ('qualified', True), ('max_command_bytes', True),
                             ('role', 'administrator'), ('reference', ''), ('unrecognized', 1)]:
            changed = copy.deepcopy(original)
            changed['capabilities'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                card_capabilities.check(changed)
        original['schema_version'] = 1
        with self.assertRaises(ValueError):
            card_capabilities.check(original)


if __name__ == '__main__':
    unittest.main()
