"""Malformed vicinity frames, clone coverage and terminal limits using actual C and timers."""
import unittest

from test_chameleon_15693 import DATA, Firmware, READER_FRAME, SENT, UID, vicinity
from firmware_15693 import ISO15693, SNIFFER, crc, iso


class Frames(Firmware):
    def test_old_images_without_coverage_are_not_silently_emulated(self):
        world, _ = self.card(form=1)
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), 'NO DATA')

    def test_sniffer_thresholds_stay_within_the_dac_range(self):
        world = self.world()
        for signal, noise in ((0, 0), (189, 189), (190, 190), (1190, 1190), (4095, 4095)):
            floor = max(0, noise - 190)
            for pulses, expected in ((0, min(4095, floor + floor // 8)),
                                     (1, min(4095, floor + floor // 4)),
                                     (2, max(0, signal - 190))):
                with self.subTest(signal=signal, noise=noise, pulses=pulses):
                    self.assertEqual(world.reader.lib.threshold(signal, noise, pulses), expected)

    def test_crc_consumes_the_entire_declared_length(self):
        world = self.world()
        for length in (0, 1, 254, 255, 256, 257, 1024):
            data = bytes(n * 37 & 255 for n in range(length))
            self.assertEqual(world.reader.lib.checksum(data, length), crc(data))

    def test_inventory_requires_its_mask_and_exact_length(self):
        world, _ = self.card()
        for request in (iso(0x26, 1), iso(0x36, 1), iso(0x36, 1, 0), iso(0x26, 1, 0, 0)):
            with self.subTest(request=request.hex()):
                self.assertEqual(world.exchange(request), 'NO DATA')
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), iso(0, 0x5A, UID))

    def test_parameterless_commands_reject_trailing_bytes(self):
        world, _ = self.card()
        for command in (0x25, 0x26, 0x2B):
            self.assertEqual(world.exchange(iso(0x22, command, UID, 0)), iso(1, 2))
        self.assertEqual(world.exchange(iso(0x22, 2, UID, 0)), iso(1, 2))
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), iso(0, 0x5A, UID))

    def test_response_count_cannot_wrap_after_adding_crc(self):
        world, card = self.card(blocks=256, size=1)
        self.assertEqual(world.exchange(iso(0x02, 0x23, 0, 252)), iso(1, 0x0F))
        self.assertEqual(world.exchange(iso(0x02, 0x2C, 0, 252)), iso(1, 0x10))
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), iso(0, 0x5A, UID))
        self.assertTrue(all(data for code, data in card.log() if code == SENT))

    def test_oversized_request_is_not_a_valid_prefix(self):
        world, card = self.card()
        # A CRC-valid 255-byte prefix followed by more bytes used to be processed as GET_SYS_INFO.
        request = iso(0x02, 0x2B, bytes(251)) + bytes(8)
        slots = [0, 5]
        for byte in request:
            for shift in range(0, 8, 2):
                slots.append(8 + 8 * (len(slots) - 2) + 2 * ((byte >> shift) & 3) + 1)
        slots.append(8 + 8 * (4 * len(request)) + 2)
        world.play(slots, (8 * 4 * len(request) + 100) * 256)
        self.assertFalse(any(code == SENT for code, _ in card.log()))
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), iso(0, 0x5A, UID))

    def test_damaged_sniff_answer_marks_partial_coverage(self):
        world = self.world(ISO15693, SNIFFER)
        card, sniffer = world.others
        vicinity(card)
        world.lib.damage(20000, 1024)
        self.assertEqual(world.exchange(iso(0x26, 1, 0)), 'DAMAGED')
        world.lib.idle(60000)
        self.assertIn((0x10, b'SNIFF C PARTIAL bits=0 reason=damaged'), sniffer.log())
        self.assertIn((READER_FRAME, iso(0x26, 1, 0)), sniffer.log())


class Clones(Firmware):
    def clone_with_reply(self, command, data, block=-1, **settings):
        world, card = self.card(**settings)
        world.reader.load(b'\x71' * 8192)
        card.lib.reply(command, block, bytes(data), len(data))
        result = world.clone()
        self.assertEqual(world.reader.data(0, 8192), b'\x71' * 8192)
        return result, world.reader

    def test_truncated_or_mismatched_system_info_never_creates_geometry(self):
        for answer in (b'\x00', b'\x00\x04', b'\x00\x04' + UID,
                       b'\x00\x04' + bytes(8) + b'\x02\x03',
                       b'\x00\x10' + UID):
            with self.subTest(answer=answer.hex()):
                result, reader = self.clone_with_reply(0x2B, answer)
                self.assertEqual(result, (True, False, 0xFF))
                self.assertEqual(reader.lib.slot_type(2), 0)

    def test_unread_block_stays_explicit_and_does_not_emulate_zero(self):
        result, reader = self.clone_with_reply(0x20, b'\x01\x13', block=2)
        self.assertEqual(result, (True, True, 2))
        image = reader.slot(2, 0, 8192)
        self.assertEqual(image[16 + 2], 0x80)
        self.assertEqual(image[DATA:DATA + 8], bytes(i * 7 & 255 for i in range(8)))
        again, card = self.card()
        card.load(image)
        self.assertEqual(again.exchange(iso(0x02, 0x20, 2)), iso(1, 0x0F))
        self.assertEqual(again.exchange(iso(0x02, 0x23, 1, 1)), iso(1, 0x0F))
        self.assertEqual(again.exchange(iso(0x02, 0x21, 2, bytes(4))), iso(1, 0x13))

    def test_ignored_option_does_not_invent_lock_status(self):
        result, reader = self.clone_with_reply(0x20, b'\x00\x11\x22\x33\x44')
        self.assertEqual(result, (True, True, 2))
        self.assertEqual(reader.slot(2, 16, 28), b'\x40' * 28)
        again, card = self.card()
        card.load(reader.slot(2, 0, 8192))
        self.assertEqual(again.exchange(iso(0x02, 0x20, 0)), iso(0, b'\x11\x22\x33\x44'))
        self.assertEqual(again.exchange(iso(0x42, 0x20, 0)), iso(1, 0x0F))
        self.assertEqual(again.exchange(iso(0x02, 0x2C, 0, 0)), iso(1, 0x0F))

    def test_unknown_geometry_is_not_inferred_from_permission_errors(self):
        result, _ = self.clone_with_reply(0x20, b'\x01\x13', block=0, info=0)
        self.assertEqual(result, (True, False, 0xFF))

    def test_first_block_size_is_bounded_before_writing(self):
        result, _ = self.clone_with_reply(0x20, b'\x00' + bytes(33), info=0)
        self.assertEqual(result, (True, False, 0xFF))


if __name__ == '__main__':
    unittest.main()
