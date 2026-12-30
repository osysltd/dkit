"""Relay must retain an outer operation's cancellation and deadline."""
import pathlib
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import apdu, type4_relay_runtime as runtime


class InheritedBounds(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.parent = apdu.Budget()
        self.token = apdu.CURRENT_BUDGET.set(self.parent)
        self.addCleanup(apdu.CURRENT_BUDGET.reset, self.token)
        self.source = runtime.Source(types.SimpleNamespace(apdu=self.send),
                                     types.SimpleNamespace(exchange=lambda c, f: f()))

    def send(self, command):
        self.calls.append(command)
        return b'\x90\x00'

    def test_cancelled_parent_prevents_raw_callback(self):
        self.parent.cancel()
        with self.assertRaises(apdu.Cancelled):
            self.source(b'\x00\xa4\x00\x00')
        self.assertEqual(self.calls, [])
        self.assertTrue(self.source.lost)

    def test_cancellation_during_callback_rejects_late_reply(self):
        self.source.card.apdu = lambda _: self.parent.cancel() or b'\x90\x00'
        with self.assertRaises(apdu.Cancelled):
            self.source(b'\x00\xa4\x00\x00')
        self.assertTrue(self.source.lost)

    def test_parent_budget_remains_attached_inside_callback(self):
        seen = []
        self.source.card.apdu = lambda _: seen.append(apdu.CURRENT_BUDGET.get().parent) or b'\x90\x00'
        self.assertEqual(self.source(b'\x00\xa4\x00\x00'), b'\x90\x00')
        self.assertEqual(seen, [self.parent])
        self.assertIs(apdu.CURRENT_BUDGET.get(), self.parent)

    def test_cancelled_parent_prevents_source_initialization(self):
        self.parent.cancel()
        with patch.object(runtime.chameleon_transport, 'validate', side_effect=AssertionError('source opened')):
            with self.assertRaises(apdu.Cancelled), runtime.source('unused', 'unused', 'unused', None, None):
                self.fail('source opened')


if __name__ == '__main__':
    unittest.main()
