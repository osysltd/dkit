"""Acknowledged public BLE Stop, including the SDK Central's lost return value.

Independent interface models and the actual Owner/Client/assessment are used;
no WHAD package, serial endpoint or radio is accessed.
"""
import pathlib
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import assessment, gatt, lifecycle, operations, whad_backend, whad_lifetime
from lib.bluetooth.problems import Busy, Gone, Problem, Unavailable

PEER = '00:00:5E:00:53:01'


class CommandResult:
    pass


class Success(CommandResult):
    pass


class Device:
    info = None

    def __init__(self, trace, answers=None):
        self.trace, self.answers, self.stops = trace, list(answers or [True]), 0
        self.hub = types.SimpleNamespace(ble=types.SimpleNamespace(create_stop=lambda: 'stop'))

    def send_command(self, command, keep=None):
        assert command == 'stop'
        self.stops += 1
        self.trace.append('stop')
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return Success() if answer else CommandResult()

    def close(self):
        self.trace.append('device_close')


class PublicBLE:
    """Model the public started/Stop contract, not SDK implementation details."""
    def __init__(self, device):
        self.device, self.hub, self.running = device, device.hub, False
        self.references, self.base_stops, self.native_starts = ['trigger'], 0, 0

    @property
    def started(self):
        return self.running

    def send_command(self, command, keep=None):
        return self.device.send_command(command, keep=keep)

    def start(self):
        if not self.running:
            self.device.trace.append('start')
            self.native_starts += 1
        self.running = True
        return True

    def stop(self):
        self.base_stops += 1
        if not self.running:
            return True
        acknowledged = isinstance(self.send_command('stop'), Success)
        if acknowledged:
            self.running = False
            self.references.clear()
        return acknowledged


class Central(PublicBLE):
    """The SDK override discards the public base method's return value."""
    def __init__(self, device):
        super().__init__(device)
        self.connect_calls, self.connect_errors = 0, []

    def stop(self):
        super().stop()

    def connect(self, address, **options):
        self.device.trace.append('connect')
        self.connect_calls += 1
        if self.connect_errors:
            raise self.connect_errors.pop(0)
        return types.SimpleNamespace(get_mtu=lambda: 23, disconnect=self.disconnect)

    def disconnect(self):
        self.device.trace.append('disconnect')
        return True

    can_be_central = lambda self: True
    can_be_peripheral = can_scan = can_sniff_new_connection = lambda self: False
    can_send = support_raw_pdu = can_reactive_jam = lambda self: False


