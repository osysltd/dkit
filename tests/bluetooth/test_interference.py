"""Bounded reactive-mode transport tests; no WHAD import, device or RF activity."""
from pathlib import Path
import sys
import threading
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import gatt, interference, port, whad_lifetime
from lib.bluetooth.problems import Invalid, Problem, Unavailable


def spec(**more):
    return {'channel': 37, 'pattern': 'a1b2c3d4', 'position': 10, **more}


class Success:
    pass


class CommandResult:
    pass


class Record:
    def __init__(self):
        self.value = {'events': [], 'limitations': []}
        self.closing, self.text = [], []

    def limit(self, name):
        if name not in self.value['limitations']:
            self.value['limitations'].append(name)

    def save(self):
        pass

    def close_with(self, name, action):
        self.closing.append((name, action))

    def say(self, text):
        self.text.append(text)


class Connector:
    def __init__(self):
        self.actions = []
        self.supported = self.configured = self.started = True
        self.stop_results = []
        self.error = None
        self.hub = types.SimpleNamespace(ble=types.SimpleNamespace(create_stop=lambda: ('stop',)))

    def can_reactive_jam(self):
        self.actions.append('capability')
        return self.supported

    def reactive_jam(self, pattern, position=0, channel=37):
        self.actions.append(('configure', pattern, position, channel))
        if self.error == 'configure':
            raise OSError('PRIVATE-DEVICE')
        return self.configured

    def start(self):
        self.actions.append('start')
        if self.error == 'start':
            raise gatt.NoAnswer()
        return self.started

    def stop(self):
        raise AssertionError('The WHAD guarded stop must not be used.')

    def send_command(self, message, keep):
        self.actions.append('stop')
        assert message == ('stop',) and keep is CommandResult
        answer = self.stop_results.pop(0) if self.stop_results else Success()
        if isinstance(answer, BaseException):
            raise answer
        return answer


class Owner:
    def __init__(self, connector):
        self.connector = connector
        self.device = object()
        self.closed = False
        self.close_calls = 0

    def call(self, action, _seconds):
        return action()

    def close(self, *before):
        self.close_calls += 1
        if self.closed:
            return
        for action in before:
            if action() is False:
                raise Problem('Stop refused.', 'dongle_cleanup_failed')
        self.closed = True


class Clock:
    def __init__(self):
        self.now = 0

    def __call__(self):
        return self.now

    def wait(self, seconds):
        self.now += seconds


