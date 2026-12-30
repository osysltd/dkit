"""iCLASS Legacy keys and logins against published values ("Dismantling iClass" and its reference programs)."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import iclass

raw = bytes.fromhex
HASH0 = {
    '0102030405060708': '0bdd6512073c460a', '1020304050607080': '0208211405f3381f', '1122334455667788': '2bee256d40ac1f3a',
    'abcdabcdabcdabcd': 'a91c9ec66f7da592', 'bcdabcdabcdabcda': '79ca5796a474e19b', 'cdabcdabcdabcdab': 'a8901b9f7ec76da4',
    'dabcdabcdabcdabc': '357aa8e0979a5b8d', '21ba6565071f9299': '34e80f88d5cf39ea', '14e2adfc5bb7e134': '6ac90c6508bd9ea3'}
DIVERSIFIED = (
    ('8bac601f53b8ed11', '0204060801030507'), ('1fdc951aea6b4bb4', '0204080601030507'),
    ('4546edcce7d38ea3', '0204060805030107'), ('34bc9dbcc4c23bc8', '0204060801030d07'),
    ('25564ec6eb2d745b', '020406f801030507'))
TABLE = raw('''F1 35 59 A1 0D 5A 26 7F 18 60 0B 96 8A C0 25 C1  BF A1 3B B0 FF 85 28 75 F2 1F C6 8F 0E 74 8F 21
               14 7A 55 16 C8 A9 7D B3 13 0C 5D C9 31 8D A9 B2  A3 56 83 0F 55 7E DE 45 71 21 D2 6D C1 57 1C 9C
               78 2F 64 51 42 7B 64 30 FA 26 51 76 D3 E0 FB B6  31 9F BF 2F 7E 4F 94 B4 BD 4F 75 91 E3 1B EB 42
               3F 88 6F B8 6C 2C 93 0D 69 2C D5 20 3C C1 61 95  43 08 A0 2F FE B3 26 D7 98 0B 34 7B 47 70 A0 AB''')


class Keys(unittest.TestCase):
    def test_key_of_a_card(self):
        for data, want in HASH0.items():
            self.assertEqual(iclass.hash0(raw(data)).hex(), want, data)
        for csn, want in DIVERSIFIED:
            self.assertEqual(iclass.diversify(raw('AEA684A6DAB23278'), raw(csn)).hex(), want, csn)

    def test_key_of_a_site_with_its_own_table(self):
        self.assertEqual(bytes(iclass.places(raw('01020304F7FF12E0'))).hex(), '7e722f402d025142')
        self.assertEqual(iclass.table(raw('5B7C62C491C11B39')), TABLE)
        self.assertEqual(iclass.turned(raw('8a0db988bba790ea')).hex(), '6c8d44f92a2d01bf')
        csn = raw('010A0FFFF7FF12E0')
        key = bytes(TABLE[place] for place in iclass.places(csn))
        self.assertEqual(iclass.diversify(raw('5B7C62C491C11B39'), csn, elite=True),
                         iclass.diversify(iclass.turned(key), csn))

    def test_login_and_checksum(self):
        mine, cards = iclass.macs(raw('E033CA419AEE43F9'), raw('FEFFFFFFFFFFFFFF00000000'))
        self.assertEqual(mine.hex(), '1d49c9da')
        self.assertEqual(len(cards), 4)
        self.assertNotEqual(mine, cards)
        self.assertEqual(iclass.crc(b'\x01').hex(), 'fa22') # READ of block 1, known from every trace


if __name__ == '__main__':
    unittest.main()
