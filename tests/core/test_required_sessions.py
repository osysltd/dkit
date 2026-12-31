"""Required operation records fail closed; optional observations stay best effort."""
import contextlib
import io
import os
import pathlib
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib import session


class RequiredRecords(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.blocked = self.root / 'not-a-directory'
        self.blocked.write_text('preserve')

    def test_failed_required_begin_prevents_operation(self):
        called = []
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(OSError):
            with session.Session('nfc', 'nfc', str(self.blocked), required=True):
                called.append('changed')
        self.assertEqual(called, [])
        self.assertEqual(self.blocked.read_text(), 'preserve')

    def test_required_finalization_failure_is_not_success(self):
        for name in ('hardware.json', 'observations.json', 'manifest.json'):
            with self.subTest(name=name):
                record = session.Session('nfc', 'nfc', str(self.root), required=True)
                original = record.put
                def put(target, value):
                    if target == name:
                        raise OSError('synthetic full disk')
                    return original(target, value)
                with patch.object(record, 'put', side_effect=put), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaisesRegex(OSError, 'full disk'):
                        with record:
                            record.observe('operation.items', 1)

    def test_primary_failure_survives_failed_finalization(self):
        record = session.Session('nfc', 'nfc', str(self.root), required=True)
        cleaned = []
        with patch.object(record, 'put', side_effect=OSError('synthetic full disk')), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, 'primary'):
                try:
                    with record:
                        raise RuntimeError('primary')
                finally:
                    cleaned.append(True)
        self.assertEqual(cleaned, [True])

    def test_successful_system_exit_cannot_hide_required_record_failure(self):
        record = session.Session('nfc', 'nfc', str(self.root), required=True)
        with patch.object(record, 'put', side_effect=OSError('synthetic full disk')), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(OSError):
                with record:
                    raise SystemExit(0)

    def test_required_settlement_failure_propagates(self):
        record = session.Session('nfc', 'nfc', str(self.root), required=True)
        with record:
            record.cleanup = 'pending'
        with patch.object(record, 'put', side_effect=OSError('synthetic full disk')), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(OSError):
                record.settle('restored')

    def test_optional_record_remains_best_effort(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with session.Session('nfc', 'nfc', str(self.blocked)) as record:
                record.observe('inspection.items', 0)
        self.assertIsNone(record.id)

    def test_required_cli_begin_refuses_unwritable_location(self):
        result = subprocess.run([sys.executable, str(ROOT / 'tools/lib/session.py'),
                                 'begin', 'nfc', 'nfc', str(os.getpid()), '--required'],
                                env={**os.environ, 'OUT': str(self.blocked)}, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), '')
        self.assertNotIn('Traceback', result.stderr)
        self.assertIn('was not saved', result.stderr)

    def test_cli_malformed_metadata_fails_before_publication(self):
        for arguments in (['--observe', 'null'], ['--observe', '[]'], ['--observe', '{}'],
                          ['--execution', 'nonsense'], ['--cleanup', 'nonsense']):
            for required in ([], ['--required']):
                with self.subTest(arguments=arguments, required=required):
                    record = session.Session('nfc', 'nfc', str(self.root))
                    result = subprocess.run([sys.executable, str(ROOT / 'tools/lib/session.py'),
                            'end', record.id, *arguments, *required],
                            env={**os.environ, 'OUT': str(self.root)}, capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn('Traceback', result.stderr)
                    self.assertEqual(session.details(str(self.root), record.id)[0]['state'], 'running')

    def shell(self, body):
        return subprocess.run(['bash', '-c', 'source "$1"; ' + body, 'test', str(ROOT / 'tools/lib/common.sh')],
                              capture_output=True, text=True)

    def test_shell_finish_preserves_record_failure(self):
        result = self.shell('SESSION=abc; SESSION_REQUIRED=yes; owned() { return 7; }; session_end 0; exit $?')
        self.assertEqual(result.returncode, 7)

    def test_shell_tracked_exit_preserves_primary_failure(self):
        for primary, expected in ((0, 7), (9, 9)):
            result = self.shell('SESSION=abc; SESSION_REQUIRED=yes; owned() { return 7; }; '
                                'trap tracked_exit EXIT; exit ' + str(primary))
            self.assertEqual(result.returncode, expected)

    def test_shell_interruption_status_is_persisted_as_interrupted(self):
        for code, execution in ((0, 'completed'), (1, 'failed'), (4, 'failed'), (130, 'interrupted')):
            with self.subTest(code=code):
                output = self.root / ('shell-' + str(code))
                result = self.shell('OUT=' + shlex.quote(str(output)) + '; DIR=' +
                                    shlex.quote(str(ROOT / 'tools')) + '; TOOL=proxmark; '
                                    'owned() { "$@"; }; tracked rfid; exit ' + str(code))
                self.assertEqual(result.returncode, code, result.stderr)
                records = session.summaries(str(output))
                self.assertEqual(len(records), 1)
                self.assertEqual(records[0]['execution'], execution)

    def test_required_shell_begin_refuses_empty_success(self):
        result = self.shell('owned() { return 0; }; session_begin nfc required; exit $?')
        self.assertNotEqual(result.returncode, 0)

    def test_ownership_cleanup_reports_any_failed_file(self):
        first, second = self.root / 'first', self.root / 'second'
        first.touch()
        second.touch()
        result = self.shell('id() { echo 0; }; count=0; '
                            'chown() { count=$((count+1)); [ "$count" -gt 1 ]; }; '
                            'MADE=("' + str(first) + '" "' + str(second) + '"); '
                            'give; result=$?; echo "$count"; exit "$result"')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.strip(), '2')


if __name__ == '__main__':
    unittest.main()
