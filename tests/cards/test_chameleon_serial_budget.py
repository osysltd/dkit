"""Delayed firmware replies must not outlive or desynchronize the reader owner."""
import contextlib
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import apdu, chameleon_transport as transport


class SerialBudget(unittest.TestCase):
    def setUp(self):
        self.now, self.ready, self.data, self.reads = 0., 0., bytearray(), []
        self.delay, self.drip, self.closed, self.depth = .320, 0., False, 0
        self.issued, self.ignored = [], []
        outer = self
        class SerialFailure(OSError): pass
        class Serial:
            def __init__(self, *args, timeout, write_timeout):
                self.timeout, self.write_timeout = timeout, write_timeout
            def __enter__(self): return self
            def __exit__(self, *args): outer.closed = True
            def reset_input_buffer(self):
                if outer.now >= outer.ready:
                    outer.data.clear()
            def read(self, size=1):
                outer.reads.append((outer.now, self.timeout))
                if not outer.data or outer.now + self.timeout < outer.ready:
                    outer.now += self.timeout
                    return b''
                outer.now = max(outer.now, outer.ready)
                value = bytes(outer.data[:size])
                del outer.data[:size]
                outer.ready = outer.now + outer.drip
                return value
            def readline(self):
                value = bytearray()
                while True:
                    part = self.read()
                    if not part: return bytes(value)
                    value.extend(part)
                    if part == b'\n': return bytes(value)
            def write(self, data):
                if data == b'\x1b': return 1
                command = data.decode().strip()
                if outer.data:
                    outer.ignored.append(command)
                else:
                    outer.issued.append(command)
                    outer.ready = outer.now + (outer.delay if command.startswith('SEND ') else .010)
                    outer.data = bytearray(b'101:OK\nAABB\n0010\nPARITY OK\n' if command.startswith('SEND ') else b'100:OK\n')
                return len(data)
        @contextlib.contextmanager
        def lease():
            self.depth += 1
            try: yield
            finally: self.depth -= 1
        self.manager = types.SimpleNamespace(lease=lease)
        self.module = types.SimpleNamespace(OUT='old', ESC=b'\x1b', Failed=type('Failed', (Exception,), {}),
            serial=types.SimpleNamespace(Serial=Serial, SerialException=SerialFailure),
            slot_manager=lambda: self.manager,
            list_ports=types.SimpleNamespace(comports=lambda: [types.SimpleNamespace(
                device='/dev/fixture', vid=0x16D0, pid=0x04B2)]))
        def command(text):
            self.module.port.reset_input_buffer()
            self.module.port.write(text.encode() + b'\r')
            status = self.module.port.readline()
            if not status: raise self.module.Failed('missing status')
            return self.module.port.readline() if status.startswith(b'101:') else None
        self.module.command = command
        self.clock = patch.object(apdu.time, 'monotonic', side_effect=lambda: self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.parent = apdu.Budget(apdu.Limits(seconds=1))
        token = apdu.CURRENT_BUDGET.set(self.parent)
        self.addCleanup(apdu.CURRENT_BUDGET.reset, token)

    def reader(self, result):
        @contextlib.contextmanager
        def scope(record):
            primary = None
            try: yield
            except BaseException as error:
                primary = error
                raise
            finally:
                try:
                    self.module.command('FIELD=0')
                    record.cleanup = 'restored'
                except Exception:
                    record.cleanup = 'failed'
                    if primary is None:
                        raise
        self.manager.reader = scope
        self.module.frame = self.module.select_card = None
        return transport.open_reader('unused', '/dev/fixture', 'new', result,
                                     limits=apdu.Limits(seconds=1), module=self.module)

    def test_declared_320ms_reply_is_not_cut_off_at_250ms(self):
        record = types.SimpleNamespace(cleanup=None)
        with patch.object(transport.iso_dep, 'Card', return_value=types.SimpleNamespace(close=lambda: None)):
            with self.reader(record):
                self.assertEqual(self.module.command('SEND E000'), b'AABB\n')
                self.assertEqual(self.module.port.readline(), b'0010\n')
                self.assertEqual(self.module.port.readline(), b'PARITY OK\n')
        self.assertEqual(self.ignored, [])
        self.assertEqual(self.issued, ['SEND E000', 'FIELD=0'])
        self.assertTrue(self.closed)

    def test_short_deadline_drains_late_send_before_cleanup(self):
        self.parent.deadline = .200
        record = types.SimpleNamespace(cleanup=None)
        with patch.object(transport.iso_dep, 'Card', return_value=types.SimpleNamespace(close=lambda: None)):
            with self.assertRaises((TimeoutError, RuntimeError)), self.reader(record):
                self.module.command('SEND E000')
        self.assertEqual(self.ignored, [], 'cleanup command was sent while prior SEND remained pending')
        self.assertEqual(self.issued, ['SEND E000', 'FIELD=0'])
        self.assertEqual(record.cleanup, 'restored')
        self.assertLess(self.now, .5)

    def test_dripping_response_cannot_restart_deadline_per_byte(self):
        self.delay, self.drip, self.parent.deadline = .040, .040, .130
        record = types.SimpleNamespace(cleanup=None)
        with patch.object(transport.iso_dep, 'Card', return_value=types.SimpleNamespace(close=lambda: None)):
            with self.assertRaises((TimeoutError, RuntimeError)), self.reader(record):
                self.module.command('SEND E000')
        self.assertTrue(all(timeout <= max(0, .130 - started) + 1e-9
                            for started, timeout in self.reads if started < .130))

    def test_byte_arriving_at_deadline_is_retained_for_cleanup(self):
        self.delay = self.parent.deadline = .200
        record = types.SimpleNamespace(cleanup=None)
        with patch.object(transport.iso_dep, 'Card', return_value=types.SimpleNamespace(close=lambda: None)):
            with self.assertRaises((TimeoutError, RuntimeError)), self.reader(record):
                self.module.command('SEND E000')
        self.assertEqual(self.ignored, [])
        self.assertEqual(self.issued, ['SEND E000', 'FIELD=0'])
        self.assertEqual(record.cleanup, 'restored')

    def test_missing_late_reply_prevents_unverified_cleanup_write(self):
        self.delay, self.parent.deadline = 5., .200
        record = types.SimpleNamespace(cleanup=None)
        with patch.object(transport.iso_dep, 'Card', return_value=types.SimpleNamespace(close=lambda: None)):
            with self.assertRaises(TimeoutError), self.reader(record):
                self.module.command('SEND E000')
        self.assertEqual(self.issued, ['SEND E000'])
        self.assertEqual(self.ignored, [])
        self.assertEqual(record.cleanup, 'failed')
        self.assertLessEqual(self.now, 2.200)
        self.assertTrue(self.closed)


if __name__ == '__main__':
    unittest.main()
