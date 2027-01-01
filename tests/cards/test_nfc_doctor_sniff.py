import sys
import unittest
from contextlib import contextmanager, nullcontext, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))

from lib.cards import apdu, chameleon_device, nfc_doctor_sniff, type4


def frame(payload):
    return payload + chameleon_device.crc_a(payload)


def pack_parity(data):
    packed = 0
    for offset, value in enumerate(data):
        symbol = value | ((1 ^ (value.bit_count() & 1)) << 8)
        packed |= symbol << (offset * 9)
    return packed.to_bytes((len(data) * 9 + 7) // 8, 'little')


class DoctorSniffTest(unittest.TestCase):
    request = apdu.encode(0, 0xA4, 4, 0, type4.AID)
    reply = b'\x90\x00'

    def test_exact_direction_order_and_payload_with_valid_crc_and_parity(self):
        sent = (0x44, 11, frame(b'\x02' + self.request))
        received = (0x47, 12, pack_parity(frame(b'\x02' + self.reply)))
        self.assertTrue(nfc_doctor_sniff.exchange_seen([sent, received], self.request, self.reply))
        self.assertFalse(nfc_doctor_sniff.exchange_seen([received, sent], self.request, self.reply))
        self.assertFalse(nfc_doctor_sniff.exchange_seen([sent, received], self.request, b'\x6a\x82'))
        self.assertFalse(nfc_doctor_sniff.exchange_seen(
            [sent, (0x10, 11, b'SNIFF C LOST reason=buffer_busy'), received], self.request, self.reply))

    def test_corrupt_parity_or_crc_does_not_match(self):
        sent = (0x44, 11, frame(b'\x03' + self.request))
        corrupted_parity = bytearray(pack_parity(frame(b'\x03' + self.reply)))
        corrupted_parity[1] ^= 1
        bad_crc = frame(b'\x03' + self.reply)[:-1] + b'\x00'
        for reply in ((0x47, 12, bytes(corrupted_parity)), (0x46, 12, bad_crc),
                      (0x46, 12, frame(b'\x02' + self.reply))):
            with self.subTest(reply=reply):
                self.assertFalse(nfc_doctor_sniff.exchange_seen([sent, reply], self.request, self.reply))

    def test_select_with_cid_matches_only_the_same_cid_and_block(self):
        sent = (0x44, 11, frame(b'\x0a\x00' + self.request))
        received = (0x47, 12, pack_parity(frame(b'\x0a\x00' + self.reply)))
        self.assertTrue(nfc_doctor_sniff.exchange_seen([sent, received], self.request, self.reply))
        wrong = (0x47, 12, pack_parity(frame(b'\x0a\x01' + self.reply)))
        self.assertFalse(nfc_doctor_sniff.exchange_seen([sent, wrong], self.request, self.reply))

    def test_interrupted_capture_restores_and_checks_previous_log_mode(self):
        manager = Mock()
        device = Mock()
        device.command.side_effect = ['MEMORY', None, 'ISO14443A_SNIFF', None, 'LIVE', 'MEMORY']
        with self.assertRaises(KeyboardInterrupt), nfc_doctor_sniff.live_logging(device, manager):
            raise KeyboardInterrupt
        manager.restore.assert_called_once_with(['LOGMODE=MEMORY'])
        self.assertEqual(device.command.call_args_list[-1], call('LOGMODE?'))

    def test_unverified_log_restore_fails(self):
        manager = Mock()
        device = Mock()
        device.command.side_effect = ['MEMORY', None, 'ISO14443A_SNIFF', None, 'LIVE', 'OFF']
        with self.assertRaisesRegex(RuntimeError, 'log mode could not be restored'):
            with nfc_doctor_sniff.live_logging(device, manager):
                pass

    def test_proxmark_preserves_nonempty_trace_without_explicit_replacement(self):
        client = Mock()
        client.invoke.return_value = (0, '[+] Recorded activity ( 123 bytes )')
        with patch.object(nfc_doctor_sniff.nfc_doctor_rf.plus, 'Client', return_value=client):
            with self.assertRaisesRegex(RuntimeError, 'existing Proxmark trace'):
                nfc_doctor_sniff.proxmark_sniffs('/fake/client', '/dev/fixture', 5)
        client.invoke.assert_called_once_with(
            ['--port', '/dev/fixture', '-c', 'trace list -t 14a -x'], b'', 5)

    def test_proxmark_keeps_sniff_client_running_through_select(self):
        order = []

        @contextmanager
        def capture(binary, port, scratch, command, *, ready):
            self.assertEqual((binary, port, command, ready),
                             ('/fake/client', '/dev/fixture', 'hf 14a sniff -i', b'to abort sniffing'))
            self.assertTrue(Path(scratch).is_dir())
            order.append('capture started')
            yield
            order.append('capture stopped')

        def read(command, folder, seconds):
            self.assertEqual((command, seconds), (self.request, 5))
            self.assertEqual(order, ['capture started'])
            order.append('SELECT completed')
            return self.reply

        client = Mock()
        client.invoke.return_value = (0, 'to abort sniffing')
        with (
            patch.object(nfc_doctor_sniff.nfc_doctor_rf, 'proxmark_command', side_effect=capture),
            patch.object(nfc_doctor_sniff.nfc_doctor_rf.plus, 'Client', return_value=client),
            patch.object(nfc_doctor_sniff.nfc_doctor_rf, 'read_phone_apdu', side_effect=read),
            patch.object(nfc_doctor_sniff, 'proxmark_trace', side_effect=[(0, ''), (20, '')]),
            patch.object(nfc_doctor_sniff, 'proxmark_trace_frames', return_value=iter([
                (0x44, 1, frame(b'\x02' + self.request)), (0x46, 2, frame(b'\x02' + self.reply)),
            ])),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(nfc_doctor_sniff.proxmark_sniffs('/fake/client', '/dev/fixture', 5), 0)
        self.assertEqual(order, ['capture started', 'SELECT completed', 'capture stopped'])
        client.invoke.assert_not_called()

    def test_proxmark_trace_parser_requires_record_boundaries_and_lengths(self):
        trace = '0.0000000000\n000000 00 fe 00 04 02 10 20 30\n000000 00 ff 00 02 02 11 22\n'
        self.assertEqual(list(nfc_doctor_sniff.proxmark_trace_frames(trace)), [(0x44, 0, b'\x02\x10\x20\x30')])

    def test_capture_drains_frames_delayed_by_one_logger_tick(self):
        sent = frame(b'\x02' + self.request)
        received = pack_parity(frame(b'\x02' + self.reply))
        trace = bytes((0x44, len(sent), 0, 1)) + sent + bytes((0x47, len(received), 0, 2)) + received
        now = [0.0]
        pending = Mock()
        pending.done.return_value = True
        pending.result.return_value = self.request, self.reply
        pool = Mock()
        pool.submit.return_value = pending
        outer = self

        class Port:
            data = trace

            @property
            def in_waiting(self):
                return len(self.data) if now[0] >= 0.6 else 0

            def receive(self, size):
                outer.assertEqual(size, len(self.data))
                data, self.data = self.data, b''
                return data

        def sleep(seconds):
            now[0] += seconds

        with (
            patch.object(nfc_doctor_sniff, 'ThreadPoolExecutor', return_value=nullcontext(pool)),
            patch.object(nfc_doctor_sniff.time, 'monotonic', side_effect=lambda: now[0]),
            patch.object(nfc_doctor_sniff.time, 'sleep', side_effect=sleep),
        ):
            self.assertTrue(nfc_doctor_sniff.capture_exchange(Port(), Mock()))


if __name__ == '__main__':
    unittest.main()
