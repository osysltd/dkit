"""BT grab labels, identity selection and BLE peer evidence; no real radio or D-Bus."""
import contextlib
import io
import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import menus

HOST = '00:00:5E:00:53:AA'
CLIENT = '00:00:5E:00:53:BB'
UNKNOWN = '00:00:5E:00:53:CC'
DEVICES = [(HOST, 'public', 'Test watch', 0x0708), (CLIENT, 'public', 'Test phone', 0)]


class Menus(unittest.TestCase):
    def identity(self, answers, links=None, near=None, listener=True, devices=DEVICES):
        output = io.StringIO()
        with patch.object(menus, 'input', side_effect=answers, create=True), \
             patch.object(menus.Menu, 'nearby', return_value=devices), \
             patch.object(menus.radio, 'start_links', return_value=object() if listener else None), \
             patch.object(menus.radio, 'read_links', return_value=(links or {}, near or [])), \
             contextlib.redirect_stdout(output):
            value = menus.Menu('bt-emulate').identity()
        return value, output.getvalue()

    def test_main_menu_names_operations_and_protocols(self):
        output = io.StringIO()
        with patch.object(menus, 'input', return_value='', create=True), contextlib.redirect_stdout(output):
            self.assertEqual(menus.main('bt-emulate'), 0)
        labels = [
            'BLE GATT device', 'BLE test adverts', 'Classic pose + export', 'Classic pose + counts',
            'Classic SPP/OPP device', 'JSON test plan', 'Capabilities', 'Recover',
        ]
        for number, label in enumerate(labels, 1):
            self.assertIn('%3d  %s' % (number, label), output.getvalue())
            self.assertLessEqual(len('%3d  %s' % (number, label)), 32)

    def test_pose_explains_pairing_and_count_vs_export_without_changing_plan(self):
        for copies in (False, True):
            with self.subTest(copies=copies):
                output = io.StringIO()
                peers, identity = [(CLIENT, 'public')], {'name': 'Test watch', 'class': 0x0708}
                with patch.object(menus.Menu, 'device', return_value=peers) as device, \
                     patch.object(menus.Menu, 'identity', return_value=identity), \
                     patch.object(menus.Menu, 'run', return_value=(0, None)) as run, \
                     contextlib.redirect_stdout(output):
                    self.assertEqual(menus.Menu('bt-emulate').pose(copies), 0)
                self.assertIn('Select the test phone', device.call_args.args[1])
                self.assertIn('Requires new pairing confirmation', output.getvalue())
                self.assertIn('PBAP: contacts and call history. MAP: messages.', output.getvalue())
                self.assertIn('data export' if copies else 'does not save record contents', output.getvalue())
                more = {'consent': ['personal_data']} if copies else {}
                run.assert_called_once_with('pose', 'classic', peers, identity=identity, **more)

    def test_scenario_menus_describe_transport_and_keep_actions_in_order(self):
        cases = {
            'bt-audit': [
                'Services (BLE/Classic)', 'Access policy', 'Transactions', 'Malformed GATT writes',
                'Pair + reconnect + unpair', 'JSON test plan',
            ],
            'ble-radio': [
                'Raw BLE frame tests', 'Initial connection probe', 'Reactive RF test', 'RF packet tests',
                'Malformed GATT writes', 'Access policy', 'Transactions', 'Services (BLE)', 'BLE GATT device', 'BLE test adverts',
                'BLE advert monitor', 'Capture connection', 'JSON test plan', 'Capabilities', 'Recover',
            ],
        }
        for tool, labels in cases.items():
            with self.subTest(tool=tool):
                output = io.StringIO()
                with patch.object(menus, 'input', return_value='', create=True), contextlib.redirect_stdout(output):
                    self.assertEqual(menus.main(tool), 0)
                for number, label in enumerate(labels, 1):
                    self.assertIn('%3d  %s' % (number, label), output.getvalue())
                    self.assertLessEqual(len('%3d  %s' % (number, label)), 32)
        for tool, choice, method in (('bt-audit', '4', 'robustness'), ('bt-audit', '5', 'pairing'),
                                     ('ble-radio', '9', 'emulate_le'), ('ble-radio', '5', 'robustness')):
            with self.subTest(tool=tool, choice=choice), \
                 patch.object(menus, 'input', return_value=choice, create=True), \
                 patch.object(menus.Menu, method, return_value=0) as action, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(menus.main(tool), 0)
                action.assert_called_once_with()

    def test_identity_lists_observed_clients_in_direction_and_keeps_selected_class(self):
        value, output = self.identity(['', '1'], {HOST.lower(): [CLIENT.lower(), UNKNOWN.lower()]})
        self.assertEqual(value, {'name': 'Test watch', 'class': 0x0708})
        self.assertIn('Observed BLE peers', output)
        self.assertIn('central %s -> peripheral %s' % (CLIENT, HOST), output)
        self.assertIn('central %s -> peripheral %s' % (UNKNOWN, HOST), output)
        self.assertIn('current connection state is unknown', output)
        self.assertIn('BLE connection initiation observed', output)

    def test_identity_shows_peripheral_when_the_listed_device_is_central(self):
        value, output = self.identity(['', '1'], {UNKNOWN.lower(): [CLIENT.lower()]}, devices=[DEVICES[1]])
        self.assertEqual(value, {'name': 'Test phone'})
        self.assertIn('central %s -> peripheral %s' % (CLIENT, UNKNOWN), output)
        self.assertIn('BLE connection initiation observed', output)

    def test_rssi_hint_is_not_reported_as_a_connection(self):
        _, output = self.identity(['', '1'], near=[[HOST.lower(), CLIENT.lower()]])
        self.assertIn('Correlated RSSI changes; connection unconfirmed', output)
        self.assertNotIn('central ', output)
        self.assertNotIn('[BLE connection initiation observed]', output)

    def test_no_dongle_still_allows_identity_selection(self):
        value, output = self.identity(['', '1'], listener=False)
        self.assertEqual(value, {'name': 'Test watch', 'class': 0x0708})
        self.assertIn('BLE peer observation unavailable', output)
        self.assertNotIn('central ', output)

    def test_no_observed_start_does_not_claim_disconnection(self):
        _, output = self.identity(['', '1'])
        self.assertIn('No BLE connection starts observed; existing connections may be missed.', output)

    def test_manual_default_and_maximum_length_names(self):
        for answers, expected in ((['n', 'Custom'], 'Custom'), (['n', ''], menus.NAME),
                                  (['n', 'x' * 61], 'x' * 60), (['', ''], menus.NAME)):
            with self.subTest(answers=answers):
                value, _ = self.identity(answers)
                self.assertEqual(value, {'name': expected})

    def test_invalid_selection_reprompts_and_empty_scan_keeps_manual_input(self):
        value, output = self.identity(['', '99', '1'])
        self.assertEqual(value['name'], 'Test watch')
        self.assertIn('There is no 99 in the list.', output)
        value, output = self.identity(['', 'Custom'], devices=[])
        self.assertEqual(value, {'name': 'Custom'})
        self.assertIn('Nothing with a name was found', output)

    def test_cancelled_scan_releases_its_optional_listener(self):
        listener = object()
        with patch.object(menus, 'input', return_value='', create=True), \
             patch.object(menus.radio, 'start_links', return_value=listener), \
             patch.object(menus.Menu, 'nearby', side_effect=KeyboardInterrupt), \
             patch.object(menus.radio, 'stop_listener') as stop, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(KeyboardInterrupt):
                menus.Menu('bt-emulate').identity()
        stop.assert_called_once_with(listener)


if __name__ == '__main__':
    unittest.main()
