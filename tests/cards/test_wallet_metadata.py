"""A disclosed payment application is not evidence of its wallet or number type."""
import pathlib
import sys
import unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import emv
from test_emv_reader import AID, card


class Wallet(unittest.TestCase):
    def test_network_application_does_not_establish_wallet(self):
        value = emv.read_application(card(), AID)
        self.assertEqual(value['wallet']['origin'], 'origin_unknown')
        self.assertEqual(value['wallet']['account_number_kind'], 'unknown')
        self.assertIsNone(value['wallet']['origin_evidence'])
        self.assertEqual(value['wallet']['production_integration'], 'not_implemented')
        self.assertNotEqual(emv.masked(value['number']), value['number'])


if __name__ == '__main__':
    unittest.main()
