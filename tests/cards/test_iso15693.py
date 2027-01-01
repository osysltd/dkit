"""Read-only ISO 15693 exchanges against synthetic NFC-V memory."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from flipper_nfc import as_bytes, read_definition
from lib.cards import iso15693, ndef


UID = bytes.fromhex('54494B44080104E0')


class Tag:
    def __init__(self, blocks, *, system=None, extended=None, error=None, group_error=None):
        self.blocks = blocks
        self.system = (b'\x00\x0f' + UID + bytes((0, 0, len(blocks) - 1, len(blocks[0]) - 1, 1))
                       if system is None else system)
        self.extended = b'\x01\x01' if extended is None else extended
        self.error = error
        self.group_error = group_error
        self.requests = []

    def __call__(self, command):
        self.requests.append(command)
        if command[0] != 0x22:
            raise AssertionError('Expected an addressed high-rate read command')
        if command == b'\x22\x2b' + UID:
            return self.system
        if command == b'\x22\x3b\x1f' + UID:
            return self.extended
        if command[2:10] != UID:
            raise AssertionError('Expected the observed wire UID')
        if command[1] == 0x23:
            if len(command) != 12 or command[10] + command[11] >= 256:
                raise AssertionError('Unexpected multiple-block request')
            first, count = command[10], command[11] + 1
            if self.group_error:
                reply = self.group_error(first, count)
                if reply is not None:
                    return reply
        else:
            width = {0x20: 1, 0x30: 2}[command[1]]
            if len(command) != 10 + width:
                raise AssertionError('Unexpected block address size')
            first, count = int.from_bytes(command[10:], 'little'), 1
        data = bytearray(b'\x00')
        for block in range(first, first + count):
            reply = None if self.error is None else self.error(block)
            if reply is not None:
                return reply
            data.extend(self.blocks[block])
        if len(data) >= 255:
            raise AssertionError('Multiple-block reply exceeded the frame size')
        return bytes(data)


def container_blocks(header, fields, block_size=4):
    data = header + fields
    data += bytes(-len(data) % block_size)
    return {i // block_size: data[i:i + block_size] for i in range(0, len(data), block_size)}


class Reader(unittest.TestCase):
    def test_slix2_fixture_geometry_and_all_blocks(self):
        fields = read_definition(ROOT / 'tests/fixtures/icode_slix_2.nfc')
        self.assertEqual(as_bytes(fields['UID'])[::-1], UID)
        data = as_bytes(fields['Data Content'])
        width, count = as_bytes(fields['Block Size'])[0], int(fields['Block Count'])
        blocks = [data[at:at + width] for at in range(0, len(data), width)]
        tag = Tag(blocks)
        info = iso15693.system_info(tag, UID, dsfid=0)
        self.assertEqual(info, iso15693.SystemInfo(UID, 0, 0, count, width, 1))
        self.assertEqual(iso15693.read_memory(tag, info), (dict(enumerate(blocks)), None))
        self.assertEqual(tag.requests[1], b'\x22\x20' + UID + b'\x00')
        groups = [b'\x22\x23' + UID + bytes((first, min(8, count - first) - 1)) for first in range(1, count, 8)]
        self.assertEqual(tag.requests[2:], groups)
        self.assertEqual(iso15693.read_ndef(info, dict(enumerate(blocks))), (None, None))

    def test_extended_geometry_and_little_endian_block_address(self):
        blocks = [bytes(4)] * 257
        blocks[256] = b'last'
        tag = Tag(blocks, system=b'\x00\x0b' + UID + b'\x00\x00\x26',
                  extended=b'\x00\x1f' + UID + b'\x00\x00\x00\x01\x03\x26')
        info = iso15693.system_info(tag, UID)
        self.assertEqual((info.block_count, info.block_size, info.ic_ref), (257, 4, 0x26))
        self.assertEqual(iso15693.read_block(tag, UID, 256, size=4), b'last')
        self.assertEqual(tag.requests[-1], b'\x22\x30' + UID + b'\x00\x01')
        capture, problem = iso15693.read_memory(tag, info, max_blocks=257)
        self.assertEqual(capture[256], b'last')
        self.assertIsNone(problem)
        self.assertEqual(tag.requests[-1], b'\x22\x30' + UID + b'\x00\x01')

    def test_no_geometry_reads_no_more_than_the_first_block(self):
        tag = Tag([b'DK\x01\x00', b'next'], system=b'\x01\x01')
        info = iso15693.system_info(tag, UID, dsfid=0)
        self.assertEqual(info, iso15693.SystemInfo(UID, dsfid=0))
        blocks, problem = iso15693.read_memory(tag, info)
        self.assertEqual(blocks, {0: b'DK\x01\x00'})
        self.assertEqual((problem.code, problem.offset), ('geometry_unavailable', 4))
        self.assertEqual(tag.requests[-1], b'\x22\x20' + UID + b'\x00')
        self.assertEqual(len(tag.requests), 3)

    def test_type5_container_bounds_the_read_without_system_information(self):
        message = ndef.message(*ndef.text('Synthetic Type 5'))
        for header, width, info_reply in ((bytes.fromhex('E1400400'), 4, b'\x01\x01'),
                                          (bytes.fromhex('E240000000000004'), 2, b'')):
            with self.subTest(header=header):
                area = ndef.field(message).ljust(32, b'\0')
                expected = container_blocks(header, area, width)
                tag = Tag(list(expected.values()) + [bytes(width)], system=info_reply, extended=info_reply)
                info = iso15693.system_info(tag, UID)
                self.assertEqual(info, iso15693.SystemInfo(UID))
                self.assertEqual(iso15693.read_memory(tag, info), (expected, None))
                self.assertEqual(iso15693.read_ndef(info, expected), (message, None))
                prefix_blocks = len(header) // width
                self.assertEqual([frame[1] for frame in tag.requests[2:2 + prefix_blocks]], [0x20] * prefix_blocks)
                self.assertEqual([frame[1] for frame in tag.requests[2 + prefix_blocks:]],
                                 [0x23] * ((len(expected) - prefix_blocks + 7) // 8))

    def test_unavailable_geometry_does_not_read_past_unverified_container(self):
        extended = bytes.fromhex('E2400000')
        for memory, max_blocks, code, received, requested in (
            ([bytes.fromhex('E140FF00'), b'junk'], 256, 'invalid_length', 1, 1),
            ([extended, bytes(4)], 1, 'limit_exceeded', 1, 1),
            ([extended, b'bad'], 256, 'invalid_response', 1, 2),
            ([extended, bytes(4)], 256, 'invalid_length', 2, 2),
        ):
            with self.subTest(memory=memory, max_blocks=max_blocks):
                tag = Tag(memory)
                blocks, problem = iso15693.read_memory(tag, iso15693.SystemInfo(UID), max_blocks=max_blocks)
                self.assertEqual(blocks, dict(enumerate(memory[:received])))
                self.assertEqual(problem.code, code)
                self.assertEqual(len(tag.requests), requested)

    def test_cc_derived_area_honors_the_read_block_limit(self):
        memory = [bytes.fromhex('E1404000'), b'part', b'next']
        tag = Tag(memory)
        info = iso15693.SystemInfo(UID)
        blocks, problem = iso15693.read_memory(tag, info, max_blocks=2)
        self.assertEqual(blocks, {0: memory[0], 1: memory[1]})
        self.assertEqual((problem.code, problem.offset), ('limit_exceeded', 8))
        self.assertEqual(len(tag.requests), 2)

    def test_wrong_identity_and_malformed_geometry_are_rejected(self):
        for system in (b'\x00\x00' + UID[:-2] + b'\xff\xe0', b'\x00\x01' + UID,
                       b'\x00\x04' + UID + b'\x00\xe3', b'\x00\x00' + UID + b'\x00',
                       b'\x00\x20' + UID, b'\x00\x01' + UID + b'\x02'):
            with self.subTest(system=system):
                tag = Tag([bytes(4)], system=system)
                with self.assertRaises(iso15693.ProtocolError):
                    iso15693.system_info(tag, UID, dsfid=0)
                self.assertEqual(len(tag.requests), 1)

    def test_block_gaps_timeout_and_block_limits_preserve_received_data(self):
        blocks = [b'zero', b'gone', b'two!', b'four']

        def error(number):
            if number == 1:
                return b'\x01\x10'
            if number == 3:
                raise TimeoutError('synthetic tag removed')

        tag = Tag(blocks, error=error)
        info = iso15693.system_info(tag, UID)
        data, problem = iso15693.read_memory(tag, info)
        self.assertEqual(data, {0: b'zero', 2: b'two!'})
        self.assertEqual((problem.code, problem.offset), ('read_interrupted', 12))

        tag = Tag(blocks)
        data, problem = iso15693.read_memory(tag, info, max_blocks=2)
        self.assertEqual(data, {0: b'zero', 1: b'gone'})
        self.assertEqual((problem.code, problem.offset), ('limit_exceeded', 8))
        self.assertEqual(len(tag.requests), 2)

    def test_multiple_read_failure_retries_only_individual_blocks(self):
        blocks = [number.to_bytes(4, 'big') for number in range(18)]
        info = iso15693.SystemInfo(UID, block_count=len(blocks), block_size=4)
        for refused in (b'', b'\x01\x01'):
            with self.subTest(refused=refused):
                tag = Tag(blocks, group_error=lambda *_: refused)
                self.assertEqual(iso15693.read_memory(tag, info), (dict(enumerate(blocks)), None))
                self.assertEqual([command[1] for command in tag.requests], [0x20, 0x23] + [0x20] * 17)

        tag = Tag(blocks, error=lambda block: b'\x01\x10' if block == 2 else None)
        data, problem = iso15693.read_memory(tag, info)
        self.assertEqual(data, {number: block for number, block in enumerate(blocks) if number != 2})
        self.assertEqual((problem.code, problem.offset), ('read_refused', 8))
        self.assertEqual([command[1] for command in tag.requests], [0x20, 0x23] + [0x20] * 8 + [0x23, 0x20])

    def test_multiple_read_rejects_truncated_data_and_limits_wide_blocks(self):
        wide = [bytes((number,)) * 32 for number in range(18)]
        info = iso15693.SystemInfo(UID, block_count=len(wide), block_size=32)
        tag = Tag(wide)
        self.assertEqual(iso15693.read_memory(tag, info), (dict(enumerate(wide)), None))
        self.assertEqual([request[-1] for request in tag.requests if request[1] == 0x23], [6, 6, 2])

        tag = Tag(wide, group_error=lambda *_: b'\x00' + wide[1])
        blocks, problem = iso15693.read_memory(tag, info)
        self.assertEqual(blocks, {0: wide[0]})
        self.assertEqual((problem.code, problem.offset), ('invalid_response', 32))
        self.assertEqual([request[1] for request in tag.requests], [0x20, 0x23])

    def test_raw_read_stops_if_the_type5_container_denies_public_read(self):
        short_cc, extended_cc = bytes.fromhex('E1440700'), bytes.fromhex('E244000000000007')
        for blocks, expected in (([short_cc, b'priv'], {0: short_cc}),
                                 ([b'\xe2', b'\x44', b'\x07', b'\x00', b'X'], {0: b'\xe2', 1: b'\x44'}),
                                 ([short_cc + b'priv'], {0: short_cc}),
                                 ([extended_cc + b'private!'], {0: extended_cc})):
            for known_geometry in (True, False):
                with self.subTest(block_size=len(blocks[0]), known_geometry=known_geometry):
                    tag = Tag(blocks)
                    info = iso15693.system_info(tag, UID) if known_geometry else iso15693.SystemInfo(UID)
                    data, problem = iso15693.read_memory(tag, info)
                    self.assertEqual(data, expected)
                    self.assertEqual((problem.code, problem.offset), ('read_refused', 1))
                    self.assertEqual(len(tag.requests), int(known_geometry) + len(expected))
                    message, problem = iso15693.read_ndef(info, data)
                    self.assertIsNone(message)
                    self.assertEqual(problem.code, 'read_refused')

    def test_standard_and_extended_type5_containers(self):
        data = ndef.message(*ndef.text('Synthetic Type 5'))
        info = iso15693.SystemInfo(UID, block_count=16, block_size=4)
        for header in (bytes.fromhex('E1400700'), bytes.fromhex('E2400700'), bytes.fromhex('E240000000000007')):
            with self.subTest(header=header):
                blocks = container_blocks(header, ndef.field(data))
                self.assertEqual(iso15693.read_ndef(info, blocks), (data, None))
        empty = container_blocks(bytes.fromhex('E1400700'), b'\x03\x00\xfe')
        self.assertEqual(iso15693.read_ndef(info, empty), (b'', None))
        self.assertEqual(iso15693.read_ndef(info, {0: b'DKIT'}), (None, None))

    def test_type5_partial_data_and_read_access_conditions(self):
        info = iso15693.SystemInfo(UID, block_count=16, block_size=4)
        ndef_data = ndef.message(*ndef.text('Truncated by a missing block'))
        blocks = container_blocks(bytes.fromhex('E1400700'), ndef.field(ndef_data))
        del blocks[3]
        data, problem = iso15693.read_ndef(info, blocks)
        self.assertEqual(data, ndef_data[:6])
        self.assertEqual((problem.code, problem.offset), ('incomplete_field', 12))
        data, problem = iso15693.read_ndef(info, {0: bytes.fromhex('E1440700')})
        self.assertIsNone(data)
        self.assertEqual(problem.code, 'read_refused')
        data, problem = iso15693.read_ndef(info, {0: bytes.fromhex('E140FF00')})
        self.assertIsNone(data)
        self.assertEqual(problem.code, 'invalid_length')


if __name__ == '__main__':
    unittest.main()
