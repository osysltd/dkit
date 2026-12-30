"""New native images require observed, representable application state."""
import copy
import importlib.util
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import capture, desfire, emv, profile_eligibility as eligibility
from test_emv_reader import AID, card, field


def chameleon():
    serial = types.ModuleType('serial')
    serial.tools = types.ModuleType('serial.tools')
    serial.tools.list_ports = types.ModuleType('serial.tools.list_ports')
    serial.tools.list_ports.comports = lambda: []
    with mock.patch.dict(sys.modules, {'serial': serial, 'serial.tools': serial.tools,
                                      'serial.tools.list_ports': serial.tools.list_ports}):
        path = ROOT / 'tools/apps/cards/chameleon.py'
        spec = importlib.util.spec_from_file_location('eligibility_chameleon', path)
        result = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(result)
        return result


def payment():
    ppse = field('6F', field('84', emv.PPSE) + field('A5', field('BF0C', field('61', field('4F', AID)))))
    send = card(directory=ppse + b'\x90\x00', select=field('6F', field('84', AID)),
                gpo=field('80', bytes(2) + bytes.fromhex('08010100')))
    app = emv.read_application(lambda command: field('70', b'') + b'\x90\x00'
                               if command[1] == 0xb2 else send(command), AID)
    return app, ppse


def observed_desfire(kind=0):
    raw = bytes((kind, 0, 0xEE, 0xEE))
    file = {'no': 1, 'type': kind, 'mode': 0, 'access': (0xEE, 0xEE),
            'settings_complete': True, 'data_read': True, 'data': b'abc'}
    if kind in (0, 1):
        file.update(size=3, settings_raw=raw + bytes((3, 0, 0)))
    elif kind == 2:
        file.update(settings_raw=raw + bytes(13), value_read=True,
                    value={'current': 0, 'lower': 0, 'upper': 0, 'credit': 0, 'limited': 0})
    else:
        file.update(settings_raw=raw + bytes((3, 0, 0, 2, 0, 0, 1, 0, 0)),
                    record={'size': 3, 'max': 2, 'count': 1, 'first': 0, 'layout': 'linearized_read'})
    master = {'settings': 15, 'keys': 1, 'keytype': 0, 'keys_known': True, 'keyvalues': [bytes(16)],
              'key_settings_raw': bytes((15, 1)), 'settings_complete': True, 'iso_ids': False}
    version = bytearray(28)
    version[0:2] = bytes((4, 1))
    version[3], version[5] = 1, 0x18
    return {'version': bytes(version), 'reported_generation': 'ev1', 'generation': 1,
            'ats': bytes((2, 0)), 'atqa': bytes((3, 0x44)), 'applications_read': True,
            'requested_apps': [(1, 0, 0)], 'transaction_state': 'clean', 'picc': master,
            'apps': [{**copy.deepcopy(master), 'aid': (1, 0, 0), 'files_read': True,
                      'requested_files': [1], 'files': [file]}]}


