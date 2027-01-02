"""Read-only raw BLE framing campaigns with fake clients; no serial or RF access."""
import pathlib
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from fake_bluez import PEER, Place
from lib.bluetooth import assessment, gatt, link_backend, link_tests, operations, scenarios, whad_backend
from lib.bluetooth.problems import Invalid, Problem, Unavailable

PROBE = {'service': '180f', 'characteristic': '2a19'}


class ConnectionBLE:
    """Public SDK state/Stop boundary for the connection-option fixtures."""
    def __init__(self, cleanup, connect):
        self.cleanup, self.connect, self.started = cleanup, connect, False

    def start(self):
        self.started = True
        return True

    def stop(self):
        if self.started:
            self.cleanup.append('stop')
            self.started = False
        return True


class ConnectionCentral(ConnectionBLE):
    def stop(self):
        super().stop() # WHAD 1.2.18 discards the public base return value.


class Client:
    name = 'whad'
    generation = 0

    def __init__(self):
        self.sent, self.closed, self.reads, self.connections = [], 0, [], 0
        self.raw, self.accept, self.sendable = True, True, True
        self.central = types.SimpleNamespace(can_send=lambda: self.sendable,
                                             support_raw_pdu=lambda: self.raw,
                                             conn_handle=7, send_pdu=self.transmit)

    def attributes(self):
        return gatt.numbered([('180f', [('2a19', 3, 2, [], None)])])

    def ask(self, action):
        return action()

    def read(self, attribute):
        value = self.reads.pop(0) if self.reads else b'\x2a'
        if isinstance(value, BaseException):
            raise value
        return value

    def transmit(self, packet, **options):
        self.sent.append((bytes(packet), options))
        return self.accept

    def reconnect(self):
        self.connections += 1
        self.generation += 1

    def close(self):
        self.closed += 1


class Run:
    def __init__(self):
        self.value = {'campaign': None, 'operations': [], 'events': [], 'limitations': []}
        self.closing, self.saved, self.folder = [], {}, '/fake'

    def close_with(self, name, action):
        self.closing.append((name, action))

    def operation(self, label, method, result, **more):
        self.value['operations'].append({'label': label, 'delivery': result.delivery, 'verified': result.verified,
                                         'error': result.error, **more})

    def limit(self, reason):
        if reason not in self.value['limitations']:
            self.value['limitations'].append(reason)

    def write(self, name, value):
        self.saved[name] = value

    def save(self, *args):
        pass

    def artifact(self, name):
        pass


def context(client, **limits):
    record = Run()
    plan = {'backend': 'whad', 'transport': 'le', 'link_test': link_tests.checked({'probe': PROBE}),
            'limits': {'cases': 6, 'per_second': 20, 'campaign_seconds': 30, **limits}}
    return types.SimpleNamespace(plan=plan, run=record, connect=lambda paired: client, say=lambda text: None)


