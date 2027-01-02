"""Public CLI/menu selectors, cancellation and passive service control."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import advertisement_watch, cli, menus, operations, scenarios
from lib.bluetooth.problems import Invalid


class Frontend(unittest.TestCase):
    def test_control_and_malformed_profiles_require_additional_consent_in_single_and_playlist(self):
        fixtures = [{'profile': 'lovespouse', 'command': '123456'},
                    {'profile': 'apple-malformed', 'variant': 'truncated-action', 'action': 1, 'flags': 2}]
        for fixture in fixtures:
            for advertisement in (fixture, {'profiles': [{'profile': 'synthetic'}, fixture]}):
                with self.subTest(advertisement=advertisement):
                    plan = operations.checked(operations.draft('advertise', 'le', 'bluez', advertisement=advertisement))
                    self.assertEqual(plan['missing_consent'], ['emulation', 'robustness'])

    def test_cli_retains_typed_model_and_action_selectors(self):
        cases = [(['--profile', 'fast-pair', '--model', '112233'], {'model': '112233'}),
                 (['--profile', 'apple-proximity-pair', '--model', '1122', '--color', '0x10', '--state', 'paired'],
                  {'model': '1122', 'color': 16, 'state': 'paired'}),
                 (['--profile', 'apple-nearby-info', '--action', '3', '--advert-status', '4', '--flags', '0'],
                  {'action': 3, 'status': 4, 'flags': 0})]
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                options = cli.parser('bt-emulate', 'le advertise').parse_args(arguments)
                plan = operations.checked(cli.plan_of('bt-emulate', 'le advertise', options))
                for key, value in expected.items():
                    self.assertEqual(plan['advertisement'][key], value)

    def test_wrong_profile_selector_is_rejected_before_backend_execution(self):
        options = cli.parser('bt-emulate', 'le advertise').parse_args(['--profile', 'synthetic', '--model', '112233'])
        with patch.object(scenarios, 'execute') as execute, self.assertRaises(Invalid):
            cli.perform('bt-emulate', cli.plan_of('bt-emulate', 'le advertise', options), allowed=['emulation'])
        execute.assert_not_called()

    def test_zero_selector_does_not_silently_override_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'plan.json'
            path.write_text(json.dumps(operations.draft('advertise', 'le', 'bluez',
                            advertisement={'profile': 'apple-nearby-action', 'action': 2})))
            options = cli.parser('bt-emulate', 'le advertise').parse_args(['--plan', str(path), '--action', '0'])
            with self.assertRaises(Invalid):
                cli.plan_of('bt-emulate', 'le advertise', options)

    def test_menu_retains_model_bytes_and_validates_reentry(self):
        with patch.object(menus, 'input', side_effect=['x', '112233'], create=True), contextlib.redirect_stdout(io.StringIO()):
            fixture = menus.Menu.advertisement_fixture('fast-pair')
        self.assertEqual(fixture['model'], '112233')

    def test_advertisement_menu_eof_starts_nothing(self):
        with patch.object(menus, 'input', side_effect=EOFError, create=True), \
             patch.object(menus.Menu, 'open') as opened, patch.object(menus.Menu, 'run') as run, \
             contextlib.redirect_stdout(io.StringIO()), self.assertRaises(menus.End):
            menus.Menu('bt-emulate').advertise()
        opened.assert_not_called()
        run.assert_not_called()

    def test_radio_advertisement_menu_serializes_each_backend_choice(self):
        for selected, backend in enumerate(('bluez', 'whad', 'both')):
            def choose(text, _most, empty=None):
                return selected if 'Backend,' in text else 0
            with self.subTest(backend=backend), patch.object(menus, 'number', side_effect=choose) as numbered, \
                 patch.object(menus, 'ask', return_value=''), patch.object(menus.Menu, 'open') as opened, \
                 patch.object(cli, 'perform', return_value=(0, {})) as performed, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(menus.Menu('ble-radio').advertise(), 0)
            self.assertEqual(performed.call_args.args[1]['backend'], backend)
            self.assertIn('Backend,', numbered.call_args_list[0].args[0])
            self.assertEqual(opened.called, backend in ('bluez', 'both'))

    def test_advertisement_backend_defaults_remain_radio_whad_and_emulation_bluez(self):
        for tool, backend, default in (('ble-radio', 'whad', 1), ('bt-emulate', 'bluez', 0)):
            def choose(text, _most, empty=None):
                return empty if 'Backend,' in text else 0
            with self.subTest(tool=tool), patch.object(menus, 'number', side_effect=choose) as numbered, \
                 patch.object(menus, 'ask', return_value=''), patch.object(menus.Menu, 'open'), \
                 patch.object(cli, 'perform', return_value=(0, {})) as performed, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(menus.Menu(tool).advertise(), 0)
            self.assertEqual(performed.call_args.args[1]['backend'], backend)
            self.assertIn('Backend, Enter = %d:' % (default + 1), numbered.call_args_list[0].args[0])
            self.assertEqual(numbered.call_args_list[0].args[2], default)

    def test_radio_advertisement_backend_eof_precedes_adapter_open(self):
        with patch.object(menus, 'input', side_effect=EOFError, create=True), \
             patch.object(menus.Menu, 'open') as opened, patch.object(cli, 'perform') as performed, \
             contextlib.redirect_stdout(io.StringIO()), self.assertRaises(menus.End):
            menus.Menu('ble-radio').advertise()
        opened.assert_not_called()
        performed.assert_not_called()

    def test_background_status_menu_does_not_open_an_adapter(self):
        with patch.object(menus, 'input', return_value='3', create=True), \
             patch.object(menus.Menu, 'open') as opened, \
             patch.object(advertisement_watch, 'background', return_value=0) as background, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(menus.Menu('bt-audit').monitor(), 0)
        opened.assert_not_called()
        self.assertEqual(background.call_args.args[2], 'status')


if __name__ == '__main__':
    unittest.main()
