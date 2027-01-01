"""Full public EMV acquisition and terminal output using synthetic cards only."""
import contextlib
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import acquisition, application_read, emv, read

AID = bytes.fromhex('A0000000031010')
PAN = '1234567890123456'


def field(tag, data):
    return bytes.fromhex(tag) + (bytes([len(data)]) if len(data) < 128 else b'\x81' + bytes([len(data)])) + data


def card(count=2, *, fail_at=None, format_status=b'\x90\x00', malformed=False):
    calls = []
    def send(command):
        calls.append(command)
        if command[1] == 0xa4:
            name = command[5:5 + command[4]]
            body = field('61', field('4F', AID)) if name == emv.PPSE else field('84', AID)
            if name == AID and count is not None:
                body += field('9F4D', bytes([11, count]))
            return field('6F', body) + b'\x90\x00'
        if command[1] == 0xa8:
            return field('80', bytes.fromhex('000008010100')) + b'\x90\x00'
        if command[1] == 0xca:
            tag = command[2:4].hex().upper()
            if tag == '9F4F':
                return field(tag, bytes.fromhex('9A039F02065F2A029F4E04')) + format_status
            if tag == '9F36':
                return field(tag, bytes.fromhex('002A')) + b'\x90\x00'
            return b'\x6a\x88'
        if command[1] == 0xb2:
            if command[3] >> 3 == 1:
                return field('70', field('5A', bytes.fromhex(PAN)) + field('5F24', bytes.fromhex('291231'))
                             + field('DF01', bytes.fromhex('DEADBEEF'))) + b'\x90\x00'
            if command[2] == fail_at:
                raise TimeoutError('synthetic removal')
            return (b'\x00' if malformed else bytes.fromhex('2701010000000012340978') + b'SHOP') + b'\x90\x00'
        raise AssertionError('undeclared command ' + command.hex())
    send.calls = calls
    return send


