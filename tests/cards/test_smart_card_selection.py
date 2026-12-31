"""Multiple PC/SC readers must never cause an implicit card selection."""
import pathlib
import subprocess
import sys
import types
import tempfile
import json
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import pcsc_ownership
from pcsc_fixture import Factory, load_smart_card

app = load_smart_card()


class Selection(unittest.TestCase):
    def setUp(self):
        self.opened, self.native = [], []
        opened = self.opened
        native = self.native
        class Reader:
            def __init__(self, name): self.name = name
            def __str__(self): return self.name
            def createConnection(self):
                opened.append(self.name)
                return types.SimpleNamespace(connect=lambda **kw: native.append(kw), disconnect=lambda: None, release=lambda: None)
        self.Reader = Reader
        self.readers = [Reader('first'), Reader('selected')]
        app.SELECTED, app.READER_SNAPSHOT, app.LEASE = None, (), None
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = pathlib.Path(temporary.name) / 'records'
        output = patch.object(app, 'OUT', str(self.output))
        output.start()
        self.addCleanup(output.stop)
        self.factory = Factory(lambda: self.readers, temporary.name)
        inventory = patch.object(pcsc_ownership, 'inventory', side_effect=self.factory.inventory)
        inventory.start()
        self.addCleanup(inventory.stop)
        owned = patch.object(pcsc_ownership, 'Connection', side_effect=self.factory)
        owned.start()
        self.addCleanup(owned.stop)

    def test_multiple_readers_require_selection(self):
        with self.assertRaises(ValueError):
            app.wait(.01)
        self.assertEqual(self.opened, [])

    def test_exact_selection_and_no_fallback(self):
        reader, card = app.wait(.01, 'selected')
        self.addCleanup(card.release)
        self.assertEqual(str(reader), 'selected')
        self.assertEqual(self.opened, ['selected'])
        with self.assertRaises(ValueError):
            app.wait(.01, 'missing')
        self.assertEqual(self.opened, ['selected'])

    def test_native_connection_is_exclusive_with_leave_card(self):
        _, card = app.wait(.01, 'selected')
        self.addCleanup(card.release)
        self.assertEqual(self.native, [{'protocol': None, 'mode': 1, 'disposition': 0}])

    def test_native_busy_is_not_retried_or_replaced(self):
        def create():
            self.opened.append('selected')
            def connect(**kw):
                error = RuntimeError('fixture busy')
                error.hresult = 0x8010000B
                raise error
            return types.SimpleNamespace(connect=connect, release=lambda: None)
        self.readers[1].createConnection = create
        with self.assertRaises(pcsc_ownership.Busy): app.wait(.01, 'selected')
        self.assertEqual(self.opened, ['selected'])

    def test_main_keeps_lease_after_native_handoff_and_releases_at_end(self):
        def report(reader, card, session):
            card.handoff()
            with self.assertRaises(pcsc_ownership.Busy):
                pcsc_ownership.Connection(reader)
        with patch.object(app, 'report', report), \
             patch.object(sys, 'argv', ['smart-card', '--reader', 'selected']):
            app.main()
        with pcsc_ownership.Connection(str(self.readers[1])): pass

    def test_inventory_snapshot_failure_after_connect_releases_owner(self):
        calls = []
        def readers(**unused):
            calls.append(True)
            if len(calls) > 1:
                raise RuntimeError('fixture snapshot failed')
            return [str(item) for item in self.readers]
        with patch.object(pcsc_ownership, 'inventory', side_effect=readers), \
             patch.object(sys, 'argv', ['smart-card', '--reader', 'selected']):
            with self.assertRaises(RuntimeError): app.main()
        with pcsc_ownership.Connection(str(self.readers[1])): pass
        self.assertEqual(len(list(self.output.glob('sessions/*/manifest.json'))), 1)

    def test_primary_report_failure_and_cleanup_are_recorded_separately(self):
        primary = ValueError('synthetic report failed')
        def report(reader, card, session):
            card.native.raw.disconnect = lambda: (_ for _ in ()).throw(OSError('private disconnect'))
            card.native.raw.release = lambda: (_ for _ in ()).throw(RuntimeError('private release'))
            raise primary
        with patch.object(app, 'report', report), \
             patch.object(sys, 'argv', ['smart-card', '--reader', 'selected']):
            with self.assertRaises(ValueError) as raised: app.main()
        self.assertIs(raised.exception, primary)
        result = json.loads(next(self.output.glob('sessions/*/manifest.json')).read_text())
        self.assertEqual((result['execution'], result['cleanup']), ('failed', 'failed'))
        self.assertIn('pcsc_cleanup_failed', result['warnings'])

    def test_successful_report_with_failed_cleanup_is_not_completed(self):
        def report(reader, card, session):
            card.native.raw.disconnect = lambda: (_ for _ in ()).throw(OSError('private disconnect'))
        with patch.object(app, 'report', report), \
             patch.object(sys, 'argv', ['smart-card', '--reader', 'selected']):
            with self.assertRaises(RuntimeError): app.main()
        result = json.loads(next(self.output.glob('sessions/*/manifest.json')).read_text())
        self.assertEqual((result['execution'], result['cleanup']), ('failed', 'failed'))

    def test_child_timeout_cleanup_failure_survives_parent_release(self):
        failure = subprocess.TimeoutExpired('fixture', 1)
        failure.pcsc_cleanup = {'status': 'failed', 'errors': ('native_cleanup_unverified',)}
        with patch.object(app, 'report', side_effect=failure), \
             patch.object(sys, 'argv', ['smart-card', '--reader', 'selected']):
            with self.assertRaises(subprocess.TimeoutExpired) as raised: app.main()
        self.assertIs(raised.exception, failure)
        result = json.loads(next(self.output.glob('sessions/*/manifest.json')).read_text())
        self.assertEqual((result['execution'], result['cleanup']), ('failed', 'failed'))

    def test_output_does_not_swallow_child_cleanup_failure(self):
        app.SELECTED, app.READER_SNAPSHOT = 'selected', ('first', 'selected')
        failure = subprocess.TimeoutExpired('fixture', 1)
        failure.pcsc_cleanup = {'status': 'failed', 'errors': ('native_cleanup_unverified',)}
        with patch.object(app.opensc_runtime, 'run', side_effect=failure):
            with self.assertRaises(subprocess.TimeoutExpired): app.output('pkcs15-tool', '--list-keys')
            with self.assertRaises(subprocess.TimeoutExpired): app.content('data', 'fixture', 'fixture')

    def test_reader_change_and_description_collision_fail(self):
        app.SELECTED, app.READER_SNAPSHOT = 'selected', ('first', 'selected')
        self.assertEqual(app.selection_args('pkcs15-tool'), ('--reader', 'selected'))
        self.assertEqual(app.selection_args('pkcs11-tool'), ('--slot-description', 'selected'))
        self.readers.reverse()
        with self.assertRaises(ValueError): app.selection_args('pkcs11-tool')
        name = 'x' * 64
        self.readers = [self.Reader(name + '1'), self.Reader(name + '2')]
        app.SELECTED, app.READER_SNAPSHOT = name + '1', tuple(map(str, self.readers))
        with self.assertRaises(ValueError): app.selection_args('pkcs11-tool')


if __name__ == '__main__':
    unittest.main()
