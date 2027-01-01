"""Reading MIFARE Ultralight and NTAG cards of every size, with lost frames and protected pages."""
import pathlib
import random
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import ultralight
from lib.cards.cipher import cbc

KEY = b'IEMKAERB!NACUOYF' # the factory key of a MIFARE Ultralight C


class Card:
    def __init__(self, pages, version=None, key=None, closed=None, loss=0, seed=1):
        self.random = random.Random(seed)
        self.data = bytes(self.random.randrange(256) for _ in range(pages * 4))
        self.pages, self.version, self.key, self.closed, self.loss = pages, version, key, closed, loss
        self.active, self.logged_in, self.challenge = False, False, None

    def select(self):
        self.active, self.logged_in, self.challenge = True, False, None
        return True

    def frame(self, data, crc=True):
        if not self.active or self.random.random() < self.loss:
            return None
        answer = self.reply(data)
        if answer is None:
            self.active = False # a refusal halts the card
        return answer

    def reply(self, data):
        if data == b'\x60':
            return self.version
        if data[0] == 0x30 and len(data) == 2:
            limit = self.pages if self.key is None else 44
            if data[1] >= limit or self.closed is not None and data[1] >= self.closed and not self.logged_in:
                return None
            return (self.data[data[1] * 4:limit * 4] + self.data)[:16]
        if data == b'\x1a\x00' and self.key:
            self.nonce = bytes(range(8))
            self.challenge = cbc(self.key, self.nonce, True, bytes(8))
            return b'\xaf' + self.challenge
        if data[0] == 0xAF and self.challenge:
            plain = cbc(self.key, data[1:], False, self.challenge)
            if plain[8:] != self.nonce[1:] + self.nonce[:1]:
                return None
            self.logged_in = True
            return b'\x00' + cbc(self.key, plain[1:8] + plain[:1], True, data[-8:])
        return None


def version(kind, size):
    return bytes((0, 4, kind, 1, 1, 0, size, 3))


class Reading(unittest.TestCase):
    def read(self, card, pages, select=None):
        card.select()
        return ultralight.read(card.frame, select or card.select, pages)

    def test_every_type_is_read_whole(self):
        for pages, answer, config in ((16, None, 'MF_ULTRALIGHT'), (20, version(3, 0x0B), 'MF_ULTRALIGHT_EV1_80B'),
                                      (41, version(3, 0x0E), 'MF_ULTRALIGHT_EV1_164B'), (135, version(4, 0x11), 'NTAG215'),
                                      (45, version(4, 0x0F), 'NTAG213'), (231, version(4, 0x13), 'NTAG216'),
                                      (20, version(4, 0x0B), None)):
            for loss in (0, 0.15):
                card = Card(pages, answer, loss=loss)
                card.select()
                with self.subTest(pages=pages, loss=loss):
                    found = ultralight.identify(card.frame, card.select)
                    self.assertEqual(found[1:3], (pages, config))
                    self.assertEqual(self.read(card, pages), (card.data, []))

    def test_a_lost_version_is_not_taken_for_another_type(self):
        card = Card(135, None) # an NTAG215 whose GET_VERSION never arrives
        card.select()
        self.assertEqual(ultralight.identify(card.frame, card.select)[1:3], (None, None))

    def test_protected_pages_are_reported(self):
        card = Card(41, version(3, 0x0E), closed=20)
        dump, unread = self.read(card, 41)
        self.assertEqual((dump, unread), (card.data[:80] + bytes(84), list(range(20, 41))))

    def test_a_removed_card_ends_the_reading(self):
        card = Card(45)
        calls = []
        def gone():
            calls.append(1)
            return False
        card.closed = 8
        self.assertEqual(self.read(card, 45, gone)[1], list(range(8, 45)))
        self.assertEqual(len(calls), 2)

    def test_ultralight_c_with_its_key(self):
        card = Card(48, key=KEY, closed=16)
        card.select()
        self.assertEqual(ultralight.identify(card.frame, card.select)[1:3], (48, 'MF_ULTRALIGHT_C'))
        self.assertEqual(self.read(card, 48)[1], list(range(16, 48)))
        self.assertIsNone(ultralight.known_key(card.frame, card.select, [bytes(16), b'\xff' * 16]))
        key = ultralight.known_key(card.frame, card.select, [bytes(16), KEY])
        self.assertEqual(key, KEY)
        select = lambda: ultralight.login(card.frame, card.select, key)
        self.assertTrue(select())
        dump, unread = self.read(card, 48, select) if select() else None
        self.assertEqual((dump[:176], unread), (card.data[:176], [44, 45, 46, 47]))
        kinds = ['unread' if i // 4 in unread else 'read' for i in range(192)]
        dump, kinds = ultralight.with_key(dump, kinds, key)
        self.assertEqual(dump[176:], b'BREAKMEIFYOUCAN!') # the order of the data sheet
        self.assertEqual((len(dump), len(kinds), set(kinds[176:])), (192, 192, {'reconstructed'}))


if __name__ == '__main__':
    unittest.main()
