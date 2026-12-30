"""Private terminal input restores echo and cannot outlive its deadline."""
import contextlib
import io
import os
import pathlib
import pty
import sys
import tempfile
import termios
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import private_input


class Input(unittest.TestCase):
    def terminal(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        return master, slave, termios.tcgetattr(slave)

    def send_hidden(self, master, slave, content):
        def write():
            end = time.monotonic() + 1
            while time.monotonic() < end:
                if not termios.tcgetattr(slave)[3] & termios.ECHO:
                    os.write(master, content)
                    return
                time.sleep(.001)
        writer = threading.Thread(target=write)
        writer.start()
        self.addCleanup(writer.join, 2)

    def read(self, descriptor, seconds=.5):
        with os.fdopen(os.dup(descriptor), 'rb', buffering=0) as stream, contextlib.redirect_stderr(io.StringIO()):
            return private_input.line('Private: ', deadline=time.monotonic() + seconds, stream=stream)

    def test_secret_is_not_echoed_and_settings_are_restored(self):
        master, slave, before = self.terminal()
        self.send_hidden(master, slave, b'fixture-secret\n')
        self.assertEqual(self.read(slave), 'fixture-secret')
        self.assertEqual(termios.tcgetattr(slave), before)
        os.set_blocking(master, False)
        try:
            echoed = os.read(master, 2048)
        except BlockingIOError:
            echoed = b''
        self.assertNotIn(b'fixture-secret', echoed)

    def test_timeout_restores_terminal(self):
        _, slave, before = self.terminal()
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            self.read(slave, .03)
        self.assertLess(time.monotonic() - started, .5)
        self.assertEqual(termios.tcgetattr(slave), before)

    def test_timeout_discards_unfinished_secret_before_restoring_echo(self):
        master, slave, before = self.terminal()
        self.send_hidden(master, slave, b'unfinished-secret')
        with self.assertRaises(TimeoutError):
            self.read(slave, .05)
        self.assertEqual(termios.tcgetattr(slave), before)
        os.write(master, b'\n')
        self.assertEqual(os.read(slave, 1024), b'\n')

    def test_final_output_failure_preserves_primary_and_marks_cleanup(self):
        _, slave, before = self.terminal()
        primary = TimeoutError('synthetic input timeout')
        def output(*args, **kwargs):
            if not args:
                raise OSError('synthetic output failure')
        with patch.object(private_input.select, 'select', side_effect=primary), \
             patch('builtins.print', side_effect=output), \
             self.assertRaises(TimeoutError) as raised:
            self.read(slave)
        self.assertIs(raised.exception, primary)
        self.assertTrue(raised.exception.input_cleanup_failed)
        self.assertEqual(termios.tcgetattr(slave), before)

    def test_final_output_failure_after_success_is_explicit(self):
        master, slave, before = self.terminal()
        self.send_hidden(master, slave, b'fixture-secret\n')
        def output(*args, **kwargs):
            if not args:
                raise OSError('synthetic output failure')
        with patch('builtins.print', side_effect=output), self.assertRaises(private_input.Unavailable) as raised:
            self.read(slave)
        self.assertTrue(raised.exception.input_cleanup_failed)
        self.assertEqual(termios.tcgetattr(slave), before)

    def test_final_output_does_not_replace_terminal_restore_failure(self):
        master, slave, before = self.terminal()
        self.send_hidden(master, slave, b'fixture-secret\n')
        real_set = termios.tcsetattr
        calls = []
        def settings(fd, when, values):
            calls.append(values)
            if len(calls) > 1:
                raise termios.error('synthetic restore failure')
            return real_set(fd, when, values)
        def output(*args, **kwargs):
            if not args:
                raise OSError('synthetic output failure')
        try:
            with patch.object(termios, 'tcsetattr', side_effect=settings), \
                 patch('builtins.print', side_effect=output), self.assertRaises(private_input.Unavailable) as raised:
                self.read(slave)
            self.assertIn('settings', str(raised.exception))
            self.assertTrue(raised.exception.input_cleanup_failed)
        finally:
            real_set(slave, termios.TCSANOW, before)

    def test_empty_line_cancels_without_echo(self):
        master, slave, before = self.terminal()
        self.send_hidden(master, slave, b'\n')
        self.assertEqual(self.read(slave), '')
        self.assertEqual(termios.tcgetattr(slave), before)

    def test_oversize_and_invalid_utf8_restore_terminal(self):
        for content, error in ((b'x' * 1100 + b'\n', ValueError), (b'\xff\n', UnicodeError)):
            master, slave, before = self.terminal()
            self.send_hidden(master, slave, content)
            with self.assertRaises(error):
                self.read(slave)
            self.assertEqual(termios.tcgetattr(slave), before)

    def test_nonterminal_and_expired_deadline_do_not_consume_input(self):
        with tempfile.TemporaryFile() as stream:
            stream.write(b'fixture-secret\n'); stream.seek(0)
            with self.assertRaises(private_input.Unavailable):
                private_input.line('', deadline=time.monotonic() + 1, stream=stream)
            self.assertEqual(stream.tell(), 0)
        master, slave, before = self.terminal()
        with os.fdopen(os.dup(slave), 'rb', buffering=0) as stream:
            with self.assertRaises(TimeoutError):
                private_input.line('', deadline=time.monotonic() - 1, stream=stream)
        self.assertEqual(termios.tcgetattr(slave), before)


if __name__ == '__main__':
    unittest.main()
