"""Typed radio plan boundaries and public dispatch, without importing WHAD or using RF."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import assessment, cli, connection_probe, operations, rf_packets, scenarios
from lib.bluetooth.problems import Invalid
from fake_bluez import Place

PEER = '00:00:5E:00:53:01'


def packets(transport='phy'):
    spec = {'frequencies_mhz': [2402]} if transport == 'phy' else {'channels': [11]}
    return operations.draft('rf-packets', transport, 'whad', rf_packets=spec)


def initial():
    return operations.draft('connection-probe', 'le', 'whad', [(PEER, 'public')],
                            connection_probe={'probe': {'service': '180f', 'characteristic': '2a19'},
                                              'preset': 'reference', 'channel': 37})


class RadioFrontend(unittest.TestCase):
    def test_packet_plans_preserve_transport_and_require_interference_consent(self):
        for transport in ('phy', 'esb', 'dot15d4'):
            with self.subTest(transport=transport):
                plan = operations.checked(packets(transport))
                self.assertEqual((plan['transport'], plan['role']), (transport, 'transmitter'))
                self.assertEqual(plan['missing_consent'], ['interference'])
                self.assertEqual(plan['limits']['rf_seconds'], 3)
                for bad in ({'backend': 'bluez'}, {'backend': 'both'}, {'transport': 'le'},
                            {'peers': [{'address': PEER, 'address_type': 'public'}]}):
                    with self.assertRaises(Invalid):
                        operations.checked({**packets(transport), **bad})

    def test_initial_probe_requires_exact_peer_backend_and_both_consents(self):
        plan = operations.checked(initial())
        self.assertEqual(plan['missing_consent'], ['emulation', 'robustness'])
        self.assertEqual(plan['role'], 'client')
        self.assertEqual(plan['connection_probe']['probe']['service'],
                         '0000180f-0000-1000-8000-00805f9b34fb')
        for bad in ({'peers': []}, {'backend': 'bluez'}, {'transport': 'classic'}):
            with self.subTest(bad=bad), self.assertRaises(Invalid):
                operations.checked({**initial(), **bad})

    def test_specific_fields_and_duration_boundaries_are_checked_before_dispatch(self):
        for value in (0, 31, True):
            with self.subTest(value=value), self.assertRaises(Invalid):
                operations.checked({**packets(), 'limits': {'rf_seconds': value}})
        for factory, extra in ((packets, {'connection_probe': initial()['connection_probe']}),
                               (initial, {'rf_packets': packets()['rf_packets']})):
            with self.assertRaises(Invalid):
                operations.checked({**factory(), **extra})

    def test_dispatch_and_assessment_keep_wire_transport_and_role(self):
        for factory, module in ((packets, rf_packets), (initial, connection_probe)):
            place = Place()
            try:
                plan = operations.checked(factory())
                plan['consent'], plan['missing_consent'] = plan['missing_consent'], []
                with patch.object(module, 'run') as handler, \
                     patch.object(scenarios.bluez_backend, 'Bus', side_effect=AssertionError('unexpected BlueZ')):
                    code, record = scenarios.execute(scenarios.Context(
                        'ble-radio', plan, place.top, say=lambda _: None, runtime=place.runtime))
                self.assertEqual(code, 0)
                self.assertEqual(handler.call_count, 1)
                self.assertEqual((record['transport'], record['role']), (plan['transport'], plan['role']))
                assessment.check(record)
            finally:
                shutil.rmtree(place.top)

    def test_absent_consent_cannot_reach_a_handler(self):
        for factory, module in ((packets, rf_packets), (initial, connection_probe)):
            with patch.object(module, 'run') as handler, self.assertRaises(Invalid):
                scenarios.execute(scenarios.Context('ble-radio', operations.checked(factory()), '/unused'))
            handler.assert_not_called()

    def test_command_help_is_passive_and_plan_must_match_command(self):
        for command, factory in (('rf-packets', packets), ('connection-probe', initial)):
            with self.subTest(command=command), contextlib.redirect_stdout(io.StringIO()), \
                 patch.object(scenarios, 'execute') as execute, self.assertRaises(SystemExit) as result:
                cli.command('ble-radio', [command, '--help'])
            self.assertEqual(result.exception.code, 0)
            execute.assert_not_called()
            with tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / 'plan.json'
                path.write_text(json.dumps(factory()))
                args = cli.parser('ble-radio', command).parse_args(['--plan', str(path)])
                self.assertEqual(cli.plan_of('ble-radio', command, args)['scenario'], command)
                path.write_text(json.dumps(initial() if command == 'rf-packets' else packets()))
                with self.assertRaises(Invalid):
                    cli.plan_of('ble-radio', command, args)


if __name__ == '__main__':
    unittest.main()
