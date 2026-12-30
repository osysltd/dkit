"""Typed WHAD initialization failures; synthetic exceptions, no serial/RF calls."""
import errno
import contextlib
import io
import json
import pathlib
import queue
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib import session
from lib.bluetooth import capabilities, cli, gatt, port, radio, whad_backend, whad_lifetime
from lib.bluetooth.problems import Busy, Unavailable

PRIVATE = '/dev/PRIVATE-DEVICE PRIVATE-SERIAL PRIVATE-PAYLOAD'


def failure(name, cause=None):
    error = type(name, (Exception,), {})(PRIVATE)
    error.__cause__ = cause
    return error


class Startup(unittest.TestCase):
    def setUp(self):
        self.closed = []
        self.patches = [mock.patch.object(port, '_open', lambda: iter([101])),
                        mock.patch.object(port, '_drop', lambda *_: None),
                        mock.patch.object(port.os, 'close', self.closed.append)]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for owner in list(port._held):
            port.release(owner)
        whad_lifetime._active = None
        for patch in reversed(self.patches):
            patch.stop()

    def factory(self, error):
        device = types.ModuleType('whad.device')
        device.WhadDevice = types.SimpleNamespace(create=mock.Mock(side_effect=error))
        return mock.patch.dict(sys.modules, {'whad': types.ModuleType('whad'), 'whad.device': device})

    def check_error(self, error, stage, kind):
        self.assertIsInstance(error, Unavailable)
        self.assertEqual(error.reason, 'whad_%s_%s' % (stage, kind))
        self.assertEqual(error.stage, stage)
        self.assertEqual(error.failure, kind)
        self.assertIn(stage, str(error))
        self.assertNotIn('Unplug', str(error))
        for private in PRIVATE.split():
            self.assertNotIn(private, str(error))
        self.assertEqual(session.code(error.reason), error.reason)

    def test_factory_failures_are_distinct_and_sanitized(self):
        cases = [(failure('WhadDeviceNotFound'), 'missing'),
                 (failure('WhadDeviceAccessDenied'), 'serial_unavailable'),
                 (OSError(errno.EACCES, PRIVATE), 'serial_unavailable'),
                 (failure('WhadDeviceTimeout'), 'timeout'),
                 (failure('WhadDeviceNotReady', queue.Empty()), 'timeout'),
                 (failure('WhadDeviceNotReady'), 'protocol_failed'),
                 (failure('WhadDeviceError'), 'protocol_failed'),
                 (failure('WhadDeviceError', OSError(errno.EIO, PRIVATE)), 'serial_unavailable'),
                 (RuntimeError(PRIVATE), 'failed')]
        for original, kind in cases:
            with self.subTest(kind=kind, error=type(original).__name__), self.factory(original), \
                 mock.patch.object(whad_backend, 'library', return_value=None):
                with self.assertRaises(Unavailable) as raised:
                    whad_backend.open_device()
                self.check_error(raised.exception, 'device_create', kind)
                self.assertFalse(port._held)
                self.assertIsNone(whad_lifetime._active)

    def connector(self, original):
        device = types.SimpleNamespace(close=mock.Mock())
        owner = whad_lifetime.Owner()
        owner.device = device
        central = mock.Mock(side_effect=original)
        return owner, device, central, types.SimpleNamespace(Central=central)

    def test_capability_initialization_keeps_timeout_and_protocol_distinct(self):
        for original, kind in ((failure('WhadDeviceTimeout'), 'timeout'),
                               (failure('WhadDeviceNotReady', queue.Empty()), 'timeout'),
                               (failure('WhadDeviceNotReady'), 'protocol_failed'),
                               (failure('UnsupportedCapability'), 'unsupported')):
            with self.subTest(kind=kind):
                owner, device, central, library = self.connector(original)
                with mock.patch.object(whad_backend, 'open_device', return_value=owner), \
                     mock.patch.object(whad_backend, 'library', return_value=library):
                    with self.assertRaises(Unavailable) as raised:
                        whad_backend.abilities()
                self.check_error(raised.exception, 'central_init', kind)
                central.assert_called_once_with(device)
                device.close.assert_called_once_with()
                self.assertFalse(port._held)

    def test_client_connector_failure_never_connects_or_retries(self):
        owner, device, central, library = self.connector(failure('WhadDeviceTimeout'))
        with mock.patch.object(whad_backend, 'open_device', return_value=owner), \
             mock.patch.object(whad_backend, 'library', return_value=library), \
             mock.patch.object(whad_backend.Client, 'open') as connect:
            with self.assertRaises(Unavailable) as raised:
                whad_backend.Client('00:00:00:00:00:01', False)
        self.check_error(raised.exception, 'central_init', 'timeout')
        connect.assert_not_called()
        central.assert_called_once_with(device)
        device.close.assert_called_once_with()

    def test_existing_cleanup_and_busy_problem_are_not_reclassified(self):
        primary = Busy('Cleanup is pending.', 'dongle_cleanup_pending')
        with self.factory(primary), mock.patch.object(whad_backend, 'library', return_value=None):
            with self.assertRaises(Busy) as raised:
                whad_backend.open_device()
        self.assertIs(raised.exception, primary)

    def test_operational_errors_keep_existing_gatt_contract(self):
        owner = types.SimpleNamespace(call=mock.Mock(side_effect=gatt.NoAnswer()))
        with self.assertRaises(gatt.NoAnswer):
            whad_backend.call(owner, lambda: None, 1)

    def test_capabilities_propagates_actual_startup_failure_and_releases_lock(self):
        try:
            whad_lifetime.initialize(lambda: (_ for _ in ()).throw(failure('WhadDeviceTimeout')), 'central_init')
        except Unavailable as original:
            error = original
        runtime = types.SimpleNamespace(lock=mock.Mock(), unlock=mock.Mock())
        with mock.patch.object(radio, 'dongle_there', return_value=True), \
             mock.patch.object(cli.lifecycle, 'Runtime', return_value=runtime), \
             mock.patch.object(whad_backend, 'abilities', side_effect=error):
            with self.assertRaises(Unavailable) as raised:
                cli.tell_capabilities('nrf52840', None)
        self.assertIs(raised.exception, error)
        self.check_error(raised.exception, 'central_init', 'timeout')
        runtime.unlock.assert_called_once_with()
        with mock.patch.object(capabilities.os.path, 'exists', return_value=True):
            self.assertEqual(capabilities.whad(None)[0]['reason'], 'no_dongle')

    def test_scanner_startup_records_stage_without_private_exception_text(self):
        for phase in ('device_create', 'scanner_init', 'scanner_start'):
            stage = 'device_create' if phase == 'device_create' else 'scanner_init'
            with self.subTest(phase=phase):
                device = types.ModuleType('whad.device')
                device.WhadDevice = types.SimpleNamespace(create=mock.Mock(
                    side_effect=failure('WhadDeviceNotFound') if stage == 'device_create' else None))
                ble = types.ModuleType('whad.ble')
                ble.Scanner = (mock.Mock(return_value=types.SimpleNamespace(start=mock.Mock(side_effect=failure('WhadDeviceTimeout'))))
                               if phase == 'scanner_start' else mock.Mock(side_effect=failure('WhadDeviceTimeout')))
                scapy = types.ModuleType('scapy.layers.bluetooth4LE')
                scapy.BTLE_ADV = object()
                owner = whad_lifetime.Owner()
                state = {'owner': owner}
                with mock.patch.dict(sys.modules, {'whad': types.ModuleType('whad'), 'whad.device': device,
                                                   'whad.ble': ble, 'scapy.layers.bluetooth4LE': scapy}):
                    radio.listen('uart0', types.SimpleNamespace(), state)
                expected = 'whad_%s_%s' % (stage, 'missing' if stage == 'device_create' else 'timeout')
                self.assertEqual(state['error_reason'], expected)
                self.assertEqual(state['error_stage'], stage)
                self.assertIn(stage, state['error'])
                for private in PRIVATE.split():
                    self.assertNotIn(private, state['error'])
                self.assertNotIn('ready', state)
                owner.close()

    def test_startup_cleanup_failure_keeps_priority_without_private_text(self):
        owner = whad_lifetime.Owner()
        owner.device = types.SimpleNamespace(close=mock.Mock(side_effect=OSError(PRIVATE)))
        with mock.patch.object(owner, 'call', side_effect=failure('WhadDeviceTimeout')):
            with self.assertRaises(Exception) as raised:
                whad_lifetime.initialize(lambda: owner.create(lambda: None, 1), 'device_create')
        self.assertEqual(raised.exception.reason, 'dongle_cleanup_pending')
        for private in PRIVATE.split():
            self.assertNotIn(private, str(raised.exception))
        self.assertIn('OSError', str(raised.exception))

    def test_scanner_start_failure_is_in_the_published_child_json(self):
        device = types.ModuleType('whad.device')
        raw = types.SimpleNamespace(close=mock.Mock())
        device.WhadDevice = types.SimpleNamespace(create=mock.Mock(return_value=raw))
        scanner = types.SimpleNamespace(start=mock.Mock(side_effect=failure('WhadDeviceTimeout')),
                                        sniff=mock.Mock())
        ble = types.ModuleType('whad.ble')
        ble.Scanner = mock.Mock(return_value=scanner)
        scapy = types.ModuleType('scapy.layers.bluetooth4LE')
        scapy.BTLE_ADV = object()
        output, finished = io.StringIO(), []
        def finish(state, code):
            finished.append((state, code))
            state['owner'].close()
        with mock.patch.dict(sys.modules, {'whad': types.ModuleType('whad'), 'whad.device': device,
                                           'whad.ble': ble, 'scapy.layers.bluetooth4LE': scapy}), \
             mock.patch.object(radio, 'finish', side_effect=finish), contextlib.redirect_stdout(output):
            radio.tell_links('uart0', 1)
        result = json.loads(output.getvalue())
        self.assertEqual(result['error_reason'], 'whad_scanner_init_timeout')
        self.assertEqual(result['error_stage'], 'scanner_init')
        self.assertIn('scanner_init', result['error'])
        for private in PRIVATE.split():
            self.assertNotIn(private, output.getvalue())
        scanner.start.assert_called_once_with()
        scanner.sniff.assert_not_called()
        self.assertEqual(finished[0][1], 0)
        self.assertNotIn('ready', finished[0][0])


if __name__ == '__main__':
    unittest.main()
