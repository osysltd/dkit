"""ISO 15693 and iCLASS of the firmware: reader, cards, sniffer and standalone clone against each other."""
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'build'), str(ROOT / 'tools')]
import firmware_15693 as fw
from firmware_15693 import ICLASS, ISO15693, SNIFFER, World, block, iso, pico
from lib.cards import iclass

UID = bytes.fromhex('10223344550104E0')
CSN = bytes.fromhex('010A0FFFF7FF12E0')
KEY = bytes.fromhex('AEA684A6DAB23278')
KD, KC = iclass.diversify(KEY, CSN), iclass.diversify(bytes.fromhex('7665544332211000'), CSN)
SECURED = bytes.fromhex('12FFFFFF7F1FFF3C') # one application up to block 0x12, keys can be changed
NR = bytes([1, 2, 3, 4])
READER_FRAME, CARD_FRAME, SENT = 0x44, 0x46, 0x41
DATA = 0x110


def vicinity(card, blocks=28, size=4, info=0x8F, afi=0x10, locks=0, form=2, uid=UID):
    card.load(uid + bytes([0x5A, afi, blocks - 1, size - 1, 0x01, info, locks, form]))
    card.load(bytes([1, 0, 1]), 0x12) # blocks 2 and 4 are locked
    card.load(bytes(i * 7 & 0xFF for i in range(blocks * size)), DATA)


def picopass(config=SECURED, purse='FEFFFFFFFFFFFFFF', kd=KD, kc=KC, pages=1):
    page = CSN + config + bytes.fromhex(purse) + kd + kc + b'\xff' * 8 + bytes(range(208))
    return page * pages


class Firmware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.folder = pathlib.Path(cls.temp.name)
        fw.compile_firmware(cls.folder)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def world(self, *kinds, latency=40):
        return World(self.folder, *kinds, latency=latency)

    def card(self, **settings):
        world = self.world(ISO15693)
        vicinity(world.others[0], **settings)
        return world, world.others[0]

    def pass_card(self, *args, **settings):
        world = self.world(ICLASS)
        world.others[0].load(picopass(*args, **settings))
        return world, world.others[0]

    def select(self, world):
        self.assertEqual(world.exchange(b'\x0A'), 'SOF')
        turned = world.exchange(b'\x0C')
        self.assertEqual(turned, block(turned[:8]))
        self.assertEqual(world.exchange(b'\x81' + turned[:8]), block(CSN))

    def login(self, world, key=KD, command=0x88):
        challenge = world.exchange(bytes([command, 2]))
        mine, cards = iclass.macs(key, challenge + NR)
        return world.exchange(b'\x05' + NR + mine), cards


