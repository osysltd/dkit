"""Read-only NFC-F exchanges with independent synthetic tag replies."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from flipper_nfc import as_bytes, read_definition
from lib.cards import felica, ndef


IDM = bytes.fromhex('02D3444B495400F1')
PMM = bytes.fromhex('00F1000000014300')
NDEF_TARGET = felica.Target(IDM, felica.NDEF_SYSTEM)
LITE_TARGET = felica.Target(IDM, felica.LITE_SYSTEM)


def frame(payload):
    return bytes((len(payload) + 1,)) + payload


def attributes(size, *, version=0x10, nbr=2, capacity=16, write_flag=0):
    fields = bytes((version, nbr, 1)) + capacity.to_bytes(2, 'big') + bytes(4)
    fields += bytes((write_flag, 0)) + size.to_bytes(3, 'big')
    return fields + sum(fields).to_bytes(2, 'big')


class Tag:
    def __init__(self, blocks, error=None):
        self.blocks = blocks
        self.error = error
        self.requests = []

    def __call__(self, command):
        if command[:2] != bytes((len(command), 0x06)) or command[2:10] != IDM:
            raise AssertionError('Expected an addressed Check command')
        if command[10:13] != b'\x01\x0b\x00':
            raise AssertionError('Expected only the read-only service 000B')
        count = command[13]
        blocks = []
        at = 14
        for _ in range(count):
            mode = command[at]
            if mode not in (0x80, 0):
                raise AssertionError('Unexpected block element mode')
            width = 1 if mode == 0x80 else 2
            blocks.append(int.from_bytes(command[at + 1:at + width + 1], 'little'))
            at += width + 1
        if at != len(command):
            raise AssertionError('Wrong block element length')
        self.requests.append(blocks)
        reply = None if self.error is None else self.error(blocks)
        if reply is not None:
            return reply
        data = b''.join(self.blocks[number] for number in blocks)
        return frame(b'\x07' + IDM + b'\x00\x00' + bytes((count,)) + data)


def ndef_tag(data, attribute=None, error=None):
    if attribute is None:
        attribute = attributes(len(data))
    padded = data + bytes(-len(data) % 16)
    return Tag([attribute] + [padded[at:at + 16] for at in range(0, len(padded), 16)], error)


def lite_fixture_blocks():
    fixture = read_definition(ROOT / 'tests/fixtures/felica_lite_s.nfc')
    return [as_bytes(fixture[f'Block {number}'])[2:] for number in range(14)]


class Reader(unittest.TestCase):
    def test_poll_requires_the_requested_system_and_complete_wire_frame(self):
        requested = []

        def send(command):
            requested.append(command)
            return frame(b'\x01' + IDM + PMM + b'\x12\xfc')

        self.assertEqual(felica.poll(send), NDEF_TARGET)
        self.assertEqual(requested, [bytes.fromhex('060012FC0100')])
        uncoded = frame(b'\x01' + IDM + PMM)
        self.assertEqual(felica.poll(lambda _: uncoded, felica.LITE_SYSTEM), LITE_TARGET)
        self.assertEqual(felica.poll(lambda _: uncoded, felica.ANY_SYSTEM), felica.Target(IDM, None))
        self.assertIsNone(felica.poll(lambda _: b''))
        for response in (b'\x12\x01' + IDM, '1201', frame(b'\x07' + IDM + PMM),
                         frame(b'\x01' + IDM + PMM + b'\x88\xb4')):
            with self.subTest(response=response), self.assertRaises(felica.ProtocolError):
                felica.poll(lambda _, response=response: response)

    def test_ndef_checks_attributes_and_reads_only_the_requested_data(self):
        payload = ndef.message(*ndef.text('A synthetic FeliCa NDEF test with multiple blocks.'))
        tag = ndef_tag(payload)
        self.assertEqual(felica.read_ndef(tag, NDEF_TARGET), (payload, None))
        self.assertEqual(tag.requests, [[0], [1, 2], [3, 4]])
        blank = ndef_tag(b'')
        self.assertEqual(felica.read_ndef(blank, NDEF_TARGET), (b'', None))
        self.assertEqual(blank.requests, [[0]])
        unavailable, problem = felica.read_ndef(Tag([]), LITE_TARGET)
        self.assertIsNone(unavailable)
        self.assertEqual(problem.code, 'application_refused')

    def test_bad_attributes_stop_before_reading_message_blocks(self):
        valid = attributes(32)
        for attr, code in ((valid[:-1] + bytes((valid[-1] ^ 1,)), 'invalid_checksum'),
                           (attributes(32, version=0x20), 'unknown_format'),
                           (attributes(32, nbr=0), 'unknown_format'),
                           (attributes(32, capacity=1), 'invalid_length'),
                           (attributes(32, write_flag=0x0F), 'write_in_progress')):
            with self.subTest(attr=attr):
                tag = ndef_tag(b'a' * 32, attribute=attr)
                data, problem = felica.read_ndef(tag, NDEF_TARGET)
                self.assertIsNone(data)
                self.assertEqual((problem.code, problem.offset), (code, 0))
                self.assertEqual(tag.requests, [[0]])

    def test_ndef_retains_prefix_on_failure_or_byte_limit(self):
        payload = bytes(range(69))

        def fail(blocks):
            if blocks[0] == 3:
                raise TimeoutError('synthetic tag removed')

        tag = ndef_tag(payload, error=fail)
        data, problem = felica.read_ndef(tag, NDEF_TARGET)
        self.assertEqual(data, payload[:32])
        self.assertEqual((problem.code, problem.offset), ('read_interrupted', 32))
        capped = ndef_tag(payload)
        data, problem = felica.read_ndef(capped, NDEF_TARGET, max_bytes=23)
        self.assertEqual(data, payload[:23])
        self.assertEqual((problem.code, problem.offset), ('limit_exceeded', 23))
        self.assertEqual(capped.requests, [[0], [1, 2]])

    def test_ndef_large_block_elements_and_frame_limit(self):
        payload = bytes(range(256)) * 17
        tag = ndef_tag(payload, attribute=attributes(len(payload), nbr=255, capacity=280))
        self.assertEqual(felica.read_ndef(tag, NDEF_TARGET), (payload, None))
        self.assertEqual(max(map(len, tag.requests)), 15)
        self.assertEqual([number for batch in tag.requests[1:] for number in batch], list(range(1, 273)))

    def test_lite_reads_all_scratchpad_blocks_in_four_frames(self):
        blocks = lite_fixture_blocks()
        tag = Tag(blocks)
        self.assertEqual(felica.read_lite(tag, LITE_TARGET), (dict(enumerate(blocks)), None))
        self.assertEqual(tag.requests, [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10, 11], [12, 13]])

    def test_lite_isolates_a_refused_block_and_keeps_other_public_data(self):
        blocks = lite_fixture_blocks()
        tag = Tag(blocks, error=lambda numbers:
                  frame(b'\x07' + IDM + b'\xff\xa5') if 2 in numbers else None)
        data, problem = felica.read_lite(tag, LITE_TARGET)
        self.assertEqual(data, {number: block for number, block in enumerate(blocks) if number != 2})
        self.assertEqual((problem.code, problem.offset), ('read_refused', 32))
        self.assertEqual(tag.requests, [[0, 1, 2, 3], [0], [1], [2], [3], [4, 5, 6, 7], [8, 9, 10, 11], [12, 13]])
        wrong = Tag(blocks)
        data, problem = felica.read_lite(wrong, felica.Target(IDM, None))
        self.assertEqual(data, {})
        self.assertEqual(problem.code, 'application_refused')
        self.assertEqual(wrong.requests, [])

    def test_lite_preserves_completed_groups_and_individual_reads_when_removed(self):
        blocks = lite_fixture_blocks()

        def error(numbers):
            if numbers == [4, 5, 6, 7]:
                return frame(b'\x07' + IDM + b'\xff\xa5')
            if numbers == [6]:
                raise TimeoutError('synthetic tag removed')

        tag = Tag(blocks, error=error)
        data, problem = felica.read_lite(tag, LITE_TARGET)
        self.assertEqual(data, dict(enumerate(blocks[:6])))
        self.assertEqual((problem.code, problem.offset), ('read_interrupted', 96))
        self.assertEqual(tag.requests, [[0, 1, 2, 3], [4, 5, 6, 7], [4], [5], [6]])

    def test_mismatched_response_identity_ends_read(self):
        tag = Tag([], error=lambda _: frame(b'\x07' + bytes(8) + b'\x00\x00\x01' + bytes(16)))
        data, problem = felica.read_lite(tag, LITE_TARGET)
        self.assertEqual(data, {})
        self.assertEqual((problem.code, problem.offset), ('invalid_response', 0))
        self.assertEqual(tag.requests, [[0, 1, 2, 3]])


if __name__ == '__main__':
    unittest.main()