class Interference(unittest.TestCase):
    def context(self, **more):
        plan = {'scenario': 'interference', 'transport': 'le', 'backend': 'whad', 'role': 'observer',
                'peers': [], 'consent': ['interference'], 'interference': spec(),
                'limits': {'interference_seconds': 1}, **more}
        return types.SimpleNamespace(plan=plan, run=Record())

    def execute(self, context=None, connector=None, wait=None):
        context, connector = context or self.context(), connector or Connector()
        owner, clock = Owner(connector), Clock()
        factory = lambda _device: connector
        with patch.object(interference, 'library', return_value=(factory, CommandResult, Success, lambda value: value)):
            interference.run(context, device=lambda: owner, clock=clock, wait=wait or clock.wait)
        return context.run, owner, connector, clock

    def test_strict_schema_channel_position_and_exact_nontrivial_pattern(self):
        self.assertEqual(interference.checked(spec(pattern='A1B2C3D4')), spec())
        for channel in (37, 38, 39):
            self.assertEqual(interference.checked(spec(channel=channel))['channel'], channel)
        for position in (0, 35):
            self.assertEqual(interference.checked(spec(position=position))['position'], position)
        bad = [spec(channel=36), spec(channel=40), spec(channel=True), spec(position=-1),
               spec(position=36), spec(position=True), spec(pattern=''), spec(pattern='aa'),
               spec(pattern='aabbccddee'), spec(pattern='not hex!'), spec(pattern='00000000'),
               spec(pattern='ffffffff'), spec(pattern='abababab'), spec(pattern='8e89bed6'),
               spec(pattern='d6be898e'), {**spec(), 'wideband': True}]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(Invalid):
                interference.checked(value)

    def test_invalid_plan_backend_duration_or_consent_never_acquires_device(self):
        for changes, error in (({'backend': 'bluez'}, Unavailable), ({'consent': []}, Invalid),
                               ({'role': 'client'}, Invalid), ({'transport': 'classic'}, Invalid),
                               ({'limits': {'interference_seconds': 0}}, Invalid),
                               ({'limits': {'interference_seconds': 11}}, Invalid),
                               ({'interference': spec(pattern='00000000')}, Invalid)):
            with self.subTest(changes=changes), self.assertRaises(error):
                interference.run(self.context(**changes), device=lambda: self.fail('device acquired'))

    def test_success_records_acknowledgements_but_never_claims_receiver_effect(self):
        record, owner, connector, clock = self.execute()
        self.assertEqual(connector.actions, ['capability', 'stop', ('configure', bytes.fromhex('a1b2c3d4'), 10, 37),
                                             'start', 'stop'])
        self.assertTrue(owner.closed)
        self.assertAlmostEqual(clock.now, 1)
        self.assertIn('receiver_effect_unverified', record.value['limitations'])
        self.assertIn('reactive_filter_four_bytes', record.value['limitations'])
        self.assertIn('peer_isolation_unverified', record.value['limitations'])
        self.assertIn('host_managed_rf_deadline', record.value['limitations'])
        self.assertIn('reactive_position_whitening_only', record.value['limitations'])
        results = [event['result'] for event in record.value['events']]
        self.assertIn('configured', results)
        self.assertIn('start_acknowledged', results)
        self.assertIn('stop_acknowledged', results)
        self.assertNotIn('jammed', str(record.value))
        record.closing[0][1]()
        self.assertEqual(connector.actions.count('stop'), 2)

    def test_unsupported_capability_never_configures_or_starts(self):
        connector = Connector()
        connector.supported = False
        with self.assertRaises(Unavailable) as raised:
            self.execute(connector=connector)
        self.assertEqual(raised.exception.reason, 'interference_not_in_firmware')
        self.assertNotIn('start', connector.actions)
        self.assertFalse(any(isinstance(action, tuple) and action[0] == 'configure' for action in connector.actions))

    def test_configure_refusal_or_exception_still_sends_unconditional_stop(self):
        for mode in ('refuse', 'error'):
            connector = Connector()
            connector.configured = mode != 'refuse'
            connector.error = 'configure' if mode == 'error' else None
            with self.subTest(mode=mode), self.assertRaises(Unavailable) as raised:
                self.execute(connector=connector)
            self.assertNotIn('PRIVATE-DEVICE', str(raised.exception))
            self.assertEqual(connector.actions[-1], 'stop')
            self.assertNotIn('start', connector.actions)

    def test_start_refusal_or_timeout_does_not_skip_stop(self):
        for mode in ('refuse', 'timeout'):
            connector, context = Connector(), self.context()
            connector.started = mode != 'refuse'
            connector.error = 'start' if mode == 'timeout' else None
            with self.subTest(mode=mode), self.assertRaises(Unavailable):
                self.execute(context, connector)
            self.assertEqual(connector.actions[-1], 'stop')
            self.assertIn('interference_start_unconfirmed', context.run.value['limitations'])

    def test_cancellation_stops_before_propagating_and_cleanup_is_idempotent(self):
        context, connector = self.context(), Connector()
        with self.assertRaises(KeyboardInterrupt):
            self.execute(context, connector, wait=lambda _: (_ for _ in ()).throw(KeyboardInterrupt()))
        self.assertEqual(connector.actions[-1], 'stop')
        context.run.closing[0][1]()
        self.assertEqual(connector.actions.count('stop'), 2)

    def test_cleanup_refusal_is_failure_and_does_not_become_success(self):
        connector = Connector()
        connector.stop_results = [Success(), object()]
        with self.assertRaises(Problem):
            self.execute(connector=connector)
        self.assertEqual(connector.actions[-1], 'stop')

    def test_storage_failure_prevents_radio_acquisition(self):
        context = self.context()
        context.run.save = lambda: (_ for _ in ()).throw(OSError('save failed'))
        with self.assertRaises(OSError):
            interference.run(context, device=lambda: self.fail('device acquired'))

    def test_connector_failure_is_sanitized_and_releases_its_owner(self):
        context, connector = self.context(), Connector()
        owner = Owner(connector)
        def fail(_):
            raise RuntimeError('PRIVATE-DEVICE')
        with patch.object(interference, 'library', return_value=(fail, CommandResult, Success, lambda value: value)):
            with self.assertRaises(Unavailable) as raised:
                interference.run(context, device=lambda: owner)
        self.assertEqual(raised.exception.reason, 'interference_initialize_failed')
        self.assertNotIn('PRIVATE-DEVICE', str(raised.exception))
        self.assertTrue(owner.closed)
        self.assertEqual(connector.actions, [])

    def test_failed_real_owner_stop_remains_failed_on_assessment_cleanup(self):
        context, connector, clock = self.context(), Connector(), Clock()
        connector.stop_results = [Success(), object()]
        def open_owner():
            owner = whad_lifetime.Owner()
            owner.device = types.SimpleNamespace(close=lambda: None)
            return owner
        with patch.object(port, '_open', lambda: iter(())), \
             patch.object(interference, 'library', return_value=(lambda _: connector, CommandResult, Success, lambda value: value)):
            try:
                with self.assertRaises(Problem):
                    interference.run(context, device=open_owner, clock=clock, wait=clock.wait)
                with self.assertRaises(Problem):
                    context.run.closing[0][1]()
                self.assertEqual(connector.actions.count('stop'), 2)
                self.assertFalse(any(event['result'] == 'stop_acknowledged' for event in context.run.value['events']))
            finally:
                whad_lifetime._active = None  # Release the failed synthetic owner only.

    def test_start_response_latency_counts_against_the_total_deadline(self):
        context, connector, clock = self.context(), Connector(), Clock()
        owner = Owner(connector)
        def delayed_start():
            connector.actions.append('start')
            clock.now += 2
            return True
        connector.start = delayed_start
        with patch.object(interference, 'library', return_value=(lambda _: connector, CommandResult, Success, lambda value: value)):
            interference.run(context, device=lambda: owner, clock=clock,
                             wait=lambda _: self.fail('wait after deadline'))
        self.assertEqual(connector.actions[-1], 'stop')

    def test_configuration_activation_and_latency_already_consume_rf_deadline(self):
        context, connector, clock = self.context(), Connector(), Clock()
        owner = Owner(connector)
        configure = connector.reactive_jam
        def delayed_configuration(*args, **kwargs):
            result = configure(*args, **kwargs)
            clock.now += 2
            return result
        connector.reactive_jam = delayed_configuration
        with patch.object(interference, 'library', return_value=(lambda _: connector, CommandResult, Success, lambda value: value)):
            with self.assertRaises(Unavailable):
                interference.run(context, device=lambda: owner, clock=clock,
                                 wait=lambda _: self.fail('wait after deadline'))
        self.assertNotIn('start', connector.actions)
        self.assertEqual(connector.actions[-1], 'stop')
        self.assertEqual(context.run.value['events'][0]['result'], 'configure_requested')

    def test_stop_waits_for_a_timed_out_start_worker_before_releasing_device(self):
        connector, context, gate = Connector(), self.context(), threading.Event()
        released = []
        def delayed_start():
            connector.actions.append('start_pending')
            gate.wait(1)
            connector.actions.append('start_finished')
            return True
        connector.start = delayed_start
        def open_owner():
            owner = whad_lifetime.Owner()
            owner.device = types.SimpleNamespace(close=lambda: released.append('device'))
            return owner
        timer = threading.Timer(.05, gate.set)
        with patch.object(port, '_open', lambda: iter(())), \
             patch.object(interference, 'COMMAND_SECONDS', .01), \
             patch.object(interference, 'library', return_value=(lambda _: connector, CommandResult, Success, lambda value: value)):
            timer.start()
            try:
                with self.assertRaises(Unavailable):
                    interference.run(context, device=open_owner)
                self.assertEqual(connector.actions[-2:], ['start_finished', 'stop'])
                self.assertEqual(released, ['device'])
                self.assertIsNone(whad_lifetime._active)
            finally:
                gate.set()
                timer.join()


if __name__ == '__main__':
    unittest.main()
