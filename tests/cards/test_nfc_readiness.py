"""HCE waits for observed adapter state and unwinds its lease on failure."""
import contextlib
import importlib.util
import io
import pathlib
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('nfc_readiness', ROOT / 'tools/apps/cards/cards.py')
nfc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nfc)


def adapter(powered=False, mode=0, enabled=True):
    return (4, enabled, powered, 15, mode, False, [])


class Runtime:
    def __init__(self, states, events=()):
        self.states, self.events = list(states), list(events)
        self.now, self.calls, self.unsubscribed, self.removed = 0, [], [], []
        self.callback = self.timer = None
        self.stopped, self.runs = False, 0
        self.bus = types.SimpleNamespace(signal_subscribe=self.subscribe,
                                         signal_unsubscribe=self.unsubscribed.append)
        self.glib = types.SimpleNamespace(Variant=lambda signature, value: value,
                                         MainLoop=lambda: self,
                                         timeout_add=self.add_timer,
                                         source_remove=self.removed.append)
        self.gio = types.SimpleNamespace(DBusSignalFlags=types.SimpleNamespace(NONE=0))

    def subscribe(self, *args):
        self.callback = args[-1]
        return 17

    def add_timer(self, milliseconds, callback):
        self.timer = callback
        return 19

    def quit(self):
        self.stopped = True

    def run(self):
        self.runs += 1
        for event in self.events:
            if self.stopped:
                break
            self.now += event
            self.callback()
        if not self.stopped:
            self.now = 5
            self.timer()

    def call(self, path, interface, method, args=None, **options):
        self.calls.append((method, options))
        if method in ('RequestMode', 'RequestTechs'):
            return (1 if method == 'RequestMode' else 2,)
        if method == 'GetAll':
            value = self.states.pop(0)
            if callable(value):
                value = value()
            if isinstance(value, Exception):
                raise value
            return value
        if method in ('ReleaseMode', 'ReleaseTechs'):
            return ()
        raise AssertionError('unexpected NFC call: ' + method)


