"""Typed WHAD initialization failures; synthetic exceptions, no serial/RF calls."""
import errno
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import queue
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib import session
from lib.bluetooth import capabilities, cli, gatt, port, radio, whad_backend, whad_lifetime
from lib.bluetooth.problems import Busy, Unavailable

PRIVATE = '/dev/PRIVATE-DEVICE PRIVATE-SERIAL PRIVATE-PAYLOAD'


class StopSuccess:
    pass


def failure(name, cause=None):
    error = type(name, (Exception,), {})(PRIVATE)
    error.__cause__ = cause
    return error


class Startup(unittest.TestCase):
    def test_advertiser_and_interference_startup_errors_keep_stage_and_privacy(self):
        for stage in ('advertiser_init', 'interference_init'):
            with self.subTest(stage=stage), self.assertRaises(Unavailable) as raised:
                whad_lifetime.initialize(lambda: (_ for _ in ()).throw(failure('WhadDeviceTimeout')), stage)
            self.check_error(raised.exception, stage, 'timeout')

    def setUp(self):
        self.closed = []
        real_close = port.os.close
        def close(descriptor):
            if descriptor == 101:
                self.closed.append(descriptor)
            else:
                real_close(descriptor)
        self.patches = [mock.patch.object(port, '_open', lambda: iter([101])),
                        mock.patch.object(port, '_drop', lambda *_: None),
                        mock.patch.object(port.os, 'close', close)]
        helpers, results = types.ModuleType('whad.helpers'), types.ModuleType('whad.hub.generic.cmdresult')
        helpers.message_filter = lambda result: result
        results.CommandResult, results.Success = object, StopSuccess
        self.patches.append(mock.patch.dict(sys.modules, {'whad.helpers': helpers, 'whad.hub.generic.cmdresult': results}))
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
        device = types.SimpleNamespace(close=mock.Mock(), send_command=mock.Mock(return_value=StopSuccess()),
                                       hub=types.SimpleNamespace(ble=types.SimpleNamespace(create_stop=lambda: 'stop')))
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
                device.send_command.assert_called_once()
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
        device.send_command.assert_called_once()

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
                cli.tell_capabilities('ble-radio', None)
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
        with tempfile.TemporaryDirectory() as runtime, mock.patch.dict(os.environ, XDG_RUNTIME_DIR=runtime), \
             mock.patch.dict(sys.modules, {'whad': types.ModuleType('whad'), 'whad.device': device,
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

    def selected_device(self, phase):
        spec = importlib.util.spec_from_file_location('nrf_startup', ROOT / 'tools/apps/bluetooth/ble-radio.py')
        nrf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(nrf)
        raw = types.SimpleNamespace(close=mock.Mock())
        peer = types.SimpleNamespace(discover=mock.Mock(), services=mock.Mock(), read=mock.Mock())
        central = types.SimpleNamespace(start=mock.Mock(), stop=mock.Mock(), connect=mock.Mock(return_value=peer))
        device = types.ModuleType('whad.device')
        device.WhadDevice = types.SimpleNamespace(create=mock.Mock(return_value=raw))
        ble = types.ModuleType('whad.ble')
        ble.Central = mock.Mock(return_value=central)
        exceptions = types.ModuleType('whad.ble.exceptions')
        exceptions.PeripheralNotFound = type('PeripheralNotFound', (Exception,), {})
        if phase == 'device_create':
            device.WhadDevice.create.side_effect = failure('WhadDeviceNotFound')
        elif phase == 'central_init':
            ble.Central.side_effect = failure('WhadDeviceTimeout')
        elif phase == 'central_start':
            central.start.side_effect = failure('WhadDeviceTimeout')
        elif phase == 'post_start':
            peer.discover.side_effect = RuntimeError(PRIVATE)
        output, finished = io.StringIO(), []
        def finish(state, code):
            radio.close(state)
            finished.append((state, code))
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.dict(sys.modules, {'whad': types.ModuleType('whad'), 'whad.device': device,
                                          'whad.ble': ble, 'whad.ble.exceptions': exceptions}), \
             mock.patch.object(nrf.ble, 'unpack', return_value={}), \
             mock.patch.object(nrf.ble, 'announced'), mock.patch.object(nrf.ble, 'read_all'), \
             mock.patch.object(nrf, 'finish', side_effect=finish), contextlib.redirect_stdout(output):
            nrf.look('uart0', {'address': '00:00:5E:00:53:01', 'random': False, 'info': {}, 'rssi': -40}, 0, folder)
            records = session.summaries(folder)
            self.assertEqual(len(records), 1)
            observations = session.details(folder, records[0]['id'])[2]
        self.assertEqual(len(finished), 1)
        self.assertFalse(whad_lifetime._active)
        self.assertFalse(port._held)
        device.WhadDevice.create.assert_called_once_with('uart0')
        if phase == 'device_create':
            ble.Central.assert_not_called()
        else:
            ble.Central.assert_called_once_with(raw)
        if phase in ('device_create', 'central_init'):
            central.start.assert_not_called()
        else:
            central.start.assert_called_once_with()
        return finished[0], records[0], observations, output.getvalue(), central

    def test_selected_device_startup_failures_keep_stage_and_private_session_reason(self):
        for phase in ('device_create', 'central_init', 'central_start'):
            with self.subTest(phase=phase):
                (state, code), record, observations, output, central = self.selected_device(phase)
                stage = 'device_create' if phase == 'device_create' else 'central_init'
                expected = 'whad_%s_%s' % (stage, 'missing' if phase == 'device_create' else 'timeout')
                self.assertEqual(state.get('error_reason'), expected)
                self.assertEqual(state.get('error_stage'), stage)
                self.assertIn(stage, output)
                self.assertEqual((code, record['execution']), (1, 'failed'))
                self.assertTrue(any(item.get('reason') == expected for item in observations))
                central.connect.assert_not_called()
                for private in PRIVATE.split():
                    self.assertNotIn(private, output + json.dumps(observations))

    def test_selected_device_ordinary_results_keep_existing_contract(self):
        for phase in ('success', 'post_start'):
            with self.subTest(phase=phase):
                (state, code), record, observations, output, central = self.selected_device(phase)
                self.assertEqual((code, record['execution']), (0, 'completed') if phase == 'success' else (1, 'failed'))
                self.assertNotIn('error_stage', state)
                central.connect.assert_called_once()
                if phase == 'post_start':
                    self.assertEqual(state['error'], 'RuntimeError')
                    self.assertTrue(any(item.get('reason') == 'no_connection' for item in observations))
                for private in PRIVATE.split():
                    self.assertNotIn(private, output + json.dumps(observations))


if __name__ == '__main__':
    unittest.main()
