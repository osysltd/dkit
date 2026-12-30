"""Finite FIDO transport boundaries and fail-closed hidden PIN input."""
import pathlib
import sys
import types
import tempfile
import unittest
import warnings
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import fido_client as fido
from lib.cards import pcsc_ownership
from pcsc_fixture import Factory


class Boundaries(unittest.TestCase):
    def setUp(self):
        self.clock = [0.0]
        self.calls = []
        self.raw = types.SimpleNamespace(
            connect=lambda **kw: self.calls.append('connect'),
            disconnect=lambda: self.calls.append('disconnect'),
            release=lambda: None,
            transmit=lambda *args: self.calls.append('transmit') or ([1], 0x90, 0))

    def connection(self):
        return fido.BoundedConnection(self.raw, 2, clock=lambda: self.clock[0])

    def test_deadline_prevents_further_transmit_and_allows_cleanup(self):
        connection = self.connection()
        connection.connect()
        self.clock[0] = 2
        with self.assertRaisesRegex(fido.FidoError, 'transport_timeout'):
            connection.transmit([0, 0xA4, 0, 0])
        connection.disconnect()
        self.assertEqual(self.calls, ['connect', 'disconnect'])

    def test_late_native_reply_is_not_returned_as_success(self):
        connection = self.connection()
        def delayed(*args):
            self.clock[0] = 3
            return [1], 0x90, 0
        self.raw.transmit = delayed
        with self.assertRaisesRegex(fido.FidoError, 'transport_timeout'):
            connection.transmit([0, 0xA4, 0, 0])

    def test_initial_connect_cannot_ignore_deadline(self):
        connection = self.connection()
        self.raw.connect = lambda: self.clock.__setitem__(0, 3)
        with self.assertRaisesRegex(fido.FidoError, 'transport_timeout'):
            connection.connect()

    def test_continuations_have_finite_count_and_failed_connection_is_sticky(self):
        connection = self.connection()
        for _ in range(connection.MAX_TRANSMITS):
            connection.transmit([0, 0xC0, 0, 0, 0])
        with self.assertRaisesRegex(fido.FidoError, 'transport_limit'):
            connection.transmit([0, 0xC0, 0, 0, 0])
        before = len(self.calls)
        with self.assertRaises(fido.FidoError):
            connection.connect()
        self.assertEqual(len(self.calls), before)

    def test_response_bytes_are_bounded(self):
        connection = self.connection()
        self.raw.transmit = lambda *args: ([0] * (connection.MAX_RESPONSE_BYTES + 1), 0x90, 0)
        with self.assertRaisesRegex(fido.FidoError, 'transport_limit'):
            connection.transmit([0, 0xC0, 0, 0, 0])

    def test_response_limit_is_aggregate_and_inclusive(self):
        connection = self.connection()
        connection.MAX_RESPONSE_BYTES = 2
        self.assertEqual(connection.transmit([0, 0xC0, 0, 0, 0]), ([1], 0x90, 0))
        connection.transmit([0, 0xC0, 0, 0, 0])
        with self.assertRaisesRegex(fido.FidoError, 'transport_limit'):
            connection.transmit([0, 0xC0, 0, 0, 0])

    def test_native_error_remains_sticky_without_disabling_cleanup(self):
        connection = self.connection()
        self.raw.transmit = lambda *args: (_ for _ in ()).throw(OSError('private'))
        with self.assertRaises(OSError):
            connection.transmit([0, 0xC0, 0, 0, 0])
        with self.assertRaises(fido.FidoError):
            connection.connect()
        connection.disconnect()
        self.assertEqual(self.calls, ['disconnect'])

    def test_device_wraps_connection_before_library_constructor(self):
        raw = self.raw
        class Reader:
            def __str__(self): return 'selected'
            def createConnection(self): return raw
        seen = []
        def device(connection, name):
            connection.connect()
            seen.append(connection)
            return types.SimpleNamespace(close=connection.disconnect)
        api = types.SimpleNamespace(device=device)
        with tempfile.TemporaryDirectory() as root, \
             patch.object(pcsc_ownership, 'Connection', side_effect=Factory(lambda: [Reader()], root)):
            with fido.device('selected', api, lambda **unused: ['selected'], seconds=1):
                self.assertIsInstance(seen[0], fido.BoundedConnection)
        self.assertEqual(self.calls, ['connect', 'disconnect'])

    def test_pin_fallback_warning_stops_before_reading_input(self):
        consumed = []
        def fallback(prompt):
            warnings.warn('input would be echoed', fido.getpass.GetPassWarning)
            consumed.append(True)
            return 'synthetic-pin'
        ui = fido.Interaction(hidden=fallback)
        with self.assertRaisesRegex(fido.FidoError, 'hidden_input_unavailable'):
            ui.request_pin(None, 'dkit.test')
        self.assertFalse(consumed)

    def test_default_pin_reader_uses_supplied_deadline_without_getpass(self):
        ui = fido.Interaction(deadline=123.5)
        with patch.object(fido.private_input, 'line', return_value='synthetic-pin') as line, \
             patch.object(fido.getpass, 'getpass', side_effect=AssertionError('unbounded PIN reader')):
            self.assertEqual(ui.request_pin(None, 'dkit.test'), 'synthetic-pin')
        line.assert_called_once_with('Authenticator PIN (empty cancels): ', deadline=123.5)

    def test_default_pin_timeout_keeps_cleanup_failure_metadata(self):
        failure = TimeoutError('synthetic timeout')
        failure.input_cleanup_failed = True
        ui = fido.Interaction(deadline=123.5)
        with patch.object(fido.private_input, 'line', side_effect=failure), \
             self.assertRaisesRegex(fido.FidoError, 'fido_transport_timeout') as caught:
            ui.request_pin(None, 'dkit.test')
        self.assertTrue(caught.exception.input_cleanup_failed)

    def test_core_cancellation_is_sticky_and_combines_operation_event(self):
        local = fido.Cancellation()
        operation = fido.Event()
        self.assertTrue(callable(getattr(local, 'set', None)))
        self.assertFalse(local.is_set())
        token = fido.OPERATION_CANCEL.set(operation)
        try:
            self.assertFalse(local.is_set())
            operation.set()
            self.assertTrue(local.is_set())
            local.set()
        finally:
            fido.OPERATION_CANCEL.reset(token)
        self.assertTrue(local.is_set())
        self.assertFalse(fido.Cancellation().is_set())


