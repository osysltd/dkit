"""Multiple PC/SC readers must never cause an implicit card selection."""
import os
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
from pcsc_fixture import Factory
SOURCE = ROOT / 'tools/apps/cards/smart-card.py'
for name in ('smartcard', 'smartcard.CardConnection', 'smartcard.Exceptions', 'smartcard.System'):
    sys.modules[name] = types.ModuleType(name)
sys.modules['smartcard.CardConnection'].CardConnection = object
sys.modules['smartcard.Exceptions'].CardConnectionException = type('CardError', (Exception,), {})
sys.modules['smartcard.Exceptions'].NoCardException = type('NoCard', (Exception,), {})
sys.modules['smartcard.System'].readers = lambda: []
source = SOURCE.read_text(encoding='utf-8')
if os.environ.get('DKIT_TEST_CARD_SELECTION_BASELINE'):
    source = subprocess.check_output(['git', 'show', 'HEAD:tools/apps/cards/smart-card.py'], cwd=ROOT, text=True)
NS = {'__name__': 'card_selection_test', '__file__': str(SOURCE)}
exec(compile(source[:source.index('\ntry:\n    main()')], str(SOURCE), 'exec'), NS)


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
        NS['SELECTED'], NS['READER_SNAPSHOT'], NS['LEASE'] = None, (), None
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.factory = Factory(lambda: self.readers, temporary.name)
        inventory = patch.object(pcsc_ownership, 'inventory', side_effect=self.factory.inventory)
        inventory.start()
        self.addCleanup(inventory.stop)
        owned = patch.object(pcsc_ownership, 'Connection', side_effect=self.factory)
        owned.start()
        self.addCleanup(owned.stop)

    def test_multiple_readers_require_selection(self):
        with self.assertRaises(ValueError):
            NS['wait'](.01)
        self.assertEqual(self.opened, [])

    def test_exact_selection_and_no_fallback(self):
        reader, card = NS['wait'](.01, 'selected')
        self.addCleanup(card.release)
        self.assertEqual(str(reader), 'selected')
        self.assertEqual(self.opened, ['selected'])
        with self.assertRaises(ValueError):
            NS['wait'](.01, 'missing')
        self.assertEqual(self.opened, ['selected'])

    def test_native_connection_is_exclusive_with_leave_card(self):
        _, card = NS['wait'](.01, 'selected')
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
        with self.assertRaises(pcsc_ownership.Busy): NS['wait'](.01, 'selected')
        self.assertEqual(self.opened, ['selected'])

    def test_main_keeps_lease_after_native_handoff_and_releases_at_end(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        def report(reader, card, session):
            card.handoff()
            with self.assertRaises(pcsc_ownership.Busy):
                pcsc_ownership.Connection(reader)
        with patch.dict(NS, {'OUT': temporary.name, 'report': report}), \
             patch.object(sys, 'argv', ['smart-card', '--reader', 'selected']):
            NS['main']()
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
            with self.assertRaises(RuntimeError): NS['main']()
        with pcsc_ownership.Connection(str(self.readers[1])): pass

    def test_primary_report_failure_and_cleanup_are_recorded_separately(self):
        primary = ValueError('synthetic report failed')
        with tempfile.TemporaryDirectory() as output:
            def report(reader, card, session):
                card.native.raw.disconnect = lambda: (_ for _ in ()).throw(OSError('private disconnect'))
                card.native.raw.release = lambda: (_ for _ in ()).throw(RuntimeError('private release'))
                raise primary
            with patch.dict(NS, {'OUT': output, 'report': report}), \
                 patch.object(sys, 'argv', ['smart-card', '--reader', 'selected']):
                with self.assertRaises(ValueError) as raised: NS['main']()
            self.assertIs(raised.exception, primary)
            result = json.loads(next(pathlib.Path(output).glob('sessions/*/manifest.json')).read_text())
            self.assertEqual((result['execution'], result['cleanup']), ('failed', 'failed'))
            self.assertIn('pcsc_cleanup_failed', result['warnings'])

    def test_successful_report_with_failed_cleanup_is_not_completed(self):
        with tempfile.TemporaryDirectory() as output:
            def report(reader, card, session):
                card.native.raw.disconnect = lambda: (_ for _ in ()).throw(OSError('private disconnect'))
            with patch.dict(NS, {'OUT': output, 'report': report}), \
                 patch.object(sys, 'argv', ['smart-card', '--reader', 'selected']):
                with self.assertRaises(RuntimeError): NS['main']()
            result = json.loads(next(pathlib.Path(output).glob('sessions/*/manifest.json')).read_text())
            self.assertEqual((result['execution'], result['cleanup']), ('failed', 'failed'))

    def test_child_timeout_cleanup_failure_survives_parent_release(self):
        failure = subprocess.TimeoutExpired('fixture', 1)
        failure.pcsc_cleanup = {'status': 'failed', 'errors': ('native_cleanup_unverified',)}
        with tempfile.TemporaryDirectory() as output:
            with patch.dict(NS, {'OUT': output, 'report': lambda *_: (_ for _ in ()).throw(failure)}), \
                 patch.object(sys, 'argv', ['smart-card', '--reader', 'selected']):
                with self.assertRaises(subprocess.TimeoutExpired) as raised: NS['main']()
            self.assertIs(raised.exception, failure)
            result = json.loads(next(pathlib.Path(output).glob('sessions/*/manifest.json')).read_text())
            self.assertEqual((result['execution'], result['cleanup']), ('failed', 'failed'))

    def test_output_does_not_swallow_child_cleanup_failure(self):
        NS['SELECTED'], NS['READER_SNAPSHOT'] = 'selected', ('first', 'selected')
        failure = subprocess.TimeoutExpired('fixture', 1)
        failure.pcsc_cleanup = {'status': 'failed', 'errors': ('native_cleanup_unverified',)}
        with patch.object(NS['opensc_runtime'], 'run', side_effect=failure):
            with self.assertRaises(subprocess.TimeoutExpired): NS['output']('pkcs15-tool', '--list-keys')
            with self.assertRaises(subprocess.TimeoutExpired): NS['content']('data', 'fixture', 'fixture')

    def test_reader_change_and_description_collision_fail(self):
        NS['SELECTED'], NS['READER_SNAPSHOT'] = 'selected', ('first', 'selected')
        self.assertEqual(NS['selection_args']('pkcs15-tool'), ('--reader', 'selected'))
        self.assertEqual(NS['selection_args']('pkcs11-tool'), ('--slot-description', 'selected'))
        self.readers.reverse()
        with self.assertRaises(ValueError): NS['selection_args']('pkcs11-tool')
        name = 'x' * 64
        self.readers = [self.Reader(name + '1'), self.Reader(name + '2')]
        NS['SELECTED'], NS['READER_SNAPSHOT'] = name + '1', tuple(map(str, self.readers))
        with self.assertRaises(ValueError): NS['selection_args']('pkcs11-tool')


if __name__ == '__main__':
    if os.environ.get('DKIT_TEST_CARD_SELECTION_BASELINE'):
        unittest.main(defaultTest='Selection.test_multiple_readers_require_selection')
    else:
        unittest.main()
