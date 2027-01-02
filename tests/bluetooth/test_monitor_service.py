"""Removal preserves foreign monitor services and verifies owned stop completion."""
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import advertisement_watch as watch
from lib.bluetooth.problems import Invalid, Unavailable

OWNED = ('LoadState=loaded\nActiveState=active\nTransient=yes\nDropInPaths=\n'
         'ExecStart={ argv[]=/usr/bin/python3 /fixture/bt-audit.py monitor --timeout 5; }')


class MonitorService(unittest.TestCase):
    def test_absent_or_inactive_service_never_starts_or_stops_anything(self):
        for text in ('LoadState=not-found\nActiveState=inactive', 'LoadState=loaded\nActiveState=inactive'):
            with self.subTest(text=text), patch.object(watch.subprocess, 'run',
                  return_value=SimpleNamespace(returncode=0, stdout=text)) as run:
                self.assertEqual(watch.stop_owned('bluez', '/fixture/bt-audit.py'), 0)
                self.assertEqual(run.call_count, 1)

    def test_owned_transient_service_stops_and_is_rechecked(self):
        replies = [OWNED, '', 'inactive']
        with patch.object(watch.subprocess, 'run', side_effect=[SimpleNamespace(returncode=0, stdout=text) for text in replies]) as run:
            self.assertEqual(watch.stop_owned('bluez', '/fixture/bt-audit.py'), 0)
        self.assertIn('stop', run.call_args_list[1].args[0])
        self.assertIn('ActiveState', run.call_args_list[2].args[0])
        self.assertFalse(any(call.kwargs.get('shell', False) for call in run.call_args_list))

    def test_foreign_program_dropin_and_nontransient_service_are_preserved(self):
        cases = [OWNED.replace('/fixture/', '/other/'), OWNED.replace('DropInPaths=', 'DropInPaths=/other.conf'),
                 OWNED.replace('Transient=yes', 'Transient=no'), 'LoadState=loaded\nActiveState=unknown']
        for text in cases:
            with self.subTest(text=text), patch.object(watch.subprocess, 'run',
                 return_value=SimpleNamespace(returncode=0, stdout=text)) as run, self.assertRaises(Unavailable):
                watch.stop_owned('bluez', '/fixture/bt-audit.py')
            self.assertEqual(run.call_count, 1)

    def test_failed_queries_and_stop_remain_failures(self):
        for responses in ([SimpleNamespace(returncode=1, stdout='')],
                          [SimpleNamespace(returncode=0, stdout=OWNED), SimpleNamespace(returncode=1, stdout='')]):
            with self.subTest(responses=len(responses)), patch.object(watch.subprocess, 'run', side_effect=responses), self.assertRaises(Unavailable):
                watch.stop_owned('bluez', '/fixture/bt-audit.py')
        with patch.object(watch.subprocess, 'run', side_effect=subprocess.TimeoutExpired('fixture', 15)), self.assertRaises(Unavailable):
            watch.stop_owned('bluez', '/fixture/bt-audit.py')
        with self.assertRaises(Invalid):
            watch.stop_owned('other', '/fixture/bt-audit.py')


if __name__ == '__main__':
    unittest.main()
