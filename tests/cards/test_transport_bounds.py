"""Nested budgets, exact APDU validation and strict ISO-DEP frame boundaries."""
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import apdu, iso_dep, pcsc_transport
COMMAND = bytes.fromhex('00CA000000')


class ApduBounds(unittest.TestCase):
    def test_exact_rejects_malformed_and_unsupported_commands_before_send(self):
        for value in (b'123', bytes.fromhex('00CA00000000'), bytes.fromhex('00CA00000000020A'), bytes.fromhex('00CA00000000010A00'), 5):
            calls = []
            with self.subTest(value=value), self.assertRaises((ValueError, TypeError)):
                apdu.exchange(value, lambda: calls.append(value) or b'\x90\0')
            self.assertFalse(calls)

    def test_all_short_cases_preserve_absent_or_maximum_le(self):
        for value in ('00CA0000', '00CA000000', '00CA0000020102', '00CA000002010200', '00CA0000020102FF'):
            self.assertEqual(apdu.encode(*apdu.parse(value)), bytes.fromhex(value))

    def test_extended_cases_keep_their_lengths(self):
        data = bytes(range(256))
        for value, le in (('00CA0000000000', 65536), ('00CA0000000101', 257), ('00CA0000000100' + data.hex(), 0),
                          ('00CA0000000100' + data.hex() + '0000', 65536), ('00CA00000000010A0101', 257)):
            with self.subTest(size=len(value) // 2, le=le):
                parsed = apdu.parse(value)
                self.assertEqual(parsed[-1], le)
                self.assertEqual(apdu.encode(*parsed), bytes.fromhex(value))
                self.assertEqual(apdu.exchange(bytes.fromhex(value), lambda: b'\x90\0'), b'\x90\0')
        for wrong in ((0, 0, 0, 0, bytes(65536)), (0, 0, 0, 0, b'', 65537)):
            self.assertRaises(ValueError, apdu.encode, *wrong)

    def test_transports_without_extended_form_refuse_before_sending(self):
        connection = types.SimpleNamespace(CardConnection=types.SimpleNamespace(T0_protocol=1))
        card = mock.Mock()
        card.getProtocol.return_value = 1
        with mock.patch.dict(sys.modules, {'smartcard': types.ModuleType('smartcard'), 'smartcard.CardConnection': connection}):
            self.assertRaises(apdu.Unsupported, pcsc_transport.sender(card), bytes.fromhex('00CA0000000101'))
        card.transmit.assert_not_called()

    def test_nonbyte_response_is_not_converted_to_zeros(self):
        for value in (2, [0x90, 0], '9000'):
            with self.subTest(value=value), self.assertRaises((ValueError, TypeError)):
                apdu.exchange(COMMAND, lambda: value)

    def test_exact_honors_response_limit(self):
        token = apdu.CURRENT_BUDGET.set(apdu.Budget(apdu.Limits(response_bytes=2)))
        try:
            with self.assertRaises(ValueError):
                apdu.exchange(COMMAND, lambda: b'abc\x90\0')
        finally:
            apdu.CURRENT_BUDGET.reset(token)

    def test_exact_honors_exchange_limit_without_double_counting_logical(self):
        token = apdu.CURRENT_BUDGET.set(apdu.Budget(apdu.Limits(exchanges=1)))
        try:
            apdu.exchange(COMMAND, lambda: b'\x90\0')
            with self.assertRaises(TimeoutError):
                apdu.exchange(COMMAND, lambda: b'\x90\0')
        finally:
            apdu.CURRENT_BUDGET.reset(token)
        result = apdu.logical(COMMAND, lambda c: apdu.exchange(c, lambda: b'\x90\0'), apdu.Limits(exchanges=1))
        self.assertEqual(result, b'\x90\0')

    def test_nested_logical_cannot_extend_parent_deadline(self):
        clock = [0.0]
        token = apdu.CURRENT_BUDGET.set(apdu.Budget(apdu.Limits(seconds=1), lambda: clock[0]))
        def late(command):
            clock[0] = 2
            return b'\x90\0'
        try:
            with self.assertRaises(TimeoutError):
                apdu.logical(COMMAND, late, apdu.Limits(seconds=30))
        finally:
            apdu.CURRENT_BUDGET.reset(token)

    def test_nested_logical_honors_parent_exchange_and_byte_limits(self):
        for limits, response in ((apdu.Limits(exchanges=1), b'a\x61\x01'), (apdu.Limits(response_bytes=1), b'ab\x90\0')):
            token = apdu.CURRENT_BUDGET.set(apdu.Budget(limits))
            calls = []
            try:
                with self.assertRaises((ValueError, TimeoutError)):
                    apdu.logical(COMMAND, lambda c: calls.append(c) or response)
            finally:
                apdu.CURRENT_BUDGET.reset(token)
            self.assertEqual(len(calls), 1)

    def test_cooperative_cancel_prevents_next_command(self):
        budget = apdu.Budget()
        budget.cancel()
        token = apdu.CURRENT_BUDGET.set(budget)
        calls = []
        try:
            with self.assertRaises(KeyboardInterrupt):
                apdu.logical(COMMAND, lambda c: calls.append(c) or b'\x90\0')
        finally:
            apdu.CURRENT_BUDGET.reset(token)
        self.assertFalse(calls)

    def test_secure_messaging_continuation_needs_application_wrapper(self):
        for cla in (0x04, 0x0C, 0x60, 0x6F):
            for status in (b'\x61\x01', b'\x6C\x01'):
                calls = []
                with self.subTest(cla=cla, status=status), self.assertRaises(ValueError):
                    apdu.logical(bytes((cla, 0xCA, 0, 0, 0)), lambda c: calls.append(c) or status)
                self.assertEqual(len(calls), 1)
        self.assertEqual(apdu.exchange(bytes.fromhex('0CCA000000'), lambda: b'\x61\x01'), b'\x61\x01')

    def test_journal_truncates_oversized_invalid_response(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(ValueError):
                with apdu.Run(None, 'nfcd', folder) as run:
                    apdu.exchange(COMMAND, lambda: b'x' * (apdu.MAX_APDU + 100))
            event = json.loads(pathlib.Path(run.journal).read_text().splitlines()[-1])
            self.assertLessEqual(len(event['response']), apdu.MAX_APDU * 2)
            self.assertTrue(event['response_truncated'])
            apdu.check(json.loads(pathlib.Path(run.result).read_text()))


class IsoBounds(unittest.TestCase):
    def card(self, answer, ats=b'\x02\x05'):
        calls = []
        def frame(data):
            calls.append(data)
            return ats if data == b'\xE0\x40' else answer(data)
        card = iso_dep.Card(frame, lambda: True, RuntimeError)
        calls.clear()
        return card, calls

    def test_malformed_ats_is_rejected(self):
        for ats in (b'\x05\x05', b'\x03\x75\0', b'\x02\x85', b'\x02\x09'):
            with self.subTest(ats=ats), self.assertRaises(RuntimeError):
                self.card(lambda data: b'\x02\x90\0', ats)

    def test_reserved_wtx_values_are_rejected_without_reply(self):
        for packet in (b'\xF2\0', b'\xF2\x3c', b'\xF2\x3f', b'\xF2\x81', b'\xFA\x01'):
            card, calls = self.card(lambda data: packet)
            with self.subTest(packet=packet), self.assertRaises(RuntimeError):
                card.transfer(COMMAND)
            self.assertEqual(len(calls), 1)

    def test_ack_with_data_is_rejected_before_another_chunk(self):
        card, calls = self.card(lambda data: b'\xA2\0', b'\x02\0')
        with self.assertRaises(RuntimeError):
            card.transfer(bytes(range(30)))
        self.assertEqual(len(calls), 1)

    def test_frame_cannot_exceed_advertised_receive_size(self):
        card, _ = self.card(lambda data: b'\x02' + bytes(60))
        with self.assertRaises(RuntimeError):
            card.transfer(COMMAND)

    def test_failed_card_requires_new_selection(self):
        card, _ = self.card(lambda data: None)
        with self.assertRaises(RuntimeError):
            card.transfer(COMMAND)
        calls = []
        card.frame = lambda data: calls.append(data) or b'\x02\x90\0'
        with self.assertRaises(RuntimeError):
            card.transfer(COMMAND)
        self.assertFalse(calls)

    def test_close_releases_logical_session_without_more_io(self):
        card, calls = self.card(lambda data: b'\x02\x90\0')
        card.close()
        with self.assertRaises(RuntimeError):
            card.transfer(COMMAND)
        self.assertFalse(calls)


if __name__ == '__main__':
    unittest.main()