class Readiness(unittest.TestCase):
    def exercise(self, runtime, error=None):
        with tempfile.TemporaryDirectory() as root:
            powered, writes = [False], []
            def set_power(value):
                powered[0] = value
                writes.append(value)
            lease = nfc.nfc_lifecycle.Lease(lambda: powered[0], set_power, 'fixture', root,
                                            str(pathlib.Path(root) / 'lock'))
            with patch.object(nfc.nfcd_transport, 'bus', runtime.bus), patch.object(nfc.nfcd_transport, 'GLib', runtime.glib), \
                 patch.object(nfc.nfcd_transport, 'Gio', runtime.gio), patch.object(nfc.nfcd_transport, 'call', side_effect=runtime.call), \
                 patch.object(nfc.time, 'monotonic', side_effect=lambda: runtime.now), \
                 patch.object(nfc.nfc_lifecycle.session, 'settle'):
                if error:
                    with self.assertRaisesRegex(RuntimeError, error) as raised:
                        with lease:
                            nfc.nfcd_transport.host_mode(lease)
                else:
                    with lease:
                        nfc.nfcd_transport.host_mode(lease)
            self.assertEqual(writes, [True, False])
            self.assertFalse(powered[0])
            self.assertFalse(pathlib.Path(lease.state_path).exists())
            self.assertEqual([name for name, options in runtime.calls][-2:],
                             ['ReleaseTechs', 'ReleaseMode'])
            if error:
                return raised.exception

    def test_ready_state_returns_without_waiting(self):
        runtime = Runtime([adapter(True, 8)])
        self.exercise(runtime)
        self.assertEqual(sum(name == 'GetAll' for name, _ in runtime.calls), 1)
        self.assertEqual(runtime.runs, 0)
        self.assertEqual(runtime.unsubscribed, [17])
        self.assertEqual(runtime.removed, [19])

    def test_pending_power_and_mode_wait_for_observed_transitions(self):
        runtime = Runtime([adapter(), adapter(True), adapter(True, 8)], [.065, .17])
        self.exercise(runtime)
        timeouts = [options['timeout_ms'] for name, options in runtime.calls if name == 'GetAll']
        self.assertEqual(len(timeouts), 3)
        self.assertTrue(0 < timeouts[-1] < timeouts[0] <= 5000)
        self.assertEqual(runtime.unsubscribed, [17])
        self.assertEqual(runtime.removed, [19])

    def test_disabled_adapter_fails_and_restores_lease(self):
        runtime = Runtime([adapter(enabled=False)])
        self.exercise(runtime, 'disabled')
        self.assertEqual(runtime.unsubscribed, [17])
        self.assertEqual(runtime.removed, [19])

    def test_timeout_fails_without_readiness_or_extra_queries(self):
        runtime = Runtime([adapter(True, 0)])
        self.exercise(runtime, 'ready.*deadline')
        self.assertEqual(sum(name == 'GetAll' for name, _ in runtime.calls), 1)
        self.assertEqual(runtime.unsubscribed, [17])
        self.assertEqual(runtime.removed, [])

    def test_state_query_failure_after_transition_unwinds(self):
        runtime = Runtime([adapter(), RuntimeError('state query failed')], [.05])
        self.exercise(runtime, 'state query failed')
        self.assertEqual(runtime.unsubscribed, [17])
        self.assertEqual(runtime.removed, [19])

    def test_malformed_adapter_state_refused(self):
        runtime = Runtime([(4, True, 'true', 15, 8)])
        self.exercise(runtime, 'invalid adapter state')

    def test_ready_reply_at_deadline_is_refused(self):
        runtime = Runtime([])
        def late_reply():
            runtime.now = 5
            return adapter(True, 8)
        runtime.states = [late_reply]
        self.exercise(runtime, 'ready.*deadline')
        self.assertEqual(runtime.runs, 0)

    def test_cleanup_failures_preserve_query_error_and_attempt_both_resources(self):
        for fail_timer, fail_subscription in ((True, False), (False, True), (True, True)):
            with self.subTest(timer=fail_timer, subscription=fail_subscription):
                runtime = Runtime([RuntimeError('primary query failed')])
                def remove(identifier):
                    runtime.removed.append(identifier)
                    if fail_timer:
                        raise RuntimeError('timer cleanup failed')
                def unsubscribe(identifier):
                    runtime.unsubscribed.append(identifier)
                    if fail_subscription:
                        raise RuntimeError('subscription cleanup failed')
                runtime.glib.source_remove = remove
                runtime.bus.signal_unsubscribe = unsubscribe
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors):
                    primary = self.exercise(runtime, 'primary query failed')
                self.assertEqual(getattr(primary, 'reader_cleanup', None), 'failed')
                self.assertFalse(getattr(primary, 'reader_cleanup_only', False))
                self.assertEqual(runtime.removed, [19])
                self.assertEqual(runtime.unsubscribed, [17])
                self.assertIn('NFC readiness cleanup failed', errors.getvalue())
                if fail_timer:
                    self.assertIn('timer cleanup failed', errors.getvalue())
                if fail_subscription:
                    self.assertIn('subscription cleanup failed', errors.getvalue())

    def test_cleanup_failure_prevents_success_after_ready_state(self):
        runtime = Runtime([adapter(True, 8)])
        def unsubscribe(identifier):
            runtime.unsubscribed.append(identifier)
            raise RuntimeError('subscription cleanup failed')
        runtime.bus.signal_unsubscribe = unsubscribe
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            failure = self.exercise(runtime, 'NFC readiness cleanup failed')
        self.assertEqual(getattr(failure, 'reader_cleanup', None), 'failed')
        self.assertTrue(getattr(failure, 'reader_cleanup_only', False))
        self.assertIn('subscription cleanup failed', errors.getvalue())

    def test_cleanup_diagnostic_cannot_replace_the_primary_error(self):
        runtime = Runtime([RuntimeError('primary query failed')])
        with patch.object(runtime.glib, 'source_remove', side_effect=RuntimeError('timer failed')), \
             patch('builtins.print', side_effect=OSError('diagnostic unavailable')):
            primary = self.exercise(runtime, 'primary query failed')
        self.assertEqual(getattr(primary, 'reader_cleanup', None), 'failed')
        self.assertEqual(runtime.unsubscribed, [17])

    def test_readiness_query_obeys_remaining_dbus_timeout(self):
        connection = types.SimpleNamespace(call_sync=lambda *args: calls.append(args) or
                                            types.SimpleNamespace(unpack=lambda: adapter(True, 8)))
        calls = []
        with patch.object(nfc.nfcd_transport, 'bus', connection), patch.object(nfc.apdu, 'remaining_ms', return_value=30000):
            self.assertEqual(nfc.nfcd_transport.call('/nfc0', 'Adapter', 'GetAll', timeout_ms=123), adapter(True, 8))
        self.assertEqual(calls[0][-2], 123)


if __name__ == '__main__':
    unittest.main()