class Signals(Firmware):
    def test_request_is_the_one_of_the_standard(self):
        world = self.world()
        self.assertEqual(world.exchange(bytes([0x1B])), 'NO DATA') # pairs 3 2 1 0, the lowest first
        pauses, _ = world.times()
        slots = [round((at - pauses[0]) / 256) for at in pauses]
        self.assertTrue(all((at - pauses[0]) % 256 == 0 for at in pauses))
        # start of frame 0 and 5, then one of positions 1 3 5 7 in every group of eight, the end is 2
        self.assertEqual(slots, [0, 5, 8 + 7, 16 + 5, 24 + 3, 32 + 1, 40 + 2])
        self.assertEqual(world.reader.lib.timers_returned(), 1)

    def test_answers_arrive_at_any_speed_of_the_interrupts(self):
        for latency in (15, 40, 65):
            world = self.world(ISO15693, latency=latency)
            vicinity(world.others[0])
            with self.subTest(latency=latency):
                self.assertEqual(world.exchange(iso(0x26, 1, 0)), iso(0, 0x5A, UID))
                pauses, pulses = world.times()
                # 320.9 us from the last pause to the start of frame, which begins with 56.6 us of silence
                self.assertAlmostEqual((pulses[0] - pauses[-1]) / 27.12, 320.9 + 56.6, delta=5)
                self.assertEqual(world.exchange(iso(0x22, 0x23, UID, 0, 27))[1:-2],
                                 bytes(i * 7 & 0xFF for i in range(112)))

    def test_no_card_a_broken_answer_and_noise(self):
        world, card = self.card()
        world.lib.damage(20000, 1024)
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), 'DAMAGED')
        world.lib.damage(0, 0)
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), iso(0, 0x5A, UID))
        world.lib.damage(0, 800) # half of the start of frame is missing
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), 'DAMAGED')
        world.lib.damage(0, 0)
        card.load(bytes(1), 15) # an empty slot is silent
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), 'NO DATA')

    def one_of_256(self, frame): # start, position 2n+1 of 512 for every byte, end
        slots, at = [0, 7], 8
        for byte in frame:
            slots.append(at + 2 * byte + 1)
            at += 512
        return slots + [at + 2], (at + 500) * 256 # and time for an answer

    def test_the_slow_code_and_bare_ends_of_frame(self):
        world, card = self.card()
        slots, cycles = self.one_of_256(iso(0x26, 1, 0))
        world.play(slots, cycles)
        self.assertEqual(card.log()[-1], (SENT, iso(0, 0x5A, UID)))
        # 16 slots: this card has the number 0 for a mask of 0 and 1 behind a mask of 4 bits
        for mask, wait in ((iso(0x06, 1, 0), 0), (iso(0x06, 1, 4, 0x00), 1)):
            before = len([x for x in card.log() if x[0] == SENT])
            slots, cycles = self.one_of_256(mask)
            world.play(slots, cycles)
            for number in range(4):
                sent = [x for x in card.log() if x[0] == SENT][before:]
                self.assertEqual(sent, [(SENT, iso(0, 0x5A, UID))] * (number >= wait), (mask.hex(), number))
                world.play([0], 500 * 256)

    def test_an_endless_request_stays_in_its_buffer(self):
        world, card = self.card()
        slots = [0, 5]
        for i in range(4 * 300):
            slots.append(8 + 8 * i + 1)
        world.play(slots + [8 + 8 * 1200 + 2], (8 * 1200 + 100) * 256)
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), iso(0, 0x5A, UID))


