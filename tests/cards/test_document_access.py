"""Access-method selection and read-boundary tests; no authentication primitives."""
import pathlib
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import passport as p


def offer(mapping=2, cipher=2, parameter=13, version=2):
    return p.do(0x31, p.do(0x30, p.do(6, p.PACE + bytes([mapping, cipher])) + p.do(2, bytes([version])) + p.do(2, bytes([parameter]))))


class Access(unittest.TestCase):
    def test_refused_master_context_never_reads_card_access_or_authenticates(self):
        calls = []
        def send(command):
            calls.append(command)
            return b'\x6a\x82'
        with mock.patch.object(p, 'read_file', side_effect=AssertionError('wrong file context')), \
             mock.patch.object(p, 'bac') as bac, mock.patch.object(p, 'pace') as pace:
            with self.assertRaises(p.AccessUnavailable) as caught:
                p.open_card(send, b'synthetic printed data')
        self.assertEqual(caught.exception.code, 'master_context_unavailable')
        self.assertEqual(calls, [bytes.fromhex('00A4000C023F00'), bytes.fromhex('00A4000C')])
        bac.assert_not_called()
        pace.assert_not_called()

    def test_successful_fallback_master_selection_retains_bac(self):
        replies = iter((b'\x6a\x82', b'\x90\x00', b'\x90\x00'))
        safe = types.SimpleNamespace()
        with mock.patch.object(p, 'read_file', return_value=None), mock.patch.object(p, 'bac', return_value=safe):
            result, label = p.open_card(lambda command: next(replies), b'synthetic printed data')
        self.assertIs(result, safe)
        self.assertEqual(label, 'BAC')

    def test_unsupported_advertisement_does_not_fall_back_to_bac(self):
        for value in (offer(mapping=3), offer(parameter=99), offer(version=3)):
            with self.subTest(value=value), mock.patch.object(p, 'read_file', return_value=value), mock.patch.object(p, 'bac') as bac:
                with self.assertRaises(p.AccessUnavailable):
                    p.open_card(lambda command: b'\x90\x00', b'synthetic printed data')
                bac.assert_not_called()

    def test_existing_pace_is_identified_without_expansion(self):
        safe = mock.Mock(return_value=b'\x90\x00')
        with mock.patch.object(p, 'read_file', return_value=offer()), mock.patch.object(p, 'pace', return_value=safe):
            result, label = p.open_card(lambda command: b'\x90\x00', b'synthetic printed data')
        self.assertEqual(label, 'PACE')
        self.assertEqual(result.access_info['selected']['mapping'], 'ECDH-GM')
        self.assertEqual(result.access_info['selected']['cipher'], 'AES-128')
        self.assertEqual(result.access_info['selected']['curve'], 'brainpoolP256r1')
        self.assertEqual(result.access_info['implementation'], 'project')
        self.assertEqual(result.access_info['chip_authentication'], 'not_performed')

    def test_bac_without_pace_is_explicit(self):
        safe = types.SimpleNamespace()
        with mock.patch.object(p, 'read_file', return_value=None), mock.patch.object(p, 'bac', return_value=safe):
            result, label = p.open_card(lambda command: b'\x90\x00', b'synthetic printed data')
        self.assertEqual(label, 'BAC')
        self.assertEqual(result.access_info['method'], 'BAC')

    def test_bad_card_access_is_typed(self):
        with mock.patch.object(p, 'read_file', return_value=b'\x31\x05\x30'), mock.patch.object(p, 'bac') as bac:
            with self.assertRaises(p.AccessUnavailable):
                p.open_card(lambda command: b'\x90\x00', b'synthetic printed data')
            bac.assert_not_called()

    def test_truncated_file_header_is_typed(self):
        replies = iter((b'\x90\x00', b'\x61\x82\x90\x00'))
        with self.assertRaises(p.Refused):
            p.read_file(lambda command: next(replies), 0x0101)

    def test_oversized_file_is_refused_before_followup_reads(self):
        replies = iter((b'\x90\x00', b'\x61\x83\x01\x00\x00\x90\x00'))
        with self.assertRaises(p.Refused):
            p.read_file(lambda command: next(replies), 0x0101)

    def test_oversized_chunk_preserves_all_received_bytes_as_partial(self):
        value = p.do(0x61, bytes(20))
        extra = bytes(15)
        replies = iter((b'\x90\x00', value[:8] + b'\x90\x00', extra + b'\x90\x00'))
        with self.assertRaises(p.IncompleteFile) as caught:
            p.read_file(lambda command: next(replies), 0x0101)
        self.assertEqual(caught.exception.partial, value[:8] + extra)

    def test_initial_read_warning_retains_unaccepted_payload(self):
        value = p.do(0x61, b'AB')
        for status in (b'\x62\x82', b'\x69\x82'):
            with self.subTest(status=status):
                replies = iter((b'\x90\x00', value + status))
                with self.assertRaises(p.IncompleteFile) as caught:
                    p.read_file(lambda command: next(replies), 0x0101)
                self.assertEqual(caught.exception.partial, value)

    def test_later_read_warning_retains_prefix_and_unaccepted_payload(self):
        value = p.do(0x61, bytes(20))
        tail = b'partial'
        replies = iter((b'\x90\x00', value[:8] + b'\x90\x00', tail + b'\x62\x82'))
        with self.assertRaises(p.IncompleteFile) as caught:
            p.read_file(lambda command: next(replies), 0x0101)
        self.assertEqual(caught.exception.partial, value[:8] + tail)

    def test_warning_payload_cannot_be_a_complete_group(self):
        value, selected = p.do(0x61, b'AB'), [None]
        def send(command):
            if command[1] == 0xa4:
                selected[0] = int.from_bytes(command[-2:], 'big')
                return b'\x90\x00' if selected[0] == 0x0101 else b'\x6a\x82'
            return value + b'\x62\x82'
        doc = p.read_all(send, requested=[1])
        self.assertEqual(doc.files.get(1), value)
        self.assertIn(1, doc.errors)
        self.assertEqual(p.compare(doc).unread, [1])

    def test_disconnect_preserves_partial_file_without_hash_mismatch(self):
        class Lost(Exception):
            pass
        data, selected, reads = p.do(0x61, bytes(20)), [None], []
        def send(command):
            if command[1] == 0xa4:
                selected[0] = int.from_bytes(command[-2:], 'big')
                return b'\x90\x00'
            if selected[0] == p.COM:
                return p.do(0x60, p.do(0x5C, b'\x61')) + b'\x90\x00'
            reads.append(command)
            if len(reads) == 1:
                return data[:8] + b'\x90\x00'
            raise Lost()
        result = p.read_all(send, lost=(Lost,))
        self.assertEqual(result.files[1], data[:8])
        self.assertIn(1, result.errors)
        self.assertEqual(p.compare(result).unread, [1])

    def test_explicit_groups_preserve_timeout_and_cancel_prefix(self):
        for error in (TimeoutError('synthetic timeout'), KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__):
                document = p.Document([], True, [1, 2])
                selected, reads = [None], [0]
                data = p.do(0x75, bytes(20))
                def send(command):
                    if command[1] == 0xa4:
                        selected[0] = int.from_bytes(command[-2:], 'big')
                        return b'\x6a\x82' if selected[0] == p.COM else b'\x90\x00'
                    if selected[0] == 0x0101:
                        return p.do(0x61, b'A') + b'\x90\x00'
                    reads[0] += 1
                    if reads[0] == 1:
                        return data[:8] + b'\x90\x00'
                    raise error
                if isinstance(error, KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt) as caught:
                        p.read_all(send, lost=(TimeoutError,), requested=[1, 2], observed=document)
                    self.assertIs(caught.exception, error)
                else:
                    self.assertIs(p.read_all(send, lost=(TimeoutError,), requested=[1, 2], observed=document), document)
                self.assertEqual(document.requested, [1, 2])
                self.assertEqual(document.files[2], data[:8])
                self.assertIn(2, document.errors)
                self.assertEqual(p.compare(document).unread, [2])


if __name__ == '__main__':
    unittest.main()
