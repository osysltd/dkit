"""Bounded public EMV discovery and malformed-input regressions; no real cards."""
import contextlib
import io
import importlib.util
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import emv

H = bytes.fromhex
AID = H('A0000006581010')


def field(tag, data):
    tag = H(tag)
    size = bytes([len(data)]) if len(data) < 128 else b'\x81' + bytes([len(data)])
    return tag + size + data


def card(directory=b'\x6a\x82', select=b'\x6f\x00', gpo=None):
    calls = []
    def send(command):
        calls.append(command)
        if command[1] == 0xa4:
            name = command[5:5 + command[4]]
            if name in (emv.PPSE, b'1PAY.SYS.DDF01'):
                return directory
            return select + b'\x90\x00' if name == AID else b'\x6a\x82'
        if command[1] == 0xa8:
            return (field('80', b'\0\0') if gpo is None else gpo) + b'\x90\x00'
        return b'\x6a\x88'
    send.calls = calls
    return send


class Validation(unittest.TestCase):
    def test_strict_tlv_truncation(self):
        for value in (H('5A03AA'), H('5A8201'), H('5A800000'), H('9F81'), H('5A8101AA')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                list(emv.tlv(value, strict=True))

    def test_tlv_depth(self):
        value = b'\x5a\0'
        for _ in range(20):
            value = field('E1', value)
        with self.assertRaises(ValueError):
            list(emv.tlv(value, strict=True))

    def test_valid_nested_tlv(self):
        value = field('6F', field('50', b'LABEL') + field('5A', bytes(130)))
        self.assertEqual(dict(emv.tlv(value, strict=True))[0x50], b'LABEL')

    def test_tolerant_diagnostics_do_not_invent_truncated_value(self):
        self.assertEqual(list(emv.tlv(H('5A03AA'))), [])

    def test_dol_truncation_before_transmit(self):
        calls = []
        with self.assertRaises(ValueError):
            emv.options(calls.append, H('9F38'))
        self.assertFalse(calls)

    def test_reserved_dol_tag_before_transmit(self):
        with self.assertRaises(ValueError):
            emv.options(lambda command: self.fail('transmitted'), b'\x00\x01')

    def test_dol_long_ber_length(self):
        calls = []
        emv.options(lambda command: calls.append(command) or b'\x90\x00', H('DF0180'))
        self.assertEqual(calls[0][5:8], b'\x83\x81\x80')
        self.assertEqual(calls[0][4], 131)

    def test_dol_work_bound(self):
        with self.assertRaises(ValueError):
            emv.options(lambda command: self.fail('transmitted'), H('DF01FF'))

    def test_record_address_validation(self):
        for sfi, number in ((0, 1), (31, 1), (1, 0), (1, 256)):
            with self.subTest(sfi=sfi, number=number), self.assertRaises(ValueError):
                emv.read_record(lambda command: self.fail('transmitted'), sfi, number)

    def test_malformed_afl_never_reads_records(self):
        for value in (H('080100'), H('00010100'), H('08020100'), H('08010102'), H('09010100')):
            send = card(gpo=field('80', b'\0\0' + value))
            result = emv.read_application(send, AID)
            with self.subTest(value=value):
                self.assertEqual(result['coverage'], 'partial')
                self.assertTrue(any(x['reason'] == 'malformed_afl' for x in result['issues']))
                self.assertFalse(any(c[1] == 0xb2 for c in send.calls))

    def test_bad_gpo_and_fci_preserve_exact_bytes(self):
        result = emv.read_application(card(gpo=H('800100')), AID)
        self.assertEqual(result['options'], '800100')
        self.assertEqual(result['coverage'], 'partial')
        send = card(select=H('6F05AA'))
        result = emv.read_application(send, AID)
        self.assertEqual(result['answer'], '6f05aa')
        self.assertEqual(result['coverage'], 'partial')
        self.assertFalse(any(c[1] == 0xa8 for c in send.calls))

    def test_bad_gpo_transport_is_not_malformed_pdol(self):
        send = card()
        with self.assertRaisesRegex(ValueError, 'transport'):
            emv.read_application(lambda c: b'' if c[1] == 0xa8 else send(c), AID)

    def test_afl_total_work_is_bounded_before_transmit(self):
        send = card(gpo=field('80', b'\0\0' + H('0801FF0010010200')))
        result = emv.read_application(send, AID)
        self.assertEqual(result['coverage'], 'partial')
        self.assertFalse(any(c[1] == 0xb2 for c in send.calls))

    def test_record_refusal_is_explicit(self):
        result = emv.read_application(card(gpo=field('80', H('000008010100'))), AID)
        self.assertTrue(any(x['reason'] == 'record_refused' and x['status'] == '6A88' for x in result['issues']))
        self.assertEqual(result['unread_records']['1.1']['status'], '6A88')

    def test_selected_application_short_response_is_transport_error(self):
        with self.assertRaisesRegex(ValueError, 'transport'):
            emv.read_application(lambda command: b'\x90', AID)

    def test_data_object_short_response_is_transport_error(self):
        send = card()
        with self.assertRaisesRegex(ValueError, 'transport'):
            emv.read_application(lambda c: b'' if c[1] == 0xca else send(c), AID)

    def test_operation_is_declared(self):
        result = emv.read_application(card(), AID)
        self.assertEqual(result['operation']['name'], 'public_inspection')
        self.assertTrue(result['operation']['gpo_may_change_state'])


class Discovery(unittest.TestCase):
    def test_directory_requires_one_fci_template(self):
        for raw in (b'', field('5A', b'\x00'), field('70', b''), field('6F', b'') * 2):
            with self.subTest(raw=raw):
                result = emv.discover(card(directory=raw + b'\x90\x00'), fallback=False)
                self.assertEqual(result['coverage'], 'partial')
                self.assertEqual(result['directory'], 'malformed')
                self.assertEqual(result['names'], [])
                self.assertEqual(result['responses'][0]['data'], raw.hex())
                self.assertTrue(any(item['reason'] == 'malformed_directory' for item in result['issues']))

    def test_directory_unknown_extensions_and_outer_padding_are_preserved(self):
        entry = field('61', field('4F', AID) + field('DF01', b'extension'))
        raw = b'\x00' + field('6F', field('84', emv.PPSE) + field('A5', field('BF0C', entry))) + b'\xff'
        result = emv.discover(card(directory=raw + b'\x90\x00'), fallback=False)
        self.assertEqual(result['coverage'], 'complete')
        self.assertEqual(result['names'], [AID])
        self.assertEqual(result['responses'][0]['data'], raw.hex())

    def test_pse_records_require_one_record_template(self):
        entry = field('61', field('4F', AID))
        for raw in (b'', entry, field('6F', entry), field('70', entry) * 2):
            with self.subTest(raw=raw):
                def send(command):
                    return (field('6F', field('88', b'\x01')) if command[1] == 0xa4 else raw) + b'\x90\x00'
                result = emv.discover(send, emv.PSE, fallback=False)
                self.assertEqual(result['coverage'], 'partial')
                self.assertEqual(result['directory'], 'malformed')
                self.assertEqual(result['names'], [])
                self.assertEqual(result['responses'][-1]['data'], raw.hex())
                self.assertTrue(any(item['reason'] == 'malformed_directory_record' for item in result['issues']))

    def test_mir_is_configured(self):
        self.assertIn(AID.hex().upper(), emv.KNOWN)

    def test_absent_directory_uses_bounded_configuration(self):
        send = card()
        result = emv.discover(send)
        self.assertEqual(result['names'], [AID])
        self.assertEqual(result['source'], 'configured')
        self.assertEqual(result['directory'], 'absent')
        self.assertEqual(len(send.calls), 1 + len(emv.KNOWN))

    def test_pse_absence_uses_same_fallback(self):
        self.assertEqual(emv.discover(card(), b'1PAY.SYS.DDF01')['names'], [AID])

    def test_refusal_not_absence(self):
        result = emv.discover(card(directory=b'\x69\x85'))
        self.assertEqual(result['directory'], 'refused')
        self.assertEqual(result['coverage'], 'partial')

    def test_malformed_directory_retains_reason_and_fallback(self):
        result = emv.discover(card(directory=H('6F04AA9000')))
        self.assertEqual(result['names'], [AID])
        self.assertEqual(result['directory'], 'malformed')

    def test_nonpayment_is_bounded_not_universal_absence(self):
        result = emv.discover(lambda command: b'\x6a\x82')
        self.assertEqual(result['names'], [])
        self.assertEqual(result['status'], 'not_found_in_configured_list')

    def test_transport_failure_propagates(self):
        def disconnected(command):
            raise OSError('removed')
        with self.assertRaisesRegex(OSError, 'removed'):
            emv.discover(disconnected)

    def test_short_transport_response_is_error(self):
        with self.assertRaises(ValueError):
            emv.discover(lambda command: b'\x90')

    def test_pse_record_transport_failure_is_not_directory_malformed(self):
        def send(command):
            return field('6F', field('88', b'\x01')) + b'\x90\x00' if command[1] == 0xa4 else b''
        with self.assertRaisesRegex(ValueError, 'transport'):
            emv.discover(send, b'1PAY.SYS.DDF01')

    def test_directory_priority_and_deduplication(self):
        entry = field('61', field('4F', AID) + field('87', b'\x82'))
        result = emv.discover(card(directory=field('6F', entry + entry) + b'\x90\x00'))
        self.assertEqual(result['names'], [AID])
        self.assertEqual(result['entries'][0]['priority'], 2)
        self.assertTrue(result['entries'][0]['confirmation_required'])

    def test_pse_records_and_limit(self):
        entry = field('70', field('61', field('4F', AID)))
        calls = []
        def send(command):
            calls.append(command)
            return (field('6F', field('88', b'\x02')) if command[1] == 0xa4 else entry) + b'\x90\x00'
        result = emv.discover(send, b'1PAY.SYS.DDF01')
        self.assertEqual(result['names'], [AID])
        self.assertEqual(len(calls), 1 + emv.MAX_DIRECTORY_RECORDS)
        self.assertTrue(any(x['reason'] == 'directory_record_limit' for x in result['issues']))
        self.assertFalse(any(c[1] == 0xa8 for c in calls))

    def test_pse_record_end_completes_directory(self):
        entry = field('70', field('61', field('4F', AID)))
        def send(command):
            if command[1] == 0xa4:
                return field('6F', field('88', b'\x02')) + b'\x90\x00'
            return entry + b'\x90\x00' if command[2] == 1 else b'\x6a\x83'
        result = emv.discover(send, b'1PAY.SYS.DDF01')
        self.assertEqual(result['coverage'], 'complete')
        self.assertEqual(result['names'], [AID])

    def test_bad_directory_aid_rejected(self):
        result = emv.discover(card(directory=field('6F', field('61', field('4F', b'a'))) + b'\x90\x00'))
        self.assertEqual(result['names'], [AID])
        self.assertEqual(result['coverage'], 'partial')

    def test_read_card_reaches_mir_without_directory(self):
        self.assertEqual(emv.read_card(card())[0]['aid'], AID.hex().upper())


class Callers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT / 'tools/apps/cards/cards.py'
        spec = importlib.util.spec_from_file_location('nfc_emv_reader_test', path)
        cls.nfc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.nfc)
        modules = ('smartcard', 'smartcard.CardConnection', 'smartcard.Exceptions', 'smartcard.System')
        for name in modules:
            sys.modules[name] = types.ModuleType(name)
        sys.modules['smartcard.CardConnection'].CardConnection = object
        sys.modules['smartcard.Exceptions'].CardConnectionException = type('Removed', (Exception,), {})
        sys.modules['smartcard.Exceptions'].NoCardException = type('Missing', (Exception,), {})
        sys.modules['smartcard.System'].readers = lambda: []
        path = ROOT / 'tools/apps/cards/smart-card.py'
        source = path.read_text(encoding='utf-8')
        cls.smart = {'__name__': 'smart_emv_test', '__file__': str(path)}
        exec(compile(source[:source.index('\ntry:\n    main()')], str(path), 'exec'), cls.smart)

    def test_smartcard_no_pse(self):
        self.assertEqual(self.smart['bank_applications'](card()), [AID])

    def test_phone_reaches_read_without_ppse(self):
        nfc, send, readings = self.nfc, card(), []
        nfc.nfcd_transport.call = lambda path, interface, method: [['org.sailfishos.nfc.IsoDep']] if method == 'GetInterfaces' else [16]
        nfc.nfcd_transport.transmit = lambda *args: (b'', 0x6a82)
        nfc.nfcd_transport.sender = lambda tag: send
        nfc.bank_card = lambda *args: readings.append(args)
        with contextlib.redirect_stdout(io.StringIO()):
            names = nfc.describe('mock')
        self.assertIn('payment card', names)
        self.assertEqual(len(readings), 1)

    def test_notice_precedes_gpo(self):
        nfc, send, output = self.nfc, card(), io.StringIO()
        # Restore the actual function after the preceding caller test's stand-in.
        source = (ROOT / 'tools/apps/cards/cards.py').read_text(encoding='utf-8')
        start, end = source.index('def bank_card('), source.index('\ndef day(')
        exec(source[start:end], nfc.__dict__)
        nfc.yes = lambda *args: False
        def guarded(command):
            if command[1] == 0xa8:
                self.assertIn('GPO', output.getvalue())
            return send(command)
        with contextlib.redirect_stdout(output):
            nfc.bank_card(guarded)
        self.assertIn('may change', output.getvalue())


if __name__ == '__main__':
    unittest.main()
