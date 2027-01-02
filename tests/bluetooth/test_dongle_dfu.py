"""Nordic serial DFU input/admission regressions with bounded fake UART only."""
import contextlib
import importlib.util
import io
from pathlib import Path
import struct
import sys
import types
import unittest
from unittest.mock import Mock, patch
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'firmware/e104-bt5040u'))
sys.dont_write_bytecode = True
serial = types.ModuleType('serial')
serial.SerialException = type('SerialException', (OSError,), {})
serial.Serial = Mock(side_effect=AssertionError('real serial port forbidden'))
tools = types.ModuleType('serial.tools')
ports = types.ModuleType('serial.tools.list_ports')
ports.comports = lambda: []
tools.list_ports, serial.tools = ports, tools
spec = importlib.util.spec_from_file_location('dkit_flash_dfu', ROOT / 'firmware/e104-bt5040u/flash.py')
flash = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {'serial': serial, 'serial.tools': tools, 'serial.tools.list_ports': ports}):
    spec.loader.exec_module(flash)


def wire(data):
    return b''.join({0xC0: b'\xdb\xdc', 0xDB: b'\xdb\xdd'}.get(byte, bytes([byte])) for byte in data) + b'\xc0'


def reply(op, payload=b'', status=1):
    return wire(bytes([0x60, op, status]) + payload)


def packet(data):
    assert data.endswith(b'\xc0')
    return data[:-1].replace(b'\xdb\xdc', b'\xc0').replace(b'\xdb\xdd', b'\xdb')


def transaction(init=b'I', app=b'ABCD', size=2, mtu=64, capacity=256):
    d = flash.NordicDfu
    frames = [reply(d.PING, b'\x01'), reply(d.PRN), reply(d.MTU, struct.pack('<H', mtu)),
              reply(d.SELECT, struct.pack('<III', capacity, 0, 0)), reply(d.CREATE),
              reply(d.CRC, struct.pack('<II', len(init), zlib.crc32(init))), reply(d.EXECUTE),
              reply(d.SELECT, struct.pack('<III', size, 0, 0))]
    sent = b''
    if size:
        for offset in range(0, len(app), size):
            sent += app[offset:offset + size]
            frames += [reply(d.CREATE), reply(d.CRC, struct.pack('<II', len(sent), zlib.crc32(sent))), reply(d.EXECUTE)]
    return frames


class Uart:
    def __init__(self, frames=(), *, repeat=b'', max_reads=4096, max_writes=None, clock=None, delay=None):
        self.incoming = bytearray(b''.join(frames))
        self.repeat, self.max_reads, self.max_writes = repeat, max_reads, max_writes
        self.clock, self.delay = clock, delay
        self.timeout, self.read_calls, self.closed = 10, 0, 0
        self.writes, self.read_timeouts = [], []
        self.interrupt = False

    def read(self, size):
        assert size == 1
        self.read_calls += 1
        assert self.read_calls <= self.max_reads, 'test guard: unbounded UART receive'
        self.read_timeouts.append(self.timeout)
        if self.interrupt:
            raise KeyboardInterrupt()
        byte = bytes(self.incoming[:1]) if self.incoming else self.repeat
        if self.incoming:
            del self.incoming[:1]
        if self.delay is not None:
            self.clock.now += self.delay(byte)
        return byte

    def write(self, data):
        assert self.max_writes is None or len(self.writes) < self.max_writes, 'test guard: unexpected DFU write'
        self.writes.append(data)
        return len(data)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed += 1


