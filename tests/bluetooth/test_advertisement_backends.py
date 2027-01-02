"""Legacy advertisement encodings and backend lifetime, without a real radio."""
import unittest
import threading
from types import SimpleNamespace
from unittest.mock import patch

from fake_bluez import FakeBus, Place
from lib.bluetooth import advertisement_backend as backend, advertisement_profiles as profiles, advertisements, advertising, ble, gatt, operations, port, scenarios, whad_lifetime
from lib.bluetooth.bluez_backend import BusError
from lib.bluetooth.problems import Invalid, Problem, Unavailable


def profile_value(profile, **more):
    required = {'lovespouse': {'command': '010203'},
                'apple-malformed': {'variant': 'truncated-action', 'action': 0, 'flags': 0}}
    return {'profile': profile, **required.get(profile, {}), **more}


class ProfileFrames(unittest.TestCase):
    def test_every_profile_fits_legacy_fields_and_carries_only_fixture_values(self):
        families = {'synthetic': 'dkit_test', 'swift-pair': 'swift_pair', 'fast-pair': 'fast_pair',
                    'apple-nearby-info': 'apple_continuity', 'apple-nearby-action': 'apple_continuity',
                    'apple-proximity-pair': 'apple_continuity', 'samsung-buds': 'samsung_easysetup',
                    'samsung-watch': 'samsung_easysetup', 'lovespouse': 'lovespouse'}
        for name in profiles.PROFILES:
            with self.subTest(profile=name):
                fixture = profiles.checked(profile_value(name))
                frame = profiles.frame(fixture, '12345678')
                self.assertLessEqual(len(frame['primary']), 31)
                other = profiles.frame(fixture, '87654321')
                if name == 'samsung-buds':
                    self.assertEqual(frame['primary'], other['primary'])
                else:
                    self.assertNotEqual(frame['primary'], other['primary'])
                self.assertNotEqual(frame['label'], other['label'])
                decoded = ble.advertised(frame['primary'])
                if name == 'name':
                    self.assertEqual(decoded['name'], 'DKITTEST-12345678')
                elif name == 'apple-malformed':
                    self.assertEqual(advertisements.classify(decoded), [])
                else:
                    self.assertIn(families[name], [item['family'] for item in advertisements.classify(decoded)])
                props = profiles.properties(fixture, 5, FakeBus().variant, '12345678')
                self.assertEqual(props['Type'], ('s', 'broadcast'))
                self.assertEqual(props['Timeout'], ('q', 5))
                self.assertNotIn('Discoverable', props)
                self.assertNotIn('Data', props)

    def test_proximity_pair_uses_all_31_bytes_without_flags_or_truncation(self):
        frame = profiles.frame(profiles.checked({'profile': 'apple-proximity-pair'}), '12345678')
        self.assertEqual(len(frame['primary']), 31)
        self.assertEqual(frame['primary'][0:4], bytes((30, 0xFF, 0x4C, 0)))
        self.assertEqual(frame['makers'][0x004C][0:2], bytes((7, 25)))
        self.assertEqual(len(frame['makers'][0x004C]), 27)

    def test_run_marker_and_utf8_bounds_are_checked_before_serialization(self):
        for profile in profiles.PROFILES:
            maximum = 12 if profile == 'swift-pair' else 8
            accepted = profiles.checked(profile_value(profile, name='é' * (maximum // 2)))
            self.assertLessEqual(len(profiles.frame(accepted, '12345678')['primary']), 31)
            with self.assertRaises(Invalid):
                profiles.checked(profile_value(profile, name='é' * (maximum // 2 + 1)))
        with self.assertRaises(ValueError):
            profiles.frame(profiles.checked({'profile': 'synthetic'}), '1234')

    def test_explicit_model_and_action_fields_keep_wire_semantics(self):
        fixtures = ({'profile': 'fast-pair', 'model': '123456'}, {'profile': 'samsung-buds', 'model': '123456'},
                    {'profile': 'samsung-watch', 'model': '12'},
                    {'profile': 'apple-proximity-pair', 'model': '1234', 'color': 9, 'state': 'tag'},
                    {'profile': 'apple-nearby-action', 'action': 9, 'flags': 0x40},
                    {'profile': 'apple-nearby-info', 'status': 3, 'action': 4, 'flags': 5})
        encoded = [profiles.frame(advertising.checked(value), '87654321') for value in fixtures]
        self.assertEqual(encoded[0]['data'][profiles.FAST_PAIR], bytes.fromhex('123456'))
        buds = encoded[1]['makers'][0x75]
        self.assertEqual(bytes((buds[10], buds[11], buds[13])), bytes.fromhex('123456'))
        self.assertEqual(encoded[2]['makers'][0x75][-1], 0x12)
        pair = encoded[3]['makers'][0x4C]
        self.assertEqual(pair[2:5], bytes((5, 0x12, 0x34)))
        self.assertEqual(pair[9], 9)
        self.assertEqual(len(pair), 27)
        self.assertEqual(encoded[4]['makers'][0x4C][:4], bytes((15, 5, 0x40, 9)))
        self.assertEqual(encoded[5]['makers'][0x4C][:4], bytes((16, 5, 0x34, 5)))
        for value in fixtures:
            checked = advertising.checked(value)
            self.assertEqual(next(advertising.schedule(checked, 1))[0], checked)

    def test_selectors_reject_wrong_sizes_types_and_unrelated_fields(self):
        for value in ({'profile': 'fast-pair', 'model': '1234'}, {'profile': 'samsung-watch', 'model': '1234'},
                      {'profile': 'synthetic', 'model': '12'}, {'profile': 'apple-nearby-action', 'action': True},
                      {'profile': 'apple-nearby-info', 'action': 16}, {'profile': 'apple-proximity-pair', 'color': -1},
                      {'profile': 'apple-proximity-pair', 'state': 'trusted'}):
            with self.subTest(value=value), self.assertRaises(Invalid):
                advertising.checked(value)


class Owner:
    def __init__(self, **info):
        self.events = []
        self.device = SimpleNamespace(info=SimpleNamespace(version_str='1.1.6', whad_version=2,
                                                          fw_author='Romain Cayre', fw_url='https://github.com/whad-team/butterfly'), events=self.events)
        for key, value in info.items():
            setattr(self.device.info, key, value)
        self.closed = False

    def call(self, action, _seconds):
        return action()

    def close(self, *before):
        if self.closed:
            return
        for action in before:
            if action() is False:
                raise Problem('Stop refused.', 'dongle_cleanup_failed')
        self.events.append('device_close')
        self.closed = True


class CommandResult:
    pass


class Success(CommandResult):
    pass


class Connector:
    def __init__(self, device):
        self.sent, self.refuse = [], None
        self.events = device.events
        self.hub = SimpleNamespace(ble=SimpleNamespace(create_stop=lambda: ('stop',)))
        self.stop_reply = Success()

    def can_send(self):
        return True

    def support_raw_pdu(self):
        return True

    def send_pdu(self, packet, **metadata):
        self.events.append('send')
        self.sent.append((bytes(packet), metadata))
        return len(self.sent) != self.refuse

    def send_command(self, command, keep):
        assert command == ('stop',) and keep is CommandResult
        self.events.append('stop')
        if isinstance(self.stop_reply, BaseException):
            raise self.stop_reply
        return self.stop_reply


class Clock:
    def __init__(self):
        self.now = 0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def wait(self, seconds, until=lambda: False):
        if until():
            return True
        self.sleep(seconds)
        return False


class BackendLifetime(unittest.TestCase):
    def test_exact_repaired_build_metadata_retains_advertising_and_requires_packet_metadata(self):
        url = ('https://github.com/whad-team/butterfly#dkit-'
               'd4480d8ffbdeb0949fe98affa371ff8552c8a5e04d6599e347b8e2481354253f')
        owner = Owner()
        owner.device.info.fw_url = url
        code, result, made, _, _ = self.execute(owner=owner)
        self.assertEqual(code, 0, result)
        self.assertTrue(made[0].link.sent)
        from lib.bluetooth import rf_packets
        for transport in rf_packets.DOMAINS:
            self.assertFalse(rf_packets.buffer_lifetime_qualified(transport))
        for rejected in (url + '0', url[:-1], url.replace('#dkit-', '#other-')):
            owner.device.info.fw_url = rejected
            self.assertFalse(backend.qualified_firmware(owner.device.info))

    def execute(self, selected='whad', *, ad=None, seconds=2, owner=None, bus=None, refuse=None, cancel=False, registration_delay=0):
        place, clock, bus = Place(), Clock(), bus or FakeBus()
        if cancel:
            def interrupted(_seconds):
                raise KeyboardInterrupt()
            clock.sleep = interrupted
        bus.wait = clock.wait
        if registration_delay:
            former = bus.on.get('RegisterAdvertisement', lambda *_: None)
            def register(*args):
                clock.sleep(registration_delay)
                return former(*args)
            bus.on['RegisterAdvertisement'] = register
        made, original = [], backend.Whad
        def create(context):
            unit = original(context, device=lambda: owner or Owner(), library=lambda: (Connector, bytes, 0, CommandResult, Success, lambda value: value))
            unit.link.refuse = refuse
            made.append(unit)
            return unit
        value = operations.checked(operations.draft('advertise', 'le', selected,
                                   advertisement=ad or {'profile': 'synthetic'}, consent=['emulation'],
                                   limits={'advertisement_seconds': seconds}))
        with patch.object(backend, 'Whad', side_effect=create), patch.object(advertising.time, 'monotonic', clock.time), \
             patch.object(advertising.time, 'sleep', clock.sleep):
            code, result = scenarios.execute(scenarios.Context('bt-emulate', value, place.data, place.say,
                                                              place.question, bus, bus, place.runtime))
        self.assertFalse(place.runtime.locks)
        self.assertFalse(bus.exports)
        return code, result, made, bus, clock

    def test_raw_backend_submits_only_nonconnectable_packets_on_qualified_metadata(self):
        code, result, made, _, clock = self.execute(seconds=1)
        self.assertEqual(code, 0)
        unit = made[0]
        self.assertTrue(unit.owner.closed)
        self.assertEqual(unit.owner.events[-2:], ['stop', 'device_close'])
        self.assertEqual(len(unit.link.sent), 6)
        for raw, metadata in unit.link.sent:
            self.assertEqual(raw[0], 0x42)
            self.assertEqual(raw[1], len(raw) - 2)
            self.assertEqual(raw[7] & 0xC0, 0xC0)
            self.assertEqual(metadata['direction'], 0)
            self.assertEqual(metadata['access_address'], 0x8E89BED6)
            self.assertNotIn('encrypt', metadata)
        self.assertEqual([meta['conn_handle'] for _, meta in unit.link.sent], [37, 38, 39] * 2)
        submitted = next(event for event in result['events'] if event['result'] == 'submitted')
        self.assertEqual(submitted['submissions'], 6)
        self.assertEqual(clock.now, 1)
        self.assertEqual(result['coverage'], 'partial')
        self.assertIn('raw_advertising_firmware_metadata_only', result['limitations'])

    def test_unqualified_firmware_never_submits_and_releases_its_owner(self):
        for change in ({'version_str': '1.1.7'}, {'fw_url': 'https://example.invalid'}, {'fw_author': 'other'}, {'whad_version': 1}):
            with self.subTest(info=change):
                owner = Owner(**change)
                code, result, made, bus, _ = self.execute('both', owner=owner)
                self.assertEqual((code, result['reason']), (3, 'advertisement_firmware_unqualified'))
                self.assertTrue(owner.closed)
                self.assertEqual(owner.events[-2:], ['stop', 'device_close'])
                self.assertEqual(made, [])
                self.assertNotIn('RegisterAdvertisement', bus.names())

    def test_dual_backend_uses_one_deadline_and_retains_partial_delivery_on_failure(self):
        code, result, made, bus, clock = self.execute('both', seconds=3, refuse=2)
        self.assertEqual((code, result['reason']), (3, 'advertisement_send_refused'))
        self.assertIn('UnregisterAdvertisement', bus.names())
        self.assertTrue(made[0].owner.closed)
        self.assertLess(clock.now, 3)
        submitted = next(event for event in result['events'] if event.get('backend') == 'whad')
        self.assertEqual(submitted['submissions'], 1)
        self.assertEqual(result['cleanup']['status'], 'restored')

    def test_cancel_after_submission_stops_both_and_records_acknowledged_stop(self):
        code, result, made, bus, _ = self.execute('both', seconds=2, cancel=True)
        self.assertEqual(code, 130)
        self.assertIn('UnregisterAdvertisement', bus.names())
        self.assertEqual(made[0].owner.events[-2:], ['stop', 'device_close'])
        self.assertTrue(made[0].owner.closed)
        self.assertEqual(result['cleanup']['status'], 'restored')
        self.assertEqual(next(event['submissions'] for event in result['events'] if event.get('result') == 'submitted'), 3)
        self.assertEqual(len([event for event in result['events'] if event['result'] == 'stop_acknowledged']), 1)

    def test_late_successful_registration_fails_before_success_or_next_backend(self):
        place, clock, bus = Place(), Clock(), FakeBus()
        bus.wait = clock.wait
        bus.on['RegisterAdvertisement'] = lambda *_: clock.sleep(1.1)
        value = operations.checked(operations.draft('advertise', 'le', 'bluez', advertisement={'profile': 'synthetic'},
                                                   consent=['emulation'], limits={'advertisement_seconds': 1}))
        with patch.object(advertising.time, 'monotonic', clock.time):
            code, result = scenarios.execute(scenarios.Context('bt-emulate', value, place.data, place.say,
                                                              place.question, bus, bus, place.runtime))
        self.assertEqual((code, result['execution'], result['reason']), (3, 'failed', 'advertisement_deadline'))
        self.assertFalse(place.runtime.locks)
        self.assertFalse(bus.exports)
        self.assertIn('UnregisterAdvertisement', bus.names())
        self.assertFalse(any(event['result'] == 'registered' for event in result['events']))
        self.assertIn('advertisement_startup_deadline', result['limitations'])
        self.assertEqual(result['cleanup']['status'], 'restored')
        code, result, made, bus, _ = self.execute('both', seconds=1, registration_delay=1.1)
        self.assertEqual((code, result['execution'], result['reason']), (3, 'failed', 'advertisement_deadline'))
        self.assertEqual(made[0].link.sent, [])
        self.assertEqual(made[0].owner.events, ['stop', 'device_close'])
        self.assertIn('UnregisterAdvertisement', bus.names())

    def test_registration_latency_consumes_each_playlist_slot(self):
        place, clock, bus, starts = Place(), Clock(), FakeBus(), []
        bus.wait = clock.wait
        def register(*_):
            starts.append(clock.now)
            clock.sleep(.4)
        bus.on['RegisterAdvertisement'] = register
        ad = {'profiles': [{'profile': 'synthetic'}, {'profile': 'name'}], 'step_seconds': 1}
        value = operations.checked(operations.draft('advertise', 'le', 'bluez', advertisement=ad,
                                                   consent=['emulation'], limits={'advertisement_seconds': 2}))
        with patch.object(advertising.time, 'monotonic', clock.time):
            code, result = scenarios.execute(scenarios.Context('bt-emulate', value, place.data, place.say,
                                                              place.question, bus, bus, place.runtime))
        self.assertEqual(code, 0)
        self.assertEqual(starts, [0, 1])
        self.assertEqual(clock.now, 2)
        self.assertEqual(result['cleanup']['status'], 'restored')
        self.assertFalse(place.runtime.locks)
        self.assertFalse(bus.exports)

    def test_playlist_runs_each_step_without_reusing_bluez_objects(self):
        bus, names = FakeBus(), []
        def register(_path, exported, _options):
            self.assertEqual(len(bus.exports), 1)
            names.append(bus.exports[exported][1]('', 'LocalName')[1])
        bus.on['RegisterAdvertisement'] = register
        ad = {'profiles': [{'profile': 'synthetic'}, {'profile': 'name'}], 'step_seconds': 1}
        code, result, made, bus, clock = self.execute('both', ad=ad, bus=bus, seconds=3)
        self.assertEqual(code, 0)
        self.assertEqual(len(names), 3)
        self.assertEqual(len(set(names)), 3)
        self.assertEqual(bus.names().count('UnregisterAdvertisement'), 3)
        self.assertEqual(clock.now, 3)
        self.assertEqual(len({raw[2:8] for raw, _ in made[0].link.sent}), 1)
        self.assertEqual(len([event for event in result['events'] if event['result'] == 'ended']), 3)

    def test_rotation_changes_only_at_steps_and_bluez_failure_stops_the_queue(self):
        code, _, made, _, _ = self.execute('whad', ad={'profile': 'name', 'rotate_address': True}, seconds=2)
        self.assertEqual(code, 0)
        self.assertEqual(len({raw[2:8] for raw, _ in made[0].link.sent}), 2)
        for address in {raw[2:8] for raw, _ in made[0].link.sent}:
            self.assertEqual({meta['conn_handle'] for raw, meta in made[0].link.sent if raw[2:8] == address}, {37, 38, 39})
        ad = {'profiles': [{'profile': 'name'}], 'step_seconds': 1, 'rotate_address': True}
        code, _, made, _, _ = self.execute('whad', ad=ad, seconds=2)
        self.assertEqual(code, 0)
        self.assertEqual(len({raw[2:8] for raw, _ in made[0].link.sent}), 2)
        bus, started = FakeBus(), []
        def register(_path, _exported, _options):
            started.append(1)
            if len(started) == 2:
                raise BusError('NotPermitted')
        bus.on['RegisterAdvertisement'] = register
        code, result, made, bus, _ = self.execute('both', ad={**ad, 'rotate_address': False}, bus=bus, seconds=3)
        self.assertEqual((code, result['reason']), (3, 'advertisement_not_permitted'))
        self.assertEqual(len(started), 2)
        self.assertTrue(made[0].owner.closed)


class OwnedStop(unittest.TestCase):
    def setUp(self):
        self.owners, self.gates, self.records = [], [], []
        self.ports = patch.object(port, '_open', lambda: iter(()))
        self.ports.start()

    def tearDown(self):
        for gate in self.gates:
            gate.set()
        for record in self.records:
            for close in record.closing:
                try:
                    close()
                except Problem:
                    pass
        for owner in self.owners:
            try:
                whad_lifetime.Owner.close(owner, seconds=1)
            except Problem:
                pass
        whad_lifetime._active = None
        self.ports.stop()

    def prepare(self):
        owner, events = whad_lifetime.Owner(), []
        owner.device = SimpleNamespace(info=Owner().device.info, events=events,
                                       close=lambda: events.append('device_close'))
        record = SimpleNamespace(value={'events': []}, closing=[], limit=lambda _reason: None)
        record.close_with = lambda _name, close: record.closing.append(close)
        self.owners.append(owner)
        self.records.append(record)
        return owner, record, SimpleNamespace(run=record)

    def build(self):
        owner, record, context = self.prepare()
        unit = backend.Whad(context, device=lambda: owner,
                            library=lambda: (Connector, bytes, 0, CommandResult, Success, lambda value: value))
        return unit, owner, record

    def gate(self):
        gate = threading.Event()
        self.gates.append(gate)
        return gate

    def test_acknowledged_stop_precedes_device_close_and_is_idempotent(self):
        unit, owner, record = self.build()
        unit.close()
        unit.close()
        self.assertTrue(owner.closed)
        self.assertEqual(owner.device.events, ['stop', 'device_close'])
        self.assertEqual([event['result'] for event in record.value['events']], ['stop_acknowledged'])

    def test_whole_group_admission_skips_short_remainder_without_a_request(self):
        unit, owner, record = self.build()
        clock = Clock()
        for remaining in (.0004, .79):
            with self.subTest(remaining=remaining):
                unit.start(profiles.checked({'profile': 'synthetic'}), 1, '12345678', address='C0:00:5E:00:53:01')
                before = len(unit.link.sent)
                with patch.object(backend.time, 'monotonic', clock.time), patch.object(owner, 'call', lambda action, _seconds: action()):
                    self.assertEqual(unit.pulse(remaining), 0)
                self.assertEqual(len(unit.link.sent), before)
                self.assertEqual(unit.submitted, 0)
                self.assertEqual(record.value['events'], [])
        unit.close()
        self.assertTrue(owner.closed)

    def test_admitted_group_keeps_three_full_fixed_reply_budgets(self):
        unit, owner, _ = self.build()
        clock, waits = Clock(), []
        unit.start(profiles.checked({'profile': 'synthetic'}), 1, '12345678', address='C0:00:5E:00:53:01')
        def accepted(action, seconds):
            waits.append(seconds)
            clock.sleep(.05)
            return action()
        with patch.object(backend.time, 'monotonic', clock.time), patch.object(owner, 'call', accepted):
            self.assertEqual(unit.pulse(1), 3)
        self.assertEqual(waits, [.2, .2, .2])
        self.assertEqual([meta['conn_handle'] for _, meta in unit.link.sent], [37, 38, 39])
        self.assertEqual(unit.submitted, 3)
        unit.close()
        self.assertTrue(owner.closed)

    def test_raw_send_timeout_records_only_budget_and_elapsed_and_preserves_failure(self):
        for slot, remaining, expected_wait in ((1.0, 1.0, .2), (10.0, 10.0, 1.0)):
            with self.subTest(remaining=remaining):
                unit, owner, record = self.build()
                clock = Clock()
                unit.start(profiles.checked({'profile': 'synthetic'}), slot, '12345678', address='C0:00:5E:00:53:01')
                def timeout(_action, seconds):
                    self.assertAlmostEqual(seconds, expected_wait)
                    clock.sleep(seconds + .0002)
                    raise gatt.NoAnswer()
                with patch.object(backend.time, 'monotonic', clock.time), patch.object(owner, 'call', timeout):
                    with self.assertRaises(Unavailable) as failed:
                        unit.pulse(remaining)
                diagnostics = list(record.value['events'])
                unit.close()
                self.assertEqual((failed.exception.code, failed.exception.reason), (3, 'advertisement_send_timeout'))
                self.assertEqual(diagnostics, [{'event': 'advertisement_send_diagnostic', 'result': 'timeout',
                                               'backend': 'whad', 'remaining_seconds': remaining,
                                               'wait_seconds': expected_wait, 'elapsed_seconds': round(expected_wait + .0002, 9)}])
                self.assertEqual(unit.submitted, 0)
                self.assertEqual(owner.device.events, ['stop', 'device_close'])
                self.assertTrue(owner.closed)

    def test_stop_refusal_is_a_cleanup_failure_even_when_transport_closes(self):
        unit, owner, record = self.build()
        unit.link.stop_reply = CommandResult()
        with self.assertRaises(Problem):
            unit.close()
        self.assertFalse(owner.closed)
        self.assertEqual(owner.device.events, ['stop', 'device_close'])
        self.assertFalse(unit.stop_acknowledged)
        self.assertEqual(record.value['events'], [])
        self.assertIs(whad_lifetime._active, owner)

    def test_stop_response_timeout_never_becomes_an_acknowledgement(self):
        unit, owner, record = self.build()
        unit.link.stop_reply = gatt.NoAnswer()
        with self.assertRaises(Problem):
            unit.close()
        self.assertFalse(unit.stop_acknowledged)
        self.assertEqual(owner.device.events, ['stop', 'device_close'])
        self.assertEqual(record.value['events'], [])

    def test_pending_stop_retains_owner_until_acknowledgement_and_close(self):
        unit, owner, record = self.build()
        gate = self.gate()
        def stop(_command, _keep):
            owner.device.events.append('stop_waiting')
            gate.wait()
            owner.device.events.append('stop_ack')
            return Success()
        unit.link.send_command = stop
        with patch.object(owner, 'close', lambda *before: whad_lifetime.Owner.close(owner, *before, seconds=.01)):
            with self.assertRaises(Problem):
                unit.close()
        self.assertFalse(owner.closed)
        self.assertEqual(owner.device.events, ['stop_waiting'])
        self.assertIs(whad_lifetime._active, owner)
        gate.set()
        whad_lifetime.Owner.close(owner, seconds=1)
        unit.close()
        self.assertEqual(owner.device.events, ['stop_waiting', 'stop_ack', 'device_close'])
        self.assertTrue(owner.closed)
        self.assertTrue(unit.stop_acknowledged)
        self.assertEqual(record.value['events'][0]['result'], 'stop_acknowledged')

    def test_pending_send_finishes_before_stop_and_device_close(self):
        unit, owner, record = self.build()
        gate = self.gate()
        def send():
            owner.device.events.append('send_waiting')
            gate.wait()
            owner.device.events.append('send_done')
        with self.assertRaises(gatt.NoAnswer):
            owner.call(send, .01)
        with patch.object(owner, 'close', lambda *before: whad_lifetime.Owner.close(owner, *before, seconds=.01)):
            with self.assertRaises(Problem):
                unit.close()
        self.assertEqual(owner.device.events, ['send_waiting'])
        self.assertIs(whad_lifetime._active, owner)
        gate.set()
        whad_lifetime.Owner.close(owner, seconds=1)
        unit.close()
        self.assertEqual(owner.device.events, ['send_waiting', 'send_done', 'stop', 'device_close'])
        self.assertEqual(record.value['events'][0]['result'], 'stop_acknowledged')

    def test_late_constructor_result_is_stopped_after_its_owned_worker(self):
        owner, record, context = self.prepare()
        gate = self.gate()
        def create(device):
            device.events.append('constructor_waiting')
            gate.wait()
            device.events.append('constructor_done')
            return Connector(device)
        with patch.object(owner, 'call', lambda action, _seconds: whad_lifetime.Owner.call(owner, action, .01)):
            with self.assertRaises(Unavailable):
                backend.Whad(context, device=lambda: owner,
                             library=lambda: (create, bytes, 0, CommandResult, Success, lambda value: value))
        with patch.object(owner, 'close', lambda *before: whad_lifetime.Owner.close(owner, *before, seconds=.01)):
            with self.assertRaises(Problem):
                record.closing[0]()
        self.assertEqual(owner.device.events, ['constructor_waiting'])
        gate.set()
        whad_lifetime.Owner.close(owner, seconds=1)
        record.closing[0]()
        self.assertEqual(owner.device.events, ['constructor_waiting', 'constructor_done', 'stop', 'device_close'])
        self.assertTrue(owner.closed)
        self.assertEqual(record.value['events'][0]['result'], 'stop_acknowledged')


if __name__ == '__main__':
    unittest.main()
