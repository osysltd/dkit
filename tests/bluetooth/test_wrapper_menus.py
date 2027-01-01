"""Bluetooth shell-menu labels and routing, with inert executables and no device access."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class WrapperMenus(unittest.TestCase):
    def wrapper(self, tool, choice, whad=True):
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
run
'''
            return subprocess.run(['bash', '-c', script, 'test', str(wrapper)],
                                  env={**os.environ, 'CHOICE': choice, 'OUT': str(folder),
                                       'DIR': str(ROOT / 'tools'),
                                       'APP_DIR': str(ROOT / 'tools/apps/bluetooth')},
                                  capture_output=True, text=True, timeout=10)

    def test_bluetooth_all_entries_dispatch_to_the_displayed_action(self):
        cases = {
            '1': ('Scan + services', 'bt-audit.py --table'),
            '2': ('Access + transactions', 'bt-audit.py --menu'),
            '3': ('HCI capture', ' capture'),
            '4': ('BLE trackers', 'bt-audit.py --trackers'),
            '5': ('PBAP/MAP permissions', ' permissions'),
            '6': ('PBAP/MAP export', ' collect'),
            '7': ('Saved scans', '/ble.py '),
            '8': ('BlueZ console', 'bluetoothctl'),
            '9': ('Capabilities', 'bt-audit.py capabilities'),
            '10': ('Recover', 'bt-audit.py recover'),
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
            '2': ('GATT tests + emulation', 'ble-radio.py --menu'),
            '3': ('Capture new connection', '/radio.py --sniff '),
            '4': ('Live advertisements', '/radio.py --sniff'),
            '5': ('BLE trackers', 'ble-radio.py --trackers'),
        }
        for choice, (label, route) in cases.items():
            with self.subTest(choice=choice):
                result = self.wrapper('ble-radio', choice)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('  %s  %s' % (choice, label), result.stdout)
                self.assertIn(route, result.stdout.split('EXEC ', 1)[-1])

    def test_nrf_offline_and_maintenance_entries_are_reachable_without_whad(self):
        cases = {
            '6': ('Inspect PCAP', '/ble_record.py '),
            '7': ('Saved scans', '/ble.py '),
            '8': ('Capabilities', 'ble-radio.py capabilities'),
            '9': ('Recover', 'ble-radio.py recover'),
        }
        for choice, (label, route) in cases.items():
            with self.subTest(choice=choice):
                result = self.wrapper('ble-radio', choice, whad=False)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('  %s  %s' % (choice, label), result.stdout)
                self.assertIn(route, result.stdout.split('EXEC ', 1)[-1])
                self.assertNotIn('WHAD is not installed', result.stdout)

    def test_nrf_default_radio_entry_still_requires_whad(self):
        result = self.wrapper('ble-radio', '', whad=False)
        self.assertEqual(result.returncode, 3)
        self.assertIn('WHAD is not installed', result.stdout)
        self.assertNotIn('EXEC ', result.stdout)

    def test_invalid_selection_starts_nothing(self):
        for tool in ('bt-audit', 'ble-radio'):
            with self.subTest(tool=tool):
                result = self.wrapper(tool, '99')
                self.assertEqual(result.returncode, 1)
                self.assertNotIn('EXEC ', result.stdout)


if __name__ == '__main__':
    unittest.main()
