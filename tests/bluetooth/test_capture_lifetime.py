"""Local HCI capture failures retain complete evidence and release resources."""
import io
import pathlib
import signal
import struct
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import capture, privileged
from lib.bluetooth.problems import Problem, StorageFailed

LIMITS = {'capture_seconds': 1, 'capture_bytes': 4096}
ENTRY = struct.pack('<IIII', 5, 0, 7, 7) + b'\x00\x00\x00\x02abc'


class Run:
    def __init__(self, folder):
        self.folder, self.value, self.unsaved = folder, {'events': []}, False
        self.limits, self.artifacts, self.closing = [], [], []

    def close_with(self, name, action):
        self.closing.append((name, action))

    def limit(self, reason):
        self.limits.append(reason)

    def artifact(self, path):
        self.artifacts.append(path)

    def say(self, _message):
        pass


class CaptureLifetime(unittest.TestCase):
    def process(self, data, status=0):
        return types.SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(data), wait=Mock(return_value=status))

    def record(self, run, process):
        recorder = capture.LocalRecorder(run, types.SimpleNamespace(name='hci0'), LIMITS,
                                         start=lambda *_: process)
        recorder.thread.join(1)
        self.assertFalse(recorder.running())
        return recorder

    def test_truncated_record_is_not_counted_as_complete(self):
        for suffix in (ENTRY[:9], ENTRY[:18]):
            with self.subTest(length=len(suffix)), tempfile.TemporaryDirectory() as folder:
                run = Run(folder)
                recorder = self.record(run, self.process(privileged.PCAP + ENTRY + suffix))
                recorder.stop()
                self.assertEqual(recorder.packets, 1)
                self.assertTrue(run.unsaved, 'truncated capture was reported as complete')
                self.assertIn('capture_incomplete', run.limits)
                self.assertEqual(pathlib.Path(recorder.path).read_bytes(), privileged.PCAP + ENTRY)
                self.assertTrue(recorder.file.closed)

    def test_helper_failure_marks_evidence_incomplete(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Run(folder)
            recorder = self.record(run, self.process(privileged.PCAP + ENTRY, status=1))
            recorder.stop()
            self.assertTrue(run.unsaved, 'failed capture helper was reported as complete')
            self.assertIn('capture_incomplete', run.limits)
            self.assertEqual(pathlib.Path(recorder.path).read_bytes(), privileged.PCAP + ENTRY)

    def test_disk_failure_releases_helper_blocked_on_full_pipe(self):
        script = ('import sys\n'
                  'out = sys.stdout.buffer\n'
                  'out.write(%r)\n'
                  'out.flush()\n'
                  'while True:\n'
                  '    out.write(%r * 4096)\n'
                  '    out.flush()\n') % (privileged.PCAP, ENTRY)
        process = subprocess.Popen([sys.executable, '-I', '-c', script], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        with tempfile.TemporaryDirectory() as folder:
            file, path = capture.store.stream(str(pathlib.Path(folder) / 'fixture.pcap'))
            stream = Mock(wraps=file)

            def write(data):
                if data != privileged.PCAP:
                    raise OSError(28, 'synthetic disk full')
                return file.write(data)

            stream.write.side_effect = write
            try:
                with patch.object(capture.store, 'stream', return_value=(stream, path)):
                    recorder = self.record(Run(folder), process)
                started = time.monotonic()
                recorder.stop()
                self.assertLess(time.monotonic() - started, 2)
                self.assertIsNotNone(process.poll(), 'blocked helper was left running')
                self.assertTrue(file.closed)
                self.assertTrue(recorder.run.unsaved)
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(2)
                process.stdin.close()
                process.stdout.close()
                file.close()

    def test_complete_capture_closes_all_handles_once(self):
        with tempfile.TemporaryDirectory() as folder:
            run, process = Run(folder), self.process(privileged.PCAP + ENTRY)
            recorder = self.record(run, process)
            recorder.stop()
            recorder.stop()
            self.assertFalse(run.unsaved)
            self.assertEqual(recorder.packets, 1)
            self.assertTrue(recorder.file.closed)
            self.assertTrue(process.stdin.closed and process.stdout.closed)
            self.assertEqual(len(run.artifacts), 1)

    def test_invalid_lengths_stop_before_reading_or_saving_the_body(self):
        cases = [(65536, 65536), (7, 6), (LIMITS['capture_bytes'], LIMITS['capture_bytes'])]
        for size, original in cases:
            with self.subTest(size=size, original=original), tempfile.TemporaryDirectory() as folder:
                run = Run(folder)
                header = struct.pack('<IIII', 5, 0, size, original)
                recorder = self.record(run, self.process(privileged.PCAP + header))
                recorder.stop()
                self.assertEqual(recorder.packets, 0)
                self.assertTrue(run.unsaved)
                self.assertEqual(pathlib.Path(recorder.path).read_bytes(), privileged.PCAP)

    def test_live_reader_prevents_finalization_and_stdout_close(self):
        recorder = capture.LocalRecorder.__new__(capture.LocalRecorder)
        recorder.process = types.SimpleNamespace(stdin=Mock(), stdout=Mock(), wait=Mock(return_value=0))
        recorder.thread = types.SimpleNamespace(is_alive=Mock(return_value=True), join=Mock())
        recorder.run, recorder.file = Run('/unused'), Mock()
        recorder.stopping, recorder.error = False, None
        recorder.packets = recorder.size = 0
        recorder.path = '/unused/fixture.pcap'
        with patch.object(capture.os, 'fsync'), self.assertRaises(Problem) as first:
            recorder.stop()
        recorder.process.stdout.close.assert_not_called()
        recorder.file.close.assert_not_called()
        self.assertEqual(recorder.run.artifacts, [])
        recorder.thread.is_alive.return_value = False
        with self.assertRaises(Problem) as retry:
            recorder.stop()
        self.assertIs(retry.exception, first.exception)
        recorder.thread.join.assert_called_once_with(10)
        recorder.process.stdout.close.assert_called_once_with()
        recorder.process.wait.assert_called_once_with(0)
        recorder.file.close.assert_called_once_with()
        self.assertEqual(recorder.run.artifacts, [])

    def test_interrupted_wait_does_not_make_cleanup_look_successful(self):
        with tempfile.TemporaryDirectory() as folder:
            run, process = Run(folder), self.process(privileged.PCAP + ENTRY)
            recorder = self.record(run, process)
            primary = KeyboardInterrupt()
            process.wait.side_effect = [primary, 0]
            try:
                with self.assertRaises(KeyboardInterrupt) as raised:
                    recorder.stop()
                self.assertIs(raised.exception, primary)
                with self.assertRaises(Problem):
                    run.closing[0][1]()
                self.assertTrue(recorder.file.closed and process.stdout.closed)
                self.assertEqual(process.wait.call_args.args, (0,))
                self.assertEqual(run.artifacts, [])
            finally:
                recorder.file.close()

    def test_stop_protects_cleanup_and_restores_signal_handlers(self):
        with tempfile.TemporaryDirectory() as folder:
            run, process = Run(folder), self.process(privileged.PCAP + ENTRY)
            recorder = self.record(run, process)
            signals = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)
            before = list(map(signal.getsignal, signals))
            seen = []
            def wait(_timeout):
                seen.extend(map(signal.getsignal, signals))
                return 0
            process.wait.side_effect = wait
            recorder.stop()
            self.assertEqual(seen, [signal.SIG_IGN] * len(signals))
            self.assertEqual(list(map(signal.getsignal, signals)), before)

    def test_failed_stop_remains_failed_when_run_cleanup_checks_again(self):
        with tempfile.TemporaryDirectory() as folder:
            run, process = Run(folder), self.process(privileged.PCAP + ENTRY)
            recorder = self.record(run, process)
            process.wait.side_effect = subprocess.TimeoutExpired('fixture', 10)
            try:
                for _ in range(2):
                    with self.assertRaises(Problem):
                        recorder.stop()
                    self.assertTrue(recorder.file.closed, 'stopped reader retained the output stream')
                self.assertEqual(run.artifacts, [])
            finally:
                recorder.file.close()

    def test_failed_initial_file_write_closes_stream_and_helper(self):
        process, file = self.process(privileged.PCAP), Mock()
        primary = OSError(28, 'synthetic disk full')
        file.write.side_effect = primary
        with patch.object(capture.store, 'stream', return_value=(file, '/fixture')):
            with self.assertRaises(StorageFailed):
                capture.LocalRecorder(Run('/unused'), types.SimpleNamespace(name='hci0'), LIMITS,
                                      start=lambda *_: process)
        file.close.assert_called_once_with()
        self.assertTrue(process.stdin.closed and process.stdout.closed)
        process.wait.assert_called_once()

    def test_failed_reader_thread_start_closes_stream_and_helper(self):
        process, file = self.process(privileged.PCAP), Mock()
        with patch.object(capture.store, 'stream', return_value=(file, '/fixture')), \
             patch.object(capture.threading.Thread, 'start', side_effect=RuntimeError('synthetic thread failure')):
            with self.assertRaisesRegex(RuntimeError, 'synthetic thread failure'):
                capture.LocalRecorder(Run('/unused'), types.SimpleNamespace(name='hci0'), LIMITS,
                                      start=lambda *_: process)
        file.close.assert_called_once_with()
        self.assertTrue(process.stdin.closed and process.stdout.closed)
        process.wait.assert_called_once()

    def test_startup_cleanup_failure_preserves_primary_error_and_marks_cleanup(self):
        for primary in (OSError(28, 'synthetic disk full'), KeyboardInterrupt()):
            with self.subTest(primary=type(primary).__name__):
                process, file = self.process(privileged.PCAP), Mock()
                process.wait.side_effect = subprocess.TimeoutExpired('fixture', 10)
                file.write.side_effect = primary
                expected = StorageFailed if isinstance(primary, OSError) else KeyboardInterrupt
                with patch.object(capture.store, 'stream', return_value=(file, '/fixture')):
                    with self.assertRaises(expected) as raised:
                        capture.LocalRecorder(Run('/unused'), types.SimpleNamespace(name='hci0'), LIMITS,
                                              start=lambda *_: process)
                self.assertEqual(raised.exception.bluetooth_cleanup_failure, 'local_capture')
                if isinstance(primary, KeyboardInterrupt):
                    self.assertIs(raised.exception, primary)
                else:
                    self.assertIs(raised.exception.__cause__, primary)
                file.close.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
