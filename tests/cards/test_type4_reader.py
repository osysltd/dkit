"""The common Type 4 reader uses only declared SELECT/READ operations."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import apdu, ndef, type4, type4_reader


class Removed(RuntimeError):
    pass


class Card:
    def __init__(self, value=None, change=None):
        self.tag = type4.Tag(value or type4.message([ndef.text('synthetic reader fixture')]))
        self.calls, self.change = [], change

    def __call__(self, command):
        self.calls.append(command)
        parsed = apdu.parse(command.hex())
        data, status = self.tag.process(*parsed)
        reply = data + status.to_bytes(2, 'big')
        return self.change(self, parsed, reply) if self.change else reply


class Reader(unittest.TestCase):
    def test_exact_message_and_only_standard_read_commands(self):
        card = Card()
        self.assertEqual(type4_reader.read(card), (card.tag.message, None))
        self.assertEqual(card.calls[0], bytes.fromhex('00A4040007D2760000850101'))
        self.assertEqual(card.calls[1], bytes.fromhex('00A4000C02E103'))
        self.assertTrue(all(command[1] in (0xA4, 0xB0) for command in card.calls))

    def test_already_selected_and_successfully_empty_are_distinct(self):
        card = Card()
        card.tag.message = b''
        self.assertEqual(type4_reader.read(card, select_application=False), (b'', None))
        self.assertEqual(card.calls[0], bytes.fromhex('00A4000C02E103'))
        refused = Card(change=lambda *_: bytes.fromhex('6A82'))
        data, problem = type4_reader.read(refused)
        self.assertIsNone(data)
        self.assertEqual(problem.code, 'application_refused')
        self.assertEqual(len(refused.calls), 1)

    def test_timeout_and_typed_removal_keep_received_prefix(self):
        value = type4.message([ndef.text('x' * 300)])
        for error in (TimeoutError('late'), Removed('gone')):
            def change(card, parsed, reply):
                if parsed[1] == 0xB0 and card.tag.selected == type4.NDEF_FILE and parsed[3] > 2:
                    raise error
                return reply
            data, problem = type4_reader.read(Card(value, change), interrupted=(Removed,))
            self.assertEqual(data, value[:240])
            self.assertEqual((problem.code, problem.offset), ('read_interrupted', 240))

    def test_refused_read_keeps_prior_bytes(self):
        value = type4.message([ndef.text('x' * 300)])
        def change(card, parsed, reply):
            if parsed[1] == 0xB0 and card.tag.selected == type4.NDEF_FILE and parsed[3] > 2:
                return bytes.fromhex('6982')
            return reply
        data, problem = type4_reader.read(Card(value, change))
        self.assertEqual(data, value[:240])
        self.assertEqual(problem.code, 'read_failed')

    def test_extended_cc_and_negotiated_short_chunks(self):
        card = Card()
        card.tag.cc += bytes(19)
        card.tag.cc = len(card.tag.cc).to_bytes(2, 'big') + card.tag.cc[2:3] + bytes.fromhex('0008') + card.tag.cc[5:]
        self.assertEqual(type4_reader.read(card), (card.tag.message, None))
        reads = [apdu.parse(command.hex()) for command in card.calls if command[1] == 0xB0]
        self.assertTrue(any(command[2:4] == (0, 15) for command in reads))
        self.assertTrue(all(command[-1] <= 8 for command in reads[1:]))

    def test_invalid_cc_is_unavailable(self):
        for field, value in ((slice(0, 2), bytes.fromhex('000E')), (slice(2, 3), b'\xF0'),
                             (slice(3, 5), b'\0\0'), (slice(13, 14), b'\xFF')):
            card = Card()
            data = bytearray(card.tag.cc)
            data[field] = value
            card.tag.cc = bytes(data)
            found, problem = type4_reader.read(card)
            self.assertIsNone(found)
            self.assertEqual(problem.code, 'unknown_format')

    def test_exact_nlen_and_payload_lengths(self):
        def nlen(card, parsed, reply):
            if parsed[1] == 0xB0 and card.tag.selected == type4.NDEF_FILE and parsed[-1] == 2:
                return b'\0\0\1\x90\0'
            return reply
        data, problem = type4_reader.read(Card(change=nlen))
        self.assertIsNone(data)
        self.assertEqual(problem.code, 'invalid_length')
        def excess(card, parsed, reply):
            if parsed[1] == 0xB0 and parsed[3] == 2:
                return reply[:-2] + b'x' + reply[-2:]
            return reply
        data, problem = type4_reader.read(Card(change=excess))
        self.assertIsNone(data)
        self.assertEqual(problem.code, 'invalid_length')

    def test_declared_byte_cc_and_command_bounds(self):
        card = Card()
        data, problem = type4_reader.read(card, max_bytes=8)
        self.assertEqual(data, card.tag.message[:8])
        self.assertEqual(problem.code, 'limit_exceeded')
        card = Card()
        card.tag.cc = bytes.fromhex('0010') + card.tag.cc[2:] + b'\0'
        self.assertEqual(type4_reader.read(card, max_cc_bytes=15)[1].code, 'limit_exceeded')
        card = Card()
        data, problem = type4_reader.read(card, limits=apdu.Limits(exchanges=3))
        self.assertIsNone(data)
        self.assertEqual(problem.code, 'read_interrupted')
        self.assertEqual(len(card.calls), 3)

    def test_bad_wire_reply_is_not_card_refusal(self):
        for value in (None, b'\x90', '9000'):
            data, problem = type4_reader.read(lambda _: value)
            self.assertIsNone(data)
            self.assertEqual(problem.code, 'invalid_response')

    def test_transport_budget_is_not_counted_twice(self):
        card = Card()
        def send(command):
            return apdu.exchange(command, lambda: card(command))
        self.assertEqual(type4_reader.read(send, limits=apdu.Limits(exchanges=6)), (card.tag.message, None))
        self.assertEqual(len(card.calls), 6)

    def test_maximum_file_and_short_successful_fragments(self):
        value = ndef.message(2, b'x', bytes(type4.MAX_MESSAGE - 7))
        self.assertEqual(len(value), type4.MAX_MESSAGE)
        self.assertEqual(type4_reader.read(Card(value), limits=apdu.Limits(exchanges=256)), (value, None))
        def fragment(card, parsed, reply):
            if parsed[1] == 0xB0 and card.tag.selected == type4.NDEF_FILE and parsed[3] >= 2:
                return reply[:-2][:3] + reply[-2:]
            return reply
        card = Card(change=fragment)
        self.assertEqual(type4_reader.read(card), (card.tag.message, None))

    def test_reported_length_cannot_exceed_file_capacity(self):
        card = Card()
        capacity = len(card.tag.message) + 2
        def longer(card, parsed, reply):
            if parsed[1] == 0xB0 and card.tag.selected == type4.NDEF_FILE and parsed[-1] == 2:
                return capacity.to_bytes(2, 'big') + b'\x90\0'
            return reply
        card.change = longer
        data, problem = type4_reader.read(card)
        self.assertEqual(data, card.tag.message)
        self.assertEqual(problem.code, 'invalid_length')

    def test_parent_deadline_is_enforced_after_a_late_reply(self):
        clock = [0]
        parent = apdu.Budget(apdu.Limits(seconds=1), clock=lambda: clock[0])
        token = apdu.CURRENT_BUDGET.set(parent)
        card = Card()
        def send(command):
            answer = card(command)
            clock[0] = 2
            return answer
        try:
            data, problem = type4_reader.read(send)
            self.assertIsNone(data)
            self.assertEqual(problem.code, 'read_interrupted')
            self.assertEqual(len(card.calls), 1)
            self.assertIs(apdu.CURRENT_BUDGET.get(), parent)
        finally:
            apdu.CURRENT_BUDGET.reset(token)

    def test_interruptions_propagate_and_context_is_restored(self):
        parent = apdu.Budget()
        token = apdu.CURRENT_BUDGET.set(parent)
        try:
            for error in (KeyboardInterrupt(), SystemExit(4)):
                def send(_):
                    raise error
                with self.assertRaises(type(error)):
                    type4_reader.read(send)
                self.assertIs(apdu.CURRENT_BUDGET.get(), parent)
        finally:
            apdu.CURRENT_BUDGET.reset(token)

    def test_invalid_parameters_never_send(self):
        card = Card()
        for options in ({'max_bytes': 0}, {'max_bytes': True}, {'max_cc_bytes': 14},
                        {'interrupted': (BaseException,)}, {'select_application': 'yes'}):
            with self.assertRaises((TypeError, ValueError)):
                type4_reader.read(card, **options)
        self.assertEqual(card.calls, [])


if __name__ == '__main__':
    unittest.main()
