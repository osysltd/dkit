"""Supplied-credential Plus reader adapter; every card/client is synthetic."""
import json
import contextlib
import importlib.util
import io
import os
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import plus, capture

KEY = '00112233445566778899aabbccddeeff'


def rows(blocks):
    return '\n'.join('[+] %3d | %s | synthetic' % (n, ' '.join('%02X' % n for _ in range(16))) for n in blocks)


class Fake:
    def __init__(self, fail=None):
        self.fail, self.calls, self.dropped = fail, [], False

    def version(self, timeout=5):
        return plus.REVISION

    def command(self, block, count, credential, timeout):
        self.calls.append((block, count))
        if self.fail and block == self.fail[0]:
            return self.fail[1], self.fail[2]
        return 0, rows(range(block, block + count))

    def drop(self):
        self.dropped = True


class Reader(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name)
        self.path = self.root / 'keys.json'
        self.path.write_text(json.dumps({'format': 'dkit-plus-keys', 'version': 1,
                                         'sectors': {'0': {'type': 'A', 'key': KEY}, '1': {'type': 'B', 'key': KEY}}}))
        self.path.chmod(0o600)

    def tearDown(self):
        self.temp.cleanup()

    def keys(self):
        return plus.load_credentials(self.path, '2k')

    def test_family_requires_product_evidence_not_iso_dep(self):
        self.assertEqual(plus.version_family(bytes.fromhex('04020011001805')), 'mifare_plus')
        self.assertEqual(plus.version_family(bytes.fromhex('04010112001805')), 'desfire')
        self.assertIsNone(plus.version_family(b'\x04\x02'))
        self.assertIsNone(plus.version_family(bytes.fromhex('04030011001805')))

    def test_phone_dispatch_does_not_send_plus_to_desfire_key_menu(self):
        path = pathlib.Path(__file__).resolve().parents[2] / 'tools/apps/cards/cards.py'
        spec = importlib.util.spec_from_file_location('nfc_plus_test', path)
        nfc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(nfc)
        for data, expected in ((bytes.fromhex('04020011001805'), False),
                               (bytes.fromhex('04010112001805'), True), (b'', False)):
            talk = mock.Mock()
            with mock.patch.object(nfc, 'here', return_value=(True, ['tag'])), \
                 mock.patch.object(nfc, 'record', return_value=contextlib.nullcontext(mock.Mock())), \
                 mock.patch.object(nfc.apdu, 'Run', return_value=contextlib.nullcontext()), \
                 mock.patch.object(nfc, 'describe', return_value=[]), \
                 mock.patch.object(nfc, 'desfire_command', return_value=(data, 0xAF)), \
                 mock.patch.object(nfc, 'talk', talk), contextlib.redirect_stdout(io.StringIO()):
                nfc.main()
            self.assertEqual(talk.call_args.args[2], expected)

    def test_explicit_credentials_and_bounded_blocks(self):
        backend = Fake()
        record = plus.read(backend, '2k', [0, 1, 2, 3, 4], self.keys())
        self.assertEqual(record['read'], ['block.%04d' % n for n in range(5)])
        self.assertEqual(record['backend']['version'], 'ddb90fe0ec55')
        self.assertEqual(backend.calls, [(0, 3), (3, 1), (4, 1)])
        self.assertTrue(backend.dropped)
        capture.check(record)
        self.assertNotIn(KEY, json.dumps(record))

    def test_missing_credential_refuses_before_hardware(self):
        backend = Fake()
        with self.assertRaises(ValueError):
            plus.read(backend, '2k', [8], self.keys())
        self.assertFalse(backend.calls)

    def test_read_budget_includes_client_version(self):
        client = Fake()
        client.version = mock.Mock(return_value=plus.REVISION)
        client.command = mock.Mock(return_value=(0, rows([0])))
        with mock.patch.object(plus.time, 'monotonic', side_effect=[100, 100, 101]):
            record = plus.read(client, '2k', [0], self.keys(), 2)
        client.version.assert_called_once_with(2)
        self.assertEqual(client.command.call_args.args[-1], 1)
        self.assertEqual(record['read'], ['block.0000'])

    def test_read_expired_before_version_never_starts_client(self):
        client = Fake()
        client.version = mock.Mock(return_value=plus.REVISION)
        with mock.patch.object(plus.time, 'monotonic', side_effect=[100, 111, 111]), \
             self.assertRaisesRegex(plus.BackendError, 'backend_timeout'):
            plus.read(client, '2k', [0], self.keys(), 10)
        client.version.assert_not_called()
        self.assertFalse(client.calls)
        self.assertFalse(client.dropped)

    def test_read_version_exhausting_budget_preserves_unread_scope_without_rf(self):
        client = Fake()
        with mock.patch.object(plus.time, 'monotonic', side_effect=[100, 100, 111]):
            record = plus.read(client, '2k', [0], self.keys(), 10)
        self.assertFalse(client.calls)
        self.assertFalse(client.dropped)
        self.assertEqual(record['read'], [])
        self.assertEqual(record['requested'], ['block.0000'])
        self.assertEqual(record['objects'][0]['reason'], 'read_time_limit')

    def test_wrong_key_not_retried_in_sector(self):
        backend = Fake((0, 0, 'Authentication error: -1'))
        record = plus.read(backend, '2k', [0, 1, 2, 3, 4], self.keys())
        self.assertEqual(backend.calls, [(0, 3), (4, 1)])
        self.assertEqual(record['read'], ['block.0004'])
        self.assertEqual(record['objects'][3]['reason'], 'authentication_refused')

    def test_mac_failure_never_publishes_chunk(self):
        backend = Fake((0, 0, rows([0, 1]) + '\nWARNING: mac not equal...'))
        record = plus.read(backend, '2k', [0, 1, 4], self.keys())
        self.assertEqual(record['read'], ['block.0004'])
        self.assertEqual(record['objects'][0]['reason'], 'integrity_rejected')

    def test_ambiguous_or_incomplete_rows_refused(self):
        for value in (rows([0]), rows([0, 0]), rows([0, 1, 2]), '0 | AA | broken'):
            with self.subTest(value=value):
                self.assertIsNotNone(plus.parse_reply(0, value, [0, 1])[1])

    def test_success_without_rows_is_not_read(self):
        self.assertEqual(plus.parse_reply(0, 'done', [0])[0], {})

    def test_card_ascii_is_not_a_backend_diagnostic(self):
        value = rows([0]).replace('synthetic', 'failed error')
        data, reason = plus.parse_reply(0, value, [0])
        self.assertIsNone(reason)
        self.assertEqual(data[0], bytes(16))

    def test_private_normal_file_required_for_credentials(self):
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.keys()
        self.path.chmod(0o600)
        link = self.root / 'link'
        link.symlink_to(self.path)
        with self.assertRaises((ValueError, OSError)):
            plus.load_credentials(link, '2k')

    def test_keys_are_not_in_repr(self):
        self.assertNotIn(KEY, repr(self.keys()))

    def test_exact_current_twelve_character_client_stamp_is_accepted(self):
        client = plus.Client('/inert-client', '/dev/null')
        client.invoke = mock.Mock(return_value=(0, 'Iceman/dkit/ddb90fe0ec55+ee38bf64285f-unclean\n'))
        self.assertEqual(client.version(), 'ddb90fe0ec55')
        client.invoke.assert_called_once_with(['--version'], b'', 5)

    def test_other_client_revision_or_truncated_alias_is_rejected(self):
        client = plus.Client('/inert-client', '/dev/null')
        for code, stamp in ((0, 'Iceman/dkit/ddb90fe+old'),
                            (0, 'Iceman/dkit/000000000000+other'),
                            (0, 'Iceman/dkit/ddb90fe0ec550+extra'),
                            (1, 'Iceman/dkit/ddb90fe0ec55+ee38bf64285f-unclean')):
            with self.subTest(code=code, stamp=stamp):
                client.invoke = mock.Mock(return_value=(code, stamp))
                with self.assertRaisesRegex(plus.BackendError, 'unsupported_client_revision'):
                    client.version()

    def test_geometry_and_ranges(self):
        self.assertEqual(plus.blocks('0-2,4,127', '2k'), [0, 1, 2, 4, 127])
        self.assertEqual(plus.sector(127), 31)
        self.assertEqual(plus.sector(128), 32)
        self.assertEqual(plus.sector(255), 39)
        for value in ('-1', '128', '3-1', '0,0', 'a', ''):
            with self.subTest(value=value), self.assertRaises(ValueError):
                plus.blocks(value, '2k')

    def test_layout_and_sl_are_declared_separately(self):
        record = plus.read(Fake(), '2k', [0], self.keys())
        self.assertEqual(record['application']['parameters']['layout_origin'], 'user_declared')
        self.assertEqual(record['radio']['observations']['card_security_level'], None)
        self.assertEqual(record['radio']['observations']['verified_sl3_sectors'], [0])

    def test_client_uses_stdin_incognito_no_logs_or_keys_in_argv(self):
        executable = self.root / 'fake-client'
        executable.write_text('#!/usr/bin/env python3\nimport sys\n'
                              'assert "--incognito" in sys.argv\n'
                              'assert not any("' + KEY + '" in a for a in sys.argv)\n'
                              'text=sys.stdin.read()\n'
                              'assert "--key ' + KEY + '" in text\n'
                              'assert "hf 14a reader --drop" in text\n'
                              'assert text.endswith("exit\\n")\n'
                              'print(text)\nprint("[+] 0 | ' + '00 ' * 16 + '| synthetic")\n')
        executable.chmod(0o700)
        before = set(self.root.iterdir())
        client = plus.Client(str(executable), '/dev/null')
        code, output = client.command(0, 1, self.keys()[0], 5)
        data, why = plus.parse_reply(code, output, [0])
        self.assertIsNone(why)
        self.assertEqual(data[0], bytes(16))
        self.assertEqual(before, set(self.root.iterdir()))

    def test_timeout_and_output_limit_are_bounded(self):
        for body, reason in (('import time; time.sleep(2)', 'backend_timeout'),
                             ('print("x" * 200000)', 'backend_output_limit')):
            path = self.root / 'bounded-client'
            path.write_text('#!/usr/bin/env python3\n' + body + '\n')
            path.chmod(0o700)
            with self.subTest(reason=reason), self.assertRaisesRegex(plus.BackendError, reason):
                plus.Client(str(path), '/dev/null').command(0, 1, self.keys()[0], .1)

    def stuck_process(self, primary):
        process = mock.Mock(pid=12345)
        process.stdin, process.stdout = io.BytesIO(), io.BytesIO()
        process.poll.return_value = None
        def wait(timeout=None):
            self.assertIsNotNone(timeout, 'final process reap must have a finite timeout')
            raise plus.subprocess.TimeoutExpired('inert-client', timeout)
        process.wait.side_effect = wait
        selector = mock.Mock()
        selector.get_map.return_value = {1: object()}
        selector.select.side_effect = primary
        return process, selector

    def test_unreapable_child_keeps_primary_and_blocks_another_invocation(self):
        for primary in (plus.BackendError('backend_timeout'), KeyboardInterrupt()):
            with self.subTest(primary=type(primary).__name__):
                process, selector = self.stuck_process(primary)
                client = plus.Client('/inert-client', '/dev/null')
                with mock.patch.object(plus.subprocess, 'Popen', return_value=process) as popen, \
                     mock.patch.object(plus.selectors, 'DefaultSelector', return_value=selector), \
                     mock.patch.object(plus.os, 'killpg'):
                    with self.assertRaises(type(primary)) as raised:
                        client.invoke([], b'', .1)
                    self.assertIs(raised.exception, primary)
                    self.assertTrue(raised.exception.cleanup_failed)
                    self.assertTrue(client.cleanup_failed)
                    self.assertEqual([call.kwargs['timeout'] for call in process.wait.call_args_list], [1, 1])
                    with self.assertRaisesRegex(plus.BackendError, 'cleanup_failed'):
                        client.drop()
                    self.assertEqual(popen.call_count, 1)

    def test_unreapable_child_preserves_prior_verified_capture(self):
        path = pathlib.Path(__file__).resolve().parents[2] / 'tools/apps/cards/proxmark.py'
        spec = importlib.util.spec_from_file_location('plus_unreapable_cli_test', path)
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        process, selector = self.stuck_process(plus.BackendError('backend_timeout'))
        client = plus.Client('/inert-client', '/dev/null')
        original = client.command
        def command(block, count, credential, timeout):
            return (0, rows([0])) if block == 0 else original(block, count, credential, timeout)
        out = self.root / 'unreapable'
        with mock.patch.object(client, 'version', return_value=plus.REVISION), \
             mock.patch.object(client, 'command', side_effect=command), \
             mock.patch.object(plus.subprocess, 'Popen', return_value=process) as popen, \
             mock.patch.object(plus.selectors, 'DefaultSelector', return_value=selector), \
             mock.patch.object(plus.os, 'killpg'), mock.patch.object(plus, 'Client', return_value=client), \
             mock.patch.dict(os.environ, {'OUT': str(out)}), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(['--port', '/dev/null', '--layout', '2k', '--blocks', '0,4', '--credentials', str(self.path)])
        self.assertEqual(code, 1)
        manifest = json.loads(next(out.glob('sessions/*/manifest.json')).read_text())
        self.assertEqual((manifest['execution'], manifest['cleanup']), ('failed', 'failed'))
        record = capture.load(next(out.glob('captures/*/capture.json')))
        self.assertEqual(record['read'], ['block.0000'])
        self.assertEqual(record['objects'][1]['reason'], 'backend_timeout')
        self.assertEqual(record['coverage'], 'partial')
        self.assertEqual(record['errors'], [{'scope': 'cleanup', 'reason': 'cleanup_failed'}])
        self.assertEqual(popen.call_count, 1)

    def test_sigkill_reap_is_bounded_and_can_confirm_cleanup(self):
        primary = plus.BackendError('backend_timeout')
        process, selector = self.stuck_process(primary)
        process.wait.side_effect = [plus.subprocess.TimeoutExpired('inert-client', 1), 0]
        client = plus.Client('/inert-client', '/dev/null')
        with mock.patch.object(plus.subprocess, 'Popen', return_value=process), \
             mock.patch.object(plus.selectors, 'DefaultSelector', return_value=selector), \
             mock.patch.object(plus.os, 'killpg') as kill:
            with self.assertRaises(plus.BackendError) as raised:
                client.invoke([], b'', .1)
        self.assertIs(raised.exception, primary)
        self.assertFalse(client.cleanup_failed)
        self.assertEqual([call.kwargs['timeout'] for call in process.wait.call_args_list], [1, 1])
        self.assertEqual([call.args[1] for call in kill.call_args_list], [plus.signal.SIGTERM, plus.signal.SIGKILL])

    def test_child_exit_signal_race_still_reaps_without_masking_primary(self):
        primary = plus.BackendError('backend_timeout')
        process, selector = self.stuck_process(primary)
        process.wait.side_effect = None
        process.wait.return_value = 0
        client = plus.Client('/inert-client', '/dev/null')
        with mock.patch.object(plus.subprocess, 'Popen', return_value=process), \
             mock.patch.object(plus.selectors, 'DefaultSelector', return_value=selector), \
             mock.patch.object(plus.os, 'killpg', side_effect=ProcessLookupError):
            with self.assertRaises(plus.BackendError) as raised:
                client.invoke([], b'', .1)
        self.assertIs(raised.exception, primary)
        self.assertFalse(client.cleanup_failed)
        process.wait.assert_called_once_with(timeout=1)

    def test_client_file_creation_is_rejected(self):
        path = self.root / 'logging-client'
        path.write_text('#!/usr/bin/env python3\nopen("unexpected.log", "w").write("test")\n')
        path.chmod(0o700)
        with self.assertRaisesRegex(plus.BackendError, 'backend_created_file'):
            plus.Client(str(path), '/dev/null').command(0, 1, self.keys()[0], 5)

    def test_cleanup_error_preserves_verified_data_and_is_explicit(self):
        client = Fake()
        client.drop = mock.Mock(side_effect=plus.BackendError('cleanup_failed'))
        record = plus.read(client, '2k', [0], self.keys())
        self.assertEqual(record['read'], ['block.0000'])
        self.assertEqual(record['coverage'], 'partial')
        self.assertEqual(record['errors'], [{'scope': 'cleanup', 'reason': 'cleanup_failed'}])

    def test_primary_failure_retains_cleanup_uncertainty(self):
        client = Fake()
        primary = ValueError('synthetic primary')
        client.command = mock.Mock(side_effect=primary)
        client.drop = mock.Mock(side_effect=plus.BackendError('cleanup_failed'))
        with self.assertRaises(ValueError) as raised:
            plus.read(client, '2k', [0], self.keys())
        self.assertIs(raised.exception, primary)
        self.assertTrue(raised.exception.cleanup_failed)

    def test_interrupt_stops_without_a_retry_and_retains_capture(self):
        client = Fake()
        client.command = mock.Mock(side_effect=KeyboardInterrupt)
        record = plus.read(client, '2k', [0, 1, 4], self.keys())
        self.assertEqual(client.command.call_count, 1)
        self.assertTrue(client.dropped)
        self.assertEqual(record['read'], [])
        self.assertTrue(all(x['reason'] == 'interrupted' for x in record['objects']))

    def test_direct_command_rejects_cross_sector_and_injected_credentials(self):
        client = plus.Client('/missing', '/dev/null')
        for block, count, credential in ((3, 2, self.keys()[0]), (0, 0, self.keys()[0]),
                                         (0, 1, plus.Credential('A', KEY + ';bad'))):
            with self.assertRaises(ValueError):
                client.command(block, count, credential, 1)

    def test_cli_saves_only_capture_and_summary_without_credentials(self):
        path = pathlib.Path(__file__).resolve().parents[2] / 'tools/apps/cards/proxmark.py'
        spec = importlib.util.spec_from_file_location('plus_cli_test', path)
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        executable = self.root / 'client'
        executable.write_text('#!/usr/bin/env python3\nimport re,sys\n'
                              'assert "--incognito" in sys.argv\n'
                              'if "--version" in sys.argv: print("Iceman/dkit/ddb90fe0ec55+ee38bf64285f-unclean"); sys.exit(0)\n'
                              'text=sys.stdin.read()\nprint(text)\n'
                              'm=re.search(r"--blk (\\d+) --count (\\d+)", text)\n'
                              'if m:\n'
                              ' for n in range(int(m[1]), int(m[1])+int(m[2])): print("[+] %d | "%n + "00 "*16 + "| test")\n')
        executable.chmod(0o700)
        output = io.StringIO()
        with mock.patch.dict(os.environ, {'OUT': str(self.root / 'data')}), contextlib.redirect_stdout(output):
            result = cli.main(['--port', '/dev/null', '--layout', '2k', '--blocks', '0-1', '--credentials', str(self.path)], str(executable))
        self.assertEqual(result, 0)
        self.assertNotIn(KEY, output.getvalue())
        captures = list((self.root / 'data/captures').glob('*/capture.json'))
        self.assertEqual(len(captures), 1)
        self.assertEqual(len(capture.load(captures[0])['read']), 2)
        for path in (self.root / 'data').rglob('*'):
            if path.is_file():
                self.assertNotIn(KEY.encode(), path.read_bytes())

    def test_cli_session_records_partial_and_cleanup_failure(self):
        path = pathlib.Path(__file__).resolve().parents[2] / 'tools/apps/cards/proxmark.py'
        spec = importlib.util.spec_from_file_location('plus_status_test', path)
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        for scenario in ('complete', 'partial', 'cleanup'):
            with self.subTest(scenario=scenario):
                client = Fake((4, 0, 'timeout')) if scenario == 'partial' else Fake()
                if scenario == 'cleanup':
                    client.drop = mock.Mock(side_effect=plus.BackendError('cleanup_failed'))
                out = self.root / scenario
                with mock.patch.object(plus, 'Client', return_value=client), \
                     mock.patch.dict(os.environ, {'OUT': str(out)}), contextlib.redirect_stdout(io.StringIO()):
                    code = cli.main(['--port', '/dev/null', '--layout', '2k', '--blocks', '0,4', '--credentials', str(self.path)])
                manifest = json.loads(next(out.glob('sessions/*/manifest.json')).read_text())
                self.assertEqual(code, 0 if scenario == 'complete' else 1)
                self.assertEqual(manifest['execution'], 'completed' if scenario == 'complete' else 'failed')
                self.assertEqual(manifest['cleanup'], 'failed' if scenario == 'cleanup' else 'restored')
                record = capture.load(next(out.glob('captures/*/capture.json')))
                self.assertEqual(len(record['read']), 1 if scenario == 'partial' else 2)
                self.assertEqual(record['coverage'], 'complete' if scenario == 'complete' else 'partial')

    def test_cli_preserves_primary_error_and_failed_cleanup(self):
        path = pathlib.Path(__file__).resolve().parents[2] / 'tools/apps/cards/proxmark.py'
        spec = importlib.util.spec_from_file_location('plus_primary_test', path)
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        client = Fake()
        primary = ValueError('synthetic primary')
        client.command = mock.Mock(side_effect=primary)
        client.drop = mock.Mock(side_effect=plus.BackendError('cleanup_failed'))
        out = self.root / 'primary'
        with mock.patch.object(plus, 'Client', return_value=client), \
             mock.patch.dict(os.environ, {'OUT': str(out)}), self.assertRaises(ValueError) as raised:
            cli.main(['--port', '/dev/null', '--layout', '2k', '--blocks', '0', '--credentials', str(self.path)])
        self.assertIs(raised.exception, primary)
        manifest = json.loads(next(out.glob('sessions/*/manifest.json')).read_text())
        self.assertEqual((manifest['execution'], manifest['cleanup']), ('failed', 'failed'))


if __name__ == '__main__':
    unittest.main()
