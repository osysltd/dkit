"""Private OpenSC policy preserves configuration and reports native cleanup."""
import ctypes as C
import contextlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import opensc_runtime as runtime
from lib.cards import pcsc_ownership


class Configuration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = os.environ.get('DKIT_OPENSC_LIBRARY', '/root/x23/pin/root/usr/lib/x86_64-linux-gnu/libopensc.so.12')
        try:
            cls.parser = runtime.Parser(C.CDLL(path))
        except (OSError, AttributeError):
            raise unittest.SkipTest('native OpenSC scconf library required for parser interoperability')

    def prepare(self, data):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        target = Path(temporary.name) / 'config'
        self.parser.prepare(data, target, Path('/trusted/provider.so'))
        context = self.parser.parse(target.read_bytes())
        self.addCleanup(self.parser.lib.scconf_free, context)
        return runtime.snapshot(context.contents.root), target.read_bytes()

    def test_existing_settings_and_inheritance_survive(self):
        data = b'''app default {
 card_driver sample { option = "private example", second; }
 reader_driver pcsc { connect_exclusive = false; connect_exclusive = false;
 disconnect_action = reset; provider_library = "old.so"; enable_pinpad = true;
 max_send_size = 512; }
}
app opensc-tool { debug = 0; }
app opensc-pkcs11 { reader_driver pcsc { fixed_pinlength = 6; } }
'''
        value, raw = self.prepare(data)
        default, tool, module = value
        self.assertIn((b'card_driver', (b'sample',), ((b'option', (b'private example', b'second')),)), default[2])
        self.assertEqual(tool[2], ((b'debug', (b'0',)),), 'must not shadow inherited reader settings')
        reader = next(item[2] for item in default[2] if item[0] == b'reader_driver')
        self.assertIn((b'enable_pinpad', (b'true',)), reader)
        self.assertIn((b'max_send_size', (b'512',)), reader)
        self.assertIn((b'connect_exclusive', (b'true',)), reader)
        self.assertIn((b'disconnect_action', (b'leave',)), reader)
        self.assertIn((b'provider_library', (b'/trusted/provider.so',)), reader)
        self.assertIn((b'fixed_pinlength', (b'6',)), module[2][0][2])
        self.assertNotIn(b'false', raw)

    def test_no_default_gets_policy_without_removing_app(self):
        value, _ = self.prepare(b'app custom { debug = 0; }')
        self.assertEqual(value[0], (b'app', (b'custom',), ((b'debug', (b'0',)),)))
        self.assertEqual(value[1][1], (b'default',))

    def test_invalid_or_binary_configuration_is_rejected(self):
        for data in (b'app default { invalid = {', b'\0', b'x' * (runtime.LIMIT + 1)):
            with self.assertRaises(runtime.Error): self.prepare(data)


