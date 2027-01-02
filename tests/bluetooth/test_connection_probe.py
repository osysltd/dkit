"""Isolated initial-frame fixtures: fake clients/transport only, no radio access."""
import copy
import json
import pathlib
import struct
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib import session
from lib.bluetooth import assessment, connection_probe as probe, gatt, lifecycle, operations
from lib.bluetooth.problems import Busy, Invalid, Problem, Unavailable
from lib.bluetooth.whad_lifetime import Owner

PEER = {'address': '12:34:56:78:9A:BC', 'address_type': 'public'}
SELECTOR = {'service': '180f', 'characteristic': '2a19'}
SPEC = {'probe': SELECTOR, 'preset': 'reference', 'channel': 37}


class Record:
    def __init__(self):
        self.value = {'events': [], 'operations': [], 'limitations': []}
        self.closing = []

    def close_with(self, name, action):
        self.closing.append((name, action))

    def limit(self, name):
        self.value['limitations'].append(name)

    def operation(self, label, method, result, **more):
        self.value['operations'].append({'label': label, 'method': method,
                                         'delivery': result.delivery, 'verified': result.verified,
                                         'error': result.error, **more})

    def save(self):
        pass


class Clock:
    now = 0

    def __call__(self):
        return self.now


def context():
    return types.SimpleNamespace(plan={'scenario': 'connection-probe', 'backend': 'whad', 'transport': 'le',
                                       'role': 'client', 'peers': [dict(PEER)], 'consent': ['robustness', 'emulation'],
                                       'connection_probe': copy.deepcopy(SPEC),
                                       'limits': {'request_seconds': 15, 'campaign_seconds': 300, 'cases': 100}},
                                 run=Record(), say=lambda text: None)


class Client:
    generation = 0

    def __init__(self, trace, number, value=b'private baseline', handle=3, fail_close=False):
        self.trace, self.number, self.value, self.handle = trace, number, value, handle
        self.fail_close, self.closes = fail_close, 0

    def attributes(self):
        self.trace.append(('discover', self.number))
        return gatt.numbered([('180f', [('2a19', self.handle, 2, [], None)])])

    def read(self, attribute):
        self.trace.append(('read', self.number, attribute.handle))
        if isinstance(self.value, BaseException):
            raise self.value
        return self.value

    def close(self):
        self.trace.append(('close_client', self.number))
        self.closes += 1
        if self.fail_close:
            raise Problem('Private transport detail', 'dongle_cleanup_pending')


class Raw:
    def __init__(self, trace, accepted=True, error=None, close_error=None):
        self.trace, self.accepted, self.error, self.close_error = trace, accepted, error, close_error
        self.attempted = self.submitted = 0
        self.initial_stop_acknowledged = self.stop_acknowledged = False
        self.stage, self.closes = 'opened', 0

    def submit(self, deadline):
        self.trace.extend(['initial_stop', 'configure', 'send'])
        self.initial_stop_acknowledged = True
        self.attempted = 1
        self.stage = 'send'
        if self.error:
            raise self.error
        self.submitted = int(self.accepted)
        return self.accepted

    def close(self):
        self.closes += 1
        self.trace.extend(['final_stop', 'close_raw'])
        if self.close_error:
            raise self.close_error
        self.stop_acknowledged = True


