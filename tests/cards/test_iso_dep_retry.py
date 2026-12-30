"""Process the last permitted ISO-DEP retry reply without adding retries."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import apdu, iso_dep

COMMAND = b'\x02\x00\xCA\x00\x00\x00'
REPLY = b'\x02\x90\x00'


class RetryBoundary(unittest.TestCase):
    def card(self, replies, limits=None):
        calls, pending = [], iter(replies)
        def frame(data):
            if data == b'\xE0\x40': return b'\x02\x05'
            calls.append(data)
            return next(pending)
        card = iso_dep.Card(frame, lambda: True, RuntimeError, limits)
        return card, calls

    def test_last_permitted_retry_reply_is_returned(self):
        card, calls = self.card([None] * 4 + [REPLY])
        self.assertEqual(card.block(COMMAND), REPLY)
        self.assertEqual(calls, [COMMAND] + [b'\xB2'] * 4)

    def test_all_missing_keeps_exact_existing_frame_count(self):
        card, calls = self.card([None] * 5)
        with self.assertRaises(RuntimeError) as error:
            card.block(COMMAND)
        self.assertEqual(error.exception.transport_reason, 'rf_lost')
        self.assertEqual(str(error.exception), 'card response missing after retries')
        self.assertEqual(calls, [COMMAND] + [b'\xB2'] * 4)

    def test_final_wtx_is_handled_then_valid_reply_is_returned(self):
        card, calls = self.card([None] * 4 + [b'\xF2\x02', REPLY])
        self.assertEqual(card.block(COMMAND), REPLY)
        self.assertEqual(calls, [COMMAND] + [b'\xB2'] * 4 + [b'\xF2\x02'])
        self.assertEqual(card.budget.counts['wtx'], 1)

    def test_final_ack_retransmits_original_frame_once(self):
        card, calls = self.card([None] * 4 + [b'\xA3', REPLY])
        self.assertEqual(card.block(COMMAND), REPLY)
        self.assertEqual(calls, [COMMAND] + [b'\xB2'] * 4 + [COMMAND])

    def test_final_ack_without_reply_does_not_add_another_retry(self):
        card, calls = self.card([None] * 4 + [b'\xA3', None])
        with self.assertRaises(RuntimeError): card.block(COMMAND)
        self.assertEqual(calls, [COMMAND] + [b'\xB2'] * 4 + [COMMAND])

    def test_final_wtx_remains_bounded_and_failure_closes_card(self):
        limits = apdu.Limits(wtx=1)
        card, calls = self.card([None] * 4 + [b'\xF2\x02', b'\xF2\x02'], limits)
        with self.assertRaises(TimeoutError): card.transfer(COMMAND[1:])
        self.assertTrue(card.closed)
        self.assertEqual(len(calls), 6)
        with self.assertRaises(RuntimeError): card.transfer(COMMAND[1:])
        self.assertEqual(len(calls), 6)

    def test_final_chained_frame_continues_with_correct_block_number(self):
        card, calls = self.card([None] * 4 + [b'\x12part', b'\x03\x90\x00'])
        self.assertEqual(card.transfer(COMMAND[1:]), b'part\x90\x00')
        self.assertEqual(calls, [COMMAND] + [b'\xB2'] * 4 + [b'\xA3'])
        self.assertFalse(card.closed)


if __name__ == '__main__':
    unittest.main()