class Child(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.config = self.folder / 'original.conf'
        self.config.write_text('app default {}')
        self.config.chmod(0o600)
        self.seen = []
        self.flags = b'IF'
        self.code = 0
        self.failure = None
        self.leases = []
        self.lease_type = pcsc_ownership.Lease
        class Version:
            def __call__(self): return b'0.27.1'
        self.library = types.SimpleNamespace(sc_get_version=Version())

    def call(self, real=None, timeout=2, lease=None, **options):
        def prepare(parser, data, target, provider):
            self.assertEqual(data, b'app default {}')
            target.write_bytes(b'private policy')
        def child(command, env, pass_fds, deadline, seconds, active, **options):
            self.seen.append(env['OPENSC_CONF'])
            self.assertEqual(env['DKIT_PCSC_READER'], 'selected')
            self.assertEqual(env['DKIT_PCSC_NATIVE'], str(self.folder / 'native.so'))
            self.assertEqual(Path(env['OPENSC_CONF']).stat().st_mode & 0o777, 0o600)
            self.assertTrue(active.path.exists(), 'record must exist before native child launch')
            self.assertEqual(pass_fds[1], active.fd, 'child must inherit the same reader lock')
            os.write(pass_fds[0], self.flags)
            if self.failure: raise self.failure
            return subprocess.CompletedProcess(command, self.code, stdout='result', stderr='')
        def load(name, symbol):
            return self.library, self.folder / ('native.so' if name == 'pcsclite' else 'opensc.so')
        def acquire(reader):
            active = self.lease_type(reader, lock_dir=self.folder / ('lease' + str(len(self.leases))))
            self.leases.append(active)
            return active
        with patch.object(runtime, 'library', side_effect=load), \
             patch.object(runtime, 'trusted_file', return_value=self.folder / 'provider.so'), \
             patch.object(runtime.Parser, '__init__', return_value=None), \
             patch.object(runtime.Parser, 'prepare', prepare), \
             patch.object(Path, 'samefile', return_value=False), \
             patch.object(pcsc_ownership, 'Lease', side_effect=acquire), \
             (contextlib.nullcontext() if real else patch.object(runtime, '_child', side_effect=child)):
            return runtime.run(real or ['pkcs15-tool'], selected='selected', lease=lease,
                               env={'OPENSC_CONF': str(self.config)}, timeout=timeout, capture_output=True, **options)

    def test_descendant_holding_output_does_not_extend_deadline(self):
        program = ('import os,time; os.write(int(os.environ["DKIT_PCSC_STATUS_FD"]),b"IF"); '
                   'child=os.fork(); time.sleep(3) if child==0 else None; os._exit(0)')
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired) as raised:
            self.call([sys.executable, '-c', program], timeout=.1)
        self.assertLess(time.monotonic() - started, 2, 'descendant pipe drain exceeded the bounded cleanup window')
        self.assertEqual(raised.exception.pcsc_cleanup['errors'], ('native_cleanup_unverified',))
        self.assertTrue(self.leases[-1].path.exists(), 'early F must not clear an interrupted lease')
        self.assertIsNone(self.leases[-1].fd)

    def test_real_child_output_is_bounded(self):
        program = ('import os; os.write(int(os.environ["DKIT_PCSC_STATUS_FD"]),b"IF"); '
                   'os.write(1,b"x"*(2*1024*1024))')
        with self.assertRaises(runtime.Error) as raised:
            self.call([sys.executable, '-c', program])
        self.assertEqual(raised.exception.reason, 'opensc_output_limit')
        self.assertTrue(self.leases[-1].path.exists())

    def test_private_child_config_is_removed_and_original_unchanged(self):
        self.assertEqual(self.call().returncode, 0)
        self.assertFalse(Path(self.seen[0]).exists())
        self.assertEqual(self.config.read_text(), 'app default {}')
        self.assertIsNone(self.leases[-1].fd)
        self.assertFalse(self.leases[-1].path.exists())

    def test_passed_lease_stays_owned_and_success_clears_marker(self):
        with self.lease_type('selected', lock_dir=self.folder / 'passed') as active:
            self.assertEqual(self.call(lease=active).returncode, 0)
            self.assertIsNotNone(active.fd)
            self.assertFalse(active.path.exists())
        self.assertEqual(self.leases, [], 'handoff must not acquire another lease')

    def test_invalid_status_preserves_pending_marker(self):
        for flags in (b'', b'I', b'IXF', b'IFF', b'FI'):
            self.flags = flags
            with self.assertRaises(runtime.Error) as raised:
                self.call()
            self.assertEqual(raised.exception.pcsc_cleanup['errors'], ('native_cleanup_unverified',))
            self.assertTrue(self.leases[-1].path.exists())

    def test_nonzero_checked_exit_has_verified_cleanup(self):
        self.code = 7
        with self.assertRaises(subprocess.CalledProcessError) as raised:
            self.call(check=True)
        self.assertEqual(raised.exception.returncode, 7)
        self.assertFalse(self.leases[-1].path.exists())

    def test_real_child_success_drains_both_outputs_and_reaps(self):
        program = ('import os; os.write(int(os.environ["DKIT_PCSC_STATUS_FD"]),b"IF"); '
                   'os.write(1,b"result"); os.write(2,b"diagnostic")')
        result = self.call([sys.executable, '-c', program], text=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, 'result', 'diagnostic'))
        self.assertFalse(self.leases[-1].path.exists())

    def test_real_child_stderr_is_bounded(self):
        program = ('import os; os.write(int(os.environ["DKIT_PCSC_STATUS_FD"]),b"IF"); '
                   'os.write(2,b"x"*(2*1024*1024))')
        with self.assertRaises(runtime.Error) as raised:
            self.call([sys.executable, '-c', program])
        self.assertEqual(raised.exception.reason, 'opensc_output_limit')

    def test_exact_output_limits_and_input_are_supported(self):
        program = ('import os,sys; data=sys.stdin.buffer.read(); '
                   'os.write(int(os.environ["DKIT_PCSC_STATUS_FD"]),b"IF"); '
                   'os.write(1,data); os.write(2,data)')
        data = b'x' * runtime.OUTPUT_LIMIT
        result = self.call([sys.executable, '-c', program], input=data)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, data, data))
        self.assertFalse(self.leases[-1].path.exists())

    def test_invalid_input_is_rejected_before_reader_lease(self):
        for data in (b'x' * (runtime.LIMIT + 1), ['invalid']):
            with self.assertRaises(runtime.Error) as raised:
                self.call(input=data)
            self.assertEqual(raised.exception.reason, 'opensc_input_limit')
        self.assertEqual(self.leases, [])

    def test_deadline_before_launch_does_not_mark_native_state(self):
        with patch.object(runtime.time, 'monotonic', side_effect=(1, 4)):
            with self.assertRaises(subprocess.TimeoutExpired) as raised:
                self.call(timeout=2)
        self.assertFalse(hasattr(raised.exception, 'pcsc_cleanup'))
        self.assertFalse(self.leases[-1].path.exists())

    def test_timed_out_child_is_reaped_even_if_term_ignored(self):
        program = ('import os,signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); '
                   'os.write(int(os.environ["DKIT_PCSC_STATUS_FD"]),b"IF"); time.sleep(10)')
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired) as raised:
            self.call([sys.executable, '-c', program], timeout=.15)
        self.assertLess(time.monotonic() - started, 2)
        self.assertTrue(raised.exception.opensc_child_reaped)
        self.assertTrue(self.leases[-1].path.exists())

    def test_pending_marker_prevents_implicit_reentry(self):
        self.flags = b'I'
        with self.assertRaises(runtime.Error):
            self.call()
        with self.assertRaises(pcsc_ownership.Busy):
            self.lease_type('selected', lock_dir=self.leases[-1].path.parent)

    def test_interrupt_stays_primary_and_cleanup_pending(self):
        self.failure = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt) as raised:
            self.call()
        self.assertIs(raised.exception, self.failure)
        self.assertEqual(raised.exception.pcsc_cleanup['errors'], ('native_cleanup_unverified',))
        self.assertTrue(self.leases[-1].path.exists())

    def test_missing_provider_status_is_not_success(self):
        for flags in (b'', b'I', b'E', b'IXF'):
            self.flags = flags
            with self.assertRaises(runtime.Error): self.call()

    def test_busy_is_typed(self):
        self.flags = b'IBF'
        with self.assertRaises(pcsc_ownership.Busy): self.call()
        self.assertFalse(self.leases[-1].path.exists(), 'verified busy response is not unconfirmed cleanup')

    def test_cleanup_failure_preserves_primary_process_error(self):
        self.flags, self.code = b'ICF', 7
        with self.assertRaises(runtime.Error) as raised: self.call()
        self.assertEqual(raised.exception.reason, 'opensc_operation_failed')
        self.assertEqual(raised.exception.returncode, 7)
        self.assertEqual(raised.exception.pcsc_cleanup['status'], 'failed')

    def test_timeout_remains_primary_with_cleanup_failure(self):
        self.flags = b'IC'
        self.failure = subprocess.TimeoutExpired('fixture', 2)
        with self.assertRaises(subprocess.TimeoutExpired) as raised: self.call()
        self.assertIs(raised.exception, self.failure)
        self.assertEqual(raised.exception.pcsc_cleanup['status'], 'failed')

    def test_timeout_without_final_marker_has_unverified_cleanup(self):
        self.flags = b'I'
        self.failure = subprocess.TimeoutExpired('fixture', 2)
        with self.assertRaises(subprocess.TimeoutExpired) as raised: self.call()
        self.assertIs(raised.exception, self.failure)
        self.assertEqual(raised.exception.pcsc_cleanup['errors'], ('native_cleanup_unverified',))

    def test_untrusted_library_is_rejected_before_constructor(self):
        bad = self.folder / 'untrusted.so'
        bad.write_bytes(b'\x7fELF\x02\x01' + bytes(12) + (62).to_bytes(2, 'little'))
        bad.chmod(0o666)
        result = subprocess.CompletedProcess([], 0,
            stdout=('\tlibopensc.so.12 (libc6,x86-64) => ' + str(bad) + '\n').encode())
        with patch.dict(os.environ, {}, clear=True), patch.object(runtime.subprocess, 'run', return_value=result), \
             patch.object(runtime.C, 'CDLL') as load:
            with self.assertRaises(runtime.Error): runtime.library('opensc', 'sc_get_version')
        load.assert_not_called()


if __name__ == '__main__':
    unittest.main()
