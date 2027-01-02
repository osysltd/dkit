"""Bounded format fixtures, input/consent checks and cleanup; no real advertisements."""
import copy
import os
import unittest
from unittest.mock import patch

from fake_bluez import FakeBus, HCI, PEER, Place
from lib.bluetooth import advertising, assessment, cli, operations, scenarios
from lib.bluetooth.problems import Invalid, StorageFailed
from lib.reports import results


def plan(profile='synthetic', **more):
    return operations.draft('advertise', 'le', 'bluez', advertisement={'profile': profile}, **more)


class Advertising(unittest.TestCase):
    def execute(self, value=None, bus=None):
        place, bus = Place(), bus or FakeBus()
        # Exercise the same requested waits without consuming RF time in an isolated fixture.
        bus.wait = lambda seconds, until=lambda: False: until()
        value = value or plan(consent=['emulation'], limits={'advertisement_seconds': 1})
        code, result = scenarios.execute(scenarios.Context('bt-emulate', operations.checked(value),
                                                         place.data, place.say, place.question, bus, bus, place.runtime))
        self.assertFalse(place.runtime.locks)
        self.assertFalse(bus.exports)
        return code, result, place, bus

    def test_strict_profile_bounds_backend_peers_and_consent(self):
        value = operations.checked(plan())
        self.assertEqual(value['missing_consent'], ['emulation'])
        self.assertEqual(value['limits']['advertisement_seconds'], 10)
        self.assertEqual(value['peers'], [])
        for backend in ('bluez', 'whad', 'both'):
            self.assertEqual(operations.checked({**plan(), 'backend': backend})['backend'], backend)
        for value in (plan(peers=[(PEER, 'public')]), {**plan(), 'backend': 'unknown'},
                      plan(limits={'advertisement_seconds': 31}), plan(limits={'advertisement_seconds': 0}),
                      {**plan(), 'advertisement': {'profile': 'rotate'}},
                      {**plan(), 'advertisement': {'profile': 'synthetic', 'raw': 'ff'}},
                      {**plan(), 'advertisement': {'profile': 'synthetic', 'name': 'x' * 9}},
                      {**plan(), 'advertisement': {'profile': 'synthetic', 'name': 'é' * 5}}):
            with self.subTest(value=value), self.assertRaises(Invalid):
                operations.checked(value)
        with self.assertRaises(Invalid):
            scenarios.execute(scenarios.Context('bt-emulate', operations.checked(plan()), '/unused'))

    def test_cli_builds_targetless_bounded_plan_and_roles_are_separate(self):
        parser = cli.parser('bt-emulate', 'le advertise')
        args = parser.parse_args(['--profile', 'swift-pair', '--name', 'DKIT TEST', '--timeout', '3', '--allow', 'emulation'])
        value = operations.checked(cli.plan_of('bt-emulate', 'le advertise', args))
        self.assertEqual(value['limits']['advertisement_seconds'], 3)
        self.assertEqual(value['advertisement'], {'profile': 'swift-pair', 'name': 'DKIT TEST'})
        self.assertNotIn('identity', value)
        self.assertNotIn('classic collect', cli.COMMANDS['bt-emulate'])
        self.assertIn('classic collect', cli.COMMANDS['bt-audit'])
        self.assertIn('classic permissions', cli.COMMANDS['bt-audit'])

    def test_playlist_schema_and_seeded_schedule_are_bounded(self):
        value = advertising.checked({'profiles': [{'profile': 'synthetic'}, {'profile': 'name'}],
                                     'order': 'random', 'seed': 7, 'step_seconds': 2})
        first = list(advertising.schedule(value, 7))
        self.assertEqual(first, list(advertising.schedule(value, 7)))
        self.assertEqual(sum(seconds for _, seconds in first), 7)
        self.assertEqual([seconds for _, seconds in first], [2, 2, 2, 1])
        self.assertEqual({entry['name'] for entry in value['profiles']}, {'DKITTEST'})
        sequential = advertising.checked({'profiles': [{'profile': 'synthetic'}, {'profile': 'name'}],
                                          'step_seconds': 2})
        self.assertEqual([entry['profile'] for entry, _ in advertising.schedule(sequential, 6)],
                         ['synthetic', 'name', 'synthetic'])
        for invalid in ({'profiles': []}, {'profiles': [{'profile': 'name'}] * 13},
                        {'profiles': [{'profile': 'name'}], 'profile': 'name'},
                        {'profiles': [{'profile': 'name'}], 'order': 'forever'},
                        {'profiles': [{'profile': 'name'}], 'seed': True},
                        {'profiles': [{'profile': 'name'}], 'step_seconds': 0},
                        {'profile': 'name', 'rotate_address': 'yes'}):
            with self.subTest(value=invalid), self.assertRaises(Invalid):
                advertising.checked(invalid)

    def test_rotation_is_explicit_and_never_promised_by_bluez_or_both(self):
        value = advertising.checked({'profile': 'name', 'rotate_address': True})
        for backend in ('bluez', 'both'):
            with self.assertRaises(Invalid):
                advertising.validate_backend(value, backend)
        advertising.validate_backend(value, 'whad')
        slots = list(advertising.schedule(value, 3))
        self.assertEqual(len(slots), 3)
        self.assertEqual([seconds for _, seconds in slots], [1, 1, 1])

    def test_success_preserves_adapter_bonds_and_exposes_a_bluez_timeout(self):
        bus = FakeBus(Pairable=True, Discoverable=True)
        before, seen = copy.deepcopy(bus.tree), {}
        def registered(_path, exported, _options):
            get = bus.exports[exported][1]
            seen.update({key: get('', key) for key in ('Type', 'LocalName', 'Timeout', 'ServiceUUIDs')})
        bus.on['RegisterAdvertisement'] = registered
        code, result, place, bus = self.execute(bus=bus)
        self.assertEqual(code, 0)
        self.assertEqual(bus.tree, before)
        self.assertEqual(seen['Type'], ('s', 'broadcast'))
        self.assertEqual(seen['Timeout'], ('q', 1))
        self.assertEqual(len(seen['ServiceUUIDs'][1]), 1)
        self.assertIn('UnregisterAdvertisement', bus.names())
        self.assertFalse(set(bus.names()) & {'RegisterAgent', 'Pair', 'Set', 'RegisterApplication'})
        self.assertEqual(result['coverage'], 'partial')
        self.assertIn('receiver_observation_required', result['limitations'])
        self.assertEqual(result['cleanup']['status'], 'restored')
        assessment.check(result)
        saved = results.read(os.path.join(place.data, 'bluetooth', result['run'], 'assessment.json'))
        self.assertEqual((saved.domain, saved.source), ('bluetooth', 'bt-emulate'))

    def test_swift_pair_uses_a_single_fixed_format(self):
        fixture = advertising.checked({'profile': 'swift-pair', 'name': 'DKIT TEST'})
        props = advertising.properties(fixture, 30, lambda kind, value: (kind, value), '12345678')
        self.assertEqual(props['ManufacturerData'], ('a{qv}', {6: ('ay', b'\x03\x00\x80DKIT TEST-12345678')}))
        self.assertEqual(props['Type'], ('s', 'broadcast'))
        self.assertEqual(props['Timeout'], ('q', 30))

    def test_packet_size_boundaries_include_run_marker_and_flags(self):
        for profile, maximum in (('synthetic', 8), ('swift-pair', 12)):
            for name in ('x' * maximum, 'é' * (maximum // 2)):
                fixture = advertising.checked({'profile': profile, 'name': name})
                props = advertising.properties(fixture, 30, lambda kind, value: value, '12345678')
                makers = props['ManufacturerData'][1]
                advertising_size = 3 + sum(4 + len(payload) for payload in makers.values())
                advertising_size += 18 if props['ServiceUUIDs'][1] else 0
                self.assertLessEqual(advertising_size, 31)
                self.assertLessEqual(2 + len(props['LocalName'][1].encode('utf-8')), 31)
            with self.assertRaises(Invalid):
                advertising.checked({'profile': profile, 'name': 'x' * (maximum + 1)})

    def test_repeat_runs_refresh_both_controller_payloads_without_rotation(self):
        for profile in ('synthetic', 'swift-pair'):
            bus, seen = FakeBus(), []
            def registered(_path, exported, _options):
                get = bus.exports[exported][1]
                first = {key: get('', key) for key in ('LocalName', 'ManufacturerData')}
                self.assertEqual(first, {key: get('', key) for key in first})
                seen.append(first)
            bus.on['RegisterAdvertisement'] = registered
            for _ in range(2):
                code, result, _, _ = self.execute(plan(profile, consent=['emulation']), bus)
                self.assertEqual(code, 0)
                self.assertEqual(result['cleanup']['status'], 'restored')
            self.assertNotEqual(seen[0]['ManufacturerData'], seen[1]['ManufacturerData'])
            self.assertNotEqual(seen[0]['LocalName'], seen[1]['LocalName'])

    def test_refused_registration_and_failed_shutdown_are_distinct(self):
        bus = FakeBus()
        bus.refuse['RegisterAdvertisement'] = 'NotPermitted'
        code, result, _, _ = self.execute(bus=bus)
        self.assertEqual((code, result['reason']), (3, 'advertisement_not_permitted'))
        bus = FakeBus()
        bus.refuse['UnregisterAdvertisement'] = 'Failed'
        code, result, _, _ = self.execute(bus=bus)
        self.assertEqual(code, 1)
        self.assertEqual(result['cleanup']['status'], 'failed')

    def test_interrupt_stops_advertising_and_rejects_an_untrusted_release(self):
        place, bus, replies = Place(), FakeBus(), []
        waits = []
        def wait(seconds, until=lambda: False):
            waits.append(seconds)
            if len(waits) == 1:
                replies.append(bus.ask(advertising.PATH, 'Release', sender=':9.9'))
                return until()
            raise KeyboardInterrupt
        bus.wait = wait
        value = operations.checked(plan(consent=['emulation']))
        code, result = scenarios.execute(scenarios.Context('bt-emulate', value, place.data, place.say,
                                                         place.question, bus, bus, place.runtime))
        self.assertEqual(code, 130)
        self.assertEqual(replies[0].failed, 'org.bluez.Error.NotAuthorized')
        self.assertEqual(result['cleanup']['status'], 'restored')
        self.assertIn('UnregisterAdvertisement', bus.names())
        self.assertFalse(bus.exports)

    def test_storage_failure_prevents_radio_registration(self):
        place, bus = Place(), FakeBus()
        value = operations.checked(plan(consent=['emulation']))
        with patch.object(assessment.Run, 'save', side_effect=StorageFailed('fixture storage unavailable')):
            with self.assertRaises(StorageFailed):
                scenarios.execute(scenarios.Context('bt-emulate', value, place.data, place.say,
                                                   place.question, bus, bus, place.runtime))
        self.assertNotIn('RegisterAdvertisement', bus.names())
        self.assertFalse(place.runtime.locks)

    def test_early_release_is_not_mistaken_for_a_completed_fixture(self):
        place, bus, waits = Place(), FakeBus(), []
        def wait(seconds, until=lambda: False):
            waits.append(seconds)
            if len(waits) == 2:
                bus.ask(advertising.PATH, 'Release')
            return until()
        bus.wait = wait
        value = operations.checked(plan(consent=['emulation']))
        code, result = scenarios.execute(scenarios.Context('bt-emulate', value, place.data, place.say,
                                                         place.question, bus, bus, place.runtime))
        self.assertEqual((code, result['reason']), (3, 'advertisement_released_early'))
        self.assertNotIn('UnregisterAdvertisement', bus.names())
        self.assertFalse(bus.exports)


if __name__ == '__main__':
    unittest.main()
