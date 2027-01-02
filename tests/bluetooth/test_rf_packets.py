"""Finite RF packet fixture contracts; synthetic transports, no UART or RF."""
from pathlib import Path
import json
import sys
import threading
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import gatt, port, rf_packets as rf, whad_lifetime
from lib.bluetooth.problems import Busy, Invalid, Problem, Unavailable


class Success:
    pass


class CommandResult:
    pass


class Clock:
    def __init__(self):
        self.now = 0.

    def __call__(self):
        return self.now

    def wait(self, seconds):
        if seconds < 0:
            raise AssertionError('negative wait')
        self.now += seconds


class Record:
    def __init__(self):
        self.value = {'events': [], 'operations': [], 'limitations': []}
        self.closing, self.text = [], []

    def limit(self, name):
        self.value['limitations'].append(name)

    def save(self, every=0):
        pass

    def close_with(self, name, action):
        self.closing.append((name, action))

    def say(self, text):
        self.text.append(text)

    def operation(self, label, method, outcome, **options):
        self.value['operations'].append({'label': label, 'method': method,
                                         'delivery': outcome.delivery, 'verified': outcome.verified, **options})


class Device:
    def __init__(self, transport='phy'):
        self.transport, self.actions, self.stop_results = transport, [], []
        self.info = types.SimpleNamespace(version_str='1.1.6', whad_version=2, fw_author='Romain Cayre',
                                         fw_url='https://github.com/whad-team/butterfly')
        self.masks = {domain: sum(1 << bit for bit in rf.COMMANDS[name]) for name, domain in rf.DOMAINS.items()}
        self.raw, self.present = True, True
        self.hub = types.SimpleNamespace(**{name: types.SimpleNamespace(create_stop=lambda name=name: ('stop', name))
                                           for name in rf.DOMAINS})

    def has_domain(self, domain):
        return self.present and domain in self.masks

    def get_domain_commands(self, domain):
        return self.masks.get(domain, 0)

    def get_domain_capability(self, _domain):
        return 0 if self.raw else 0x80

    def send_command(self, command, keep=None):
        if command != ('stop', self.transport) or keep is not CommandResult:
            raise AssertionError('wrong domain Stop')
        self.actions.append('stop')
        result = self.stop_results.pop(0) if self.stop_results else Success()
        if isinstance(result, BaseException):
            raise result
        return result

    def close(self):
        self.actions.append('device_close')


class Connector:
    def __init__(self, device, clock):
        self.device, self.clock = device, clock
        self.delays, self.results, self.sent, self.methods = {}, {}, [], []

    def action(self, name, *args, **kwargs):
        self.device.actions.append((name, args, kwargs))
        self.clock.now += self.delays.get(name, 0)
        result = self.results.get(name, True)
        if callable(result):
            return result()
        if isinstance(result, BaseException):
            raise result
        return result

    def support_raw_pdu(self):
        return self.device.raw

    def set_gfsk(self, **kw):
        return self.action('gfsk', **kw)

    def set_datarate(self, rate):
        return self.action('datarate', rate)

    def set_endianness(self, value):
        return self.action('endianness', value)

    def set_tx_power(self, value):
        return self.action('power', value)

    def set_sync_word(self, word):
        return self.action('sync', word)

    def set_packet_size(self, size):
        return self.action('size', size)

    def set_frequency(self, frequency):
        return self.action('frequency', frequency)

    def start_sniff(self, **kw):
        return self.action('sniff', **kw)

    def set_end_device_mode(self, channel):
        return self.action('end_device', channel)

    def start(self):
        return self.action('start')

    def send(self, packet, **kw):
        self.methods.append('send')
        self.sent.append((self.clock.now, bytes(packet), kw))
        return self.action('send', **kw)

    def send_mac(self, pdu, **kw):
        self.methods.append('send_mac')
        self.sent.append((self.clock.now, bytes(pdu), kw))
        return self.action('send', **kw)


class Owner:
    def __init__(self, device):
        self.device, self.closed, self.calls = device, False, []

    def call(self, action, seconds):
        self.calls.append(seconds)
        return action()

    def close(self, *before):
        if self.closed:
            return
        for action in before:
            if action() is False:
                raise Problem('Stop refused.', 'dongle_cleanup_failed')
        self.device.close()
        self.closed = True