class EmvEligibility(unittest.TestCase):
    def rejected(self, app, ppse, reason, status='9000'):
        value = eligibility.emv_read_phase([app], ppse, status)
        self.assertFalse(value['eligible'], value)
        self.assertIn(reason, value['reasons'])

    def test_exact_empty_pdol_aip_afl_profile(self):
        app, ppse = payment()
        self.assertTrue(eligibility.emv_read_phase([app], ppse, '9000')['eligible'])
        self.assertEqual(app['read_phase']['gpo_command'], '80a8000002830000')
        app['options'] = field('77', field('82', bytes(2)) + field('94', bytes.fromhex('08010100'))).hex()
        self.assertTrue(eligibility.emv_read_phase([app], ppse, '9000')['eligible'])

    def test_all_status_fields_are_required_and_validated(self):
        app, ppse = payment()
        for field_name in ('select_status', 'gpo_status'):
            for value in (None, '', '900', '9000 ', '6985'):
                bad = copy.deepcopy(app)
                bad['read_phase'][field_name] = value
                self.rejected(bad, ppse, 'select_not_successful' if field_name == 'select_status' else 'gpo_not_successful')
        for status in (None, '9000 ', '6985'):
            self.rejected(app, ppse, 'directory_not_successful', status)
        bad = copy.deepcopy(app)
        bad['read_phase']['record_status']['1.1'] = '6985'
        self.rejected(bad, ppse, 'record_not_successful')
        bad['read_phase']['record_status'] = {}
        self.rejected(bad, ppse, 'record_scope_unknown')

    def test_dynamic_unknown_and_duplicate_gpo_tags(self):
        for tag in ('9F26', '9F27', '9F36', '9F4B', '9F10', 'DF01', '82'):
            app, ppse = payment()
            app['options'] = field('77', field('82', bytes(2)) + field('94', bytes.fromhex('08010100'))
                                   + field(tag, b'x')).hex()
            self.rejected(app, ppse, 'dynamic_or_unknown_gpo_fields')

    def test_dynamic_select_responses_never_reach_image_generation(self):
        for tag in ('9F10', '9F26', '9F27', '9F36', '9F4B'):
            app, ppse = payment()
            app['answer'] = field('6F', field('84', AID) + field('A5', field(tag, b'x'))).hex()
            self.rejected(app, ppse, 'dynamic_fci_fields')
            app, ppse = payment()
            ppse = field('6F', field('84', emv.PPSE) + field('61', field('4F', AID)) + field(tag, b'x'))
            self.rejected(app, ppse, 'dynamic_directory_fields')

    def test_input_scope_and_missing_data_are_not_defaults(self):
        app, ppse = payment()
        mutations = [({'gpo_command': '80a800000283010000'}, 'gpo_request_out_of_subset'),
                     ({'gpo_command': None}, 'gpo_request_out_of_subset')]
        for changes, reason in mutations:
            bad = copy.deepcopy(app)
            bad['read_phase'].update(changes)
            self.rejected(bad, ppse, reason)
        app['answer'] = field('6F', field('84', AID) + field('A5', field('9F38', b'\x9f\x37\x04'))).hex()
        self.rejected(app, ppse, 'input_dependent_gpo')
        app, ppse = payment()
        app['records'] = {}
        self.rejected(app, ppse, 'record_scope_unknown')
        app, ppse = payment()
        app['options'] = ''
        self.rejected(app, ppse, 'gpo_unavailable')
        app['coverage'] = 'partial'
        app['issues'] = [{'reason': 'malformed_record'}]
        self.rejected(app, ppse, 'incomplete_read_phase')

    def test_refusal_status_and_command_provenance_match_acquisition(self):
        send = card(gpo=field('80', bytes(2)))
        app = emv.read_application(lambda command: b'payload\x69\x85'
                                   if command[1] == 0xa8 else send(command), AID)
        self.assertEqual(app['read_phase']['select_status'], '9000')
        self.assertEqual(app['read_phase']['gpo_status'], '6985')
        self.assertEqual(app['read_phase']['gpo_command'], '80a8000002830000')
        self.assertEqual(bytes.fromhex(app['options']), b'payload')
        self.assertEqual(app['read_phase']['record_status'], {})

    def test_optional_history_failure_does_not_change_read_phase_eligibility(self):
        app, ppse = payment()
        send = card(select=field('6F', field('84', AID) + field('A5', field('9F4D', b'\x01'))),
                    gpo=field('80', bytes(2) + bytes.fromhex('08010100')))
        app = emv.read_application(lambda command: field('70', b'') + b'\x90\x00'
                                   if command[1] == 0xb2 else send(command), AID)
        self.assertEqual(app['coverage'], 'partial')
        self.assertEqual(app['issues'], [{'reason': 'malformed_log_entry'}])
        original = copy.deepcopy(app)
        self.assertTrue(eligibility.emv_read_phase([app], ppse, '9000')['eligible'])
        self.assertEqual(app, original)
        for reason in ('malformed_fci', 'malformed_pdol', 'malformed_gpo', 'malformed_afl', 'unknown_issue'):
            changed = copy.deepcopy(app)
            changed['issues'].append({'reason': reason})
            self.rejected(changed, ppse, 'incomplete_read_phase')

    def test_zero_records_and_dynamic_record_remain_distinct(self):
        app, ppse = payment()
        app['options'] = field('80', bytes(2)).hex()
        app['records'] = {}
        app['read_phase']['record_status'] = {}
        self.assertTrue(eligibility.emv_read_phase([app], ppse, '9000')['eligible'])
        app, ppse = payment()
        app['records']['1.1'] = field('70', field('9F36', bytes(2))).hex()
        self.rejected(app, ppse, 'dynamic_record_fields')

    def test_extra_directory_app_and_malformed_response(self):
        app, ppse = payment()
        ppse = field('6F', field('84', emv.PPSE) + field('61', field('4F', AID))
                     + field('61', field('4F', bytes.fromhex('A0000000031010'))))
        self.rejected(app, ppse, 'application_scope_incomplete')
        app, ppse = payment()
        app['options'] = '80030000'
        self.rejected(app, ppse, 'invalid_metadata')

    def test_eligible_capture_reaches_existing_serializer(self):
        module, (app, ppse) = chameleon(), payment()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(module, 'OUT', folder), \
                mock.patch.object(module.emv_image, 'build', wraps=module.emv_image.build) as build, \
                mock.patch.object(module, 'store_slot', return_value=None) as write, \
                mock.patch.object(module, 'command', return_value='EMV_REPLAY'):
            module.clone_emv([app], '01020304050607', ppse, b'\x02\x00', [], '1', lambda _: None,
                             directory_status='9000')
            self.assertEqual(build.call_count, 1)
            self.assertEqual(write.call_count, 1)
            self.assertEqual(len(list(pathlib.Path(folder).glob('auto/captures/*/capture.json'))), 2)


