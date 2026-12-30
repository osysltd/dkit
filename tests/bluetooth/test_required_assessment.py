"""Failed required startup records must not leak the radio lease."""
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.bluetooth import assessment
from lib.bluetooth.problems import StorageFailed


class RequiredAssessment(unittest.TestCase):
    def test_primary_startup_failure_survives_failed_record_cleanup(self):
        calls, messages = [], []
        runtime = types.SimpleNamespace(lock=lambda *_: calls.append('lock'),
                                        unlock=lambda *_: calls.append('unlock'))
        run = assessment.Run('fixture', {}, '/unused', runtime, say=messages.append)
        primary = StorageFailed('primary evidence write failed')

        def finish(execution):
            self.assertEqual(execution, 'failed')
            calls.append('end')
            raise OSError('secondary final record write failed')

        def begin():
            run.session = types.SimpleNamespace(ended=False, end=finish)
            raise primary

        with patch.object(run, 'begin', side_effect=begin):
            with self.assertRaises(StorageFailed) as raised:
                with run:
                    self.fail('operation started after required startup failed')

        self.assertIs(raised.exception, primary)
        self.assertEqual(calls, ['lock', 'unlock', 'end'])
        self.assertTrue(messages, 'secondary cleanup failure must be reported')

    def test_failed_startup_records_completed_cleanup_without_pending_state(self):
        calls = []
        runtime = types.SimpleNamespace(lock=lambda *_: calls.append('lock'),
                                        unlock=lambda *_: calls.append('unlock'))
        plan = dict(scenario='inventory', policy={}, transport='le', backend='bluez', role='client', peers=[])
        with tempfile.TemporaryDirectory() as folder:
            run = assessment.Run('fixture', plan, folder, runtime, adapter=object(), say=lambda *_: None)
            journal = types.SimpleNamespace(forget=lambda: calls.append('forget'))
            with patch.object(assessment.lifecycle, 'Journal', return_value=journal), \
                 patch.object(run, 'save', side_effect=StorageFailed('initial assessment write failed')):
                with self.assertRaises(StorageFailed):
                    run.__enter__()
            manifest = json.loads(pathlib.Path(run.session.path(run.session.id, 'manifest.json')).read_text())
            self.assertEqual(manifest['execution'], 'failed')
            self.assertEqual(manifest['cleanup'], 'restored')
            self.assertEqual(calls, ['lock', 'forget', 'unlock'])

    def test_failed_startup_cleanup_is_recorded_and_primary_survives(self):
        calls = []
        runtime = types.SimpleNamespace(lock=lambda *_: calls.append('lock'),
                                        unlock=lambda *_: calls.append('unlock'))
        run = assessment.Run('fixture', {}, '/unused', runtime, say=lambda *_: None)
        primary = StorageFailed('primary assessment write failed')

        def finish(execution):
            calls.append(('end', execution, run.session.cleanup))

        def forget():
            calls.append('forget')
            raise OSError('journal cleanup failed')

        def begin():
            run.session = types.SimpleNamespace(ended=False, cleanup='pending', end=finish)
            run.journal = types.SimpleNamespace(forget=forget)
            raise primary

        with patch.object(run, 'begin', side_effect=begin):
            with self.assertRaises(StorageFailed) as raised:
                run.__enter__()
        self.assertIs(raised.exception, primary)
        self.assertEqual(calls, ['lock', 'forget', 'unlock', ('end', 'failed', 'failed')])


if __name__ == '__main__':
    unittest.main()
