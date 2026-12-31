"""PC/SC captures retain private evidence while console summaries omit identities."""
import contextlib
import glob
import io
import pathlib
import shlex
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import capture, read as card_read
from lib.session import Session
from pcsc_fixture import load_smart_card

app = load_smart_card()


class Captures(unittest.TestCase):
    def test_failed_opensc_query_is_not_complete(self):
        app.SELECTED, app.READER_SNAPSHOT = 'selected', ('selected',)
        app.readers = lambda: ['selected']
        with mock.patch.object(app.opensc_runtime, 'run', return_value=types.SimpleNamespace(stdout='partial', returncode=1)):
            value = app.output('pkcs15-tool', '--list-keys')
        self.assertEqual(value, 'partial')
        self.assertFalse(value.complete)

    def run_read(self, partial=False, reader='PRIVATE READER'):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = directory.name
        app.OUT = root
        aid = bytes.fromhex('a0000000031010')
        def discovery(send, result):
            result.update(status='found', source='directory', directory='present',
                          coverage='partial' if partial else 'complete', names=[aid], issues=[])
            return [aid]
        app.bank_applications = discovery
        handoff = mock.Mock()
        card = types.SimpleNamespace(getATR=lambda: [0x3B, 0x99, 0xAB], handoff=handoff)
        output = io.StringIO()
        with Session('smartcard', 'smart-card', root) as session:
            # The specialist inventory must never read an application (no GPO): read_application must not be called.
            with mock.patch.object(app.pcsc_transport, 'sender', return_value=None), \
                 mock.patch.object(app.emv, 'read_application', side_effect=AssertionError('specialist inventory sent GPO')), \
                 contextlib.redirect_stdout(output):
                app.report(reader, card, session)
        handoff.assert_called_once_with()
        paths = glob.glob(root + '/captures/*/capture.json')
        self.assertEqual(len(paths), 1)
        value = capture.load(paths[0])
        # No record is read, so no PAN exists anywhere; the reader name and ATR never reach the screen.
        for secret in (reader, '3B 99 AB'):
            self.assertNotIn(secret, output.getvalue())
        self.assertIn('dkit cards read --backend pcsc --profile emv', output.getvalue())
        return value, pathlib.Path(paths[0]), session

    def test_explicit_read_guidance_uses_the_published_command_and_exact_selector(self):
        reader = 'private "quoted" reader $(literal) ; test'
        value, path, _ = self.run_read(reader=reader)
        artifact = next(item for item in value['artifacts'] if item['role'] == 'private_inventory')
        private = (path.parent / artifact['path']).read_text()
        line = next(line for line in private.splitlines() if 'Read it explicitly with Cards:' in line)
        command = shlex.split(line.split('Cards: ', 1)[1])
        self.assertEqual(command[:3], ['dkit', 'cards', 'read'])
        options = card_read.options(command[3:], command[2])
        self.assertEqual((options.backend, options.profile, options.reader), ('pcsc', 'emv', reader))
        self.assertTrue(options.allow_state_change)

    def test_inventory_lists_directory_without_gpo(self):
        value, path, session = self.run_read()
        self.assertEqual(value['coverage'], 'complete')
        self.assertEqual(value['format'], capture.FORMAT)
        self.assertIn('atr', value['read'])
        self.assertIn('application_directory', value['read'])
        kinds = {o['code']: o for o in session.observations}
        self.assertEqual(kinds['card.type']['value'], 'payment_card')
        self.assertEqual(kinds['payment.applications']['value'], 1)
        self.assertEqual(kinds['payment.applications']['scope'], 'configured_or_directory_applications')

    def test_partial_directory_is_reported_not_read(self):
        value, _, session = self.run_read(partial=True)
        kinds = {o['code']: o for o in session.observations}
        self.assertEqual(kinds['payment.applications'].get('coverage'), 'partial')
        self.assertIn('application_directory', value['read'])


if __name__ == '__main__':
    unittest.main()