class DesfireEligibility(unittest.TestCase):
    def test_representable_existing_file_types(self):
        for kind in range(5):
            value = eligibility.desfire(observed_desfire(kind))
            self.assertTrue(value['eligible'], (kind, value))

    def test_transaction_state_and_actual_value_representation(self):
        for kind in range(1, 5):
            for state in (None, 'pending'):
                card = observed_desfire(kind)
                card['transaction_state'] = state
                self.assertEqual(eligibility.desfire(card)['reasons'], ['transaction_state_unknown_or_pending'])
        card = observed_desfire(2)
        file = card['apps'][0]['files'][0]
        file['value']['upper'] = 10
        file['settings_raw'] = file['settings_raw'][:8] + bytes((10, 0, 0, 0)) + file['settings_raw'][12:]
        self.assertTrue(eligibility.desfire(card)['eligible'])
        file['value']['current'] = 11
        self.assertFalse(eligibility.desfire(card)['eligible'])

    def test_missing_extended_and_unsupported_metadata(self):
        changes = [('required_features', ['proximity_check'], 'unsupported_required_feature'),
                   ('reported_generation', None, 'generation_unknown'),
                   ('ats', b'', 'activation_unavailable'),
                   ('requested_apps', [], 'application_scope_unknown')]
        for key, value, reason in changes:
            card = observed_desfire()
            card[key] = value
            self.assertEqual(eligibility.desfire(card)['reasons'], [reason])
        for generation, code in [('ev2', 0x12), ('ev3', 0x33)]:
            card = observed_desfire()
            card['version'] = card['version'][:3] + bytes((code,)) + card['version'][4:]
            card['reported_generation'] = generation
            self.assertEqual(eligibility.desfire(card)['reasons'], ['extended_feature_requirements_unknown'])
        card = observed_desfire()
        card['apps'][0]['key_settings_raw'] = bytes((15, 0x21))
        self.assertEqual(eligibility.desfire(card)['reasons'], ['iso_or_extended_key_settings'])

    def test_rejection_retains_capture_without_image(self):
        module = chameleon()
        card = observed_desfire(1)
        card['transaction_state'] = None
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(module, 'OUT', folder), \
                mock.patch.object(module.desfire_image, 'build') as build, \
                mock.patch.object(module, 'store_slot') as write:
            module.clone_desfire(card, 'fixture', [], '1', lambda _: None)
            build.assert_not_called()
            write.assert_not_called()
            paths = list(pathlib.Path(folder).glob('auto/captures/*/capture.json'))
            self.assertEqual(len(paths), 1)
            self.assertEqual(capture.load(paths[0])['application']['kind'], 'desfire')

    def test_raw_settings_preserve_iso_bit_and_incomplete_file(self):
        chip = types.SimpleNamespace(key_settings=lambda: bytes((15, 0x21)), file_ids=lambda: [1],
                                     file_settings=lambda _: {'type': 0, 'mode': 0, 'access': (0xEE, 0xEE),
                                                              'settings_complete': False, 'settings_raw': bytes(4)})
        app, _, count = desfire.app_description(chip, bytes((1, 0, 0)))
        self.assertTrue(app['iso_ids'])
        self.assertEqual(app['key_settings_raw'], bytes((15, 0x21)))
        self.assertEqual(count, 0)
        self.assertNotIn('data', app['files'][0])
        self.assertNotIn('size', app['files'][0])

    def test_value_and_extended_settings_preserve_original_evidence(self):
        raw = bytes.fromhex('0200EEEE') + (-5).to_bytes(4, 'little', signed=True) \
            + (10).to_bytes(4, 'little') + (3).to_bytes(4, 'little') + bytes((1,))
        chip = desfire.Card(lambda ins, data: (raw, 0))
        settings = chip.file_settings(1)
        self.assertTrue(settings['settings_complete'])
        self.assertEqual((settings['lower'], settings['upper'], settings['credit_limit'], settings['limited']),
                         (-5, 10, 3, 1))
        self.assertEqual(settings['settings_raw'], raw)
        chip.send = lambda ins, data: (raw + b'extension', 0)
        self.assertFalse(chip.file_settings(1)['settings_complete'])
        chip.send = lambda ins, data: (bytes((15, 0x21, 1)), 0)
        self.assertEqual(chip.key_settings(), (15, 0x21, 1))

    def test_extended_settings_keep_available_inspection_data(self):
        raw = bytes.fromhex('0000EEEE030000') + b'extension'
        chip = desfire.Card(lambda ins, data: (raw, 0))
        settings = chip.file_settings(1)
        self.assertFalse(settings['settings_complete'])
        self.assertTrue(settings['settings_fields_complete'])
        fake = types.SimpleNamespace(key_settings=lambda: bytes((15, 1)), file_ids=lambda: [1],
                                     file_settings=lambda number: settings, read_data=lambda number, size: b'abc')
        app, _, read = desfire.app_description(fake, bytes((1, 0, 0)))
        self.assertEqual(read, 1)
        self.assertEqual(app['files'][0]['data'], b'abc')
        self.assertFalse(app['files'][0]['settings_complete'])