class Vicinity(Firmware):
    def test_inventory_and_states(self):
        world, _ = self.card()
        ask = world.exchange
        for request in (iso(0x26, 1, 8, UID[:1]), iso(0x26, 1, 60, UID), iso(0x36, 1, 0x10, 0), iso(0x36, 1, 0, 0)):
            self.assertEqual(ask(request), iso(0, 0x5A, UID), request.hex())
        for request in (iso(0x26, 1, 8, 0x11), iso(0x36, 1, 0x20, 0), iso(0x26, 1, 0)[:-1] + b'\0', iso(0x26, 1, 65, UID, 0)):
            self.assertEqual(ask(request), 'NO DATA', request.hex())
        self.assertEqual(ask(iso(0x22, 2, UID)), 'NO DATA') # quiet
        self.assertEqual(ask(iso(0x26, 1, 0)), 'NO DATA')
        self.assertEqual(ask(iso(0x02, 0x20, 0)), 'NO DATA')
        self.assertEqual(ask(iso(0x22, 0x20, UID, 0)), iso(0, bytes([0, 7, 14, 21])))
        self.assertEqual(ask(iso(0x12, 0x20, 0)), 'NO DATA')
        self.assertEqual(ask(iso(0x22, 0x25, UID)), iso(0)) # selected
        self.assertEqual(ask(iso(0x12, 0x20, 0)), iso(0, bytes([0, 7, 14, 21])))
        self.assertEqual(ask(iso(0x22, 0x25, bytes(8))), 'NO DATA') # another one is
        self.assertEqual(ask(iso(0x12, 0x20, 0)), 'NO DATA')
        self.assertEqual(ask(iso(0x22, 0x26, UID)), iso(0))

    def test_reading(self):
        world, _ = self.card()
        ask = world.exchange
        self.assertEqual(ask(iso(0x62, 0x20, UID, 2)), iso(0, 1, bytes([56, 63, 70, 77])))
        self.assertEqual(ask(iso(0x42, 0x23, 1, 1)), iso(0, 0, bytes([28, 35, 42, 49]), 1, bytes([56, 63, 70, 77])))
        self.assertEqual(ask(iso(0x02, 0x2C, 1, 3)), iso(0, 0, 1, 0, 1))
        self.assertEqual(ask(iso(0x02, 0x2B)), iso(0, 0x0F, UID, 0x5A, 0x10, 27, 3, 1))
        for request, code in ((iso(0x02, 0x20, 28), 0x10), (iso(0x02, 0x23, 27, 1), 0x10), (iso(0x02, 0x20), 0x02),
                              (iso(0x02, 0xA0), 0x01), (iso(0x02, 0x2C, 0, 28), 0x10)):
            self.assertEqual(ask(request), iso(1, code), request.hex())
        world, _ = self.card(blocks=247, size=32, info=0) # as much as fits
        self.assertEqual(world.exchange(iso(0x02, 0x2B)), iso(1, 0x01))
        self.assertEqual(world.exchange(iso(0x02, 0x20, 246)), iso(0, bytes((246 * 32 + i) * 7 & 0xFF for i in range(32))))
        self.assertEqual(world.exchange(iso(0x02, 0x23, 0, 7)), iso(1, 0x0F)) # longer than a frame
        world, _ = self.card(blocks=248, size=32)
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), 'NO DATA')

    def test_writing_and_locks(self):
        world, card = self.card()
        ask, new = world.exchange, bytes.fromhex('DEADBEEF')
        self.assertEqual(ask(iso(0x02, 0x21, 3, new)), iso(0))
        self.assertEqual(card.data(DATA + 12, 4), new)
        self.assertEqual(ask(iso(0x02, 0x21, 2, new)), iso(1, 0x12))
        self.assertEqual(ask(iso(0x02, 0x22, 2)), iso(1, 0x11))
        self.assertEqual(ask(iso(0x02, 0x21, 3, new[:3])), iso(1, 0x02))
        self.assertEqual(ask(iso(0x02, 0x21, 28, new)), iso(1, 0x10))
        self.assertEqual(ask(iso(0x02, 0x22, 3)), iso(0))
        self.assertEqual(ask(iso(0x02, 0x21, 3, new)), iso(1, 0x12))
        self.assertEqual(ask(iso(0x02, 0x27, 0x44)), iso(0))
        self.assertEqual(ask(iso(0x02, 0x28)), iso(0))
        self.assertEqual(ask(iso(0x02, 0x27, 0x45)), iso(1, 0x12))
        self.assertEqual(ask(iso(0x02, 0x29, 0x77)), iso(0))
        self.assertEqual(card.data(0, 16), UID + bytes([0x77, 0x44, 27, 3, 1, 0x8F, 1, 2]))
        card.lib.read_only(1)
        self.assertEqual(ask(iso(0x02, 0x21, 5, new)), iso(1, 0x13))
        self.assertEqual(ask(iso(0x02, 0x29, 0x78)), iso(1, 0x13))

    def test_uid_of_the_terminal_is_the_printed_one(self):
        import ctypes
        _, card = self.card()
        shown = ctypes.create_string_buffer(16)
        card.lib.uid(0, shown)
        self.assertEqual(shown.raw[:8], UID[::-1])
        card.lib.uid(1, bytes(range(8)))
        self.assertEqual(card.data(0, 9), bytes(range(7, -1, -1)) + b'\x5A')