class Clock:
    def __init__(self):
        self.now = 0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class LinkTests(unittest.TestCase):
    def target(self, client):
        return link_backend.Target(client, link_tests.checked({'probe': PROBE})['probe'], packet=bytes)

    def execute(self, client=None, **limits):
        client = client or Client()
        c, clock = context(client, **limits), Clock()
        link_tests.run(c, target_factory=lambda cl, probe: link_backend.Target(cl, probe, packet=bytes),
                       clock=clock, sleep=clock.sleep)
        for _, close in reversed(c.run.closing):
            close()
        return c, client, clock

    def test_strict_spec_has_read_only_probe_and_bounded_fixed_cases(self):
        spec = link_tests.checked({'probe': PROBE})
        self.assertEqual((spec['tests'], spec['count']), (['length', 'fragment', 'sequence'], 6))
        self.assertEqual(spec['probe']['service'], gatt.full('180f'))
        for value in ({}, {'probe': PROBE, 'raw': '00'}, {'probe': PROBE, 'count': True},
                      {'probe': PROBE, 'count': 0}, {'probe': PROBE, 'count': 25},
                      {'probe': PROBE, 'tests': []}, {'probe': PROBE, 'tests': ['length', 'length']},
                      {'probe': PROBE, 'tests': ['security']}, {'probe': PROBE, 'tests': [{}]}, {'probe': {'handle': 3}}):
            with self.subTest(value=value), self.assertRaises(Invalid):
                link_tests.checked(value)

    def test_reproducible_cases_keep_buffer_lengths_and_att_cid(self):
        spec = link_tests.checked({'probe': PROBE, 'count': 24})
        first = list(link_tests.cases(spec, 3))
        self.assertEqual(first, list(link_tests.cases(spec, 3)))
        self.assertEqual(len(first), 24)
        self.assertEqual({c['test'] for c in first}, {'length', 'fragment', 'sequence'})
        for case in first:
            self.assertLessEqual(len(case['frames']), 3)
            for frame in case['frames']:
                self.assertEqual(frame[1], len(frame) - 2)
                self.assertIn(frame[0], (1, 2))
                if frame[0] == 2:
                    self.assertEqual(frame[4:7], b'\x04\x00\x0a')
        with self.assertRaises(Invalid):
            list(link_tests.cases(spec, 0))

    def test_backend_requires_raw_support_and_never_uses_hci_fallback(self):
        for field in ('raw', 'sendable'):
            client = Client()
            setattr(client, field, False)
            with self.assertRaises(Unavailable):
                self.target(client)
            self.assertEqual(client.sent, [])
        client = Client()
        client.name = 'bluez'
        with self.assertRaises(Unavailable):
            self.target(client)

    def test_raw_transmit_is_bound_to_connection_and_not_remote_ack(self):
        client = Client()
        target = self.target(client)
        self.assertIs(target.healthy(), True)
        frame = next(link_tests.cases(link_tests.checked({'probe': PROBE}), target.handle))['frames'][0]
        target.send(frame)
        self.assertEqual(client.sent, [(frame, {'conn_handle': 7})])
        client.accept = False
        with self.assertRaises(gatt.NotPossible):
            target.send(frame)
        with self.assertRaises(Invalid):
            target.send(bytes.fromhex('030100'))

    def test_packet_normalization_is_rejected_before_submission(self):
        client = Client()
        target = link_backend.Target(client, link_tests.checked({'probe': PROBE})['probe'], packet=lambda data: data[:-1])
        frame = next(link_tests.cases(link_tests.checked({'probe': PROBE}), target.handle))['frames'][0]
        with self.assertRaises(gatt.NotPossible):
            target.send(frame)
        self.assertEqual(client.sent, [])

    def test_backend_rejects_other_cids_operations_handles_and_length_mismatch(self):
        client = Client()
        target = self.target(client)
        for value in ('0207030006000a0300', '020703000400120300', '0207030004000a0400',
                      '01020400', '0208030004000a0300'):
            with self.subTest(value=value), self.assertRaises(Invalid):
                target.send(bytes.fromhex(value))
        self.assertEqual(client.sent, [])

    def test_campaign_records_only_queued_pdus_and_limits_effective_rate(self):
        c, client, clock = self.execute()
        note = c.run.value['campaign']
        self.assertEqual((note['attempted'], note['planned'], note['reason']), (6, 6, 'all_cases_done'))
        self.assertEqual(note['submitted_pdus'], len(client.sent))
        self.assertEqual(note['effective_per_second'], 5)
        self.assertTrue(all(o['delivery'] == 'queued' and o['verified'] is None for o in c.run.value['operations']))
        self.assertIn('receiver_observation_required', c.run.value['limitations'])
        self.assertEqual(client.closed, 1)
        self.assertGreater(clock.now, 1)

    def test_unhealthy_baseline_never_transmits(self):
        client = Client()
        client.reads = [gatt.NoAnswer()]
        c, client, _ = self.execute(client)
        self.assertEqual(c.run.value['campaign']['reason'], 'not_healthy_at_the_start')
        self.assertEqual(client.sent, [])
        self.assertIn('nothing_was_sent', c.run.value['limitations'])

    def test_changed_probe_stops_saves_case_and_checks_fresh_connection_once(self):
        client = Client()
        client.reads = [b'\x2a', b'\x00', b'\x2a']
        c, client, _ = self.execute(client)
        note = c.run.value['campaign']
        self.assertEqual((note['attempted'], note['reason'], note['answers_again']), (1, 'probe_with_other_value', True))
        self.assertEqual(client.connections, 1)
        self.assertEqual(c.run.saved['case.json']['case'], 1)
        self.assertIn('campaign_ended_early', c.run.value['limitations'])

    def test_local_refusal_is_distinct_from_submitted_data(self):
        client = Client()
        client.accept = False
        c, _, _ = self.execute(client)
        note = c.run.value['campaign']
        self.assertEqual((note['reason'], note['submitted_pdus'], note['refused_locally']), ('local_refusal', 0, 1))
        self.assertEqual(c.run.value['operations'][0]['delivery'], 'local_error')

    def test_partial_case_records_each_submission_and_refusal_separately(self):
        client = Client()
        def transmit(packet, **options):
            client.accept = not client.sent
            return client.transmit(packet, **options)
        client.central.send_pdu = transmit
        c, clock = context(client), Clock()
        c.plan['link_test']['tests'] = ['sequence']
        link_tests.run(c, target_factory=lambda cl, probe: self.target(cl), clock=clock, sleep=clock.sleep)
        note = c.run.value['campaign']
        self.assertEqual((note['submitted_pdus'], note['attempted_pdus'], note['refused_locally']), (1, 2, 1))
        self.assertEqual([o['delivery'] for o in c.run.value['operations']], ['queued', 'local_error'])

    def test_interruption_retains_first_submission_and_registered_cleanup(self):
        client = Client()
        def transmit(packet, **options):
            if client.sent:
                raise KeyboardInterrupt
            return client.transmit(packet, **options)
        client.central.send_pdu = transmit
        c, clock = context(client), Clock()
        c.plan['link_test']['tests'] = ['sequence']
        with self.assertRaises(KeyboardInterrupt):
            link_tests.run(c, target_factory=lambda cl, probe: self.target(cl), clock=clock, sleep=clock.sleep)
        self.assertEqual(c.run.value['campaign']['reason'], 'stopped')
        self.assertEqual(c.run.value['campaign']['submitted_pdus'], 1)
        self.assertEqual([o['delivery'] for o in c.run.value['operations']], ['queued'])
        self.assertIn('case.json', c.run.saved)
        for _, close in reversed(c.run.closing):
            close()
        self.assertEqual(client.closed, 1)

    def test_probe_timeout_stops_before_next_case_and_reports_recovery(self):
        client = Client()
        client.reads = [b'\x2a', gatt.NoAnswer(), b'\x2a']
        c, client, _ = self.execute(client)
        note = c.run.value['campaign']
        self.assertEqual((note['attempted'], note['reason'], note['answers_again']), (1, 'probe_without_answer', True))
        self.assertEqual(client.connections, 1)

    def test_deadline_and_case_limit_stop_without_extra_frames(self):
        c, client, clock = self.execute(cases=1, campaign_seconds=0.1)
        self.assertEqual(c.run.value['campaign']['reason'], 'time_limit')
        self.assertEqual(len(client.sent), 1)
        self.assertEqual(c.run.value['campaign']['planned'], 1)
        self.assertLessEqual(clock.now, 0.2)

    def test_target_initialization_failure_still_registers_client_cleanup(self):
        client = Client()
        client.raw = False
        c, clock = context(client), Clock()
        with self.assertRaises(Unavailable):
            link_tests.run(c, target_factory=lambda cl, probe: self.target(cl), clock=clock, sleep=clock.sleep)
        for _, close in c.run.closing:
            close()
        self.assertEqual(client.closed, 1)

    def test_wrong_backend_is_rejected_before_connecting(self):
        c = context(Client())
        c.plan['backend'] = 'bluez'
        c.connect = lambda _: self.fail('unsupported backend must not connect')
        with self.assertRaises(Unavailable):
            link_tests.run(c)

    def test_connection_failure_records_no_transmissions_and_terminal_reason(self):
        c = context(Client())
        def connect(_):
            raise gatt.NoAnswer
        c.connect = connect
        with self.assertRaises(gatt.NoAnswer):
            link_tests.run(c)
        self.assertEqual(c.run.value['campaign']['reason'], 'stopped')
        self.assertEqual(c.run.value['campaign']['submitted_pdus'], 0)
        self.assertIn('nothing_was_sent', c.run.value['limitations'])

    def test_integrated_assessment_stays_partial_and_cleanup_failure_stays_failed(self):
        for cleanup_fails in (False, True):
            with self.subTest(cleanup_fails=cleanup_fails):
                client, place, clock = Client(), Place(), Clock()
                if cleanup_fails:
                    def close():
                        raise Problem('Test cleanup failed.', 'dongle_cleanup_failed')
                    client.close = close
                plan = operations.checked(operations.draft('link-test', 'le', 'whad', [(PEER, 'public')],
                    link_test={'probe': PROBE, 'count': 1}, consent=['robustness']))
                c = scenarios.Context('ble-radio', plan, place.data, place.say, place.question, runtime=place.runtime)
                c.connect = lambda _: client
                original = link_tests.run
                def execute(context):
                    return original(context, target_factory=lambda cl, probe: self.target(cl), clock=clock, sleep=clock.sleep)
                with patch.object(link_tests, 'run', execute):
                    code, result = scenarios.execute(c)
                self.assertEqual(code, 1 if cleanup_fails else 0)
                self.assertEqual(result['coverage'], 'partial')
                self.assertEqual(result['cleanup']['status'], 'failed' if cleanup_fails else 'restored')
                self.assertEqual(result['operations'][0]['delivery'], 'queued')
                self.assertIsNone(result['operations'][0]['verified'])
                assessment.check(result)
                self.assertFalse(place.runtime.locks)

    def test_expanded_families_are_explicit_and_keep_legacy_defaults(self):
        self.assertEqual(link_tests.TESTS, ('length', 'fragment', 'sequence', 'headers', 'padding',
                                          'att_mtu', 'llid', 'll_control', 'll_version'))
        spec = link_tests.checked({'probe': PROBE, 'tests': list(link_tests.TESTS), 'count': 18})
        cases = list(link_tests.cases(spec, 3))
        self.assertEqual(len({case['label'] for case in cases}), 18)
        self.assertEqual(cases, list(link_tests.cases(spec, 3)))
        self.assertEqual({case['test'] for case in cases}, set(link_tests.TESTS))
        self.assertEqual(link_tests.checked({'probe': PROBE})['tests'], ['length', 'fragment', 'sequence'])
        legacy = list(link_tests.cases(link_tests.checked({'probe': PROBE}), 3))
        self.assertEqual([(case['label'], [value.hex() for value in case['frames']]) for case in legacy], [
            ('declared_short', ['0207020004000a0300']), ('missing_tail', ['0205030004000a']),
            ('reordered_fragments', ['01020300', '0205030004000a', '01020300']),
            ('declared_long', ['0207040004000a0300']), ('orphan_tail', ['01020300']),
            ('duplicate_start', ['0205030004000a', '0205030004000a', '01020300'])])
        for case in cases:
            self.assertLessEqual(len(case['frames']), 3)
            for frame in case['frames']:
                self.assertLessEqual(len(frame) - 2, 40)
                self.assertEqual(frame[1], len(frame) - 2)
                self.assertEqual(frame[0] & 12, 0)  # firmware supplies SN/NESN
                if frame[0] == 3:
                    self.assertIn(frame[2], (0x0c, 0x08, 0x14))
                elif frame[0] == 2 and len(frame) >= 6:
                    self.assertEqual(frame[4:6], b'\x04\x00')
        target = self.target(Client())
        for case in cases:
            for frame in case['frames']:
                self.assertTrue(target.send(frame))

    def test_every_family_reports_delivery_refusal_and_health_recovery(self):
        for family in link_tests.TESTS:
            for mode in ('accepted', 'refused', 'unhealthy'):
                with self.subTest(family=family, mode=mode):
                    client, clock = Client(), Clock()
                    client.accept = mode != 'refused'
                    if mode == 'unhealthy':
                        client.reads = [b'\x2a', b'\x00', b'\x2a']
                    c = context(client)
                    c.plan['link_test'] = link_tests.checked({'probe': PROBE, 'tests': [family], 'count': 2})
                    link_tests.run(c, target_factory=lambda cl, probe: self.target(cl), clock=clock, sleep=clock.sleep)
                    note = c.run.value['campaign']
                    for _, close in c.run.closing:
                        close()
                    self.assertEqual(client.closed, 1)
                    if mode == 'accepted':
                        self.assertEqual((note['reason'], note['attempted'], note['probes']), ('all_cases_done', 2, 2))
                        self.assertEqual(note['submitted_pdus'], len(client.sent))
                        self.assertTrue(all(o['delivery'] == 'queued' and o['verified'] is None for o in c.run.value['operations']))
                    elif mode == 'refused':
                        self.assertEqual((note['reason'], note['submitted_pdus'], note['refused_locally']), ('local_refusal', 0, 1))
                        self.assertEqual(client.connections, 0)
                        self.assertEqual(c.run.value['operations'][0]['delivery'], 'local_error')
                    else:
                        self.assertEqual((note['reason'], note['attempted'], note['answers_again']), ('probe_with_other_value', 1, True))
                        self.assertEqual(client.connections, 1)
                        self.assertEqual(c.run.saved['case.json']['test'], family)

    def test_new_presets_are_exact_whitelist_not_arbitrary_data(self):
        client = Client()
        target = self.target(client)
        for family in link_tests.TESTS[3:]:
            spec = link_tests.checked({'probe': PROBE, 'tests': [family], 'count': 2})
            for case in link_tests.cases(spec, 3):
                frame = case['frames'][0]
                mutations = (frame + b'\0', bytes((frame[0] | 8,)) + frame[1:],
                             frame[:1] + bytes((41,)) + frame[2:])
                for value in mutations:
                    with self.subTest(family=family, value=value), self.assertRaises(Invalid):
                        target.send(value)
        for value in (b'', b'\x03\x01\x03', b'\x03\x01\x05', b'\x02\x04\x00\x00\x06\x00',
                      b'\x02\x29' + b'\0' * 41):
            with self.assertRaises(Invalid):
                target.send(value)
        self.assertEqual(client.sent, [])

    def test_recovery_rebinds_handle_whitelist_and_control_cancel_keeps_cleanup(self):
        client = Client()
        client.attributes = lambda: gatt.numbered([('180f', [('2a19', 3 + client.generation, 2, [], None)])])
        target = self.target(client)
        target.healthy()
        old = next(link_tests.cases(link_tests.checked({'probe': PROBE}), target.handle))['frames'][0]
        self.assertTrue(target.fresh())
        self.assertEqual(target.handle, 4)
        with self.assertRaises(Invalid):
            target.send(old)
        current = next(link_tests.cases(link_tests.checked({'probe': PROBE}), target.handle))['frames'][0]
        self.assertTrue(target.send(current))
        client = Client()
        def transmit(packet, **options):
            if client.sent:
                raise KeyboardInterrupt
            return client.transmit(packet, **options)
        client.central.send_pdu = transmit
        c, clock = context(client), Clock()
        c.plan['link_test'] = link_tests.checked({'probe': PROBE, 'tests': ['ll_version'], 'count': 2})
        with self.assertRaises(KeyboardInterrupt):
            link_tests.run(c, target_factory=lambda cl, probe: self.target(cl), clock=clock, sleep=clock.sleep)
        for _, close in c.run.closing:
            close()
        self.assertEqual(client.closed, 1)
        self.assertEqual(c.run.value['campaign']['reason'], 'stopped')
        self.assertEqual(c.run.value['campaign']['submitted_pdus'], 1)
        self.assertEqual(c.run.saved['case.json']['test'], 'll_version')

    def test_connection_options_are_bounded_and_normalized_before_io(self):
        options = {'channel_map': '0300000000', 'hop_interval': 1, 'hop_increment': 31}
        spec = link_tests.checked({'probe': PROBE, 'connection': options})
        self.assertEqual(spec['connection'], options)
        self.assertEqual(whad_backend.connection_options({'channel_map': '010000001F'}), {'channel_map': '010000001f'})
        self.assertEqual(whad_backend.connection_options({'hop_interval': 3200, 'hop_increment': 1}),
                         {'hop_interval': 3200, 'hop_increment': 1})
        invalid = ({'channel_map': '0000000000'}, {'channel_map': '0000000020'},
                   {'channel_map': '03'}, {'channel_map': b'0300000000'}, {'channel_map': '03 00000000'},
                   {'hop_interval': 0}, {'hop_interval': 3201}, {'hop_interval': True},
                   {'hop_increment': 0}, {'hop_increment': 32}, {'hop_increment': 1.0},
                   {'latency': 0}, {'raw': '00'})
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(Invalid):
                link_tests.checked({'probe': PROBE, 'connection': value})
            with patch.object(whad_backend, 'library', side_effect=AssertionError('must validate before IO')):
                with self.assertRaises(Invalid):
                    whad_backend.Client(PEER, False, connection=value)

    def test_real_client_forwards_public_connection_options_on_open_and_reconnect(self):
        sent, cleanup = [], []
        peer = types.SimpleNamespace(get_mtu=lambda: 23, disconnect=lambda: cleanup.append('disconnect'))
        central = ConnectionCentral(cleanup, lambda *args, **kwargs: sent.append((args, kwargs)) or peer)
        owner = types.SimpleNamespace(device=object(), call=lambda action, seconds: action(),
                                      close=lambda *actions: [action() for action in actions])
        class ChannelMap:
            def __init__(self, value):
                self.value = value

            @classmethod
            def from_bytes(cls, value):
                return cls(value)
        module = types.ModuleType('whad.hub.ble')
        module.ChannelMap = ChannelMap
        options = {'channel_map': '0100000000', 'hop_interval': 1, 'hop_increment': 31}
        with patch.object(whad_backend, 'library', return_value=types.SimpleNamespace(BLE=ConnectionBLE, Central=lambda device: central)), \
             patch.dict(sys.modules, {'whad.hub.ble': module}):
            client = whad_backend.Client(PEER, False, 4, connection=options, device=lambda: owner)
            options['hop_interval'] = 999  # caller cannot mutate reconnect settings
            client.reconnect()
            client.close()
        self.assertEqual(len(sent), 2)
        for args, kwargs in sent:
            self.assertEqual(args, (PEER,))
            self.assertEqual({k: v for k, v in kwargs.items() if k != 'channel_map'},
                             {'random': False, 'timeout': 4, 'hop_interval': 1, 'hop_increment': 31})
            self.assertEqual(kwargs['channel_map'].value, b'\x01\0\0\0\0')
        self.assertEqual(cleanup, ['disconnect', 'stop', 'disconnect', 'stop'])
        self.assertFalse(central.started)

    def test_connection_option_failure_keeps_owner_cleanup_and_no_hidden_defaults(self):
        closed, attempts = [], []
        def connect(*args, **kwargs):
            attempts.append(kwargs)
            raise gatt.Lost()
        central = ConnectionCentral(closed, connect)
        owner = types.SimpleNamespace(device=object(), call=lambda action, seconds: action(),
                                      close=lambda *actions: [action() for action in actions] and closed.append('device'))
        with patch.object(whad_backend, 'library', return_value=types.SimpleNamespace(BLE=ConnectionBLE, Central=lambda device: central)):
            with self.assertRaises(gatt.Lost):
                whad_backend.Client(PEER, True, 4, connection={'hop_interval': 1}, device=lambda: owner)
        self.assertEqual(attempts, [{'random': True, 'timeout': 4, 'hop_interval': 1}] * 2)
        self.assertEqual(closed, ['stop', 'stop', 'device'])
        self.assertFalse(central.started)

    def test_context_forwards_checked_connection_only_for_whad_link_test(self):
        for scenario, connection in (('link-test', {'channel_map': '010000001F', 'hop_interval': 1}),
                                     ('link-test', None), ('inventory', None)):
            with self.subTest(scenario=scenario, connection=connection):
                more = {}
                if scenario == 'link-test':
                    more = {'link_test': {'probe': PROBE}, 'consent': ['robustness']}
                    if connection is not None:
                        more['link_test']['connection'] = connection
                plan = operations.checked(operations.draft(scenario, 'le', 'whad', [(PEER, 'public')], **more))
                if scenario != 'link-test':
                    # The dispatcher guard also prevents accidental future forwarding
                    # if a non-link consumer has a similarly named nested field.
                    plan['link_test'] = {'connection': {'hop_interval': 1}}
                place = Place()
                context = scenarios.Context('ble-radio', plan, place.data, runtime=place.runtime)
                with patch.object(whad_backend, 'Client') as client:
                    self.assertIs(context.connect(False), client.return_value)
                expected = {} if connection is None else {'connection': {'channel_map': '010000001f', 'hop_interval': 1}}
                client.assert_called_once_with(PEER, False, plan['limits']['request_seconds'], **expected)


if __name__ == '__main__':
    unittest.main()
