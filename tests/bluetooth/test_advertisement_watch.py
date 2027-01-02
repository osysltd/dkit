"""Monitor receiver integration: isolated D-Bus messages and transient-service commands."""
import copy
import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import time
import types
import unittest
from unittest.mock import patch

from fake_bluez import FakeBus, HCI, Place
from lib.bluetooth import advertisement_watch as watch, operations, port, scenarios, whad_lifetime
from lib.bluetooth.bluez_backend import DEVICE
from lib.bluetooth.problems import Invalid, Unavailable


def plan(**more):
    return operations.draft('monitor', 'le', more.pop('backend', 'bluez'), **{'monitor': {}, **more})


class Receiver:
    """Fake WHAD transport, with real dkit listener/Owner/stop lifetime."""
    def __init__(self, packets=(), start_error=None, receive_error=None, close_error=None, start_result=True):
        self.packets, self.start_error = list(packets), start_error
        self.receive_error, self.close_error = receive_error, close_error
        self.start_result = start_result
        self.actions, self.started = [], threading.Event()
        self.layer = object()

    def start(self):
        self.actions.append('start')
        if self.start_error:
            raise self.start_error
        self.started.set()
        return self.start_result

    def stop(self):
        self.actions.append('stop')
        return True

    def close(self):
        self.actions.append('close')
        if self.close_error:
            raise self.close_error

    def packet(self, pdu):
        layer = self.layer
        class Packet:
            metadata = types.SimpleNamespace(rssi=-40, is_crc_valid=True)
            def haslayer(self, value):
                return value is layer
            def __getitem__(self, value):
                assert value is layer
                return pdu
        return Packet()

    def poll(self, _scanner, messages, timeout):
        assert len(messages) == 2 and timeout <= .5
        if self.receive_error:
            raise self.receive_error
        if self.packets:
            packet = self.packet(self.packets.pop(0))
            return iter([types.SimpleNamespace(to_packet=lambda: packet)])
        time.sleep(.005)
        return iter(())

    def modules(self):
        scanner = types.SimpleNamespace(start=self.start, stop=self.stop,
                        enable_synchronous=lambda value: self.actions.append(('synchronous', value)))
        ble, device = types.ModuleType('whad.ble'), types.ModuleType('whad.device')
        ble.Scanner = lambda _device: scanner
        device.WhadDevice = types.SimpleNamespace(create=lambda _interface: self)
        connector = types.ModuleType('whad.device.connector')
        connector.Connector = types.SimpleNamespace(sniff=self.poll)
        hub = types.ModuleType('whad.hub.ble.pdu')
        hub.BleAdvPduReceived = type('Adv', (), {})
        hub.BleRawPduReceived = type('Raw', (), {})
        scapy = types.ModuleType('scapy.layers.bluetooth4LE')
        scapy.BTLE_ADV = self.layer
        return {'whad.ble': ble, 'whad.device': device, 'whad.device.connector': connector,
                'whad.hub.ble.pdu': hub, 'scapy.layers.bluetooth4LE': scapy}

    def __enter__(self):
        self.patches = [patch.dict(sys.modules, self.modules()), patch.object(port, '_open', lambda: iter(()))]
        for item in self.patches:
            item.start()
        return self

    def __exit__(self, *_):
        for item in reversed(self.patches):
            item.stop()
        whad_lifetime._active = None  # Only synthetic owners can exist in this isolated test.


def advertisement(value=b'A'):
    payload = b'\x05\xff\x06\x00\x03\x00\x80' + value
    # Keep the AD length correct for the manufacturer bytes above.
    payload = bytes([len(payload) - 1]) + payload[1:]
    return bytes([2, len(payload) + 6]) + b'ABCDEF' + payload


