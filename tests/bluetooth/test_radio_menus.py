"""Radio scenario wizards with inert plan dispatch; no WHAD, D-Bus or devices."""
import contextlib
import io
import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import connection_probe, link_tests, menus, rf_packets

PEERS = [('00:00:5E:00:53:AA', 'public')]
ATTRIBUTE = {'service': '180f', 'service_instance': 1, 'characteristic': '2a19',
             'characteristic_instance': 1, 'properties': ['read']}


class RadioMenus(unittest.TestCase):
    def invoke(self, method, answers, *, attributes=None, initial_backend='bluez', expected_end=False):
        menu = menus.Menu('ble-radio', '/fake')
        menu.backend = initial_backend
        output = io.StringIO()
        with patch.object(menus, 'input', side_effect=answers, create=True), \
             patch.object(menu, 'device', return_value=PEERS), \
             patch.object(menu, 'look', return_value={'attributes': [ATTRIBUTE] if attributes is None else attributes}), \
             patch.object(menu, 'open', side_effect=AssertionError('no built-in adapter needed')), \
             patch.object(menu, 'run', return_value=(0, {})) as run, contextlib.redirect_stdout(output):
            if expected_end:
                with self.assertRaises(menus.End):
                    getattr(menu, method)()
                run.assert_not_called()
            else:
                self.assertEqual(getattr(menu, method)(), 0)
        return menu, run, output.getvalue()

    def test_link_default_covers_all_families_twice_and_explains_connection_boundary(self):
        menu, run, output = self.invoke('link_test', ['', '', '', ''])
        self.assertEqual(menu.backend, 'whad')
        args, kwargs = run.call_args
        self.assertEqual(args, ('link-test', 'le', PEERS))
        self.assertEqual(kwargs['link_test']['tests'], list(link_tests.TESTS))
        self.assertEqual(kwargs['link_test']['count'], 18)
        self.assertNotIn('connection', kwargs['link_test'])
        self.assertIn('initial connection', output.lower())
        self.assertIn('SN/NESN', output)

    def test_link_selected_families_and_checked_initial_options(self):
        _, run, _ = self.invoke('link_test', ['', '2', '2 6 9', '', 'yes', '', '1', '31'])
        spec = run.call_args.kwargs['link_test']
        self.assertEqual(spec['tests'], ['fragment', 'att_mtu', 'll_version'])
        self.assertEqual(spec['count'], 6)
        self.assertEqual(spec['connection'], {'hop_interval': 1, 'hop_increment': 31})
        _, run, output = self.invoke('link_test', ['', '', '24', 'yes', '0000000000', '', '',
                                                  '010000001F', '3200', '1'])
        self.assertEqual(run.call_args.kwargs['link_test']['connection'],
                         {'channel_map': '010000001f', 'hop_interval': 3200, 'hop_increment': 1})
        self.assertIn('channel_map', output)

    def test_empty_family_selection_and_eof_never_dispatch_raw_cases(self):
        self.invoke('link_test', ['', '2', ''], expected_end=True)
        for prefix in ([], [''], ['', ''], ['', '', '']):
            with self.subTest(prefix=prefix):
                self.invoke('link_test', [*prefix, EOFError()], expected_end=True)

    def test_rf_list_defaults_and_boundaries_dispatch_only_whad(self):
        menu, run, output = self.invoke('rf_packets', ['', '', '2400 2500', '', '', '', ''])
        self.assertEqual(menu.backend, 'whad')
        self.assertEqual(run.call_args.args, ('rf-packets', 'phy', []))
        self.assertEqual(run.call_args.kwargs, {'rf_packets': {'frequencies_mhz': [2400, 2500],
                         'order': 'sequential', 'seed': 0}, 'limits': {'rf_seconds': 3, 'per_second': 5}})
        self.assertIn('synthetic', output.lower())
        self.assertIn('receiver', output.lower())
        _, run, _ = self.invoke('rf_packets', ['3', '', '11,26', '2', str((1 << 63) - 1), '1', '5'])
        self.assertEqual(run.call_args.args, ('rf-packets', 'dot15d4', []))
        self.assertEqual(run.call_args.kwargs['rf_packets'], {'channels': [11, 26], 'order': 'random', 'seed': (1 << 63) - 1})

    def test_rf_explicit_range_is_checked_and_random_seed_retained(self):
        _, run, _ = self.invoke('rf_packets', ['2', '2', '0', '100', '50', '2', '123', '30', '1'])
        self.assertEqual(run.call_args.args, ('rf-packets', 'esb', []))
        self.assertEqual(run.call_args.kwargs['rf_packets'], {'channels': [0, 50, 100], 'order': 'random', 'seed': 123})
        self.assertEqual(run.call_args.kwargs['limits'], {'rf_seconds': 30, 'per_second': 1})

    def test_rf_invalid_targets_reprompt_and_cancel_before_dispatch(self):
        _, run, output = self.invoke('rf_packets', ['', '', '2400 2400', '2399', '2400', '', '', '', ''])
        self.assertEqual(run.call_args.kwargs['rf_packets']['frequencies_mhz'], [2400])
        self.assertIn('duplicates', output)
        self.invoke('rf_packets', ['', '', ''], expected_end=True)
        default = ['', '', '2400', '', '', '', '']
        for size in range(len(default)):
            with self.subTest(size=size):
                self.invoke('rf_packets', [*default[:size], EOFError()], expected_end=True)

    def test_initial_probe_requires_named_preset_channel_and_own_fixture_recovery(self):
        menu, run, output = self.invoke('connection_probe', ['', '2', '3', 'Restore the owned fixture'])
        self.assertEqual(menu.backend, 'whad')
        self.assertEqual(run.call_args.args, ('connection-probe', 'le', PEERS))
        spec = run.call_args.kwargs['connection_probe']
        self.assertEqual(spec['preset'], connection_probe.PRESETS[1])
        self.assertEqual(spec['channel'], 39)
        self.assertEqual(run.call_args.kwargs['recovery'], {'fixture_reset': 'Restore the owned fixture'})
        self.assertIn('unsynchronized', output.lower())
        self.assertIn('stateful', output.lower())
        for answers in (['', ''], ['', '1', ''], ['', '1', '1', '']):
            with self.subTest(answers=answers):
                self.invoke('connection_probe', answers, expected_end=True)
        for size in range(4):
            self.invoke('connection_probe', [*['', '1', '1', 'Recover own fixture'][:size], EOFError()], expected_end=True)
        _, run, output = self.invoke('connection_probe', ['', '1', '1', 'x' * 301, 'x' * 300])
        self.assertEqual(len(run.call_args.kwargs['recovery']['fixture_reset']), 300)
        self.assertIn('up to 300', output)

    def test_health_probe_filters_unreadable_values_and_stops_without_readable_value(self):
        for method in ('link_test', 'connection_probe'):
            with self.subTest(method=method):
                _, run, output = self.invoke(method, [], attributes=[{**ATTRIBUTE, 'properties': ['write']}])
                run.assert_not_called()
                self.assertIn('readable', output.lower())

    def test_radio_python_menu_security_order_and_handler_map(self):
        entries = [('Raw BLE frame tests', 'link_test'), ('Initial connection probe', 'connection_probe'),
                   ('Reactive RF test', 'interference'), ('RF packet tests', 'rf_packets'),
                   ('Malformed GATT writes', 'robustness'), ('Access policy', 'access'),
                   ('Transactions', 'transact'), ('Services (BLE)', 'inventory'),
                   ('BLE GATT device', 'emulate_le'), ('BLE test adverts', 'advertise'),
                   ('BLE advert monitor', 'monitor'), ('Capture connection', 'capture'),
                   ('JSON test plan', 'plan'), ('Capabilities', 'able')]
        with patch.object(menus, 'choose', return_value=0) as choose:
            self.assertEqual(menus.main('ble-radio', '/fake'), 0)
        shown = choose.call_args.args[0]
        self.assertEqual([(label, action.__name__) for label, action in shown[:-1]], entries)
        self.assertEqual(shown[-1], ('Recover', menus.cli.recover))
        for choice, (label, _) in enumerate(shown, 1):
            self.assertLessEqual(len('%3d  %s' % (choice, label)), 32)


if __name__ == '__main__':
    unittest.main()