class NordicDfu(unittest.TestCase):
    def setUp(self):
        self.clock = types.SimpleNamespace(now=0)
        self.sleep = Mock()
        self.time = patch.object(flash, 'time', types.SimpleNamespace(
            monotonic=lambda: self.clock.now, time=lambda: self.clock.now, sleep=self.sleep))
        self.time.start()
        self.addCleanup(self.time.stop)
        self.d = flash.NordicDfu

    def update(self, port, init=b'I', app=b'ABCD'):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.d(port).update(init, app)

    def test_short_success_header_raises_stage_oserror(self):
        port = Uart([wire(bytes([0x60, self.d.PING]))])
        with self.assertRaisesRegex(OSError, 'PING.*header'):
            self.d(port).request(self.d.PING, b'\x01')
        self.assertEqual(len(port.writes), 1)

    def test_success_payload_lengths_are_exact_for_used_operations(self):
        bad = ((self.d.PING, b''), (self.d.PING, b'ab'), (self.d.PRN, b'x'),
               (self.d.MTU, b''), (self.d.MTU, b'x'), (self.d.MTU, b'xxx'),
               (self.d.SELECT, b''), (self.d.SELECT, bytes(11)), (self.d.SELECT, bytes(13)),
               (self.d.CRC, b''), (self.d.CRC, bytes(7)), (self.d.CRC, bytes(9)),
               (self.d.CREATE, b'x'), (self.d.EXECUTE, b'x'))
        for op, payload in bad:
            with self.subTest(op=op, length=len(payload)), self.assertRaises(OSError):
                self.d(Uart([reply(op, payload)])).request(op)

    def test_malformed_numeric_update_responses_have_stage_and_stop(self):
        for index, op, payload, stage, writes in ((2, self.d.MTU, b'x', 'MTU', 3),
                                                  (3, self.d.SELECT, bytes(11), 'COMMAND SELECT', 4),
                                                  (5, self.d.CRC, bytes(7), 'CRC', 7),
                                                  (7, self.d.SELECT, bytes(11), 'DATA SELECT', 9)):
            frames = transaction()
            frames[index] = reply(op, payload)
            port = Uart(frames, max_writes=writes)
            with self.subTest(stage=stage), self.assertRaisesRegex(OSError, stage):
                self.update(port)
            self.assertEqual(len(port.writes), writes)

    def test_zero_data_capacity_refuses_before_data_create_or_write(self):
        port = Uart(transaction(size=0), max_writes=9)
        with self.assertRaisesRegex(OSError, 'DATA SELECT'):
            self.update(port)
        packets = [packet(value) for value in port.writes]
        self.assertEqual(len(packets), 9)
        self.assertEqual(packets[-1], bytes([self.d.SELECT, self.d.DATA]))
        self.assertEqual([value[1] for value in packets if value[0] == self.d.CREATE], [self.d.COMMAND])
        self.assertEqual([value[1:] for value in packets if value[0] == self.d.WRITE], [b'I'])

    def test_unusable_mtu_refuses_before_command_transaction(self):
        for mtu in range(7):
            port = Uart(transaction(mtu=mtu), max_writes=3)
            with self.subTest(mtu=mtu), self.assertRaisesRegex(OSError, 'MTU'):
                self.update(port)
            self.assertEqual(len(port.writes), 3)

    def test_command_capacity_refuses_before_create(self):
        port = Uart(transaction(capacity=0), max_writes=4)
        with self.assertRaisesRegex(OSError, 'COMMAND SELECT'):
            self.update(port)
        self.assertEqual(len(port.writes), 4)

    def test_actual_encoded_control_packet_must_fit_negotiated_mtu(self):
        port = Uart()
        client = self.d(port)
        client.mtu = 7
        with self.assertRaisesRegex(OSError, 'MTU'):
            client.send(bytes([self.d.CREATE]) + struct.pack('<BI', self.d.DATA, 0xC0))
        self.assertEqual(port.writes, [])

    def test_empty_object_refuses_before_create(self):
        port = Uart(max_writes=0)
        client = self.d(port)
        client.room, client.mtu = 2, 7
        with self.assertRaisesRegex(OSError, 'empty'):
            client.object(self.d.DATA, b'', b'')

    def test_receive_bounds_continuous_and_empty_delimiter_streams(self):
        for byte in (b'X', b'\xc0'):
            port = Uart(repeat=byte, max_reads=128)
            with self.subTest(byte=byte), self.assertRaises(OSError):
                self.d(port).receive()
            self.assertLessEqual(port.read_calls, 32)
            self.assertEqual(port.timeout, 10)

    def test_maximum_escaped_reply_and_leading_end_are_preserved(self):
        data = (b'\xc0\xdb' * 8)[:15]
        port = Uart([b'\xc0' + wire(data)])
        port.timeout = 7
        self.assertEqual(self.d(port).receive(), data)
        self.assertEqual(port.read_calls, 32)
        self.assertEqual(port.timeout, 7)

    def test_bad_escape_sequences_refuse(self):
        for tail in (b'\xdb\x00\xc0', b'\xdb\xc0'):
            port = Uart([b'\x60\x09\x01' + tail])
            with self.subTest(tail=tail), self.assertRaisesRegex(OSError, 'PING.*SLIP'):
                self.d(port).request(self.d.PING)

    def test_trickle_response_has_aggregate_deadline_and_restores_timeout(self):
        port = Uart([reply(self.d.PING, b'\x01')], clock=self.clock, delay=lambda _: 3)
        with self.assertRaisesRegex(OSError, 'PING.*timeout'):
            self.d(port).request(self.d.PING)
        self.assertEqual(port.read_calls, 4)
        self.assertLessEqual(port.read_timeouts[-1], 1)
        self.assertEqual(port.timeout, 10)

    def test_late_delimiter_does_not_turn_timeout_into_success(self):
        port = Uart([reply(self.d.PING, b'\x01')], clock=self.clock, delay=lambda byte: 11 if byte == b'\xc0' else 0)
        with self.assertRaisesRegex(OSError, 'PING.*timeout'):
            self.d(port).request(self.d.PING)
        self.assertEqual(port.timeout, 10)

    def test_positive_update_boundaries_and_exact_wire_counts(self):
        for mtu in (7, 64, 65535):
            init, app = b'\xc0', b'\xc0\xdbAB'
            port = Uart(transaction(init, app, size=1, mtu=mtu, capacity=1))
            self.update(port, init, app)
            packets = [packet(value) for value in port.writes]
            self.assertEqual(len(packets), 9 + 4 * len(app))
            self.assertEqual([value[1:] for value in packets if value[0] == self.d.WRITE], [init, *[bytes([v]) for v in app]])
            self.assertEqual([value[1] for value in packets if value[0] == self.d.CREATE], [self.d.COMMAND] + [self.d.DATA] * len(app))
            self.assertTrue(all(len(value) <= mtu for value in port.writes[3:]))
            self.assertEqual(port.timeout, 10)

    def test_refusal_and_crc_mismatch_do_not_execute_or_continue(self):
        for status in (4, 11):
            port = Uart([reply(self.d.PING, b'\x0a' if status == 11 else b'', status)])
            with self.subTest(status=status), self.assertRaisesRegex(OSError, 'PING.*refused'):
                self.d(port).request(self.d.PING, b'\x01')
            self.assertEqual(len(port.writes), 1)
        frames = transaction()
        frames[5] = reply(self.d.CRC, struct.pack('<II', 1, 0))
        port = Uart(frames, max_writes=7)
        with self.assertRaisesRegex(OSError, 'CRC'):
            self.update(port)
        self.assertEqual(packet(port.writes[-1]), bytes([self.d.CRC]))

    def test_port_closes_on_success_refusal_timeout_and_cancel(self):
        for outcome in ('success', 'refusal', 'timeout', 'cancel'):
            port = Uart(transaction())
            if outcome == 'refusal':
                port = Uart([reply(self.d.PING, status=4)])
            if outcome == 'timeout':
                port = Uart()
            if outcome == 'cancel':
                port = Uart()
                port.interrupt = True
            with self.subTest(outcome=outcome), patch.object(flash.serial, 'Serial', return_value=port) as opened, \
                 contextlib.redirect_stdout(io.StringIO()):
                if outcome == 'success':
                    flash.flash_nordic('fixture', b'I', b'ABCD')
                else:
                    with self.assertRaises(KeyboardInterrupt if outcome == 'cancel' else OSError):
                        flash.flash_nordic('fixture', b'I', b'ABCD')
                opened.assert_called_once_with('fixture', 115200, timeout=10)
            self.assertEqual(port.closed, 1)
            self.assertEqual(port.timeout, 10)


