"""Private bounded APDU command dispatch, using the real shared PC/SC fixture."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import pty
import sys
import tempfile
import termios
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('nfc_backend_fixture', pathlib.Path(__file__).with_name('test_type4_backends.py'))
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)
nfc = fixtures.nfc
from lib.cards import apdu, apdu_commands, reader as card_reader


class Commands(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.Backends('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def run_cli(self, text='00A4040007D2760000850101\n', extra=()):
        output = io.StringIO()
        with tempfile.TemporaryFile() as source:
            source.write(text.encode()); source.seek(0)
            with patch.object(sys, 'stdin', source), contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                code = nfc.entry(['apdu', '--backend', 'pcsc', '--reader', 'exact fixture reader',
                                  '--allow-state-change', '--json', *extra])
        return code, output.getvalue()

    def test_exact_is_default_and_summary_contains_no_bytes(self):
        with patch.object(self.fixture.tag, 'process', return_value=(b'private response', 0x6101)):
            code, output = self.run_cli()
        self.assertEqual(code, 0, output)
        value = json.loads(output)
        self.assertEqual(value['mode'], 'exact')
        self.assertEqual(value['responses'][0]['status'], '6101')
        self.assertEqual(len([event for event in self.fixture.events if event[0] == 'apdu']), 1)
        self.assertNotIn('private', output)
        self.assertNotIn('D276', output.upper())
        self.assertFalse(list(self.fixture.root.glob('*-apdu-*')))
        self.assertFalse(self.fixture.awake)

    def test_logical_uses_shared_continuations(self):
        with patch.object(self.fixture.tag, 'process', side_effect=[(b'A', 0x6101), (b'B', 0x9000)]):
            code, output = self.run_cli(extra=['--logical'])
        value = json.loads(output)
        self.assertEqual(code, 0, output)
        self.assertEqual(value['responses'][0]['bytes'], 2)
        self.assertEqual(value['responses'][0]['status'], '9000')
        calls = [event[1] for event in self.fixture.events if event[0] == 'apdu']
        self.assertEqual(calls[-1], bytes.fromhex('00C0000001'))

    def test_private_full_journal_requires_optin_and_is_one_stdout_result(self):
        code, output = self.run_cli(extra=['--full'])
        self.assertEqual(code, 0, output)
        self.assertEqual(len(output.splitlines()), 1)
        files = list(self.fixture.root.glob('*-apdu-*.jsonl'))
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
        self.assertIn('D2760000850101', files[0].read_text())

    def test_all_commands_validate_before_any_reader(self):
        code, output = self.run_cli('00A4040007D2760000850101\nprivate-invalid-input\n')
        self.assertEqual(code, 2, output)
        self.assertNotIn('private', output)
        self.assertEqual(self.fixture.events, [])
        self.assertFalse(self.fixture.awake)

    def test_missing_consent_and_cli_command_are_rejected_privately(self):
        for arguments in (['--backend', 'pcsc', '--reader', 'exact fixture reader'],
                          ['--backend', 'pcsc', '--reader', 'exact fixture reader', '--allow-state-change', '--command', 'private-key']):
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                code = nfc.entry(['apdu', *arguments, '--json'])
            self.assertEqual(code, 2)
            self.assertNotIn('private-key', output.getvalue())
        self.assertEqual(self.fixture.events, [])

    def test_refusal_stops_batch_and_records_actual_response_only(self):
        with patch.object(self.fixture.tag, 'process', return_value=(b'', 0x6982)):
            code, output = self.run_cli('00A4040007D2760000850101\n00B0000001\n')
        value = json.loads(output)
        self.assertEqual(code, 1)
        self.assertEqual(value['reason'], 'application_refused')
        self.assertEqual(value['requested'], 2)
        self.assertEqual(len(value['responses']), 1)

    def test_cleanup_failure_keeps_exchange_outcome_and_single_result(self):
        self.fixture.fail_close = True
        code, output = self.run_cli()
        value = json.loads(output)
        self.assertEqual(code, 1)
        self.assertEqual(value['exchange_status'], 'completed')
        self.assertEqual(value['cleanup'], 'failed')
        self.assertEqual(value['reason'], 'cleanup_failed')

    def test_exchange_count_bounds_logical_loop(self):
        with patch.object(self.fixture.tag, 'process', return_value=(b'', 0x6101)):
            code, output = self.run_cli(extra=['--logical', '--max-exchanges', '2'])
        self.assertEqual(code, 1, output)
        self.assertEqual(json.loads(output)['reason'], 'transport_timeout')
        self.assertEqual(len([event for event in self.fixture.events if event[0] == 'apdu']), 2)

    def test_removed_pcsc_card_is_transport_failure(self):
        with patch.object(self.fixture.tag, 'process', side_effect=fixtures.Removed('private card detail')):
            code, output = self.run_cli()
        self.assertEqual(code, 1, output)
        self.assertEqual(json.loads(output)['reason'], 'transport_failed')
        self.assertNotIn('private', output)
        self.assertFalse(self.fixture.awake)

    def test_chameleon_exact_uses_shared_owned_reserved_slot(self):
        module, manager, card = self.fixture.chameleon()
        with tempfile.TemporaryFile() as source:
            source.write(b'00A4040007D2760000850101\n'); source.seek(0)
            output = io.StringIO()
            with patch.object(sys, 'stdin', source), patch.object(card_reader.chameleon_transport, 'load', return_value=module), \
                 patch.object(card_reader.chameleon_transport.iso_dep, 'Card', card), \
                 contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                code = nfc.entry(['apdu', '--backend', 'chameleon', '--port', '/dev/fixture', '--allow-state-change'])
        self.assertEqual(code, 0, output.getvalue())
        self.assertEqual(self.fixture.slot, 2)
        self.assertEqual(self.fixture.configs, {1: 'HF_READER', 2: 'USER_CARD'})
        self.assertEqual(manager.depth, 0)

    def test_chameleon_serial_cleanup_failure_is_reported_once(self):
        module, _, card = self.fixture.chameleon()
        self.fixture.fail_serial_close = True
        output = io.StringIO()
        with tempfile.TemporaryFile() as source:
            source.write(b'00A4040007D2760000850101\n'); source.seek(0)
            with patch.object(sys, 'stdin', source), patch.object(card_reader.chameleon_transport, 'load', return_value=module), \
                 patch.object(card_reader.chameleon_transport.iso_dep, 'Card', card), \
                 contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                code = nfc.entry(['apdu', '--backend', 'chameleon', '--port', '/dev/fixture', '--allow-state-change'])
        self.assertEqual(code, 1)
        value = json.loads(output.getvalue())
        self.assertEqual(value['reason'], 'cleanup_failed')
        self.assertEqual(value['cleanup'], 'failed')
        self.assertEqual(value['exchange_status'], 'completed')
        self.assertEqual(fixtures.session.summaries(str(self.fixture.root))[0]['cleanup'], 'failed')

    def test_nfcd_exact_and_logical_restore_original_power(self):
        for logical, full in ((False, False), (True, False), (False, True)):
            with self.subTest(logical=logical, full=full):
                power, replies, methods = [False], [b'A\x61\x01', b'B\x90\x00'], []
                native = nfc.nfc_lifecycle.Lease
                def lease(read, write, identity, root):
                    return native(read, write, identity, root, str(self.fixture.root / 'nfcd.lock'))
                def switched(value=None):
                    if value is not None: power[0] = value
                    return power[0]
                def request(path, interface, method, *args):
                    methods.append(method)
                    if method == 'Transmit':
                        reply = replies.pop(0)
                        return reply[:-2], reply[-2], reply[-1]
                    return (7,)
                with tempfile.TemporaryFile() as source:
                    source.write(b'00A4040007D2760000850101\n'); source.seek(0)
                    output = io.StringIO()
                    with patch.object(sys, 'stdin', source), patch.object(nfc.nfcd_transport, 'identity', return_value='fixture'), \
                         patch.object(nfc.nfcd_transport, 'power', side_effect=switched), patch.object(nfc.nfcd_transport, 'call', side_effect=request), \
                         patch.object(nfc, 'here', return_value=(True, ['tag'])), \
                         patch.object(nfc.nfc_lifecycle, 'Lease', side_effect=lease), \
                         patch.object(nfc, 'GLib', fixtures.types.SimpleNamespace(Variant=lambda signature, value: value)), \
                         patch.object(nfc.nfcd_transport, 'GLib', fixtures.types.SimpleNamespace(Variant=lambda signature, value: value)), \
                         contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                        code = nfc.entry(['apdu', '--backend', 'nfcd', '--allow-state-change',
                                          *(['--logical'] if logical else []), *(['--full'] if full else [])])
                self.assertEqual(code, 0, output.getvalue())
                self.assertEqual(methods.count('Transmit'), 2 if logical else 1)
                self.assertFalse(power[0])
                self.assertEqual(methods[-1], 'ReleaseMode')
                self.assertEqual(len(output.getvalue().splitlines()), 1)
                if full:
                    saved = list(self.fixture.root.glob('*-apdu-*.result.json'))
                    self.assertEqual(len(saved), 1)
                    value = json.loads(saved[0].read_text())
                    apdu.check(value)
                    detail = fixtures.session.details(str(self.fixture.root), value['session_id'])[0]
                    self.assertEqual(len(detail['artifacts']), 2)

    def test_primary_error_survives_serial_close_and_session_records_failed_cleanup(self):
        module, _, card = self.fixture.chameleon()
        self.fixture.fail_serial_close = True
        options = apdu_commands.options(['--backend', 'chameleon', '--port', '/dev/fixture', '--allow-state-change'])
        prepared = {'module': module, 'path': 'unused'}
        with patch.object(card_reader.chameleon_transport.iso_dep, 'Card', card), \
             patch.object(apdu_commands, 'exchange', side_effect=ValueError('private primary')):
            with self.assertRaises(ValueError) as found:
                apdu_commands.external(options, [bytes.fromhex('00A40000')], prepared,
                                  str(self.fixture.root), nfc.Gio, nfc.GLib)
        self.assertEqual(str(found.exception), 'private primary')
        self.assertEqual(found.exception.reader_cleanup, 'failed')
        self.assertEqual(fixtures.session.summaries(str(self.fixture.root))[0]['cleanup'], 'failed')

    def test_expired_screen_acquisition_never_changes_nfcd_power(self):
        now, writes = [0], []
        class Screen:
            def __enter__(self): now[0] = 31; return self
            def __exit__(self, *args): return False
            def close(self): pass
        def power(value=None):
            if value is not None: writes.append(value)
            return False
        with tempfile.TemporaryFile() as source:
            source.write(b'00A40000\n'); source.seek(0)
            output = io.StringIO()
            with patch.object(sys, 'stdin', source), patch.object(apdu_commands.time, 'monotonic', side_effect=lambda: now[0]), \
                 patch.object(nfc.nfcd_transport, 'identity', return_value='fixture'), patch.object(nfc.nfcd_transport, 'power', side_effect=power), \
                 patch.object(card_reader.nfc_lifecycle, 'ScreenInhibitor', return_value=Screen()), \
                 patch.object(nfc.nfcd_transport, 'call', side_effect=AssertionError('expired invocation sent a request')), \
                 contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                code = nfc.entry(['apdu', '--backend', 'nfcd', '--allow-state-change'])
        self.assertEqual(code, 1, output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['reason'], 'transport_timeout')
        self.assertEqual(writes, [])
        self.assertIsNone(apdu.CURRENT_BUDGET.get())

    def test_nfcd_raw_journal_failure_prevents_power_or_reader_changes(self):
        with tempfile.TemporaryFile() as source:
            source.write(b'00A40000\n'); source.seek(0)
            output = io.StringIO()
            with patch.object(sys, 'stdin', source), patch.object(nfc.nfcd_transport, 'identity', return_value='fixture'), \
                 patch.object(apdu.Run, 'start', side_effect=OSError('private journal failure')), \
                 patch.object(nfc.nfcd_transport, 'power', side_effect=AssertionError('RF before journal')), \
                 patch.object(nfc.nfcd_transport, 'call', side_effect=AssertionError('request before journal')), \
                 contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                code = nfc.entry(['apdu', '--backend', 'nfcd', '--allow-state-change', '--full'])
        self.assertEqual(code, 1, output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['reason'], 'local_io_failed')

    def test_expired_reader_call_never_sends_command_and_cleanup_has_fresh_budget(self):
        now = [0]
        self.fixture.connect_hook = lambda: now.__setitem__(0, 31)
        with patch.object(apdu_commands.time, 'monotonic', side_effect=lambda: now[0]):
            code, output = self.run_cli()
        self.assertEqual(code, 1, output)
        self.assertEqual(json.loads(output)['reason'], 'transport_timeout')
        self.assertFalse(any(event[0] == 'apdu' for event in self.fixture.events))
        self.assertIn(('disconnect',), self.fixture.events)
        self.assertFalse(self.fixture.awake)

    def test_no_raw_journal_can_open_reader_after_storage_failure(self):
        with patch.object(apdu.Run, 'start', side_effect=OSError('private full disk')):
            code, output = self.run_cli(extra=['--full'])
        self.assertEqual(code, 1, output)
        self.assertEqual(self.fixture.events, [])

    def test_private_file_and_batch_bounds(self):
        options = apdu_commands.options(['--backend', 'nfcd', '--allow-state-change'])
        with tempfile.TemporaryFile() as source:
            source.write(b'00A40000\n'); source.seek(0)
            os.fchmod(source.fileno(), 0o644)
            with self.assertRaises(ValueError):
                apdu_commands.commands(options, source)
        self.assertEqual(self.run_cli('00A40000\n' * 65)[0], 2)
        self.assertEqual(self.run_cli('00A4000000000201\n')[0], 2)

    def test_empty_or_stalled_stdin_never_activates_reader(self):
        self.assertEqual(self.run_cli('')[0], 2)
        with patch.object(apdu_commands.select, 'select', return_value=([], [], [])):
            code, output = self.run_cli()
        self.assertEqual(code, 1, output)
        self.assertEqual(self.fixture.events, [])

    def test_hidden_tty_is_restored_and_never_falls_back_to_echo(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master); self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        options = apdu_commands.options(['--backend', 'nfcd', '--allow-state-change'])
        source = os.fdopen(os.dup(slave), 'rb', buffering=0)
        self.addCleanup(source.close)
        select_real = apdu_commands.select.select
        def ready(read, write, error, timeout):
            self.assertFalse(termios.tcgetattr(slave)[3] & termios.ECHO)
            os.write(master, b'00A40000\n\n')
            return select_real(read, write, error, timeout)
        with patch.object(apdu_commands.select, 'select', side_effect=ready), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(apdu_commands.commands(options, source), [bytes.fromhex('00A40000')])
        self.assertEqual(termios.tcgetattr(slave), original)
        with patch.object(apdu_commands.termios, 'tcgetattr', side_effect=termios.error('hidden unavailable')):
            with self.assertRaises(card_reader.Unavailable):
                apdu_commands.commands(options, source)

    def test_terminal_timeout_discards_partial_private_command(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master); self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        options = apdu_commands.options(['--backend', 'nfcd', '--allow-state-change'])
        with os.fdopen(os.dup(slave), 'rb', buffering=0) as source:
            def expired(*unused):
                os.write(master, b'00A4')
                return [], [], []
            with patch.object(apdu_commands.select, 'select', side_effect=expired), \
                 contextlib.redirect_stderr(io.StringIO()), self.assertRaises(TimeoutError):
                apdu_commands.commands(options, source)
        self.assertEqual(termios.tcgetattr(slave), original)
        os.write(master, b'\n')
        self.assertEqual(os.read(slave, 1024), b'\n', 'private input leaked into the next terminal read')

    def test_terminal_prompt_failure_still_restores_echo(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master); self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        options = apdu_commands.options(['--backend', 'nfcd', '--allow-state-change'])
        primary = OSError('synthetic prompt failure')
        try:
            with os.fdopen(os.dup(slave), 'rb', buffering=0) as source, \
                 patch('builtins.print', side_effect=primary), self.assertRaises(OSError) as raised:
                apdu_commands.commands(options, source)
            self.assertIs(raised.exception, primary)
            self.assertEqual(termios.tcgetattr(slave), original)
        finally:
            termios.tcsetattr(slave, termios.TCSANOW, original)

    def test_terminal_diagnostic_failure_does_not_replace_primary(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master); self.addCleanup(os.close, slave)
        original, real_set = termios.tcgetattr(slave), termios.tcsetattr
        options = apdu_commands.options(['--backend', 'nfcd', '--allow-state-change'])
        primary, calls = TimeoutError('synthetic timeout'), []
        def settings(fd, when, values):
            calls.append(values)
            if len(calls) > 1:
                raise termios.error('synthetic restore failure')
            return real_set(fd, when, values)
        def output(message, **kwargs):
            if 'cleanup' in message:
                raise OSError('synthetic output failure')
        try:
            with os.fdopen(os.dup(slave), 'rb', buffering=0) as source, \
                 patch.object(apdu_commands.select, 'select', side_effect=primary), \
                 patch.object(termios, 'tcsetattr', side_effect=settings), \
                 patch('builtins.print', side_effect=output), self.assertRaises(TimeoutError) as raised:
                apdu_commands.commands(options, source)
            self.assertIs(raised.exception, primary)
            self.assertEqual(primary.reader_cleanup, 'failed')
            self.assertTrue(primary.input_cleanup_failed)
        finally:
            real_set(slave, termios.TCSANOW, original)

    def test_terminal_flush_failure_still_restores_echo_and_marks_cleanup(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master); self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        options = apdu_commands.options(['--backend', 'nfcd', '--allow-state-change'])
        primary = TimeoutError('synthetic timeout')
        with os.fdopen(os.dup(slave), 'rb', buffering=0) as source, \
             patch.object(apdu_commands.select, 'select', side_effect=primary), \
             patch.object(termios, 'tcflush', side_effect=termios.error('synthetic flush failure')), \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaises(TimeoutError) as raised:
            apdu_commands.commands(options, source)
        self.assertIs(raised.exception, primary)
        self.assertEqual(primary.reader_cleanup, 'failed')
        self.assertTrue(primary.input_cleanup_failed)
        self.assertEqual(termios.tcgetattr(slave), original)

    def test_terminal_restore_failure_preserves_invalid_input_and_reports_cleanup(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master); self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        source = os.fdopen(os.dup(slave), 'rb', buffering=0)
        self.addCleanup(source.close)
        real_select, real_set = apdu_commands.select.select, termios.tcsetattr
        calls = []
        def ready(read, write, error, timeout):
            os.write(master, b'invalid-private-input\n\n')
            return real_select(read, write, error, timeout)
        def settings(fd, when, values):
            calls.append(values)
            if len(calls) > 1:
                raise termios.error('synthetic restore failure')
            return real_set(fd, when, values)
        output = io.StringIO()
        try:
            with patch.object(sys, 'stdin', source), patch.object(apdu_commands.select, 'select', side_effect=ready), \
                 patch.object(termios, 'tcsetattr', side_effect=settings), \
                 contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                code = nfc.entry(['apdu', '--backend', 'nfcd', '--allow-state-change'])
        finally:
            real_set(slave, termios.TCSANOW, original)
        self.assertEqual(code, 2, output.getvalue())
        value = json.loads(output.getvalue())
        self.assertEqual(value['reason'], 'invalid_input')
        self.assertEqual(value['cleanup'], 'failed')
        self.assertNotIn('private', output.getvalue())
        self.assertEqual(self.fixture.events, [])


class Usage(unittest.TestCase):
    """The command moved from the old nfc tool to Cards; its help and errors must say so."""
    def test_help_and_errors_name_the_cards_command(self):
        from lib.cards import read as card_read
        for build in (lambda: apdu_commands.options(['--help']), lambda: card_read.options(['--help'], 'read')):
            out = io.StringIO()
            with self.assertRaises(SystemExit), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                build()
            self.assertIn('dkit cards', out.getvalue())
            self.assertNotIn('dkit nfc', out.getvalue())
        for build, hint in ((lambda: apdu_commands.options(['--bogus']), 'dkit cards apdu --help'),
                            (lambda: card_read.options(['--bogus'], 'read'), 'dkit cards read --help')):
            with self.assertRaises(ValueError) as caught:
                build()
            self.assertIn(hint, str(caught.exception))


if __name__ == '__main__':
    unittest.main()
