"""Phone NFC producers preserve partial data using common private capture records."""
import contextlib
import glob
import importlib.util
import io
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import capture
spec = importlib.util.spec_from_file_location('nfc_capture_test', ROOT / 'tools/apps/cards/cards.py')
nfc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nfc)


class Captures(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        nfc.OUT = self.folder.name

    def records(self):
        return [capture.load(path) for path in glob.glob(self.folder.name + '/captures/*/capture.json')]

    def test_removed_type2_preserves_observed_prefix(self):
        pages = [bytes(4)] * 4
        def partial(tag, target):
            target.extend(pages)
            raise nfc.DBusError('removed')
        with mock.patch.object(nfc, 'read_tag', partial), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(nfc.DBusError):
                nfc.tag_menu(None)
        values = self.records()
        self.assertEqual(len(values), 1)
        self.assertEqual(values[0]['coverage'], 'partial')
        self.assertEqual(values[0]['objects'][0]['ranges'][0]['data'], bytes(16).hex())
        self.assertEqual(values[0]['artifacts'][0]['role'], 'partial_memory')

    def test_removed_before_first_page_is_unavailable(self):
        path = nfc.acquisition.type2(self.folder.name, [], interrupted=True)
        value = capture.load(path)
        self.assertEqual(value['coverage'], 'unavailable')
        self.assertEqual(value['read'], [])
        self.assertIsNone(value['objects'][0]['byte_length'])

    def test_payment_opt_in_uses_opaque_capture(self):
        app = {'aid': 'A0000000031010', 'label': 'Test', 'number': '5555444433332222', 'expiry': '2912',
               'records': {}, 'payments': None, 'coverage': 'complete'}
        with mock.patch.object(nfc.emv, 'read_card', return_value=[app]), mock.patch.object(nfc, 'yes', return_value=True), contextlib.redirect_stdout(io.StringIO()):
            nfc.bank_card(None)
        value = self.records()[0]
        self.assertEqual(value['application']['kind'], 'payment')
        for path in pathlib.Path(self.folder.name).rglob('*'):
            self.assertNotIn(app['number'], path.name)
        self.assertEqual(value['artifacts'][0]['role'], 'application_data')

    def test_type4_read_is_preserved(self):
        answer = lambda path, interface, method: [['org.sailfishos.nfc.IsoDep']] if method == 'GetInterfaces' else [8]
        selected = lambda tag, cla, ins, p1, p2, aid, le: (b'', 0x9000 if aid.hex() == 'd2760000850101' else 0x6a82)
        discovery = {'names': [], 'status': 'not_found_in_configured_list', 'source': 'configured', 'directory': 'absent', 'coverage': 'complete'}
        with mock.patch.object(nfc.nfcd_transport, 'call', answer), mock.patch.object(nfc.nfcd_transport, 'transmit', selected), mock.patch.object(nfc.nfcd_transport, 'sender', return_value=None), \
             mock.patch.object(nfc.type4_reader, 'read', return_value=(b'abc', None)) as read, mock.patch.object(nfc.emv, 'discover', return_value=discovery), contextlib.redirect_stdout(io.StringIO()):
            nfc.describe('mock')
        read.assert_called_once_with(None, select_application=False, interrupted=(nfc.DBusError,))
        value = self.records()[0]
        self.assertEqual(value['application']['kind'], 'type4')
        self.assertEqual(value['objects'][0]['ranges'][0]['data'], b'abc'.hex())

    def test_type4_activation_records_validated_intent(self):
        application = types.SimpleNamespace(start=lambda: None, run=lambda duration: None,
            sessions=0, selections=0, calls=0, delivered=0, failed=0, pending={})
        options = types.SimpleNamespace(message=nfc.ndef.message(*nfc.ndef.text('synthetic')), writable=False, duration=1)
        with mock.patch.object(nfc.nfcd_transport, 'host_application', return_value=application), mock.patch.object(nfc.nfcd_transport, 'host_mode'), contextlib.redirect_stdout(io.StringIO()):
            nfc.emulate(options, object())
        paths = glob.glob(self.folder.name + '/profiles/*.json')
        self.assertEqual(len(paths), 1)
        from lib.cards import profile
        value = profile.load(paths[0])
        self.assertTrue(value['synthetic'])
        self.assertEqual(value['commands'], ['select', 'read_binary'])
        self.assertEqual(value['application']['kind'], 'type4')


if __name__ == '__main__':
    unittest.main()