def settings(transport, **more):
    return {('frequencies_mhz' if transport == 'phy' else 'channels'):
            ([2400, 2450, 2500] if transport == 'phy' else [0, 50, 100] if transport == 'esb' else [11, 18, 26]), **more}


def context(transport='phy', **more):
    return types.SimpleNamespace(plan={'scenario': 'rf-packets', 'backend': 'whad', 'transport': transport,
                                      'role': 'transmitter', 'consent': ['interference'],
                                      'rf_packets': settings(transport),
                                      'limits': {'rf_seconds': 3, 'per_second': 5}, **more}, run=Record())


def api(connector, transport, factory=None, restore=lambda: None):
    return types.SimpleNamespace(connector=factory or (lambda _: connector),
                                 packet=lambda: rf.DOT_FRAME if transport == 'dot15d4' else rf.FIXTURE,
                                 options={'endianness': 'little', 'power': 'low'},
                                 result=CommandResult, success=Success, keep=lambda value: value, restore=restore)


class Packets(unittest.TestCase):
    def test_packet_buffer_contract_requires_exact_repaired_metadata(self):
        info = Device().info
        for transport in rf.DOMAINS:
            self.assertFalse(rf.buffer_lifetime_qualified(transport, info))
        info.fw_url = rf.DKIT_FIRMWARE_URL
        for transport in rf.DOMAINS:
            self.assertTrue(rf.buffer_lifetime_qualified(transport, info))
        self.assertFalse(rf.buffer_lifetime_qualified('le', info))
        for key, value in (('fw_url', info.fw_url + '0'), ('version_str', '1.1.7'),
                           ('fw_author', 'other'), ('whad_version', 1)):
            with self.subTest(field=key):
                changed = types.SimpleNamespace(**vars(info))
                setattr(changed, key, value)
                self.assertFalse(rf.buffer_lifetime_qualified('phy', changed))

    def test_real_gate_uses_discovered_identity_before_configuration(self):
        for transport in rf.DOMAINS:
            for repaired in (False, True):
                with self.subTest(transport=transport, repaired=repaired):
                    device, clock, ctx = Device(transport), Clock(), context(transport)
                    if repaired:
                        from lib.bluetooth.advertisement_backend import DKIT_FIRMWARE_URL
                        device.info.fw_url = DKIT_FIRMWARE_URL
                    connector, owner = Connector(device, clock), Owner(device)
                    with patch.object(rf, 'library', return_value=api(connector, transport)):
                        if repaired:
                            rf.run(ctx, device=lambda: owner, clock=clock, wait=clock.wait)
                            self.assertTrue(connector.sent)
                        else:
                            with self.assertRaises(Unavailable) as rejected:
                                rf.run(ctx, device=lambda: owner, clock=clock, wait=clock.wait)
                            self.assertEqual(rejected.exception.reason, 'firmware_buffer_lifetime_unqualified')
                            self.assertEqual(connector.sent, [])
                            self.assertEqual(device.actions, ['stop', 'device_close'])

    def execute(self, transport='phy', ctx=None, connector=None, clock=None, device=None, owner=None, factory=None,
                qualified=True):
        ctx, clock, device = ctx or context(transport), clock or Clock(), device or Device(transport)
        connector = connector or Connector(device, clock)
        owner = owner or Owner(device)
        # Adapter/scheduling tests use a synthetic qualified firmware. Separate
        # assertions below enforce the real pinned PHY/ESB fail-closed boundary.
        with patch.object(rf, 'library', return_value=api(connector, transport, factory)), \
             patch.object(rf, 'buffer_lifetime_qualified', return_value=qualified):
            rf.run(ctx, device=lambda: owner, clock=clock, wait=clock.wait)
        return ctx, connector, owner, clock

    def test_explicit_ranges_normalize_to_one_target_list(self):
        for transport, name, key, start, stop, step in (
                ('phy', 'range_mhz', 'frequencies_mhz', 2400, 2500, 25),
                ('esb', 'channel_range', 'channels', 0, 100, 25),
                ('dot15d4', 'channel_range', 'channels', 11, 26, 5)):
            with self.subTest(transport=transport):
                result = rf.checked({name: {'start': start, 'stop': stop, 'step': step}}, transport)
                self.assertEqual(result, {key: list(range(start, stop + 1, step)), 'order': 'sequential', 'seed': 0})
                self.assertEqual(rf.checked(result, transport), result)
                explicit = rf.checked({key: [stop, start], 'order': 'random', 'seed': 7}, transport)
                self.assertEqual(explicit, {key: [stop, start], 'order': 'random', 'seed': 7})

    def test_strict_targets_negatives_and_boundaries(self):
        for transport, (low, high) in rf.BOUNDS.items():
            key, range_key = ('frequencies_mhz', 'range_mhz') if transport == 'phy' else ('channels', 'channel_range')
            bad = [None, [], {}, {key: []}, {key: [low, low]}, {key: [low - 1]}, {key: [high + 1]},
                   {key: [True]}, {key: [float(low)]}, {key: str(low)}, {key: [low], 'raw': 'aa'},
                   {key: [low], 'seed': True}, {key: [low], 'seed': -1}, {key: [low], 'seed': 1 << 63},
                   {key: [low], 'order': 'shuffle'}, {key: [low], range_key: {'start': low, 'stop': high, 'step': 1}},
                   {range_key: {'start': high, 'stop': low, 'step': 1}},
                   {range_key: {'start': low, 'stop': high, 'step': 0}},
                   {range_key: {'start': low, 'stop': high, 'step': True}},
                   {range_key: {'start': low, 'stop': high}},
                   {range_key: {'start': low, 'stop': high, 'step': 1, 'raw': True}}]
            for value in bad:
                with self.subTest(transport=transport, value=value), self.assertRaises(Invalid):
                    rf.checked(value, transport)
            self.assertEqual(rf.checked({key: [low, high], 'seed': (1 << 63) - 1}, transport)[key], [low, high])
        with self.assertRaises(Invalid):
            rf.checked({'channels': [1]}, 'le')

    def test_gate_requires_each_real_handler_and_raw_transport(self):
        for transport in rf.DOMAINS:
            device = Device(transport)
            self.assertTrue(rf.capable(device, transport))
            for bit in rf.COMMANDS[transport]:
                with self.subTest(transport=transport, missing=bit):
                    device.masks[rf.DOMAINS[transport]] ^= 1 << bit
                    self.assertFalse(rf.capable(device, transport))
                    device.masks[rf.DOMAINS[transport]] ^= 1 << bit
            device.raw = False
            self.assertEqual(rf.capable(device, transport), transport == 'phy')
            device.present = False
            self.assertFalse(rf.capable(device, transport))
        self.assertFalse(rf.capable(object(), 'esb'))
        self.assertFalse(rf.capable(Device(), 'le'))
        # Advertised Jam alone never qualifies an implementation.
        device = Device('phy')
        device.masks[rf.DOMAINS['phy']] = 1 << 17
        self.assertFalse(rf.capable(device, 'phy'))

    def test_pinned_packet_modes_fail_before_any_rf_configuration_despite_full_command_bitmap(self):
        for transport in rf.DOMAINS:
            with self.subTest(transport=transport):
                self.assertFalse(rf.buffer_lifetime_qualified(transport))
                device, clock, ctx = Device(transport), Clock(), context(transport)
                connector = Connector(device, clock)
                with self.assertRaises(Unavailable) as raised:
                    self.execute(transport, ctx, connector, clock, device, qualified=False)
                self.assertEqual(raised.exception.reason, 'firmware_buffer_lifetime_unqualified')
                self.assertEqual(device.actions, ['stop', 'device_close'])
                self.assertEqual(connector.sent, [])
                self.assertEqual(ctx.run.value['operations'], [])

    def test_invalid_plan_does_not_import_or_acquire(self):
        cases = [({'backend': 'bluez'}, Unavailable), ({'role': 'observer'}, Invalid),
                 ({'transport': 'le'}, Invalid), ({'consent': []}, Invalid),
                 ({'rf_packets': {'frequencies_mhz': []}}, Invalid)]
        for duration in (0, 31, True):
            cases.append(({'limits': {'rf_seconds': duration, 'per_second': 5}}, Invalid))
        for rate in (0, 21, True):
            cases.append(({'limits': {'rf_seconds': 3, 'per_second': rate}}, Invalid))
        for changes, error in cases:
            with self.subTest(changes=changes), patch.object(rf, 'library') as load, self.assertRaises(error):
                rf.run(context(**changes), device=lambda: self.fail('acquired'))
            load.assert_not_called()

    def test_evidence_failure_prevents_open(self):
        ctx = context()
        ctx.run.save = lambda: (_ for _ in ()).throw(OSError('fixture write'))
        with self.assertRaises(OSError), patch.object(rf, 'library') as load:
            rf.run(ctx, device=lambda: self.fail('acquired'))
        load.assert_not_called()

    def test_each_transport_submits_fixed_fixture_and_stops_before_device_close(self):
        for transport in rf.DOMAINS:
            with self.subTest(transport=transport):
                ctx, connector, owner, clock = self.execute(transport)
                self.assertEqual(clock.now, 3)
                self.assertTrue(owner.closed)
                self.assertEqual(owner.device.actions[-2:], ['stop', 'device_close'])
                events = ctx.run.value['events']
                self.assertEqual(events[-1], {'event': 'rf_packets', 'result': 'stop_acknowledged'})
                accepted = [item for item in events if item['result'] == 'controller_accepted']
                self.assertGreaterEqual(len(accepted), 3)
                key = 'frequency_mhz' if transport == 'phy' else 'channel'
                self.assertEqual([item[key] for item in accepted[:3]], settings(transport)['frequencies_mhz' if transport == 'phy' else 'channels'])
                self.assertEqual({frame for _, frame, _ in connector.sent}, {rf.DOT_FRAME if transport == 'dot15d4' else rf.FIXTURE})
                self.assertEqual(events[0]['input_bytes'], len(connector.sent[0][1]))
                self.assertEqual('firmware_tx_completion_unverified' in ctx.run.value['limitations'],
                                 transport == 'dot15d4')
                self.assertTrue(all(item['delivery'] == 'queued' and not item['verified'] for item in ctx.run.value['operations']))
                ctx.run.closing[0][1]()
                self.assertEqual(owner.device.actions.count('stop'), 2)

    def test_preflight_stop_consumes_the_rf_window_before_packet_admission(self):
        transport = 'esb'
        device, clock, ctx = Device(transport), Clock(), context(transport)
        connector = Connector(device, clock)
        original = device.send_command
        stops = []

        def delayed_stop(*args, **kwargs):
            if not stops:
                clock.now += 2
            stops.append(clock.now)
            return original(*args, **kwargs)
        device.send_command = delayed_stop
        with self.assertRaises(Unavailable) as raised:
            self.execute(transport, ctx, connector, clock, device)
        self.assertEqual(raised.exception.reason, 'rf_packets_none_accepted')
        self.assertEqual(connector.sent, [])
        self.assertEqual(device.actions[-2:], ['stop', 'device_close'])
        self.assertEqual(clock.now, 2)

    def test_phy_configuration_is_exact_two_megabit_fixture_and_first_frequency_has_two_reply_phases(self):
        _, connector, owner, _ = self.execute()
        actions = owner.device.actions
        self.assertIn(('gfsk', (), {'deviation': 320000}), actions)
        self.assertIn(('datarate', (2000000,), {}), actions)
        self.assertIn(('sync', (rf.SYNC_WORD,), {}), actions)
        self.assertIn(('size', (32,), {}), actions)
        self.assertIn(('power', ('low',), {}), actions)
        self.assertEqual(owner.calls[2:10], [.6, .6, .6, .6, .6, .6, 1.2, .6])
        self.assertTrue(all(set(kw) == set() for _, _, kw in connector.sent))

    def test_esb_uses_explicit_promiscuous_configuration_and_no_retry(self):
        _, connector, owner, _ = self.execute('esb')
        self.assertEqual(owner.device.actions[:3], ['stop', ('sniff', (), {'channel': 0, 'address': 'FF:FF:FF:FF:FF',
                                                                         'show_acknowledgements': False}), ('start', (), {})])
        for _, _, options in connector.sent:
            self.assertEqual(options['address'], rf.ESB_ADDRESS)
            self.assertEqual(options['retransmission_count'], 1)

    def test_dot_uses_raw_mac_api_with_canonical_mac_and_one_sdk_fcs(self):
        _, connector, _, _ = self.execute('dot15d4')
        self.assertEqual(set(connector.methods), {'send_mac'})
        expected = bytes.fromhex('419800fffffffffeff') + b'DKIT-RF-PACKET-TEST-01' + b'\x00' * 10
        self.assertEqual(len(expected), 41)
        for _, mac, options in connector.sent:
            self.assertEqual(mac, expected)
            self.assertEqual(mac[9], 0x44)
            # Input excludes FCS; the public send_mac API appends one computed
            # FCS via Dot15d4Raw, which preserves all MAC bytes without reparsing.
            self.assertEqual(options, {'channel': options['channel'], 'add_fcs': True})
            self.assertIn(options['channel'], (11, 18, 26))

    def test_random_order_is_seeded_and_repeats_a_shuffled_permutation(self):
        outputs = []
        for seed in (12, 12, 17):
            ctx, *_ = self.execute('esb', context('esb', rf_packets=settings('esb', order='random', seed=seed)))
            sequence = [item['channel'] for item in ctx.run.value['events'] if item['result'] == 'controller_accepted']
            self.assertEqual(sorted(sequence[:3]), [0, 50, 100])
            self.assertEqual(sequence[:3], sequence[3:6])
            outputs.append(sequence)
        self.assertEqual(outputs[0], outputs[1])
        self.assertNotEqual(outputs[0], outputs[2])

    def test_one_second_slots_have_nonzero_packets_and_no_near_zero_waits(self):
        for transport in rf.DOMAINS:
            with self.subTest(transport=transport):
                ctx, connector, owner, clock = self.execute(transport, context(transport, limits={'rf_seconds': 1, 'per_second': 20}))
                self.assertGreater(len(connector.sent), 0)
                self.assertEqual(clock.now, 1)
                self.assertEqual(owner.calls[:2], [20, 1])
                self.assertTrue(all(seconds in (2, .2, .4) for seconds in owner.calls[2:]))
                self.assertEqual(ctx.run.value['events'][0]['per_second'], 5)

    def test_pacing_effective_five_per_second_and_total_frame_bound(self):
        for rate in (1, 5, 20):
            _, connector, _, _ = self.execute('esb', context('esb', limits={'rf_seconds': 30, 'per_second': rate}))
            self.assertLessEqual(len(connector.sent), 150)
            starts = [at for at, _, _ in connector.sent]
            self.assertTrue(all(b - a >= 1 / min(rate, 5) - 1e-8 for a, b in zip(starts, starts[1:])))
        with patch.object(rf, 'MAX_FRAMES', 3):
            _, connector, _, clock = self.execute('esb', context('esb', limits={'rf_seconds': 30, 'per_second': 20}))
        self.assertEqual(len(connector.sent), 3)
        self.assertEqual(clock.now, 30)

    def test_whole_group_admission_waits_out_end_without_extra_send(self):
        clock, device = Clock(), Device('phy')
        connector = Connector(device, clock)
        connector.delays['start'] = .41  # leaves .59, below three complete .2 phases
        with self.assertRaises(Unavailable) as raised:
            self.execute('phy', context(limits={'rf_seconds': 1, 'per_second': 5}), connector, clock, device)
        self.assertEqual(raised.exception.reason, 'rf_packets_none_accepted')
        self.assertEqual(connector.sent, [])
        self.assertEqual(device.actions[-2:], ['stop', 'device_close'])

    def test_late_configuration_and_start_cannot_report_success_or_send(self):
        for stage in ('gfsk', 'start'):
            clock, device = Clock(), Device()
            connector = Connector(device, clock)
            connector.delays[stage] = 4
            with self.subTest(stage=stage), self.assertRaises(Unavailable) as raised:
                self.execute(connector=connector, clock=clock, device=device)
            self.assertTrue(raised.exception.reason.startswith('rf_packets_deadline_during_'))
            self.assertEqual(connector.sent, [])
            self.assertEqual(device.actions[-2:], ['stop', 'device_close'])

    def test_real_send_refusal_and_timeout_preserve_partial_counts_and_no_retry(self):
        for error, suffix in ((False, 'refused'), (gatt.NoAnswer(), 'timeout'), (OSError('PRIVATE-DEVICE'), 'failed')):
            clock, device, ctx = Clock(), Device('esb'), context('esb')
            connector = Connector(device, clock)
            def send_result():
                if len(connector.sent) == 1:
                    return True
                if isinstance(error, Exception):
                    raise error
                return error
            connector.results['send'] = send_result
            with self.subTest(error=error), self.assertRaises(Unavailable) as raised:
                self.execute('esb', ctx, connector, clock, device)
            self.assertEqual(raised.exception.reason, 'rf_packets_send_' + suffix)
            self.assertEqual(len(connector.sent), 2)
            event = next(item for item in ctx.run.value['events'] if item['result'] == 'send_unconfirmed')
            self.assertEqual(event['accepted'], 1)
            self.assertEqual(event['reply_budget_seconds'], .6)
            self.assertNotIn('PRIVATE', json.dumps(ctx.run.value))
            self.assertEqual(device.actions[-2:], ['stop', 'device_close'])

    def test_late_successful_send_is_counted_but_deadline_fails(self):
        clock, device, ctx = Clock(), Device('dot15d4'), context('dot15d4')
        connector = Connector(device, clock)
        connector.delays['send'] = 4
        with self.assertRaises(Unavailable) as raised:
            self.execute('dot15d4', ctx, connector, clock, device)
        self.assertEqual(raised.exception.reason, 'rf_packets_deadline_during_send')
        self.assertEqual(len(ctx.run.value['operations']), 1)
        self.assertEqual(sum(event['result'] == 'controller_accepted' for event in ctx.run.value['events']), 1)
        self.assertFalse(any(event['result'] == 'deadline_reached' for event in ctx.run.value['events']))

    def test_refused_configuration_start_preflight_and_unsupported_firmware_cleanup(self):
        for stage in ('sniff', 'start', 'preflight', 'firmware', 'capabilities'):
            clock, device, ctx = Clock(), Device('esb'), context('esb')
            connector = Connector(device, clock)
            if stage == 'preflight':
                device.stop_results = [object()]
            elif stage == 'firmware':
                device.info.version_str = 'unknown'
            elif stage == 'capabilities':
                device.masks[rf.DOMAINS['esb']] = 1 << 2
            else:
                connector.results[stage] = False
            with self.subTest(stage=stage), self.assertRaises(Unavailable):
                self.execute('esb', ctx, connector, clock, device)
            self.assertEqual(connector.sent, [])
            self.assertEqual(device.actions[-1], 'device_close')
            # Base construction discovers the firmware before either gate;
            # even a rejected discovered device receives cleanup Stop.
            self.assertEqual(device.actions.count('stop'), 1 if stage in ('firmware', 'capabilities') else 2)

    def test_partial_constructor_failure_uses_device_stop_and_hides_private_exception(self):
        device, ctx = Device(), context()
        def partial(_device):
            device.actions.append('partial_constructor')
            raise OSError('PRIVATE-CONSTRUCTOR')
        with self.assertRaises(Unavailable) as raised:
            self.execute(ctx=ctx, device=device, factory=partial)
        self.assertEqual(raised.exception.reason, 'whad_rf_packets_init_serial_unavailable')
        self.assertEqual(device.actions, ['partial_constructor', 'stop', 'device_close'])
        self.assertNotIn('PRIVATE', str(raised.exception))

    def test_fresh_uart_is_discovered_by_one_base_constructor_before_metadata_gate(self):
        device, clock = Device(), Clock()
        connector = Connector(device, clock)
        discovered = device.info
        device.info = None  # WHAD Device.create/Uart.list do not open/discover.
        def constructor(current):
            self.assertIs(current, device)
            self.assertIsNone(current.info)
            current.actions.append('base_constructor_discover')
            current.info = discovered
            return connector
        _, _, owner, _ = self.execute(connector=connector, clock=clock, device=device, factory=constructor)
        self.assertEqual(device.actions[0], 'base_constructor_discover')
        self.assertEqual(device.actions.count('base_constructor_discover'), 1)
        self.assertGreater(len(connector.sent), 0)
        self.assertTrue(owner.closed)

    def test_interrupt_stops_and_does_not_become_send_failure(self):
        clock, device, ctx = Clock(), Device('dot15d4'), context('dot15d4')
        connector = Connector(device, clock)
        connector.results['send'] = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.execute('dot15d4', ctx, connector, clock, device)
        self.assertEqual(device.actions[-2:], ['stop', 'device_close'])

    def test_cleanup_refusal_or_timeout_never_emits_stop_acknowledged(self):
        for answer in (object(), gatt.NoAnswer()):
            clock, device, ctx = Clock(), Device('esb'), context('esb')
            device.stop_results = [Success(), answer]
            with self.subTest(answer=answer), self.assertRaises((Problem, gatt.NoAnswer)):
                self.execute('esb', ctx, clock=clock, device=device)
            self.assertFalse(any(event['result'] == 'stop_acknowledged' for event in ctx.run.value['events']))

    def test_dot_library_captures_global_before_sdk_import_and_retains_initial_none(self):
        conf = types.SimpleNamespace(dot15d4_protocol=None)
        modules = {}
        for name in ('scapy', 'scapy.config', 'whad', 'whad.helpers', 'whad.hub', 'whad.hub.generic',
                     'whad.hub.generic.cmdresult', 'whad.dot15d4', 'whad.dot15d4.connector'):
            modules[name] = types.ModuleType(name)
            modules[name].__path__ = []
        modules['scapy.config'].conf = conf
        modules['whad.helpers'].message_filter = lambda value: value
        modules['whad.hub.generic.cmdresult'].CommandResult = CommandResult
        modules['whad.hub.generic.cmdresult'].Success = Success
        arguments = []
        def constructor(device, *, scapy_config):
            arguments.append((device, scapy_config))
            conf.dot15d4_protocol = 'zigbee'
            return object()
        def imported(name):
            if name == 'Dot15d4':
                # Import hooks can change global Scapy state before construction.
                conf.dot15d4_protocol = 'zigbee'
                return constructor
            raise AttributeError(name)
        modules['whad.dot15d4.connector'].__getattr__ = imported
        with patch.dict(sys.modules, modules):
            loaded = rf.library('dot15d4')
            owned_device = object()
            loaded.connector(owned_device)
            self.assertEqual(arguments, [(owned_device, None)])
            loaded.restore()
            self.assertIsNone(conf.dot15d4_protocol)

    def test_dot_global_restore_is_after_pending_constructor_and_stop_even_if_stop_refuses(self):
        for refused in (False, True):
            device, ctx, clock, gate = Device('dot15d4'), context('dot15d4'), Clock(), threading.Event()
            connector, global_state = Connector(device, clock), {'protocol': None}
            if refused:
                device.stop_results = [object()]
            def constructor(_device):
                gate.wait(2)
                global_state['protocol'] = 'zigbee'
                device.actions.append('constructor_finished')
                return connector
            def restore():
                global_state['protocol'] = None
                device.actions.append('scapy_restored')
            owners = []
            def acquire():
                owner = whad_lifetime.Owner()
                owner.device = device
                owners.append(owner)
                return owner
            original_call, original_close = whad_lifetime.Owner.call, whad_lifetime.Owner.close
            def bounded_call(owner, action, seconds):
                return original_call(owner, action, .01)
            def bounded_close(owner, *before):
                return original_close(owner, *before, seconds=.01)
            with self.subTest(refused=refused), patch.object(port, '_open', lambda: iter(())), \
                 patch.object(rf, 'library', return_value=api(connector, 'dot15d4', constructor, restore)), \
                 patch.object(whad_lifetime.Owner, 'call', bounded_call), \
                 patch.object(whad_lifetime.Owner, 'close', bounded_close):
                try:
                    with self.assertRaises(Unavailable):
                        rf.run(ctx, device=acquire, clock=clock, wait=clock.wait)
                    self.assertIsNone(global_state['protocol'])
                    self.assertNotIn('scapy_restored', device.actions)
                    gate.set()
                    owners[0].closer.join(1)
                    self.assertIsNone(global_state['protocol'])
                    self.assertEqual(device.actions[-4:], ['constructor_finished', 'stop', 'scapy_restored', 'device_close'])
                finally:
                    gate.set()
                    for owner in owners:
                        if owner.closer:
                            owner.closer.join(1)
                        port.release(owner)
                    whad_lifetime._active = None  # Synthetic quarantined owner only.

    def test_real_owner_serializes_pending_send_before_stop_and_device_release(self):
        device, ctx, clock = Device('esb'), context('esb'), Clock()
        connector = Connector(device, clock)
        gate = threading.Event()
        def pending():
            device.actions.append('send_pending')
            gate.wait(2)
            device.actions.append('send_finished')
            return True
        connector.results['send'] = pending
        owners = []
        def acquire():
            owner = whad_lifetime.Owner()
            owner.device = device
            owners.append(owner)
            return owner
        timer = threading.Timer(.05, gate.set)
        original_call = whad_lifetime.Owner.call
        def bounded_call(owner, action, seconds):
            return original_call(owner, action, min(seconds, .01))
        with patch.object(port, '_open', lambda: iter(())), \
             patch.object(rf, 'library', return_value=api(connector, 'esb')), \
             patch.object(rf, 'buffer_lifetime_qualified', return_value=True), \
             patch.object(whad_lifetime.Owner, 'call', bounded_call):
            timer.start()
            try:
                with self.assertRaises(Unavailable) as raised:
                    rf.run(ctx, device=acquire, clock=clock, wait=clock.wait)
                self.assertEqual(raised.exception.reason, 'rf_packets_send_timeout')
                self.assertEqual(device.actions[-3:], ['send_finished', 'stop', 'device_close'])
                self.assertTrue(owners[0].closed)
                self.assertIsNone(whad_lifetime._active)
            finally:
                gate.set()
                timer.join()

    def test_pending_constructor_and_unacknowledged_stop_remain_quarantined(self):
        for fail_stop in (False, True):
            device, ctx, clock = Device(), context(), Clock()
            gate = threading.Event()
            connector = Connector(device, clock)
            def pending(_device):
                device.actions.append('constructor_pending')
                gate.wait(2)
                device.actions.append('constructor_finished')
                return connector
            if fail_stop:
                device.stop_results = [object()]
            owners = []
            def acquire():
                owner = whad_lifetime.Owner()
                owner.device = device
                owners.append(owner)
                return owner
            original_call, original_close = whad_lifetime.Owner.call, whad_lifetime.Owner.close
            def bounded_call(owner, action, seconds):
                return original_call(owner, action, .01)
            def bounded_close(owner, *before):
                return original_close(owner, *before, seconds=.01)
            with self.subTest(fail_stop=fail_stop), patch.object(port, '_open', lambda: iter(())), \
                 patch.object(rf, 'library', return_value=api(connector, 'phy', pending)), \
                 patch.object(whad_lifetime.Owner, 'call', bounded_call), \
                 patch.object(whad_lifetime.Owner, 'close', bounded_close):
                try:
                    with self.assertRaises(Unavailable) as raised:
                        rf.run(ctx, device=acquire, clock=clock, wait=clock.wait)
                    self.assertEqual(raised.exception.reason, 'whad_rf_packets_init_timeout')
                    self.assertEqual(getattr(raised.exception, 'bluetooth_cleanup_failure', None), 'dongle')
                    self.assertNotIn('stop', device.actions)
                    with self.assertRaises(Busy):
                        whad_lifetime.Owner()
                    gate.set()
                    owners[0].closer.join(1)
                    self.assertEqual(device.actions[-3:], ['constructor_finished', 'stop', 'device_close'])
                    self.assertEqual(owners[0].closed, not fail_stop)
                    if fail_stop:
                        with self.assertRaises(Problem):
                            ctx.run.closing[0][1]()
                        with self.assertRaises(Busy):
                            whad_lifetime.Owner()
                    else:
                        ctx.run.closing[0][1]()
                        self.assertIsNone(whad_lifetime._active)
                finally:
                    gate.set()
                    for owner in owners:
                        if owner.closer:
                            owner.closer.join(1)
                        port.release(owner)
                    whad_lifetime._active = None  # Synthetic quarantined owner only.


if __name__ == '__main__':
    unittest.main()