class Picopass(Firmware):
    def test_ways_to_select(self):
        world, card = self.pass_card()
        self.assertEqual(world.exchange(b'\x0C'), 'NO DATA') # not active yet
        self.select(world)
        self.assertEqual(card.lib.static_load(), 0)
        self.assertEqual(world.exchange(b'\x00'), 'SOF')
        self.assertEqual(card.lib.static_load(), 0) # the bare start of frame leaves no load behind
        self.assertEqual(world.exchange(pico(0x0C, 1)), 'NO DATA')
        self.assertEqual(world.exchange(b'\x0E'), 'NO DATA') # ACT does not wake it up
        self.assertEqual(world.exchange(b'\x81' + CSN), block(CSN))
        self.assertEqual(world.exchange(b'\x81' + bytes(8)), 'NO DATA')

    def test_login_opens_the_application(self):
        for latency in (15, 65):
            world = self.world(ICLASS, latency=latency)
            world.others[0].load(picopass())
            self.select(world)
            self.assertEqual(world.exchange(pico(0x0C, 1)), block(SECURED))
            for number in (iclass.KD, iclass.KC, 6):
                self.assertEqual(world.exchange(pico(0x0C, number)), block(iclass.UNKNOWN))
            self.assertEqual(*self.login(world))
            self.assertEqual(world.exchange(pico(0x0C, 6)), block(range(8)))
            self.assertEqual(world.exchange(pico(0x06, 6)), block(range(32)))
            self.assertEqual(world.exchange(pico(0x0C, 0x13)), block(iclass.UNKNOWN)) # the second application
            self.assertEqual(world.exchange(pico(0x0C, iclass.KD)), block(iclass.UNKNOWN))
            self.assertEqual(*self.login(world, KC, 0x18))
            self.assertEqual(world.exchange(pico(0x0C, 0x13)), block(range(0x68, 0x70)))
            self.assertEqual(world.exchange(pico(0x0C, 6)), block(iclass.UNKNOWN))

    def test_wrong_and_unknown_keys_stay_unanswered(self):
        world, _ = self.pass_card(kc=iclass.UNKNOWN)
        self.select(world)
        self.assertEqual(self.login(world, KC)[0], 'NO DATA')
        self.assertEqual(self.login(world, iclass.UNKNOWN, 0x18)[0], 'NO DATA')
        self.assertEqual(world.exchange(pico(0x0C, 6)), block(iclass.UNKNOWN))
        self.assertEqual(*self.login(world))

    def update(self, world, number, data, key=KD):
        data = bytes(data)
        return world.exchange(bytes([0x87, number]) + data + iclass.macs(key, bytes([number]) + data)[0])

    def test_writing(self):
        world, card = self.pass_card()
        self.select(world)
        self.assertEqual(self.update(world, 7, range(8)), 'NO DATA') # before the login
        self.login(world)
        self.assertEqual(self.update(world, 7, range(8)), block(range(8)))
        self.assertEqual(world.exchange(bytes([0x87, 7]) + bytes(12)), 'NO DATA')
        self.assertEqual(card.data(56, 8), bytes(range(8)))
        # the value of the purse goes to its other half
        self.assertEqual(self.update(world, 2, bytes.fromhex('FDFFFFFFFFFFFFFF')), block(bytes.fromhex('FFFFFFFFFDFFFFFF')))
        self.assertEqual(self.update(world, 2, bytes.fromhex('FFFFFFFFFCFFFFFF')), block(bytes.fromhex('FCFFFFFFFFFFFFFF')))
        # a key arrives as the difference to the old one
        new = iclass.diversify(bytes(range(8)), CSN)
        self.assertEqual(self.update(world, 3, bytes(a ^ b for a, b in zip(KD, new))), block(iclass.UNKNOWN))
        self.assertEqual(card.data(24, 8), new)
        self.assertEqual(self.login(world)[0], 'NO DATA')
        self.assertEqual(*self.login(world, new))
        card.lib.read_only(1)
        self.assertEqual(self.update(world, 7, bytes(8), new), 'NO DATA')

    def test_open_card_and_pages(self):
        config = bytearray(SECURED)
        config[7] = 0x2C # no security
        config[4] = 0x6F # 16 KBit: eight pages
        image = bytearray(picopass(bytes(config), pages=8))
        image[3 * 256 + 48:3 * 256 + 56] = b'page 3!!'
        world = self.world(ICLASS)
        world.others[0].load(image)
        self.select(world)
        self.assertEqual(world.exchange(pico(0x0C, 6)), block(range(8)))
        self.assertEqual(world.exchange(pico(0x84, 3)), block(config))
        self.assertEqual(world.exchange(pico(0x0C, 6)), block(b'page 3!!'))
        self.assertEqual(world.exchange(pico(0x84, 8)), 'NO DATA')
        world, _ = self.pass_card()
        self.select(world)
        self.assertEqual(world.exchange(pico(0x84, 1)), 'NO DATA') # 2 KBit


class Sniffer(Firmware):
    def test_both_sides_of_both_kinds_of_cards(self):
        for latency in (15, 40, 65):
            world = self.world(ISO15693, SNIFFER, latency=latency)
            card, sniffer = world.others
            vicinity(card)
            seen = []
            for request in (iso(0x26, 1, 0), iso(0x62, 0x20, UID, 5), iso(0x26, 1, 64, bytes(8)), iso(0x02, 0x23, 0, 27)):
                answer = world.exchange(request)
                world.lib.idle(60000)
                seen.append((READER_FRAME, request))
                if answer != 'NO DATA':
                    seen.append((CARD_FRAME, answer))
            self.assertEqual(sniffer.log(), seen, latency)
        world = self.world(ICLASS, SNIFFER)
        card, sniffer = world.others
        card.load(picopass())
        self.select(world)
        self.login(world)
        world.lib.idle(60000)
        frames = sniffer.log()
        self.assertEqual(frames[:2], [(READER_FRAME, b'\x0A'), (CARD_FRAME, b'')])
        self.assertEqual([len(data) for _, data in frames], [1, 0, 1, 10, 9, 10, 2, 8, 9, 4])