class Details(unittest.TestCase):
    def options(self, operation='read'):
        return read.options(['--backend', 'nfcd', '--profile', 'emv'] +
                            (['--allow-state-change'] if operation == 'read' else []), operation)

    def test_common_read_requests_auxiliary_and_history(self):
        send, state = card(), {}
        self.assertEqual(application_read.read_emv(self.options(), send, state), ('completed', None))
        app = state['apps'][0]
        self.assertEqual(app['number'], PAN)
        self.assertEqual(app['tags']['9F36'], '002a')
        self.assertEqual(len(app['payments']), 2)
        self.assertEqual(app['payments'][0]['amount'], '000000001234')
        self.assertEqual(app['payments'][0]['shop'], 'SHOP')
        self.assertEqual(app['history']['status'], 'complete')
        self.assertEqual(app['history']['records']['1']['status'], '9000')
        self.assertEqual(app['auxiliary']['9F17']['status'], '6A88')

    def test_inspection_still_only_selects_directory(self):
        send, state = card(), {}
        self.assertEqual(application_read.read_emv(self.options('inspect'), send, state), ('completed', None))
        self.assertEqual([command[1] for command in send.calls], [0xa4])

    def test_default_budget_covers_a_full_advertised_log(self):
        self.assertEqual(self.options().max_exchanges, 512)

    def test_log_sfi_outside_11_to_30_is_rejected_before_any_command(self):
        for sfi in (0, 1, 10, 31):
            calls, observed = [], {}
            def send(command):
                calls.append(command)
                return field('9F4F', bytes.fromhex('9A03')) + b'\x90\x00'
            with self.subTest(sfi=sfi):
                self.assertIsNone(emv.payments(send, bytes([sfi, 1]), observed=observed))
                self.assertEqual(calls, [])
                self.assertEqual(observed['status'], 'malformed_entry')

    def test_all_advertised_log_records_are_read(self):
        for count in (0, 51, 255):
            with self.subTest(count=count):
                app = emv.read_application(card(count), AID)
                self.assertEqual(len(app['payments']), count)
                self.assertEqual(app['history']['status'], 'complete')

    def test_absent_history_is_distinct_from_refused_format(self):
        absent = emv.read_application(card(None), AID)
        refused = emv.read_application(card(format_status=b'\x69\x82'), AID)
        self.assertIsNone(absent['payments'])
        self.assertEqual(absent['history']['status'], 'not_advertised')
        self.assertEqual(refused['history']['status'], 'format_refused')
        self.assertEqual(refused['history']['format_status'], '6982')
        self.assertEqual(refused['coverage'], 'partial')

    def test_malformed_log_keeps_exact_response_and_reason(self):
        app = emv.read_application(card(malformed=True), AID)
        self.assertEqual(app['history']['records']['1']['data'], '00')
        self.assertEqual(app['history']['status'], 'partial')
        self.assertIn('log_record_unread', [issue['reason'] for issue in app['issues']])

    def test_refused_log_record_does_not_hide_later_records(self):
        send = card(3)
        def wire(command):
            if command[1] == 0xb2 and command[3] >> 3 == 11 and command[2] == 2:
                return b'\x69\x82'
            return send(command)
        app = emv.read_application(wire, AID)
        self.assertEqual(len(app['payments']), 2)
        self.assertEqual(app['history']['records']['2']['status'], '6982')
        self.assertIn('3', app['history']['records'])
        self.assertEqual(app['history']['status'], 'partial')

    def test_get_data_can_supply_missing_log_entry(self):
        send = card(None)
        def wire(command):
            if command == bytes.fromhex('80CA9F4D00'):
                return field('9F4D', b'\x0b\x02') + b'\x90\x00'
            return send(command)
        app = emv.read_application(wire, AID)
        self.assertEqual(len(app['payments']), 2)
        self.assertEqual(app['history']['status'], 'complete')

    def test_interruption_preserves_application_fields_and_log_prefix(self):
        observed = {}
        with self.assertRaises(TimeoutError):
            emv.read_application(card(fail_at=2), AID, observed=observed)
        self.assertEqual(observed['number'], PAN)
        self.assertEqual(observed['tags']['9F36'], '002a')
        self.assertEqual(observed['history']['records']['1']['data'], '270101000000001234097853484f50')
        self.assertEqual(observed['history']['status'], 'partial')
        self.assertEqual(len(observed['payments']), 1)

    def test_human_output_contains_full_data_but_json_summary_stays_private(self):
        app = emv.read_application(card(), AID)
        app['label'] = 'SYNTHETIC\x1b[2J\nLABEL'
        app['records']['9.1'] = 'ab' * 4096
        with tempfile.TemporaryDirectory() as folder:
            path = acquisition.payment(folder, [app])
            summary = {'status': 'completed', 'operation': 'read', 'profile': 'emv', 'capture': path}
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(read.emit(summary, details=True), 0)
            text = output.getvalue()
            for value in (PAN, 'deadbeef', 'SHOP', '000000001234', 'ab' * 4096, 'Transaction history'):
                self.assertIn(value, text)
            self.assertNotIn('\x1b', text)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                read.emit(summary)
            self.assertEqual(json.loads(output.getvalue()), summary)
            self.assertNotIn(PAN, output.getvalue())

    def test_automatic_phone_loop_uses_full_display(self):
        spec = importlib.util.spec_from_file_location('emv_detail_phone', ROOT / 'tools/apps/cards/cards.py')
        nfc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(nfc)
        output = io.StringIO()
        # Unrelated key diagnostics are outside acquisition/display verification.
        with patch.object(nfc.emv_keys, 'inspect', side_effect=lambda apps, *args: [app.update(rsa_keys=[]) for app in apps]), \
                patch.object(nfc.emv_keys, 'lines', return_value=[]), patch.object(nfc, 'yes', return_value=False), \
                contextlib.redirect_stdout(output):
            nfc.bank_card(card())
        self.assertIn(PAN, output.getvalue())
        self.assertIn('deadbeef', output.getvalue())
        self.assertIn('SHOP', output.getvalue())

    def test_automatic_phone_interruption_preserves_and_displays_partial_read(self):
        spec = importlib.util.spec_from_file_location('emv_detail_phone', ROOT / 'tools/apps/cards/cards.py')
        nfc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(nfc)
        with tempfile.TemporaryDirectory() as folder, patch.object(nfc, 'OUT', folder), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(TimeoutError):
                nfc.bank_card(card(fail_at=2))
            self.assertIn(PAN, output.getvalue())
            self.assertIn('SHOP', output.getvalue())
            manifests = list(pathlib.Path(folder).glob('captures/*/capture.json'))
            self.assertEqual(len(manifests), 1)
            record = nfc.capture.load(manifests[0])
            self.assertEqual(record['coverage'], 'partial')
            artifact = next(item for item in record['artifacts'] if item['role'] == 'application_data')
            app = json.loads((manifests[0].parent / artifact['path']).read_bytes())[0]
            self.assertEqual(app['number'], PAN)
            self.assertEqual(len(app['payments']), 1)

    def test_partial_capture_failure_does_not_replace_transport_failure(self):
        spec = importlib.util.spec_from_file_location('emv_detail_phone', ROOT / 'tools/apps/cards/cards.py')
        nfc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(nfc)
        with patch.object(nfc.acquisition, 'payment', side_effect=OSError('synthetic full filesystem')), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(TimeoutError) as failure:
            nfc.bank_card(card(fail_at=2))
        self.assertEqual(failure.exception.capture_failure, 'OSError')


if __name__ == '__main__':
    unittest.main()