class WorkflowTests(unittest.TestCase):
    def execute(self, *, values=None, raw=None, c=None, baseline_close=False, factory_error=None):
        c, trace, clock = c or context(), [], Clock()
        clients = []
        values = values or [b'private baseline', b'private baseline']

        def client_factory(ctx):
            self.assertIs(ctx, c)
            if clients:
                self.assertEqual(clients[0].closes, 1)
                self.assertIn('close_raw', trace)
            client = Client(trace, len(clients), values[len(clients)], 3 + 4 * len(clients), baseline_close)
            clients.append(client)
            trace.append(('open_client', len(clients) - 1))
            return client

        raw = raw or Raw(trace)
        raw.trace = trace

        def raw_factory(ctx, spec, peer, *, clock):
            self.assertEqual(clients[0].closes, 1)
            self.assertEqual(peer, PEER)
            trace.append('open_raw')
            if factory_error:
                raise factory_error
            return raw

        probe.run(c, client_factory=client_factory, raw_factory=raw_factory, clock=clock)
        return c, trace, clients, raw

    def test_strict_schema_required_finite_selection_and_consents(self):
        checked = probe.checked(SPEC)
        self.assertEqual(checked['probe']['service'], gatt.full('180f'))
        self.assertEqual(probe.required_consents(), {'robustness', 'emulation'})
        for name in probe.PRESETS:
            for channel in (37, 38, 39):
                self.assertEqual(probe.checked({**SPEC, 'preset': name, 'channel': channel})['preset'], name)
        invalid = [None, [], {}, {**SPEC, 'preset': []}, {**SPEC, 'preset': 'arbitrary'},
                   {**SPEC, 'channel': True}, {**SPEC, 'channel': 36}, {**SPEC, 'channel': 40},
                   {**SPEC, 'raw': '00'}, {**SPEC, 'probe': {'handle': 3}}]
        invalid += [{k: v for k, v in SPEC.items() if k != missing} for missing in SPEC]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(Invalid):
                probe.checked(value)

    def test_invalid_plan_never_opens_transport(self):
        for change in ({'backend': 'bluez'}, {'transport': 'classic'}, {'role': 'server'},
                       {'peers': []}, {'peers': [PEER, PEER]}, {'consent': ['robustness']},
                       {'consent': [{}]},
                       {'connection_probe': {**SPEC, 'count': 2}}):
            c = context()
            c.plan.update(change)
            with self.subTest(change=change), self.assertRaises((Invalid, Unavailable)):
                probe.run(c, client_factory=lambda ctx: self.fail('unexpected client open'),
                          raw_factory=lambda *a, **k: self.fail('unexpected raw open'))

    def test_handoff_fresh_database_and_queue_are_not_remote_ack(self):
        c, trace, clients, raw = self.execute()
        self.assertEqual(trace, [('open_client', 0), ('discover', 0), ('read', 0, 3), ('close_client', 0),
                                 'open_raw', 'initial_stop', 'configure', 'send', 'final_stop', 'close_raw',
                                 ('open_client', 1), ('discover', 1), ('read', 1, 7), ('close_client', 1)])
        note = c.run.value['campaign']
        self.assertEqual((note['attempted_pdus'], note['submitted_pdus']), (1, 1))
        self.assertEqual(note['fixture'], 'UNSYNCHRONIZED_FIXTURE')
        self.assertEqual(note['recovery'], 'healthy')
        self.assertEqual(c.run.value['operations'][0]['delivery'], 'queued')
        self.assertIsNone(c.run.value['operations'][0]['verified'])
        self.assertEqual(raw.closes, 1)
        for _, close in reversed(c.run.closing):
            close()
        self.assertEqual([cl.closes for cl in clients], [1, 1])
        self.assertTrue({'no_tifs_alignment', 'no_central_session_from_raw', 'no_remote_ack'} <=
                        set(c.run.value['limitations']))
        encoded = json.dumps(c.run.value)
        self.assertNotIn(PEER['address'], encoded)
        self.assertNotIn('private baseline', encoded)
        self.assertNotIn('advertisement', encoded)

    def test_baseline_denied_lost_missing_prevents_raw(self):
        for value in (gatt.Denied(2), gatt.NoAnswer(), gatt.Lost()):
            c, trace, clients, raw = self.execute(values=[value])
            self.assertNotIn('open_raw', trace)
            self.assertEqual(raw.attempted, 0)
            self.assertEqual(clients[0].closes, 1)
            self.assertEqual(c.run.value['campaign']['recovery'], 'not_attempted')

    def test_refusal_and_timeout_still_close_before_fresh_health(self):
        for accepted, error, delivery in ((False, None, 'local_error'), (True, gatt.NoAnswer(), 'timeout'),
                                           (True, gatt.Lost(), 'lost')):
            raw = Raw([], accepted=accepted, error=error)
            c, trace, _, raw = self.execute(raw=raw)
            note = c.run.value['campaign']
            self.assertEqual((note['attempted_pdus'], note['submitted_pdus']), (1, 0))
            self.assertEqual(c.run.value['operations'][0]['delivery'], delivery)
            self.assertEqual(note['recovery'], 'healthy')
            self.assertLess(trace.index('close_raw'), trace.index(('open_client', 1)))
            self.assertNotIn('nothing_was_sent', c.run.value['limitations'])
            self.assertIn('controller_acceptance_not_confirmed', c.run.value['limitations'])

    def test_fresh_health_compares_private_value_and_catches_new_failures(self):
        for value, expected in ((b'changed', 'changed'), (gatt.Denied(2), 'denied'),
                                 (gatt.NoAnswer(), 'no_answer'), (gatt.Lost(), 'lost')):
            c, _, clients, _ = self.execute(values=[b'private baseline', value])
            self.assertEqual(c.run.value['campaign']['recovery'], expected)
            self.assertEqual(clients[1].closes, 1)

    def test_close_failure_quarantines_and_never_opens_next_owner(self):
        with self.assertRaises(Problem):
            self.execute(baseline_close=True)
        raw = Raw([], close_error=Problem('private', 'dongle_cleanup_pending'))
        c = context()
        with self.assertRaises(Problem):
            self.execute(c=c, raw=raw)
        self.assertEqual(c.run.value['campaign']['recovery'], 'not_attempted')
        self.assertEqual(c.run.value['campaign']['raw_cleanup'], 'failed')

    def test_cancellation_preserves_interruption_and_stops_raw(self):
        for error in (KeyboardInterrupt(), EOFError()):
            raw, c = Raw([], error=error), context()
            with self.assertRaises(type(error)):
                self.execute(c=c, raw=raw)
            self.assertEqual(raw.closes, 1)
            self.assertTrue(raw.stop_acknowledged)
            self.assertEqual(c.run.value['campaign']['reason'], 'stopped')

    def test_default_factory_explicitly_clears_mutated_connection_options(self):
        c = context()
        c.plan['link_test'] = {'connection': {'hop_interval': 1}}
        with patch.object(probe.whad_backend, 'Client') as client:
            probe.default_client(c)
        self.assertEqual(client.call_args.kwargs['connection'], {})

    def test_insufficient_campaign_budget_opens_nothing(self):
        c = context()
        c.plan['limits']['campaign_seconds'] = 1
        probe.run(c, client_factory=lambda ctx: self.fail('budget should prevent open'))
        self.assertEqual(c.run.value['campaign']['reason'], 'insufficient_recovery_budget')

    def test_evidence_save_failure_cannot_skip_raw_stop(self):
        c, raw = context(), Raw([])
        c.run.operation = lambda *a, **k: (_ for _ in ()).throw(Problem('storage', 'evidence_not_saved'))
        with self.assertRaises(Problem):
            self.execute(c=c, raw=raw)
        self.assertTrue(raw.stop_acknowledged)
        self.assertEqual(raw.closes, 1)

    def test_interruption_survives_cleanup_failure_and_retains_failure_marker(self):
        error = KeyboardInterrupt()
        raw = Raw([], error=error, close_error=Problem('private', 'dongle_cleanup_pending'))
        with self.assertRaises(KeyboardInterrupt) as found:
            self.execute(raw=raw)
        self.assertIs(found.exception, error)
        self.assertEqual(error.bluetooth_cleanup_failure, 'dongle')

    def test_late_attempt_is_counted_after_cleanup_and_original_result_retained(self):
        raw = Raw([])
        original_close = raw.close

        def delayed_submission(deadline):
            raise gatt.NoAnswer()

        def late_close():
            raw.attempted = 1
            original_close()
        raw.submit = delayed_submission
        raw.close = late_close
        c, _, _, _ = self.execute(raw=raw)
        self.assertEqual(c.run.value['campaign']['attempted_pdus'], 1)
        self.assertEqual(c.run.value['campaign']['submission_result'], 'timeout')

    def test_baseline_spending_recovery_reserve_prevents_raw_open(self):
        c, clock = context(), Clock()
        client = Client([], 0)
        original_read = client.read

        def read(attribute):
            clock.now = 100
            return original_read(attribute)
        client.read = read
        probe.run(c, client_factory=lambda ctx: client,
                  raw_factory=lambda *a, **k: self.fail('raw open without recovery budget'), clock=clock)
        self.assertEqual(c.run.value['campaign']['reason'], 'insufficient_recovery_budget')
        self.assertEqual(client.closes, 1)

    def test_real_assessment_completes_and_reads_queued_timeout_and_no_rf_campaigns(self):
        for mode, attempted, submitted in (('queued', 1, 1), ('timeout', 1, 0), ('no_rf', 0, 0)):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                plan = operations.checked(operations.draft(
                    'connection-probe', 'le', 'whad', [(PEER['address'], PEER['address_type'])],
                    connection_probe=SPEC, consent=['robustness', 'emulation'],
                    limits={'campaign_seconds': 1 if mode == 'no_rf' else 300}))
                trace, clients = [], []
                raw = Raw(trace, error=gatt.NoAnswer() if mode == 'timeout' else None)

                def client_factory(ctx):
                    self.assertNotEqual(mode, 'no_rf')
                    client = Client(trace, len(clients))
                    clients.append(client)
                    return client

                def raw_factory(*args, **kwargs):
                    self.assertNotEqual(mode, 'no_rf')
                    return raw

                runtime = lifecycle.Runtime(str(pathlib.Path(temporary) / 'runtime'))
                with patch.object(probe.whad_backend, 'open_device', side_effect=AssertionError('unexpected device open')):
                    with assessment.Run('ble-radio', plan, temporary, runtime, [('uart0', 'control')], say=lambda _: None) as record:
                        c = types.SimpleNamespace(plan=plan, run=record, say=lambda _: None)
                        probe.run(c, client_factory=client_factory, raw_factory=raw_factory, clock=Clock())
                self.assertEqual(record.code, 0)
                self.assertEqual(record.value['campaign']['attempted'], attempted)
                self.assertEqual(record.value['campaign']['submitted_pdus'], submitted)
                self.assertEqual(record.value['execution'], 'completed')
                self.assertEqual(record.value['cleanup']['status'], 'restored' if attempted else 'not_required')
                self.assertTrue(record.session.ended)
                self.assertEqual(runtime.locks, {})
                self.assertEqual(assessment.check(record.value), record.value)
                self.assertIn('Cases: %d of 1' % attempted, '\n'.join(assessment.summary(record.value)))
                cases = [item for item in assessment.observations(record.value) if item['code'] == 'bluetooth.cases']
                self.assertEqual([(item['value'], item['requested']) for item in cases], [(attempted, 1)])
                stored = json.loads((pathlib.Path(record.folder) / 'assessment.json').read_text())
                self.assertEqual(assessment.check(stored), record.value)
                self.assertEqual([client.closes for client in clients], [1, 1] if attempted else [])

    def test_closed_window_is_interrupted_in_campaign_and_actual_assessment(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan = operations.checked(operations.draft(
                'connection-probe', 'le', 'whad', [(PEER['address'], PEER['address_type'])],
                connection_probe=SPEC, consent=['robustness', 'emulation']))
            trace, clients, error = [], [], session.Closed(1)
            raw = Raw(trace, error=error)

            def client_factory(ctx):
                client = Client(trace, len(clients))
                clients.append(client)
                return client

            runtime = lifecycle.Runtime(str(pathlib.Path(temporary) / 'runtime'))
            with patch.object(probe.whad_backend, 'open_device', side_effect=AssertionError('unexpected device open')):
                with self.assertRaises(session.Closed) as found:
                    with assessment.Run('ble-radio', plan, temporary, runtime, [('uart0', 'control')], say=lambda _: None) as record:
                        c = types.SimpleNamespace(plan=plan, run=record, say=lambda _: None)
                        probe.run(c, client_factory=client_factory, raw_factory=lambda *a, **k: raw, clock=Clock())
            self.assertIs(found.exception, error)
            self.assertEqual(record.value['campaign']['reason'], 'stopped')
            self.assertEqual(record.value['campaign']['submission_result'], 'interrupted')
            self.assertEqual(record.value['execution'], 'interrupted')
            self.assertEqual(record.code, 130)
            self.assertEqual(record.value['cleanup']['status'], 'restored')
            self.assertTrue(record.session.ended)
            self.assertEqual(runtime.locks, {})
            self.assertTrue(raw.stop_acknowledged)
            self.assertEqual(raw.closes, 1)
            self.assertEqual([client.closes for client in clients], [1])
            self.assertEqual(assessment.check(record.value), record.value)
            stored = json.loads((pathlib.Path(record.folder) / 'assessment.json').read_text())
            self.assertEqual(assessment.check(stored), record.value)


class FrameTests(unittest.TestCase):
    def frame(self, name='reference', peer=None, seed=b'0' * 16):
        return probe.fixture({**SPEC, 'preset': name}, peer or PEER, seed)

    def test_fixed_fully_backed_frames_have_owned_identity_and_fields(self):
        original = self.frame()
        self.assertEqual(len(original), 36)
        self.assertEqual(original[:2], b'\x45\x22')
        self.assertEqual(original[8:14], bytes.fromhex('BC9A78563412'))
        self.assertEqual(original[7] & 0xC0, 0xC0)
        self.assertNotEqual(original[2:8], original[8:14])
        self.assertEqual(original, self.frame())
        self.assertNotEqual(original[2:8], self.frame(seed=b'1' * 16)[2:8])
        random_frame = self.frame(peer={**PEER, 'address_type': 'random'})
        self.assertEqual(random_frame[0], 0xC5)
        self.assertEqual(struct.unpack_from('<BHHHH', original, 21), (1, 0, 40, 0, 100))
        self.assertEqual(original[30:35], b'\xff\xff\xff\xff\x1f')
        self.assertEqual(original[35], 7)
        self.assertTrue(probe.valid_access_address(int.from_bytes(original[14:18], 'little')))
        for name, changes in (('window-size-zero', {21: 0}), ('window-offset-range', {22: 41}),
                              ('latency-range', {26: 244, 27: 1}), ('supervision-relation', {28: 10})):
            expected = bytearray(original)
            for index, value in changes.items():
                expected[index] = value
            self.assertEqual(self.frame(name), bytes(expected))

    def test_access_address_and_nonce_boundaries(self):
        for value in (0, 0xFFFFFFFF, 0x8E89BED6, 0x8E89BED7, 0x55555555, True, -1, 1 << 32):
            self.assertFalse(probe.valid_access_address(value))
        for nonce in (b'', b'short', 'string', b'x' * 17):
            with self.assertRaises(Invalid):
                self.frame(seed=nonce)
        with patch.object(probe, 'valid_access_address', return_value=False), self.assertRaises(Unavailable):
            self.frame()

    def test_owned_identity_cannot_equal_explicit_target(self):
        original = self.frame()
        identity = ':'.join('%02X' % byte for byte in original[2:8][::-1])
        different = self.frame(peer={'address': identity, 'address_type': 'random'})
        self.assertNotEqual(different[2:8], different[8:14])
        self.assertNotEqual(different[2:8], original[2:8])

    def test_reference_and_each_semantic_violation_are_independently_asserted(self):
        def validity(raw):
            window, offset, interval, latency, timeout = struct.unpack_from('<BHHHH', raw, 21)
            return {'window': 1 <= window <= min(8, interval - 1), 'offset': 0 <= offset <= interval,
                    'latency': 0 <= latency <= 499, 'timeout_range': 10 <= timeout <= 3200,
                    'timeout_relation': timeout * 4 > (latency + 1) * interval}
        self.assertTrue(all(validity(self.frame()).values()))
        for name, failed in (('window-size-zero', {'window'}), ('window-offset-range', {'offset'}),
                              ('latency-range', {'latency', 'timeout_relation'}),
                              ('supervision-relation', {'timeout_relation'})):
            result = validity(self.frame(name))
            self.assertEqual({key for key, valid in result.items() if not valid}, failed)


class Success:
    pass


class TransportTests(unittest.TestCase):
    def raw(self, *, replies=None, normalized=False, firmware=True, capability=True, owner=None, clock=None,
            configured=True, sent=True, send_error=None, on_config=None):
        c, self.trace = context(), []
        c.run.value['campaign'] = {}
        self.responses = list(replies or [True, True])
        outer = self

        class FakeOwner:
            device = types.SimpleNamespace(info=types.SimpleNamespace())
            closed = False

            def call(self, action, seconds):
                self.last_wait = seconds
                return action()

            def close(self, action):
                outer.trace.append('owner_close')
                if not self.closed:
                    if action() is False:
                        raise Problem('Stop refused', 'dongle_cleanup_failed')
                    self.closed = True

        class Connector:
            hub = types.SimpleNamespace(ble=types.SimpleNamespace(create_stop=lambda: 'stop'))

            def __init__(self, device):
                pass

            def can_send(self):
                return capability

            support_raw_pdu = can_send
            can_sniff_advertisements = can_send

            def send_command(self, command, keep):
                outer.trace.append('stop')
                return Success() if outer.responses.pop(0) else object()

            def sniff_advertisements(self, **kw):
                outer.trace.append(('config', kw))
                if on_config:
                    on_config()
                return configured

            def send_pdu(self, frame, **kw):
                outer.trace.append(('send', bytes(frame), kw))
                if send_error:
                    raise send_error
                return sent

            def stop(self):
                outer.fail('conditional BLE.stop must never be used')

        owner = owner or FakeOwner()
        library = lambda: (Connector, (lambda raw: raw[:-1]) if normalized else bytes,
                           'unknown', object, Success, lambda value: value)
        with patch.object(probe, 'qualified_firmware', return_value=firmware):
            raw = probe.RawSession(c, probe.checked(SPEC), PEER, clock=clock or Clock(),
                                   device=lambda: owner, library=library, nonce=lambda n: b'0' * n)
        return raw, c, owner

    def test_native_unknown_direction_channel_and_final_stop_without_start(self):
        raw, c, owner = self.raw()
        self.assertTrue(raw.submit(10))
        raw.close()
        sent = [value for value in self.trace if isinstance(value, tuple) and value[0] == 'send']
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][2], {'conn_handle': 37, 'direction': 'unknown', 'access_address': 0x8E89BED6})
        self.assertTrue(owner.closed)
        self.assertTrue(raw.initial_stop_acknowledged and raw.stop_acknowledged)
        self.assertEqual(self.trace.count('stop'), 2)
        raw.close()
        self.assertEqual(self.trace.count('stop'), 2)
        self.assertNotIn('advertisement', json.dumps(c.run.value))

    def test_initial_stop_refusal_and_encoding_change_never_send(self):
        for settings in ({'replies': [False, True]}, {'normalized': True}):
            raw, _, _ = self.raw(**settings)
            with self.assertRaises((Unavailable, Invalid)):
                raw.submit(10)
            raw.close()
            self.assertFalse(any(isinstance(v, tuple) and v[0] == 'send' for v in self.trace))

    def test_capability_or_firmware_rejection_still_closes_acquired_owner(self):
        for settings in ({'firmware': False}, {'capability': False}):
            with self.assertRaises(Unavailable):
                self.raw(**settings)
            self.assertIn('owner_close', self.trace)
            self.assertIn('stop', self.trace)

    def test_configuration_refusal_prevents_send_and_final_stop_refusal_is_failure(self):
        raw, _, _ = self.raw(configured=False)
        with self.assertRaises(Unavailable):
            raw.submit(10)
        raw.close()
        self.assertEqual(raw.attempted, 0)
        raw, c, owner = self.raw(replies=[True, False])
        raw.submit(10)
        with self.assertRaises(Problem):
            raw.close()
        self.assertFalse(owner.closed)
        self.assertFalse(raw.stop_acknowledged)
        self.assertEqual(c.run.value['campaign']['raw_cleanup'], 'failed')

    def test_transport_refusal_and_exception_never_allow_a_second_attempt(self):
        for settings in ({'sent': False}, {'send_error': gatt.NoAnswer()}, {'send_error': KeyboardInterrupt()}):
            raw, _, _ = self.raw(**settings)
            try:
                result = raw.submit(10)
                self.assertFalse(result)
            except (gatt.NoAnswer, KeyboardInterrupt):
                pass
            self.assertEqual((raw.attempted, raw.submitted), (1, 0))
            with self.assertRaises(Invalid):
                raw.submit(10)
            raw.close()
            self.assertTrue(raw.stop_acknowledged)

    def test_configuration_spending_window_cannot_start_send(self):
        clock = Clock()
        raw, _, _ = self.raw(clock=clock, on_config=lambda: setattr(clock, 'now', 8))
        with self.assertRaises(probe.Deadline):
            raw.submit(10)
        self.assertEqual(raw.attempted, 0)
        raw.close()

    def test_raw_deadline_reserves_cleanup_and_never_retries(self):
        raw, _, _ = self.raw()
        with self.assertRaises(probe.Deadline):
            raw.submit(3)
        raw.close()
        self.assertEqual(raw.attempted, 0)

    def test_delayed_worker_rechecks_deadline_before_any_effect(self):
        clock = Clock()
        raw, _, owner = self.raw(clock=clock)
        original_call = owner.call

        def delayed(action, seconds):
            clock.now = 12
            return original_call(action, seconds)
        owner.call = delayed
        with self.assertRaises(probe.Deadline):
            raw.submit(10)
        self.assertNotIn('stop', self.trace)
        self.assertEqual(raw.attempted, 0)
        raw.close()
        self.assertTrue(raw.stop_acknowledged)

    def test_backing_is_revalidated_before_any_rf_configuration(self):
        raw, _, _ = self.raw()
        raw.frame = b'\x45\x22' + b'\0' * 33
        with self.assertRaises(Invalid):
            raw.submit(10)
        raw.close()
        self.assertFalse(any(isinstance(v, tuple) and v[0] in ('config', 'send') for v in self.trace))

    def test_real_owner_pending_worker_blocks_new_owner_until_cleanup(self):
        release, started = threading.Event(), threading.Event()
        with patch('lib.bluetooth.whad_lifetime.port.hold'), patch('lib.bluetooth.whad_lifetime.port.release'):
            owner = Owner()
            owner.device = types.SimpleNamespace(info=None, close=lambda: self.trace.append('device_close'))
            self.trace = []

            def pending():
                started.set()
                release.wait(2)

            try:
                with self.assertRaises(gatt.NoAnswer):
                    owner.call(pending, 0.01)
                self.assertTrue(started.is_set())
                with self.assertRaises(Problem):
                    owner.close(lambda: self.trace.append('deferred_stop'), seconds=0.01)
                with self.assertRaises(Busy):
                    Owner()
                self.assertEqual(self.trace, [])
            finally:
                release.set()
                owner.close(seconds=2)
            self.assertEqual(self.trace, ['deferred_stop', 'device_close'])
            replacement = Owner()
            replacement.close()

    def test_raw_session_pending_submission_defers_final_stop_and_quarantines(self):
        release, started, trace = threading.Event(), threading.Event(), []

        class Connector:
            hub = types.SimpleNamespace(ble=types.SimpleNamespace(create_stop=lambda: 'stop'))

            def __init__(self, device):
                pass

            def can_send(self):
                return True

            support_raw_pdu = can_send
            can_sniff_advertisements = can_send

            def send_command(self, command, keep):
                trace.append('stop')
                return Success()

            def sniff_advertisements(self, **kw):
                return True

            def send_pdu(self, frame, **kw):
                trace.append('send_started')
                started.set()
                release.wait(2)
                trace.append('send_finished')
                return True

        with patch('lib.bluetooth.whad_lifetime.port.hold'), patch('lib.bluetooth.whad_lifetime.port.release'):
            owner, c = Owner(), context()
            owner.device = types.SimpleNamespace(info=None, close=lambda: trace.append('device_close'))
            c.run.value['campaign'] = {}
            library = lambda: (Connector, bytes, 'unknown', object, Success, lambda value: value)
            with patch.object(probe, 'qualified_firmware', return_value=True):
                raw = probe.RawSession(c, SPEC, PEER, clock=Clock(), device=lambda: owner, library=library)
            original_close = owner.close
            try:
                with self.assertRaises(gatt.NoAnswer):
                    raw.submit(4.01)
                self.assertTrue(started.is_set())
                with patch.object(owner, 'close', side_effect=lambda *actions: original_close(*actions, seconds=0.01)):
                    with self.assertRaises(Problem):
                        raw.close()
                self.assertEqual(trace, ['stop', 'send_started'])
                self.assertEqual(c.run.value['campaign']['raw_cleanup'], 'failed')
                with self.assertRaises(Busy):
                    Owner()
            finally:
                release.set()
                original_close(seconds=2)
            raw.close()
            self.assertEqual(trace, ['stop', 'send_started', 'send_finished', 'stop', 'device_close'])
            self.assertTrue(raw.stop_acknowledged)
            self.assertEqual((raw.attempted, raw.submitted), (1, 0))


if __name__ == '__main__':
    unittest.main()