class StopTests(unittest.TestCase):
    def setUp(self):
        self.trace, self.owners = [], []
        helpers, results = types.ModuleType('whad.helpers'), types.ModuleType('whad.hub.generic.cmdresult')
        helpers.message_filter = lambda result: result
        results.CommandResult, results.Success = CommandResult, Success
        self.api = types.SimpleNamespace(BLE=PublicBLE, Central=Central)
        self.patches = [patch.object(whad_lifetime.port, 'hold'),
                        patch.object(whad_lifetime.port, 'release', side_effect=lambda owner: self.trace.append('release')),
                        patch.object(whad_backend, 'library', return_value=self.api),
                        patch.dict(sys.modules, {'whad.helpers': helpers, 'whad.hub.generic.cmdresult': results})]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for owner in self.owners:
            try:
                owner.close(seconds=.2)
            except Problem:
                pass
        # Refused-stop cases intentionally quarantine an entirely fake device.
        whad_lifetime._active = None
        for item in reversed(self.patches):
            item.stop()

    def owner(self, answers=None):
        owner = whad_lifetime.Owner()
        owner.device = Device(self.trace, answers)
        self.owners.append(owner)
        return owner

    def client(self, owner, *, errors=None):
        central = Central(owner.device)
        central.connect_errors = list(errors or [])
        self.api.Central = Mock(return_value=central)
        client = whad_backend.Client(PEER, False, device=lambda: owner)
        return client, central

    def test_started_public_base_stop_preserves_state_and_returns_refusal(self):
        device = Device(self.trace, [False, True])
        central = Central(device)
        central.start()
        self.assertIs(whad_backend.stop_acknowledged(central), False)
        self.assertTrue(central.started)
        self.assertEqual(central.references, ['trigger'])
        self.assertEqual((device.stops, central.base_stops), (1, 1))
        self.assertIs(whad_backend.stop_acknowledged(central), True)
        self.assertFalse(central.started)
        self.assertEqual(central.references, [])
        self.assertEqual((device.stops, central.base_stops), (2, 2))

    def test_not_started_requires_one_unconditional_ack_without_starting(self):
        for accepted in (False, True):
            device = Device(self.trace, [accepted])
            central = Central(device)
            self.assertIs(whad_backend.stop_acknowledged(central), accepted)
            self.assertEqual((device.stops, central.base_stops, central.native_starts), (1, 0, 0))
            self.assertFalse(central.started)

    def test_client_close_refused_stop_is_failed_and_quarantines(self):
        owner = self.owner([False])
        client, central = self.client(owner)
        with self.assertRaises(Problem) as failure:
            client.close()
        self.assertEqual(failure.exception.reason, 'dongle_cleanup_failed')
        self.assertFalse(owner.closed)
        self.assertTrue(central.started)
        self.assertEqual(owner.device.stops, 1)
        self.assertIn('device_close', self.trace)
        with self.assertRaises(Busy):
            whad_lifetime.Owner()

    def test_client_close_acknowledgement_keeps_exactly_one_stop(self):
        owner = self.owner()
        client, central = self.client(owner)
        client.close()
        self.assertTrue(owner.closed)
        self.assertFalse(central.started)
        self.assertEqual(owner.device.stops, 1)
        self.assertEqual(self.trace[-4:], ['disconnect', 'stop', 'release', 'device_close'])
        client.close()
        self.assertEqual(owner.device.stops, 1)

    def test_retry_uses_acknowledged_stop_and_a_fresh_native_start(self):
        owner = self.owner()
        client, central = self.client(owner, errors=[gatt.Lost()])
        self.assertEqual((central.connect_calls, central.native_starts, central.base_stops), (2, 2, 1))
        self.assertEqual(self.trace, ['start', 'connect', 'stop', 'start', 'connect'])
        client.close()

    def test_retry_refusal_never_starts_or_connects_again(self):
        owner = self.owner([False])
        central = Central(owner.device)
        central.connect_errors = [gatt.Lost()]
        self.api.Central = Mock(return_value=central)
        with self.assertRaises(Problem):
            whad_backend.Client(PEER, False, device=lambda: owner)
        self.assertEqual((central.connect_calls, central.native_starts), (1, 1))
        self.assertTrue(central.started)
        self.assertFalse(owner.closed)

    def test_reconnect_refusal_retains_generation_and_never_opens_again(self):
        owner = self.owner([False])
        client, central = self.client(owner)
        with self.assertRaises(Problem):
            client.reconnect()
        self.assertEqual(client.generation, 0)
        self.assertEqual((central.connect_calls, central.native_starts), (1, 1))
        self.assertTrue(central.started)

    def test_reconnect_success_keeps_public_started_transitions(self):
        owner = self.owner()
        client, central = self.client(owner)
        client.reconnect()
        self.assertEqual(client.generation, 1)
        self.assertEqual((central.connect_calls, central.native_starts), (2, 2))
        self.assertTrue(central.started)
        client.close()
        self.assertFalse(central.started)

    def test_capability_cleanup_requires_ack_even_without_start(self):
        for accepted in (False, True):
            with self.subTest(accepted=accepted):
                owner = self.owner([accepted])
                if accepted:
                    self.assertEqual(whad_backend.abilities(device=lambda: owner), {'central'})
                    self.assertTrue(owner.closed)
                else:
                    with self.assertRaises(Problem) as failure:
                        whad_backend.abilities(device=lambda: owner)
                    self.assertEqual(failure.exception.bluetooth_cleanup_failure, 'dongle')
                    self.assertFalse(owner.closed)
                self.assertEqual(owner.device.stops, 1)
                whad_lifetime._active = None

    def test_packet_buffer_capabilities_come_from_discovered_exact_identity(self):
        from lib.bluetooth import rf_packets
        for repaired in (False, True):
            with self.subTest(repaired=repaired):
                owner = self.owner()
                owner.device.info = types.SimpleNamespace(version_str='1.1.6', whad_version=2,
                    fw_author='Romain Cayre', fw_url=rf_packets.DKIT_FIRMWARE_URL if repaired else
                    'https://github.com/whad-team/butterfly')
                with patch.object(rf_packets, 'capable', return_value=True):
                    found = whad_backend.abilities(device=lambda: owner)
                for transport in rf_packets.DOMAINS:
                    self.assertIn('rf_%s_packets' % transport, found)
                    self.assertEqual('rf_%s_buffers' % transport in found, repaired)
                self.assertTrue(owner.closed)

    def test_failed_constructor_uses_device_stop_and_preserves_sanitized_primary(self):
        owner = self.owner()
        original = type('WhadDeviceTimeout', (Exception,), {})('PRIVATE-TRANSPORT')
        self.api.Central = Mock(side_effect=original)
        with self.assertRaises(Unavailable) as failure:
            whad_backend.Client(PEER, False, device=lambda: owner)
        self.assertEqual(failure.exception.reason, 'whad_central_init_timeout')
        self.assertNotIn('PRIVATE', str(failure.exception))
        self.assertEqual(owner.device.stops, 1)
        self.assertTrue(owner.closed)

    def test_partial_constructor_stop_failure_preserves_cancellation_or_primary(self):
        timeout = type('WhadDeviceTimeout', (Exception,), {})('PRIVATE-TRANSPORT')
        for original in (timeout, KeyboardInterrupt(), EOFError()):
            with self.subTest(original=type(original).__name__):
                owner = self.owner([False])
                self.api.Central = Mock(side_effect=original)
                expected = type(original) if isinstance(original, (KeyboardInterrupt, EOFError)) else Problem
                with self.assertRaises(expected) as failure:
                    whad_backend.Client(PEER, False, device=lambda: owner)
                self.assertEqual(failure.exception.bluetooth_cleanup_failure, 'dongle')
                self.assertNotIn('PRIVATE', str(failure.exception))
                if expected is not Problem:
                    self.assertIs(failure.exception, original)
                self.assertFalse(owner.closed)
                self.assertEqual(owner.device.stops, 1)
                whad_lifetime._active = None

    def test_transport_stop_error_never_leaks_private_text_or_reports_closed(self):
        owner = self.owner([OSError('PRIVATE-TRANSPORT')])
        client, central = self.client(owner)
        with self.assertRaises(Problem) as failure:
            client.close()
        self.assertNotIn('PRIVATE', str(failure.exception))
        self.assertTrue(central.started)
        self.assertFalse(owner.closed)

    def peripheral_modules(self):
        declarations = {
            'whad.ble.exceptions': {'HookReturnGattError': type('HookError', (Exception,), {}),
                                    'HookReturnValue': type('HookValue', (Exception,), {})},
            'whad.ble.profile': {'GenericProfile': object,
                                 'Characteristic': lambda uuid, **options: types.SimpleNamespace(value_handle=3, **options),
                                 'PrimaryService': lambda uuid, **values: types.SimpleNamespace(**values)},
            'whad.ble.profile.attribute': {'UUID': lambda value: value},
            'whad.ble.profile.advdata': {name: lambda *values: values for name in (
                'AdvCompleteLocalName', 'AdvCompServiceUuid16List', 'AdvCompServiceUuid128List', 'AdvDataFieldList', 'AdvFlagsField')}}
        modules = {}
        for name, members in declarations.items():
            module = types.ModuleType(name)
            module.__dict__.update(members)
            modules[name] = module
        return patch.dict(sys.modules, modules)

    def peripheral_plan(self):
        return {'fixture': {'name': 'DKIT', 'authorized': [], 'advertise': [],
                             'services': [{'uuid': '180f', 'characteristics': [
                                 {'id': 'probe', 'uuid': '2a19', 'properties': ['read'], 'value': '00'}]}]},
                'peers': [{'address': PEER, 'address_type': 'public'}]}

    def test_peripheral_announce_and_close_use_public_acknowledged_stop(self):
        for accepted in (False, True):
            with self.subTest(accepted=accepted):
                owner, closing = self.owner([accepted]), []

                class Peripheral(PublicBLE):
                    def __init__(self, device, **options):
                        super().__init__(device)

                    def enable_scan_mode(self):
                        self.device.trace.append('scan_mode')
                        return True

                    def enable_peripheral_mode(self, **options):
                        self.device.trace.append('peripheral_mode')
                        return True

                self.api.Peripheral = Peripheral
                run = types.SimpleNamespace(close_with=lambda name, action: closing.append(action))
                with self.peripheral_modules():
                    if accepted:
                        whad_backend.serve(run, self.peripheral_plan(), say=lambda _: None,
                                           exercise=lambda: None, device=lambda: owner)
                        closing[0]()
                        self.assertTrue(owner.closed)
                        self.assertEqual(owner.device.stops, 3)
                    else:
                        with self.assertRaises(Gone) as failure:
                            whad_backend.serve(run, self.peripheral_plan(), say=lambda _: None,
                                               exercise=lambda: None, device=lambda: owner)
                        self.assertEqual(failure.exception.reason, 'dongle_lost')
                        self.assertNotIn('scan_mode', self.trace)
                        with self.assertRaises(Problem):
                            closing[0]()
                        self.assertFalse(owner.closed)
                        self.assertEqual(owner.device.stops, 2)
                whad_lifetime._active = None
                self.trace.clear()

    def test_failed_peripheral_constructor_cleanup_stops_owned_device(self):
        owner, closing = self.owner(), []
        original = type('WhadDeviceTimeout', (Exception,), {})('PRIVATE-TRANSPORT')
        self.api.Peripheral = Mock(side_effect=original)
        run = types.SimpleNamespace(close_with=lambda name, action: closing.append(action))
        with self.peripheral_modules():
            with self.assertRaises(Unavailable) as failure:
                whad_backend.serve(run, self.peripheral_plan(), say=lambda _: None,
                                   exercise=lambda: None, device=lambda: owner)
            closing[0]()
        self.assertEqual(failure.exception.reason, 'whad_peripheral_init_timeout')
        self.assertEqual(owner.device.stops, 1)
        self.assertTrue(owner.closed)

    def test_pending_call_finishes_before_stop_and_refusal_remains_quarantined(self):
        release, started = threading.Event(), threading.Event()
        owner = self.owner([False])
        client, central = self.client(owner)

        def pending():
            self.trace.append('worker_started')
            started.set()
            release.wait(2)
            self.trace.append('worker_finished')
        original_close = owner.close
        try:
            with self.assertRaises(gatt.NoAnswer):
                owner.call(pending, .01)
            self.assertTrue(started.is_set())
            with patch.object(owner, 'close', side_effect=lambda *actions: original_close(*actions, seconds=.01)):
                with self.assertRaises(Problem):
                    client.close()
            self.assertNotIn('stop', self.trace)
            with self.assertRaises(Busy):
                whad_lifetime.Owner()
        finally:
            release.set()
        with self.assertRaises(Problem):
            original_close(seconds=2)
        self.assertLess(self.trace.index('worker_finished'), self.trace.index('stop'))
        self.assertFalse(owner.closed)
        self.assertTrue(central.started)

    def test_actual_assessment_cannot_report_restored_after_refused_stop(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan = operations.checked(operations.draft('inventory', 'le', 'whad', [(PEER, 'public')]))
            runtime = lifecycle.Runtime(str(pathlib.Path(temporary) / 'runtime'))
            owner = self.owner([False])
            client, _ = self.client(owner)
            with assessment.Run('ble-radio', plan, temporary, runtime, [('uart0', 'control')], say=lambda _: None) as record:
                record.close_with('connection', client.close)
            self.assertEqual(record.code, 1)
            self.assertEqual(record.value['cleanup']['status'], 'failed')
            self.assertEqual(record.value['cleanup']['resources'][0]['state'], 'failed')
            self.assertTrue(record.session.ended)
            self.assertEqual(runtime.locks, {})
            self.assertEqual(assessment.check(record.value), record.value)


if __name__ == '__main__':
    unittest.main()
