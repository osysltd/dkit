"""PC/SC captures retain private evidence while console summaries omit identities."""
import contextlib
import glob
import io
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import capture
from lib.session import Session

for name in ('smartcard', 'smartcard.CardConnection', 'smartcard.Exceptions', 'smartcard.System'):
    sys.modules[name] = types.ModuleType(name)
sys.modules['smartcard.CardConnection'].CardConnection = object
Error = type('CardError', (Exception,), {})
sys.modules['smartcard.Exceptions'].CardConnectionException = Error
sys.modules['smartcard.Exceptions'].NoCardException = type('NoCard', (Exception,), {})
sys.modules['smartcard.System'].readers = lambda: []
SOURCE = ROOT / 'tools/apps/cards/smart-card.py'
source = SOURCE.read_text()
NS = {'__name__': 'pcsc_capture_test', '__file__': str(SOURCE)}
exec(compile(source[:source.index('\ntry:\n    main()')], str(SOURCE), 'exec'), NS)


class Captures(unittest.TestCase):
    def test_failed_opensc_query_is_not_complete(self):
        NS['SELECTED'], NS['READER_SNAPSHOT'] = 'selected', ('selected',)
        NS['readers'] = lambda: ['selected']
        with mock.patch.object(NS['opensc_runtime'], 'run', return_value=types.SimpleNamespace(stdout='partial', returncode=1)):
            value = NS['output']('pkcs15-tool', '--list-keys')
        self.assertEqual(value, 'partial')
        self.assertFalse(value.complete)

    def run_read(self, removed=False):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = directory.name
        NS['OUT'] = root
        aid = bytes.fromhex('a0000000031010')
        def discovery(send, result):
            result.update(status='found', source='directory', directory='present', coverage='complete', names=[aid], issues=[])
            return [aid]
        NS['bank_applications'] = discovery
        handoff = mock.Mock()
        card = types.SimpleNamespace(getATR=lambda: [0x3B, 0x99, 0xAB], handoff=handoff)
        app = {'label': 'PRIVATE LABEL', 'aid': aid.hex(), 'expiry': '2912', 'number': '5555444433332222',
               'records': {'1.1': 'SECRET RECORD'}, 'tags': {'5A': '5555444433332222'}, 'payments': [], 'coverage': 'complete'}
        output = io.StringIO()
        with Session('smartcard', 'smart-card', root) as session:
            with mock.patch.object(NS['pcsc_transport'], 'sender', return_value=None), \
                 mock.patch.object(NS['emv'], 'read_application', side_effect=Error('removed') if removed else None,
                                   return_value=app), contextlib.redirect_stdout(output):
                if removed:
                    with self.assertRaises(Error): NS['report']('PRIVATE READER', card, session)
                else:
                    NS['report']('PRIVATE READER', card, session)
        if removed:
            handoff.assert_not_called()
        else:
            handoff.assert_called_once_with()
        paths = glob.glob(root + '/captures/*/capture.json')
        self.assertEqual(len(paths), 1)
        value = capture.load(paths[0])
        for secret in ('PRIVATE READER', 'PRIVATE LABEL', '5555444433332222', '3B 99 AB'):
            self.assertNotIn(secret, output.getvalue())
        self.assertNotIn('5555444433332222', json.dumps(session.observations))
        return value, pathlib.Path(paths[0])

    def test_complete_private_capture(self):
        value, path = self.run_read()
        self.assertEqual(value['coverage'], 'complete')
        self.assertEqual(value['format'], capture.FORMAT)
        artifact = path.parent / value['artifacts'][0]['path']
        self.assertIn('5555444433332222', artifact.read_text())
        self.assertEqual(artifact.stat().st_mode & 0o777, 0o600)

    def test_interruption_preserves_available_objects(self):
        value, _ = self.run_read(removed=True)
        self.assertEqual(value['coverage'], 'partial')
        self.assertTrue(value['errors'])
        self.assertIn('atr', value['read'])
        self.assertGreater(len(value['requested']), len(value['read']))


if __name__ == '__main__':
    unittest.main()
