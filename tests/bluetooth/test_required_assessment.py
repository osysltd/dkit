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
from lib.bluetooth import assessment, bluez_backend, gatt, whad_backend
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

    def test_interrupted_client_startup_retains_failed_cleanup_in_both_records(self):
        calls = []
        runtime = types.SimpleNamespace(lock=lambda *_: calls.append('lock'),
                                        unlock=lambda *_: calls.append('unlock'))
        plan = dict(scenario='inventory', policy={}, transport='le', backend='bluez', role='client', peers=[])
        bus = types.SimpleNamespace(listen=lambda *_: lambda: (_ for _ in ()).throw(OSError('cleanup failed')))
        primary = KeyboardInterrupt()
        with tempfile.TemporaryDirectory() as folder:
            run = assessment.Run('fixture', plan, folder, runtime, say=lambda *_: None)
            with patch.object(bluez_backend, 'find', return_value='/fixture'), \
                 patch.object(bluez_backend.PairedClient, 'connect', side_effect=primary), \
                 patch.object(bluez_backend.PairedClient, 'disconnect'):
                with run:
                    bluez_backend.PairedClient(bus, object(), '00:00:5E:00:53:01')
                    self.fail('operation continued after cancellation')
            self.assertEqual(run.value['execution'], 'interrupted')
            self.assertEqual(run.value['cleanup']['status'], 'failed')
            self.assertIn({'kind': 'session', 'name': 'connection', 'state': 'failed'}, run.value['cleanup']['resources'])
            self.assertEqual(run.code, 1)
            manifest = json.loads(pathlib.Path(run.session.path(run.session.id, 'manifest.json')).read_text())
            self.assertEqual((manifest['execution'], manifest['cleanup']), ('interrupted', 'failed'))
            self.assertEqual(calls, ['lock', 'unlock'])

    def test_interrupted_subscription_retains_failed_cleanup_and_stops_operations(self):
        calls = []
        runtime = types.SimpleNamespace(lock=lambda *_: None, unlock=lambda *_: None)
        plan = dict(scenario='transact', policy={}, transport='le', backend='whad', role='client', peers=[])
        client = whad_backend.Client.__new__(whad_backend.Client)
        characteristic = types.SimpleNamespace(value_handle=3, gatt=types.SimpleNamespace(
            register_notification_callback=lambda *_: None,
            unregister_notification_callback=lambda *_: calls.append('unsubscribe_callback')))
        attribute = types.SimpleNamespace(handle=3, descriptors=[(gatt.full('2902'), 4)], properties=16)
        client.peer = types.SimpleNamespace(read=lambda *_: b'\x00\x00',
                                           services=lambda: [types.SimpleNamespace(characteristics=lambda: [characteristic])],
                                           disconnect=lambda: calls.append('disconnect'))
        client.ask, client.central, client.supports, client.mtu = lambda action: action(), None, {'subscribe'}, 23

        def write(_handle, value):
            if value == b'\x00\x00':
                raise gatt.NoAnswer()

        client.peer.write = write
        client.owner = types.SimpleNamespace(close=lambda *actions: [action() for action in actions])
        database = types.SimpleNamespace(find=lambda _at: attribute)
        with tempfile.TemporaryDirectory() as folder:
            run = assessment.Run('fixture', plan, folder, runtime, say=lambda *_: None)
            with patch.object(whad_backend.time, 'sleep', side_effect=KeyboardInterrupt()):
                with run:
                    run.close_with('connection', client.close)
                    gatt.perform(client, database, {'method': 'subscribe', 'at': {}}, lambda: 0)
                    self.fail('operation continued after cancellation')
            self.assertEqual(run.value['execution'], 'interrupted')
            self.assertEqual(run.value['cleanup']['status'], 'failed')
            self.assertEqual(run.code, 1)
            self.assertEqual(calls, ['unsubscribe_callback', 'disconnect'])
            manifest = json.loads(pathlib.Path(run.session.path(run.session.id, 'manifest.json')).read_text())
            self.assertEqual((manifest['execution'], manifest['cleanup']), ('interrupted', 'failed'))


if __name__ == '__main__':
    unittest.main()