class Regressions(unittest.TestCase):
    def test_refused_gpo_body_never_becomes_native_image(self):
        send = card(gpo=field('80', bytes(2)))
        app = emv.read_application(lambda command: b'private refusal\x69\x85'
                                   if command[1] == 0xa8 else send(command), AID)
        self.assertEqual(bytes.fromhex(app['options']), b'private refusal')
        module = chameleon()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(module, 'OUT', folder), \
                mock.patch.object(module.emv_image, 'build', return_value=b'image') as build, \
                mock.patch.object(module, 'store_slot') as write, \
                mock.patch.object(module, 'command', return_value='EMV_REPLAY'):
            module.clone_emv([app], '01020304050607', b'', b'', [], '1', lambda _: None)
            self.assertFalse(build.called, 'refused GPO body reached the native serializer')
            write.assert_not_called()
            paths = list(pathlib.Path(folder).glob('auto/captures/*/capture.json'))
            self.assertEqual(len(paths), 1)
            value = capture.load(paths[0])
            self.assertEqual(value['application']['kind'], 'payment')
            self.assertTrue(any(a['role'] == 'application_data' for a in value['artifacts']))

    def test_truncated_file_settings_do_not_become_empty_file(self):
        chip = desfire.Card(lambda ins, data: (bytes.fromhex('0000EEEE'), 0))
        settings = chip.file_settings(1)
        self.assertTrue(settings is None or settings.get('settings_complete') is False,
                        'truncated standard-file settings were accepted as complete')


if __name__ == '__main__':
    unittest.main()
