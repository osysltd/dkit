"""NFC owns only its desktop inhibitor; no display, services or radios are used."""
import contextlib
import importlib.util
import io
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import apdu, nfc_lifecycle, reader


class Desktop:
    def __init__(self):
        self.calls, self.connections = [], []
        self.cookies = {999: 'other application'}
        self.locked = [False, False]
        self.failure = None
        self.fail_close = False
        self.manager = ':1.20'
        self.glib = types.SimpleNamespace(Variant=lambda signature, values: values)
        self.gio = types.SimpleNamespace(
            DBusConnectionFlags=types.SimpleNamespace(AUTHENTICATION_CLIENT=1, MESSAGE_BUS_CONNECTION=2),
            DBusCallFlags=types.SimpleNamespace(NO_AUTO_START=4),
            DBusConnection=types.SimpleNamespace(new_for_address_sync=self.connect))

    def connect(self, address, flags, observer, cancellable):
        desktop = self
        class Connection:
            def __init__(self):
                self.closed = False
            def call_sync(self, owner, path, interface, method, args, reply, flags, timeout, cancel):
                desktop.calls.append((owner, method, args))
                if method == desktop.failure and method != 'Inhibit':
                    raise RuntimeError(method + ' failed')
                if method == 'GetNameOwner':
                    value = desktop.manager if args[0] == 'org.gnome.SessionManager' else ':1.21'
                elif method == 'GetActive':
                    value = desktop.locked.pop(0) if len(desktop.locked) > 1 else desktop.locked[0]
                elif method == 'Inhibit':
                    if owner != ':1.20' or args != ('dkit', 0, 'NFC operation', 8):
                        raise AssertionError('unexpected inhibition request')
                    value = 100 + len(desktop.connections)
                    desktop.cookies[value] = self
                    if desktop.failure == 'Inhibit':
                        raise RuntimeError('Inhibit reply lost')
                elif method == 'Uninhibit':
                    if owner != ':1.20' or desktop.cookies[args[0]] is not self:
                        raise AssertionError('attempted to release another owner')
                    del desktop.cookies[args[0]]
                    value = None
                else:
                    raise AssertionError('unexpected desktop mutation: ' + method)
                return types.SimpleNamespace(unpack=lambda: (value,))
            def close_sync(self, cancel):
                desktop.calls.append(('connection', 'close', None))
                if desktop.fail_close:
                    raise RuntimeError('connection close failed')
                self.closed = True
                for cookie, owner in list(desktop.cookies.items()):
                    if owner is self:
                        del desktop.cookies[cookie]
        connection = Connection()
        self.connections.append(connection)
        return connection

    def inhibit(self):
        return nfc_lifecycle.ScreenInhibitor(self.gio, self.glib)