class StandardPcscLoops(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from fido2.pcsc import CtapPcscDevice
        except ImportError:
            raise unittest.SkipTest('optional qualified python-fido2/pyscard unavailable')
        cls.device_type = CtapPcscDevice

    def test_standard_keepalive_loop_is_bounded_even_without_event_context(self):
        clock, calls = [0.0], []
        def transmit(*args):
            calls.append(args)
            clock[0] += .6
            return [1], 0x91, 0
        raw = types.SimpleNamespace(transmit=transmit)
        handle = object.__new__(self.device_type)
        handle._conn = fido.BoundedConnection(raw, 2, clock=lambda: clock[0])
        handle.use_ext_apdu = False
        handle.use_nfcctap_getresponse = False
        from threading import Event
        cancelled = Event()
        with fido.quiet_library(), self.assertRaisesRegex(fido.FidoError, 'transport_timeout'):
            handle._call_cbor(b'', cancelled, lambda _: cancelled.set())
        self.assertTrue(cancelled.is_set())
        self.assertEqual(len(calls), 4)

    def test_standard_keepalive_cancellation_stops_before_next_transmit(self):
        calls = []
        raw = types.SimpleNamespace(transmit=lambda *args: calls.append(args) or ([1], 0x91, 0))
        handle = object.__new__(self.device_type)
        handle._conn = fido.BoundedConnection(raw, 2, clock=lambda: 0)
        handle.use_ext_apdu = False
        handle.use_nfcctap_getresponse = False
        def operation(options, event):
            return handle._call_cbor(b'', event, lambda _: event.set())
        with fido.quiet_library(), self.assertRaisesRegex(fido.FidoError, 'transport_cancelled'):
            fido.client_operation(operation, None)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(fido.OPERATION_CANCEL.get())

    def test_standard_61_continuation_loop_has_an_exchange_limit(self):
        calls = []
        raw = types.SimpleNamespace(transmit=lambda *args: calls.append(args) or ([1], 0x61, 1))
        handle = object.__new__(self.device_type)
        handle._conn = fido.BoundedConnection(raw, 2, clock=lambda: 0)
        handle.use_ext_apdu = False
        handle.use_nfcctap_getresponse = False
        with fido.quiet_library(), self.assertRaisesRegex(fido.FidoError, 'transport_limit'):
            handle._chain_apdus(0, 0xA4, 0, 0)
        self.assertEqual(len(calls), handle._conn.MAX_TRANSMITS)


if __name__ == '__main__':
    unittest.main()
