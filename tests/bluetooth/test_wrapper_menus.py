"""Bluetooth shell-menu labels and routing, with inert executables and no device access."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class WrapperMenus(unittest.TestCase):
    def wrapper(self, tool, choice, whad=True, args=()):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            environment = folder / 'whad'
            environment.mkdir()
            if whad:
                for name in ('python', 'wsniff'):
                    executable = environment / name
                    executable.write_text('#!/bin/sh\nprintf "EXEC whad %s\\n" "$*"\n')
                    executable.chmod(0o755)
            source = (ROOT / 'tools/apps/bluetooth' / (tool + '.sh')).read_text()
            wrapper = folder / 'wrapper.sh'
            wrapper.write_text(source.replace('/opt/whad/bin', str(environment)))
            script = '''source "$1"
ask() { printf '%s\n' "$CHOICE"; }
python3() { printf 'EXEC system %s\n' "$*"; }
bluetoothctl() { echo 'EXEC bluetoothctl'; }
tracked() { :; }
record() { F="$OUT/test"; }
stop() { echo "$*"; exit 1; } # matches tools/lib/common.sh
run "${@:2}"
'''
            return subprocess.run(['bash', '-c', script, 'test', str(wrapper), *args],
                                  env={**os.environ, 'CHOICE': choice, 'OUT': str(folder),
                                       'DIR': str(ROOT / 'tools'),
                                       'APP_DIR': str(ROOT / 'tools/apps/bluetooth')},
                                  capture_output=True, text=True, timeout=10)

    def test_bluetooth_all_entries_dispatch_to_the_displayed_action(self):
        cases = {
            '1': ('Scan + services', 'bt-audit.py --table'),
            '2': ('BLE advert monitor', ' monitor'),
            '3': ('Access + transactions', 'bt-audit.py --menu'),
            '4': ('HCI capture', ' capture'),
            '5': ('BLE trackers', 'bt-audit.py --trackers'),
            '6': ('PBAP/MAP permissions', ' permissions'),
            '7': ('PBAP/MAP export', ' collect'),
            '8': ('Saved scans', '/ble.py '),
            '9': ('BlueZ console', 'bluetoothctl'),
            '10': ('Capabilities', 'bt-audit.py capabilities'),
            '11': ('Recover', 'bt-audit.py recover'),
        }
        for choice, (label, route) in cases.items():
            with self.subTest(choice=choice):
                result = self.wrapper('bt-audit', choice)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('%3d  %s' % (int(choice), label), result.stdout)
                self.assertLessEqual(len('%3d  %s' % (int(choice), label)), 32)
                self.assertIn(route, result.stdout.split('EXEC ', 1)[-1])

    def test_nrf_radio_entries_dispatch_to_the_displayed_action(self):
        cases = {
            '1': ('BLE scan + links', 'ble-radio.py uart0'),
            '2': ('BLE advert monitor', ' monitor'),
            '3': ('GATT tests + emulation', 'ble-radio.py --menu'),
            '4': ('BLE test adverts', ' advertise'),
            '5': ('Raw BLE frame tests', ' link_test'),
            '6': ('Reactive RF test', ' interference'),
            '7': ('RF packet tests', ' rf_packets'),
            '8': ('Initial connection probe', ' connection_probe'),
            '9': ('Capture new connection', '/radio.py --sniff '),
            '10': ('Live advertisements', '/radio.py --sniff'),
            '11': ('BLE trackers', 'ble-radio.py --trackers'),
        }
        for choice, (label, route) in cases.items():
            with self.subTest(choice=choice):
                result = self.wrapper('ble-radio', choice)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('%3d  %s' % (int(choice), label), result.stdout)
                self.assertLessEqual(len('%3d  %s' % (int(choice), label)), 32)
                self.assertIn(route, result.stdout.split('EXEC ', 1)[-1])

    def test_nrf_offline_and_maintenance_entries_are_reachable_without_whad(self):
        cases = {
            '12': ('Inspect PCAP', '/ble_record.py '),
            '13': ('Saved scans', '/ble.py '),
            '14': ('Capabilities', 'ble-radio.py capabilities'),
            '15': ('Recover', 'ble-radio.py recover'),
        }
        for choice, (label, route) in cases.items():
            with self.subTest(choice=choice):
                result = self.wrapper('ble-radio', choice, whad=False)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('%3d  %s' % (int(choice), label), result.stdout)
                self.assertIn(route, result.stdout.split('EXEC ', 1)[-1])
                self.assertNotIn('WHAD is not installed', result.stdout)

    def test_nrf_default_radio_entry_still_requires_whad(self):
        result = self.wrapper('ble-radio', '', whad=False)
        self.assertEqual(result.returncode, 3)
        self.assertIn('WHAD is not installed', result.stdout)
        self.assertNotIn('EXEC ', result.stdout)

    def test_radio_advertisement_cli_reaches_backend_validation_and_help_without_whad(self):
        cases = (('le', 'advertise', '--backend', 'bluez', '--profile', 'synthetic', '--allow', 'emulation'),
                 ('le', 'advertise', '--plan', 'bluez-plan.json'), ('le', 'advertise', '--help'))
        for whad in (False, True):
            for args in cases:
                with self.subTest(whad=whad, args=args):
                    result = self.wrapper('ble-radio', '', whad=whad, args=args)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn('EXEC ' + ('whad' if whad else 'system') + ' ', result.stdout)
                    self.assertIn('ble-radio.py ' + ' '.join(args), result.stdout)
                    self.assertNotIn('WHAD is not installed', result.stdout)

    def test_radio_scan_command_still_requires_whad(self):
        result = self.wrapper('ble-radio', '', whad=False, args=('scan',))
        self.assertEqual(result.returncode, 3)
        self.assertIn('WHAD is not installed', result.stdout)
        self.assertNotIn('EXEC ', result.stdout)

    def test_scoped_radio_help_uses_available_python_without_whad_requirement(self):
        for command in ('link-test', 'interference', 'rf-packets', 'connection-probe'):
            for whad in (False, True):
                for flag in ('--help', '-h'):
                    with self.subTest(command=command, whad=whad, flag=flag):
                        result = self.wrapper('ble-radio', '', whad=whad, args=(command, flag))
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                        self.assertIn('EXEC ' + ('whad' if whad else 'system') + ' ', result.stdout)
                        self.assertIn('ble-radio.py %s %s' % (command, flag), result.stdout)
                        self.assertNotIn('WHAD is not installed', result.stdout)

    def test_new_radio_operations_and_menu_entries_still_require_whad(self):
        for args in (('link-test',), ('interference',), ('rf-packets',), ('connection-probe',)):
            with self.subTest(args=args):
                result = self.wrapper('ble-radio', '', whad=False, args=args)
                self.assertEqual(result.returncode, 3)
                self.assertNotIn('EXEC ', result.stdout)
        for choice in ('5', '6', '7', '8'):
            with self.subTest(choice=choice):
                result = self.wrapper('ble-radio', choice, whad=False)
                self.assertEqual(result.returncode, 3)
                self.assertNotIn('EXEC ', result.stdout)

    def test_radio_advertisement_menu_reaches_wizard_without_whad(self):
        for whad in (False, True):
            with self.subTest(whad=whad):
                result = self.wrapper('ble-radio', '4', whad=whad)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('EXEC ' + ('whad' if whad else 'system') + ' ', result.stdout)
                self.assertIn('ble-radio.py --menu ', result.stdout)
                self.assertTrue(result.stdout.strip().endswith(' advertise'))
                self.assertNotIn('WHAD is not installed', result.stdout)

    def test_invalid_selection_starts_nothing(self):
        for tool in ('bt-audit', 'ble-radio'):
            with self.subTest(tool=tool):
                result = self.wrapper(tool, '99')
                self.assertEqual(result.returncode, 1)
                self.assertNotIn('EXEC ', result.stdout)

    def test_emulation_uses_existing_whad_environment_for_cli_and_menu(self):
        for args in ((), ('le', 'advertise', '--backend', 'both', '--profile', 'synthetic', '--allow', 'emulation')):
            with self.subTest(args=args):
                result = self.wrapper('bt-emulate', '', args=args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('EXEC whad ', result.stdout)
                self.assertIn('bt-emulate.py ' + (' '.join(args) if args else '--menu'), result.stdout)

    def test_emulation_remains_available_without_the_optional_whad_environment(self):
        result = self.wrapper('bt-emulate', '', whad=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('EXEC system ', result.stdout)
        self.assertIn('bt-emulate.py --menu', result.stdout)


if __name__ == '__main__':
    unittest.main()