class Watch(unittest.TestCase):
    def test_background_retains_selected_data_directory_as_one_environment_argument(self):
        value = operations.checked(plan())
        with patch.dict(os.environ, {'OUT': '/fixture/private data'}), patch.object(watch.subprocess, 'run') as command:
            command.return_value.returncode = 0
            watch.background('bt-audit', value, 'start')
        self.assertIn('--setenv=OUT=/fixture/private data', command.call_args.args[0])

    def execute(self, bus=None, backend='bluez', seconds=1):
        place = Place()
        value = plan(backend=backend, limits={'monitor_seconds': seconds})
        return (*scenarios.execute(scenarios.Context('bt-audit' if backend == 'bluez' else 'ble-radio',
                     operations.checked(value), place.data, place.say, place.question, bus, bus, place.runtime)), place)

    def test_strict_settings_and_targetless_observer(self):
        value = operations.checked(plan())
        self.assertEqual(value['role'], 'observer')
        self.assertEqual(value['peers'], [])
        self.assertEqual(value['missing_consent'], [])
        for value in ({'notify': 1}, {'window_seconds': 0}, {'min_observations': 513},
                      {'min_distinct': 30, 'min_observations': 20}, {'unknown': 1}):
            with self.subTest(value=value), self.assertRaises(Invalid):
                watch.checked(value)

    def test_bluez_counts_live_fields_and_restores_discovery_without_pairing(self):
        bus, place = FakeBus(), Place()
        before = copy.deepcopy(bus.tree)
        bus.wait = lambda seconds, until=lambda: False: until()
        # Drive the public receiver callback through its own injected listener below.
        listeners = []
        bus.listen = lambda _name, interface, member, callback: listeners.append((member, callback)) or (lambda: None)
        def started(_path):
            callback = next(callback for member, callback in listeners if member == 'PropertiesChanged')
            callback(HCI + '/dev_fixture', (DEVICE, {'ManufacturerData': {6: b'\x03\x00\x80A'}}, []))
            callback(HCI + '/dev_fixture', (DEVICE, {'RSSI': -40}, []))
            callback('/org/bluez/hci9/dev_other', (DEVICE, {'ManufacturerData': {6: b'\x03\x00\x80B'}}, []))
            callback(HCI + '/dev_fixture', (DEVICE, {'ManufacturerData': {6: b'\x03\x00\x80B'}}, []))
        bus.on['StartDiscovery'] = started
        value = plan(limits={'monitor_seconds': 1})
        code, result = scenarios.execute(scenarios.Context('bt-audit', operations.checked(value),
                                        place.data, place.say, place.question, bus, bus, place.runtime))
        self.assertEqual(code, 0)
        summary = next(event for event in result['events'] if event['event'] == 'monitor_summary')
        self.assertEqual(summary['observations'], 2)
        self.assertIn('StopDiscovery', bus.names())
        self.assertFalse(set(bus.names()) & {'RegisterAgent', 'Pair', 'Set'})
        self.assertEqual(bus.tree, before)
        self.assertEqual(result['cleanup']['status'], 'restored')
        self.assertFalse(place.runtime.locks)
        self.assertNotIn('dev_fixture', json.dumps(result))

    def test_notification_failure_does_not_restart_or_stop_monitor(self):
        run = type('Run', (), {'value': {'events': []}, 'limit': lambda self, code: self.limits.add(code),
                              'say': lambda self, text: None})()
        run.limits = set()
        sink = watch.Sink(run, {'notify': True}, 'bluez')
        alert = {'event': 'suspicious_activity', 'family': 'test', 'label': 'Test',
                 'observations': 20, 'distinct_payloads': 8, 'evidence_limit': 'unconfirmed'}
        with patch.object(watch, 'notify', side_effect=OSError('private notification error')):
            sink.alert(alert)
        self.assertIn('notifications_unavailable', run.limits)
        self.assertEqual(len(run.value['events']), 1)

    def test_background_command_has_bounded_lifetime_and_no_shell(self):
        value = operations.checked(plan(monitor={'notify': True}, limits={'monitor_seconds': 12}))
        with patch.object(watch.subprocess, 'run') as command, contextlib.redirect_stdout(io.StringIO()):
            command.return_value.returncode = 0
            watch.background('bt-audit', value, 'start')
        args, kwargs = command.call_args
        self.assertEqual(args[0][0], 'systemd-run')
        self.assertIn('--user', args[0])
        self.assertIn('--property=RuntimeMaxSec=42', args[0])
        self.assertIn('--notify', args[0])
        self.assertNotIn('--background', args[0])
        self.assertFalse(kwargs.get('shell', False))

    def test_bluez_rejects_non_octet_values_before_converting_or_allocating(self):
        for value in (3, True, 'private', [0] * 1651, [256], [-1], [True]):
            with self.subTest(value=type(value).__name__), self.assertRaises(ValueError):
                watch.information({'ManufacturerData': {6: value}})
        info = watch.information({'ManufacturerData': {6: [3, 0, 128]}})
        self.assertEqual(info['makers'][6], b'\x03\x00\x80')

    def test_bluez_cancellation_releases_listeners_and_owned_discovery(self):
        bus = FakeBus()
        bus.wait = lambda *_: (_ for _ in ()).throw(KeyboardInterrupt())
        code, result, place = self.execute(bus)
        self.assertEqual((code, result['execution'], result['reason']), (130, 'interrupted', 'stopped'))
        self.assertFalse(bus.listeners)
        self.assertIn('StopDiscovery', bus.names())
        self.assertEqual(result['cleanup']['status'], 'restored')
        self.assertFalse(place.runtime.locks)

    def test_bluez_cleanup_failure_is_reported_without_private_error_text(self):
        bus = FakeBus()
        bus.wait = lambda *_: False
        bus.refuse['StopDiscovery'] = 'Failed'
        code, result, place = self.execute(bus)
        self.assertEqual(code, 1)
        self.assertEqual(result['cleanup']['status'], 'failed')
        self.assertFalse(bus.listeners)
        self.assertFalse(place.runtime.locks)

    def test_whad_delivers_real_listener_observations_and_stops_its_worker(self):
        with Receiver([advertisement(b'A'), advertisement(b'B')]) as receiver:
            code, result, place = self.execute(backend='whad')
            self.assertEqual(code, 0)
            self.assertEqual(result['cleanup']['status'], 'restored')
            summary = next(event for event in result['events'] if event['event'] == 'monitor_summary')
            self.assertEqual((summary['observations'], summary['backend']), (2, 'whad'))
            self.assertEqual(receiver.actions.count('stop'), 1)
            self.assertEqual(receiver.actions.count('close'), 1)
            self.assertIn(('synchronous', False), receiver.actions)
            self.assertIsNone(whad_lifetime._active)
            self.assertFalse(place.runtime.locks)
            self.assertNotIn('ABCDEF', json.dumps(result))
            self.assertNotIn('46:45:44:43:42:41', json.dumps(result))

    def test_whad_receive_failure_is_sanitized_and_resources_are_released(self):
        with Receiver(receive_error=OSError('PRIVATE-RADIO-PAYLOAD')) as receiver:
            code, result, place = self.execute(backend='whad')
            self.assertEqual((code, result['reason']), (3, 'monitor_receiver_stopped'))
            self.assertNotIn('PRIVATE', json.dumps(result) + place.text)
            self.assertEqual(result['cleanup']['status'], 'restored')
            self.assertEqual(receiver.actions.count('stop'), 1)
            self.assertIsNone(whad_lifetime._active)

    def test_whad_start_failure_survives_failed_cleanup(self):
        timeout = type('WhadDeviceTimeout', (Exception,), {})('PRIVATE-PORT')
        with Receiver(start_error=timeout, close_error=OSError('PRIVATE-CLOSE')):
            code, result, place = self.execute(backend='whad')
            self.assertEqual(code, 1)
            self.assertEqual(result['reason'], 'whad_scanner_init_timeout')
            self.assertEqual(result['cleanup']['status'], 'failed')
            self.assertNotIn('PRIVATE', json.dumps(result) + place.text)
            self.assertFalse(place.runtime.locks)

    def test_whad_explicit_start_refusal_is_not_reported_as_ready_monitor(self):
        with Receiver(start_result=False) as receiver:
            code, result, place = self.execute(backend='whad')
            self.assertEqual((code, result['reason']), (3, 'whad_scanner_init_refused'))
            self.assertEqual(result['cleanup']['status'], 'restored')
            self.assertEqual(receiver.actions.count('stop'), 1)
            self.assertIsNone(whad_lifetime._active)
            self.assertFalse(place.runtime.locks)

    def test_whad_cancel_survives_failed_cleanup(self):
        with Receiver(close_error=OSError('PRIVATE-CLOSE')) as receiver:
            def cancellation():
                if receiver.started.is_set():
                    raise KeyboardInterrupt()
            with patch.object(watch.lifecycle, 'go_on', cancellation):
                code, result, place = self.execute(backend='whad')
            self.assertEqual(code, 1)
            self.assertEqual((result['execution'], result['reason']), ('interrupted', 'stopped'))
            self.assertEqual(result['cleanup']['status'], 'failed')
            self.assertFalse(place.runtime.locks)

    def test_whad_worker_start_failure_releases_owner_without_joining_unstarted_thread(self):
        real_thread = threading.Thread
        class Unstarted:
            def start(self):
                raise RuntimeError('PRIVATE-THREAD')
            def join(self, *_):
                raise RuntimeError('cannot join before started')
        def thread(*args, **kwargs):
            return Unstarted() if kwargs.get('target') is watch.radio.listen else real_thread(*args, **kwargs)
        with Receiver(), patch.object(watch.threading, 'Thread', thread):
            code, result, place = self.execute(backend='whad')
            self.assertEqual((code, result['reason']), (3, 'monitor_worker_start_failed'))
            self.assertEqual(result['cleanup']['status'], 'restored')
            self.assertIsNone(whad_lifetime._active)
            self.assertNotIn('PRIVATE', place.text)

    def test_whad_cancellation_after_native_thread_start_still_joins_owned_worker(self):
        real_thread, gate, workers = threading.Thread, threading.Event(), []
        class InterruptedStart:
            def __init__(self):
                self.thread = real_thread(target=lambda: gate.wait(1), daemon=True)
                workers.append(self.thread)
            @property
            def ident(self):
                return self.thread.ident
            def start(self):
                self.thread.start()
                raise KeyboardInterrupt()
            def join(self, seconds=None):
                self.thread.join(seconds)
        def thread(*args, **kwargs):
            return InterruptedStart() if kwargs.get('target') is watch.radio.listen else real_thread(*args, **kwargs)
        timer = threading.Timer(.05, gate.set)
        with Receiver(), patch.object(watch.threading, 'Thread', thread):
            timer.start()
            try:
                code, result, _ = self.execute(backend='whad')
                self.assertEqual((code, result['execution']), (130, 'interrupted'))
                self.assertFalse(workers[0].is_alive(), 'cleanup must join even when start was interrupted')
                self.assertIsNone(whad_lifetime._active)
            finally:
                gate.set()
                workers[0].join(1)
                timer.join()

    def test_background_backend_tool_mapping_is_validated_before_subprocess(self):
        value = operations.checked(plan())
        for tool in ('../../private', 'ble-radio'):
            with self.subTest(tool=tool), patch.object(watch.subprocess, 'run') as command:
                with self.assertRaises(Invalid):
                    watch.background(tool, value, 'start')
                command.assert_not_called()

    def test_background_whad_uses_whad_python_and_revalidates_serialized_settings(self):
        value = operations.checked(plan(backend='whad'))
        with patch.object(watch.subprocess, 'run') as command, contextlib.redirect_stdout(io.StringIO()):
            command.return_value.returncode = 0
            watch.background('ble-radio', value, 'start')
        arguments = command.call_args.args[0]
        self.assertIn('/opt/whad/bin/python', arguments)
        self.assertTrue(any(argument.endswith('/ble-radio.py') for argument in arguments))
        value['monitor']['window_seconds'] = 0
        with patch.object(watch.subprocess, 'run') as command, self.assertRaises(Invalid):
            watch.background('ble-radio', value, 'start')
        command.assert_not_called()

    def test_background_manager_failures_omit_captured_private_diagnostics(self):
        value = operations.checked(plan())
        for error in (OSError('PRIVATE-PATH'), subprocess.TimeoutExpired('PRIVATE-COMMAND', 15)):
            with self.subTest(error=type(error).__name__), patch.object(watch.subprocess, 'run', side_effect=error):
                with self.assertRaises(Unavailable) as raised:
                    watch.background('bt-audit', value, 'start')
                self.assertNotIn('PRIVATE', str(raised.exception))
        response = types.SimpleNamespace(returncode=1, stdout='PRIVATE-OUTPUT', stderr='PRIVATE-ERROR')
        with patch.object(watch.subprocess, 'run', return_value=response):
            with self.assertRaises(Unavailable) as raised:
                watch.background('bt-audit', value, 'status')
            self.assertNotIn('PRIVATE', str(raised.exception))

    def test_background_status_prints_only_expected_properties(self):
        value = operations.checked(plan())
        response = types.SimpleNamespace(returncode=0, stdout='ActiveState=active\nSubState=running\nResult=success\n')
        with patch.object(watch.subprocess, 'run', return_value=response), contextlib.redirect_stdout(io.StringIO()) as output:
            watch.background('bt-audit', value, 'status')
        self.assertIn('ActiveState=active', output.getvalue())
        response.stdout = 'ActiveState=active\nSubState=running\nResult=success\nPRIVATE-UNEXPECTED\n'
        with patch.object(watch.subprocess, 'run', return_value=response), contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(Unavailable):
                watch.background('bt-audit', value, 'status')
        self.assertNotIn('PRIVATE', output.getvalue())


if __name__ == '__main__':
    unittest.main()