class Screen(unittest.TestCase):
    def test_only_owned_cookie_is_released(self):
        desktop = Desktop()
        with desktop.inhibit():
            self.assertEqual(len(desktop.cookies), 2)
        self.assertEqual(desktop.cookies, {999: 'other application'})
        self.assertTrue(desktop.connections[0].closed)

    def test_two_connections_never_release_each_others_cookie(self):
        desktop = Desktop()
        first, second = desktop.inhibit(), desktop.inhibit()
        first.__enter__()
        second.__enter__()
        first.close()
        self.assertEqual(len(desktop.cookies), 2)
        second.close()
        second.close()
        self.assertEqual(desktop.cookies, {999: 'other application'})
        self.assertEqual(sum(method == 'Uninhibit' for _, method, _ in desktop.calls), 2)

    def test_locked_screen_or_lock_during_acquisition_is_refused(self):
        for states in ([True], [False, True]):
            with self.subTest(states=states):
                desktop = Desktop()
                desktop.locked = states
                with self.assertRaisesRegex(RuntimeError, 'unlock'):
                    with desktop.inhibit():
                        self.fail('locked screen must not reach NFC')
                self.assertEqual(desktop.cookies, {999: 'other application'})
                self.assertTrue(desktop.connections[0].closed)

    def test_failed_acquisition_closes_its_connection(self):
        for failure in ('GetNameOwner', 'Inhibit'):
            with self.subTest(failure=failure):
                desktop = Desktop()
                desktop.failure = failure
                with self.assertRaisesRegex(RuntimeError, failure):
                    with desktop.inhibit():
                        self.fail('failed acquisition must not reach NFC')
                self.assertEqual(desktop.cookies, {999: 'other application'})
                self.assertTrue(desktop.connections[0].closed)

    def test_cleanup_remains_bound_to_original_service_owner(self):
        desktop = Desktop()
        with desktop.inhibit():
            desktop.manager = ':1.99'
        release = [owner for owner, method, args in desktop.calls if method == 'Uninhibit']
        self.assertEqual(release, [':1.20'])

    def test_release_failure_is_not_success_and_primary_is_preserved(self):
        desktop = Desktop()
        with self.assertRaisesRegex(RuntimeError, 'screen inhibition cleanup failed'):
            with desktop.inhibit():
                desktop.failure = 'Uninhibit'
        self.assertTrue(desktop.connections[0].closed)
        desktop = Desktop()
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            with self.assertRaisesRegex(ValueError, 'primary'):
                with desktop.inhibit():
                    desktop.failure = 'Uninhibit'
                    raise ValueError('primary')
        self.assertIn('screen inhibition cleanup failed', errors.getvalue())
        self.assertEqual(desktop.cookies, {999: 'other application'})

    def test_failed_connection_close_retains_only_its_owned_handle(self):
        desktop = Desktop()
        inhibitor = desktop.inhibit()
        inhibitor.__enter__()
        desktop.fail_close = True
        with self.assertRaisesRegex(RuntimeError, 'connection close failed'):
            inhibitor.close()
        self.assertEqual(desktop.cookies, {999: 'other application'})
        self.assertIs(inhibitor.connection, desktop.connections[0])
        desktop.fail_close = False
        inhibitor.close()
        self.assertEqual(sum(method == 'Uninhibit' for _, method, _ in desktop.calls), 1)

    def test_failed_acquisition_cleanup_marks_the_primary_and_preserves_it(self):
        desktop = Desktop()
        desktop.locked = [True]
        desktop.fail_close = True
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(RuntimeError, 'unlock') as raised:
            desktop.inhibit().__enter__()
        self.assertEqual(getattr(raised.exception, 'reader_cleanup', None), 'failed')
        self.assertFalse(desktop.connections[0].closed)

    def test_cleanup_diagnostic_failure_cannot_replace_the_primary(self):
        desktop = Desktop()
        primary = ValueError('primary')
        with patch('builtins.print', side_effect=OSError('diagnostic unavailable')):
            with self.assertRaises(ValueError) as raised:
                with desktop.inhibit():
                    desktop.failure = 'Uninhibit'
                    raise primary
        self.assertIs(raised.exception, primary)
        self.assertEqual(getattr(primary, 'reader_cleanup', None), 'failed')
        self.assertTrue(desktop.connections[0].closed)

    def test_external_reader_cleanup_diagnostic_preserves_primary_and_budget(self):
        for backend in ('pcsc', 'chameleon'):
            for kind in (ValueError, KeyboardInterrupt, type(None)):
                with self.subTest(backend=backend, kind=kind), tempfile.TemporaryDirectory() as root:
                    desktop = Desktop()
                    options = types.SimpleNamespace(backend=backend, full=False, seconds=2, max_exchanges=4)
                    primary = None if kind is type(None) else kind('primary')
                    expected = RuntimeError if primary is None else kind
                    prior = apdu.Budget()
                    token = apdu.CURRENT_BUDGET.set(prior)
                    record = None
                    try:
                        with patch('builtins.print', side_effect=OSError('diagnostic unavailable')):
                            with self.assertRaises(expected) as raised:
                                with reader.session(options, root, desktop.gio, desktop.glib) as (record, _):
                                    desktop.failure = 'Uninhibit'
                                    if primary is not None:
                                        raise primary
                        if primary is not None:
                            self.assertIs(raised.exception, primary)
                        self.assertEqual(raised.exception.reader_cleanup, 'failed')
                        self.assertEqual(record.cleanup, 'failed')
                        self.assertIs(apdu.CURRENT_BUDGET.get(), prior)
                        self.assertTrue(desktop.connections[0].closed)
                        from lib import session
                        saved = session.summaries(root)
                        self.assertEqual(saved[0]['cleanup'], 'failed')
                    finally:
                        apdu.CURRENT_BUDGET.reset(token)

    def test_ordinary_operation_records_dependency_and_fails_before_rf(self):
        spec = importlib.util.spec_from_file_location('nfc_screen_cli', ROOT / 'tools/apps/cards/cards.py')
        nfc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(nfc)
        for outcome in ('success', 'failure', 'cancel', 'locked', 'acquisition', 'acquisition_cleanup',
                        'cleanup', 'reader_cleanup'):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as root:
                desktop = Desktop()
                if outcome in ('locked', 'acquisition_cleanup'):
                    desktop.locked = [True]
                if outcome == 'acquisition_cleanup':
                    desktop.fail_close = True
                if outcome == 'acquisition':
                    desktop.failure = 'Inhibit'
                power, writes = [False], []
                def set_power(value):
                    power[0] = value
                    writes.append(value)
                lease = nfc_lifecycle.Lease(lambda: power[0], set_power, 'fixture', root, str(pathlib.Path(root) / 'lock'))
                with patch.object(nfc, 'Gio', desktop.gio), patch.object(nfc, 'GLib', desktop.glib), patch.object(nfc, 'OUT', root):
                    try:
                        with nfc.operation(lease) as record:
                            self.assertEqual(len(desktop.cookies), 2)
                            if outcome == 'failure':
                                raise ValueError('primary')
                            if outcome == 'cancel':
                                raise KeyboardInterrupt
                            if outcome == 'cleanup':
                                desktop.failure = 'Uninhibit'
                            if outcome == 'reader_cleanup':
                                failure = RuntimeError('readiness cleanup failed')
                                failure.reader_cleanup = 'failed'
                                raise failure
                    except (ValueError, KeyboardInterrupt, RuntimeError):
                        self.assertNotEqual(outcome, 'success')
                self.assertEqual(writes, [] if outcome in ('locked', 'acquisition', 'acquisition_cleanup') else [True, False])
                self.assertEqual(desktop.cookies, {999: 'other application'})
                self.assertFalse(power[0])
                self.assertIsNone(nfc.power_owner)
                from lib import session
                records = session.summaries(root)
                self.assertEqual(len(records), 1)
                if outcome in ('cleanup', 'acquisition_cleanup', 'reader_cleanup'):
                    self.assertEqual(records[0]['cleanup'], 'failed')
                observations = session.details(root, records[0]['id'])[2]
                self.assertTrue(any(item['code'] == 'screen.dependency' for item in observations))


if __name__ == '__main__':
    unittest.main()
