"""Restricted relay commands and private journals with a synthetic NDEF source."""
import json
import os
import pathlib
import tempfile
import unittest
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import apdu, ndef, type4, type4_relay


class Log:
    def __init__(self):
        self.commands, self.fail = [], False

    def exchange(self, command, action):
        if self.fail:
            raise OSError('synthetic full log volume')
        self.commands.append(command)
        return action()


class Relay(unittest.TestCase):
    def setUp(self):
        self.message = type4.message([ndef.text('Synthetic relay fixture')])
        self.source = type4.Tag(self.message)
        self.commands = []
        self.log = Log()
        self.relay = type4_relay.Tag(self.send, self.log)

    def send(self, command):
        self.commands.append(command)
        data, status = self.source.process(*apdu.parse(command.hex()))
        return data + status.to_bytes(2, 'big')

    def select(self, file):
        return self.relay.process(0, 0xA4, 0, 0x0C, file)

    def test_source_application_selection_uses_nfcd_supported_p2(self):
        def source(command):
            parsed = apdu.parse(command.hex())
            if parsed[1:3] == (0xA4, 4) and parsed[3] != 0:
                return bytes.fromhex('6A00')
            return self.send(command)
        relay = type4_relay.Tag(source, Log())
        self.assertEqual(relay.process(0, 0xA4, 0, 0x0C, type4.NDEF_FILE)[1], 0x9000)

    def test_reads_live_ndef_and_readonly_container(self):
        self.assertEqual(self.select(type4.CC_FILE), (b'', 0x9000))
        cc, status = self.relay.process(0, 0xB0, 0, 0, le=15)
        self.assertEqual(status, 0x9000)
        self.assertEqual(cc[-2:], b'\0\xFF')
        self.assertEqual(type4.container(cc)['max_read'], 128)
        self.assertEqual(self.select(type4.NDEF_FILE), (b'', 0x9000))
        expected = len(self.message).to_bytes(2, 'big') + self.message
        self.assertEqual(self.relay.process(0, 0xB0, 0, 0, le=len(expected)), (expected, 0x9000))
        self.source.message = self.message.replace(b'fixture', b'changed')
        self.assertIn(b'changed', self.relay.process(0, 0xB0, 0, 0, le=len(expected))[0])

    def test_every_other_instruction_is_local_refusal(self):
        self.select(type4.NDEF_FILE)
        before = len(self.commands)
        for instruction in range(256):
            if instruction not in (0xA4, 0xB0):
                self.assertEqual(self.relay.process(0, instruction, 0, 0)[1], 0x6D00)
        self.assertEqual(len(self.commands), before)
        self.assertEqual(self.relay.denied, 254)

    def test_reset_discards_file_selection(self):
        self.select(type4.NDEF_FILE)
        self.relay.reset()
        before = len(self.commands)
        self.assertEqual(self.relay.process(0, 0xB0, 0, 0, le=2)[1], 0x6986)
        self.assertEqual(len(self.commands), before)

    def test_log_failure_stops_before_source_command(self):
        self.select(type4.NDEF_FILE)
        before = len(self.commands)
        self.log.fail = True
        with self.assertRaises(OSError):
            self.relay.process(0, 0xB0, 0, 0, le=2)
        self.assertEqual(len(self.commands), before)

    def test_source_failure_is_permanent_for_this_session(self):
        self.select(type4.NDEF_FILE)
        calls = []
        def lost(command):
            calls.append(command)
            raise OSError('gone')
        self.relay.source = lost
        with self.assertRaises(OSError):
            self.relay.process(0, 0xB0, 0, 0, le=2)
        with self.assertRaises(RuntimeError):
            self.relay.reset()
        self.assertEqual(len(calls), 1)

    def test_unreadable_or_malformed_source_is_not_activated(self):
        with self.assertRaises(ValueError):
            type4_relay.Tag(lambda _: b'\x69\x82', self.log)
        with self.assertRaises(ValueError):
            type4_relay.Tag(lambda _: b'\x90', self.log)
        self.source.cc = b'\0\x0f' + bytes(13)
        with self.assertRaises(ValueError):
            type4_relay.Tag(self.send, self.log)

    def test_short_success_response_is_not_claimed_complete(self):
        self.select(type4.NDEF_FILE)
        self.relay.source = lambda command: b'\x00\x90\x00'
        with self.assertRaises(ValueError):
            self.relay.process(0, 0xB0, 0, 0, le=2)
        self.assertTrue(self.relay.broken)

    def test_source_read_limit_is_advertised(self):
        self.source.cc = self.source.cc[:3] + b'\0\x10' + self.source.cc[5:]
        relay = type4_relay.Tag(self.send, self.log)
        self.assertEqual(relay.max_read, 16)
        self.assertEqual(type4.container(relay.cc)['max_read'], 16)

    def test_real_log_is_private_and_contains_response_timing(self):
        with tempfile.TemporaryDirectory() as folder:
            with apdu.Run(None, 'nfcd', folder) as log:
                relay = type4_relay.Tag(self.send, log)
                relay.process(0, 0xA4, 0, 0x0C, type4.NDEF_FILE)
                relay.process(0, 0xB0, 0, 0, le=2)
            self.assertEqual(os.stat(log.journal).st_mode & 0o777, 0o600)
            events = [json.loads(line) for line in pathlib.Path(log.journal).read_text().splitlines()]
            self.assertTrue(any(event.get('command') == '00B0000002' for event in events))
            self.assertTrue(any(event.get('event') == 'response' and 'elapsed_ms' in event for event in events))


    def test_foreign_applications_files_and_classes_are_never_forwarded(self):
        before = len(self.commands)
        for aid in ('A0000000031010', 'A0000002471001', 'A0000006472F0001'):
            self.assertEqual(self.relay.process(0, 0xA4, 4, 0, bytes.fromhex(aid))[1], 0x6A82)
        self.assertEqual(self.select(b'\x12\x34')[1], 0x6A82)
        self.assertEqual(self.relay.process(0x90, 0xB0, 0, 0, le=2)[1], 0x6E00)
        self.assertEqual(self.relay.process(0x10, 0xA4, 4, 0, type4.AID)[1], 0x6E00)
        self.assertEqual(len(self.commands), before)

    def test_read_ranges_and_extended_requests_are_rejected(self):
        self.select(type4.NDEF_FILE)
        before = len(self.commands)
        self.assertEqual(self.relay.process(0, 0xB0, 0, 0, le=129)[1], 0x6C80)
        self.assertEqual(self.relay.process(0, 0xB0, 0, 0, le=65536)[1], 0x6700)
        self.assertEqual(self.relay.process(0, 0xB0, 0x80, 0, le=2)[1], 0x6986)
        self.assertEqual(self.relay.process(0, 0xB0, 0x7F, 0, le=2)[1], 0x6B00)
        self.assertEqual(len(self.commands), before)


if __name__ == '__main__':
    unittest.main()