class DongleDiscovery(unittest.TestCase):
    FAMILIES = (flash.BUTTERFLY, flash.NORDIC, (flash.ADAFRUIT, 0x8029), (flash.ADAFRUIT, 0x0029))

    @staticmethod
    def endpoint(family, number):
        return types.SimpleNamespace(vid=family[0], pid=family[1], device='fixture-' + str(number), product='fixture')

    def test_none_and_unsupported_endpoints_are_not_selected(self):
        for endpoints in ([], [self.endpoint((0x1234, 1), 0)], [self.endpoint((None, None), 0)]):
            with self.subTest(endpoints=len(endpoints)), patch.object(flash, 'comports', return_value=endpoints):
                self.assertIsNone(flash.find())

    def test_sole_existing_family_endpoint_is_preserved(self):
        other = self.endpoint((0x1234, 1), 0)
        for family in self.FAMILIES:
            selected = self.endpoint(family, 1)
            with self.subTest(family=family), patch.object(flash, 'comports', return_value=[other, selected]):
                self.assertIs(flash.find(), selected)

    def test_same_family_endpoints_require_disambiguation(self):
        for family in self.FAMILIES:
            endpoints = [self.endpoint(family, number) for number in (1, 2)]
            with self.subTest(family=family), patch.object(flash, 'comports', return_value=endpoints):
                with self.assertRaisesRegex(SystemExit, 'Disconnect.*Nordic.*--port'):
                    flash.find()

    def test_mixed_existing_families_never_choose_the_first(self):
        for index, first in enumerate(self.FAMILIES):
            for second in self.FAMILIES[index + 1:]:
                endpoints = [self.endpoint(first, 1), self.endpoint(second, 2)]
                with self.subTest(first=first, second=second), patch.object(flash, 'comports', return_value=endpoints):
                    with self.assertRaises(SystemExit):
                        flash.find()

    def test_main_refuses_before_any_automatic_reset_or_write(self):
        for family in self.FAMILIES:
            other = flash.BUTTERFLY if family == flash.NORDIC else flash.NORDIC
            endpoints = [self.endpoint(family, 1), self.endpoint(other, 2)]
            with self.subTest(family=family), patch.object(flash, 'comports', return_value=endpoints), \
                 patch.object(sys, 'argv', ['flash.py', '--force']), patch.object(flash, 'load', side_effect=[b'init', b'app']), \
                 patch.object(flash, 'start_bootloader', side_effect=AssertionError('ambiguous reset attempted')) as reset, \
                 patch.object(flash, 'flash_nordic', side_effect=AssertionError('ambiguous Nordic write attempted')) as nordic, \
                 patch.object(flash, 'flash_adafruit', side_effect=AssertionError('ambiguous Adafruit write attempted')) as adafruit, \
                 patch.object(flash, 'wait_for', side_effect=AssertionError('ambiguous discovery retried')) as wait, \
                 contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(SystemExit, 'Disconnect.*Nordic.*--port'):
                    flash.main()
                for action in (reset, nordic, adafruit, wait):
                    action.assert_not_called()

    def test_wait_for_propagates_ambiguity_without_predicate_or_retry(self):
        endpoints = [self.endpoint(flash.BUTTERFLY, 1), self.endpoint(flash.NORDIC, 2)]
        predicate = Mock(side_effect=AssertionError('ambiguous endpoint reached predicate'))
        sleep = Mock(side_effect=AssertionError('ambiguity was retried'))
        with patch.object(flash, 'comports', return_value=endpoints) as discover, \
             patch.object(flash, 'time', types.SimpleNamespace(time=lambda: 0, sleep=sleep)):
            with self.assertRaises(SystemExit):
                flash.wait_for(predicate, 8)
        discover.assert_called_once_with()
        predicate.assert_not_called()
        sleep.assert_not_called()

    def test_explicit_nordic_port_keeps_existing_write_and_verification_flow(self):
        selected = self.endpoint(flash.BUTTERFLY, 1)
        with patch.object(sys, 'argv', ['flash.py', '--port', 'fixture-nordic']), \
             patch.object(flash, 'load', side_effect=[b'init', b'app']) as load, \
             patch.object(flash, 'comports', side_effect=AssertionError('automatic selection before explicit port')) as discover, \
             patch.object(flash, 'start_bootloader', side_effect=AssertionError('explicit port reset')) as reset, \
             patch.object(flash, 'flash_nordic') as nordic, patch.object(flash, 'flash_adafruit') as adafruit, \
             patch.object(flash, 'wait_for', return_value=selected) as wait, contextlib.redirect_stdout(io.StringIO()):
            flash.main()
        nordic.assert_called_once_with('fixture-nordic', b'init', b'app')
        load.assert_any_call(*flash.INIT)
        load.assert_any_call(*flash.APP)
        discover.assert_not_called()
        reset.assert_not_called()
        adafruit.assert_not_called()
        self.assertEqual(wait.call_count, 1)
        self.assertEqual(wait.call_args.args[1], 15)


if __name__ == '__main__':
    unittest.main()