class Clone(Firmware):
    def reader(self, world):
        world.reader.load(b'\x71' * 32768)
        return world.reader

    def test_iso15693_with_and_without_system_information(self):
        for settings in ({}, {'info': 0, 'blocks': 5}, {'blocks': 64, 'size': 8, 'info': 0x84}):
            world, card = self.card(**settings)
            reader = self.reader(world)
            self.assertEqual(world.clone(), (True, True, 2), settings)
            size = settings.get('blocks', 28) * settings.get('size', 4)
            want = bytearray(card.data(0, DATA + size))
            if not want[13] & 2:
                want[9] = 0 # the family was not told
            if not want[13] & 8:
                want[12] = 0
            blocks = settings.get('blocks', 28)
            want[16 + blocks:DATA] = b'\x80' * (256 - blocks)
            if not want[13] & 4:
                want[16:16 + blocks] = b'\x40' * blocks # lock status was not read
            self.assertEqual(reader.slot(2, 0, DATA + size), want)
            self.assertEqual(reader.slot(2, DATA + size, 100), bytes(100))
            self.assertEqual(reader.lib.slot_type(2), card_type('ISO15693'))
            self.assertEqual(reader.data(0, 8192), b'\x71' * 8192) # the reader's own memory is back
            again = self.world(ISO15693)
            again.others[0].load(reader.slot(2, 0, 8192))
            self.assertEqual(again.exchange(iso(0x26, 1, 0)), iso(0, 0x5A, UID))

    def test_iclass_keeps_what_the_card_shows(self):
        world, _ = self.pass_card()
        reader = self.reader(world)
        self.assertEqual(world.clone(), (True, True, 2))
        shown = CSN + SECURED + bytes.fromhex('FEFFFFFFFFFFFFFF')
        self.assertEqual(reader.slot(2, 0, 8192), shown + b'\xff' * (8192 - len(shown)))
        self.assertEqual(reader.lib.slot_type(2), card_type('ICLASS'))
        self.assertEqual(world.clone(), (True, False, 2)) # identical acquired image, no new slot
        self.assertEqual(reader.lib.slot_type(3), 0)

    def test_autoclone_reads_vicinity_and_skips_picopass(self):
        world, _ = self.pass_card()
        reader = self.reader(world)
        self.assertEqual(world.clone(automatic=True), (False, False, 0))
        self.assertEqual(reader.lib.slot_type(2), 0)

        world, _ = self.card()
        reader = self.reader(world)
        self.assertEqual(world.clone(automatic=True), (True, True, 2))
        self.assertEqual(reader.lib.slot_type(2), card_type('ISO15693'))

    def test_incomplete_vicinity_capture_requires_manual_clone(self):
        world, card = self.card()
        reader = self.reader(world)
        card.lib.reply(0x20, 2, b'\x01\x0f', 2)
        self.assertEqual(world.clone(automatic=True), (True, False, 0xFF))
        self.assertEqual(reader.lib.slot_type(2), 0)
        self.assertEqual(world.clone(), (True, True, 2))
        self.assertEqual(reader.slot(2, 0x12, 1), b'\x80')

    def test_nothing_is_stored_without_a_card_or_a_free_slot(self):
        self.assertEqual(self.world().clone(), (False, False, 0))
        world, _ = self.card()
        reader = self.reader(world)
        for slot in range(2, 6):
            reader.lib.occupy(slot, 1)
        self.assertEqual(world.clone(), (True, False, 0))
        self.assertEqual(reader.data(0, 8192), b'\x71' * 8192)

    def test_a_card_that_leaves_is_not_stored(self):
        world, _ = self.card()
        reader = self.reader(world)
        world.lib.damage(400000, 1 << 30)
        self.assertEqual(world.clone(), (True, False, 0xFF))
        self.assertEqual([reader.lib.slot_type(slot) for slot in range(2, 6)], [0] * 4)


def card_type(name):
    kinds = fw.MOCK.split('typedef enum {CONFIG_NONE', 1)[1].split('}', 1)[0]
    return 1 + [k.strip().removeprefix('CONFIG_') for k in kinds.strip(', ').split(',')].index(name)


if __name__ == '__main__':
    unittest.main()
