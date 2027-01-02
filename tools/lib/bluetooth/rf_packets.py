"""Finite synthetic packet submissions using WHAD 1.2.18 base connectors.

Interface facts: WHAD hub/{phy,esb,dot15d4} command identifiers and connector
base APIs; ButteRFly 693e17e2 core.cpp domain handlers. A command acknowledgement
does not establish reception, interference, or application-protocol support.
"""
import random
import time
from types import SimpleNamespace

from lib.bluetooth import gatt, lifecycle, operations, whad_backend, whad_lifetime
from lib.bluetooth.advertisement_backend import DKIT_FIRMWARE_URL, qualified_firmware
from lib.bluetooth.problems import Invalid, Problem, Unavailable

DOMAINS = {'phy': 0x01000000, 'esb': 0x06000000, 'dot15d4': 0x04000000}
# Exact public WHAD 1.2.18 command positions; Jam is deliberately not a gate.
COMMANDS = {'phy': (2, 7, 8, 9, 10, 11, 12, 13, 15, 19, 20),
            'esb': (1, 4, 7, 8), 'dot15d4': (5, 6, 9, 10)}
BOUNDS = {'phy': (2400, 2500), 'esb': (0, 100), 'dot15d4': (11, 26)}
MAX_FRAMES = 150
FIXTURE = b'DKIT-RF-PACKET-TEST-01'.ljust(32, b'\x00')
SYNC_WORD = b'DKRF'
ESB_ADDRESS = 'd2:4b:49:54:01'
# Unsecured MAC data, version 1, short addresses, PAN compression, no ACK request.
# No association, Zigbee network, security header, or user-supplied bytes.
DOT_FRAME = bytes.fromhex('419800fffffffffeff') + FIXTURE


def checked(value, transport):
    operations.choice(transport, tuple(DOMAINS), 'RF transport')
    key, range_key = ('frequencies_mhz', 'range_mhz') if transport == 'phy' else ('channels', 'channel_range')
    operations.fields(value, 'rf_packets', (), (key, range_key, 'order', 'seed'))
    if (key in value) == (range_key in value):
        raise Invalid('RF packets require exactly one explicit %s or %s.' % (key, range_key))
    low, high = BOUNDS[transport]
    if key in value:
        targets = operations.several(value[key], high - low + 1, key)
        targets = [operations.number(item, low, high, key) for item in targets]
    else:
        selected = operations.fields(value[range_key], range_key, ('start', 'stop', 'step'))
        start = operations.number(selected['start'], low, high, range_key + ' start')
        stop = operations.number(selected['stop'], start, high, range_key + ' stop')
        step = operations.number(selected['step'], 1, high - low + 1, range_key + ' step')
        targets = list(range(start, stop + 1, step))
    if not targets or len(set(targets)) != len(targets):
        raise Invalid('RF packet targets must be nonempty and contain no duplicates.')
    return {key: targets, 'order': operations.choice(value.get('order', 'sequential'),
                                                   ('sequential', 'random'), 'RF order'),
            'seed': operations.number(value.get('seed', 0), 0, (1 << 63) - 1, 'RF seed')}


def capable(device, transport):
    """Only discovered metadata; no connector, mode, command, or device opening."""
    if transport not in DOMAINS:
        return False
    try:
        domain = DOMAINS[transport]
        mask = device.get_domain_commands(domain)
        if not device.has_domain(domain) or not all(mask & (1 << bit) for bit in COMMANDS[transport]):
            return False
        # These SDK send() adapters select SendRaw unless NoRawData is set.
        return transport == 'phy' or not device.get_domain_capability(domain) & 0x80
    except (AttributeError, TypeError, ValueError):
        return False


def buffer_lifetime_qualified(transport, info=None):
    """Select the exact repaired input identity checked in source/target tests.

    The delivered base-URL firmware retains unsafe packet backing/Disable.
    The repaired candidate owns persistent PHY/ESB backing and quiesces DMA
    before reuse/free. Its informational URL is not binary attestation;
    actual frame completion, reception and effect remain separate checks.
    """
    return transport in DOMAINS and qualified_firmware(info) and info.fw_url == DKIT_FIRMWARE_URL


def library(transport):
    """Lazy imports; constructors here are the base connectors, not RF roles."""
    conf, previous = None, None

    def restore():
        if conf is not None:
            conf.dot15d4_protocol = previous

    try:
        if transport == 'dot15d4':
            from scapy.config import conf
            previous = conf.dot15d4_protocol
        from whad.helpers import message_filter
        from whad.hub.generic.cmdresult import CommandResult, Success
        if transport == 'phy':
            from whad.phy.connector.base import Phy, Endianness, TxPower
            connector, packet = Phy, lambda: FIXTURE
            options = {'endianness': Endianness.LITTLE, 'power': TxPower.LOW}
        elif transport == 'esb':
            from scapy.packet import Raw
            from whad.esb.connector.base import ESB
            from whad.scapy.layers.esb import ESB_Hdr, ESB_Payload_Hdr
            connector = ESB
            packet = lambda: (ESB_Hdr(address=ESB_ADDRESS, pid=0, no_ack=1) /
                              ESB_Payload_Hdr() / Raw(FIXTURE))
            options = {}
        else:
            from whad.dot15d4.connector import Dot15d4
            # Imports/construction/dissection may change this process global.
            # Use the pre-import value, and restore only after the owner worker.
            connector = lambda device: Dot15d4(device, scapy_config=previous)
            packet, options = lambda: DOT_FRAME, {}
    except ImportError as error:
        restore()
        raise Unavailable('WHAD is not installed. Run tools/install.sh again.', 'whad_missing') from error
    except BaseException:
        restore()
        raise
    return SimpleNamespace(connector=connector, packet=packet, options=options,
                           result=CommandResult, success=Success, keep=message_filter, restore=restore)


def _call(owner, action, stage, budget):
    try:
        return owner.call(action, budget)
    except Problem:
        raise
    except gatt.NoAnswer:
        raise Unavailable('The RF packet %s command timed out.' % stage, 'rf_packets_%s_timeout' % stage) from None
    except Exception:
        raise Unavailable('The RF packet %s command failed.' % stage, 'rf_packets_%s_failed' % stage) from None


def _wait_until(end, clock, wait):
    while clock() < end:
        lifecycle.go_on()
        wait(min(.05, end - clock()))
    lifecycle.go_on()


def run(context, *, device=None, clock=time.monotonic, wait=time.sleep):
    """Host-bounded fixture transmission; retain ownership until Stop completes.

    Fixed reply waits never shrink to an end-of-run remainder. Admission reserves
    the complete command group plus one dispatch phase; this is a logical host
    budget, not a radio watchdog or a guarantee against transport/host failure.
    """
    plan, record = context.plan, context.run
    if plan['backend'] != 'whad':
        raise Unavailable('RF packet submission requires WHAD.', 'rf_packets_needs_whad')
    if plan['role'] != 'transmitter':
        raise Invalid('RF packets require the transmitter role.')
    transport = operations.choice(plan['transport'], tuple(DOMAINS), 'RF transport')
    if 'interference' not in plan.get('consent', ()):
        raise Invalid('This needs your consent to the bounded RF test.', 'no_consent')
    spec = checked(plan['rf_packets'], transport)
    seconds = operations.number(plan['limits']['rf_seconds'], 1, 30, 'RF seconds')
    rate = min(5, operations.number(plan['limits']['per_second'], 1, 20, 'packets per second'))
    targets = spec['frequencies_mhz' if transport == 'phy' else 'channels'][:]
    if spec['order'] == 'random':
        random.Random(spec['seed']).shuffle(targets)
    for reason in ('synthetic_packets_only', 'controller_submission_only', 'receiver_effect_unverified',
                   'host_managed_rf_deadline', 'configuration_may_activate_rf', 'firmware_metadata_not_patchset_proof'):
        record.limit(reason)
    if transport == 'dot15d4':
        record.limit('firmware_tx_completion_unverified')
    record.save()  # A failed evidence write must prevent acquiring the radio.
    api = library(transport)
    try:
        owner = (device or whad_backend.open_device)()
    except BaseException:
        api.restore()
        raise
    state = {'engaged': False, 'closed': False, 'stop_ack': False, 'accepted': 0}

    def stop():
        if not state['engaged']:
            return True
        # Use the owned device, not a possibly partial/failed constructor result.
        # The public Device path also avoids any connector's guarded Stop.
        domain = getattr(owner.device.hub, transport)
        reply = owner.device.send_command(domain.create_stop(), keep=api.keep(api.result))
        state['stop_ack'] = isinstance(reply, api.success)
        return state['stop_ack']

    def cleanup():
        if state['closed']:
            return
        owner.close(stop, api.restore)
        state['closed'] = True
        if state['stop_ack']:
            record.value['events'].append({'event': 'rf_packets', 'result': 'stop_acknowledged'})
            record.save()

    record.close_with('rf_packets', cleanup)
    primary = None
    try:
        def create():
            state['engaged'] = True
            return api.connector(owner.device)

        link = whad_lifetime.initialize(lambda: owner.call(create, 20), 'rf_packets_init')
        # Device.create returns an unopened/undiscovered UART. Only this base
        # constructor opens/discovers it; none of these constructors starts RF.
        if not qualified_firmware(owner.device.info) or not capable(owner.device, transport):
            raise Unavailable('The required RF packet commands are unavailable in this firmware.', 'rf_packets_not_in_firmware')
        if not buffer_lifetime_qualified(transport, owner.device.info):
            raise Unavailable('The current firmware does not qualify RF packet buffer lifetime for this transport.',
                              'firmware_buffer_lifetime_unqualified')
        record.limit('rf_buffer_contract_identity_metadata_only')
        # ESB Stop can itself configure RX before its final disable. Its full
        # reply phase belongs to the RF window, not to unbudgeted discovery.
        requested = clock()
        deadline = requested + seconds
        budget = min(1., seconds / 5.)
        if not _call(owner, stop, 'stop', min(2, seconds)):
            raise Unavailable('The firmware refused preflight Stop.', 'rf_packets_stop_refused')
        if transport != 'phy' and not _call(owner, link.support_raw_pdu, 'capability', 2):
            raise Unavailable('Raw packet submission is unavailable.', 'rf_packets_not_in_firmware')
        packet = api.packet()
        state['stop_ack'] = False
        record.say('Synthetic %s packets, up to %d/s for %d s including configuration. '
                   'Controller acceptance does not verify reception or interference.' % (transport, rate, seconds))
        record.value['events'].append({'event': 'rf_packets', 'result': 'configure_requested', 'transport': transport,
                                       'seconds': seconds, 'per_second': rate, 'targets': len(targets),
                                       'input_bytes': len(bytes(packet))})
        record.save()

        def command(action, stage, phases=1):
            lifecycle.go_on()
            if deadline - clock() < phases * budget:
                raise Unavailable('The RF deadline was reached during %s.' % stage, 'rf_packets_deadline_during_' + stage)
            result = _call(owner, action, stage, phases * budget)
            if not result:
                raise Unavailable('The firmware refused the RF packet %s command.' % stage, 'rf_packets_%s_refused' % stage)
            if stage != 'send' and clock() >= deadline:
                raise Unavailable('The RF deadline was reached during %s.' % stage, 'rf_packets_deadline_during_' + stage)

        if transport == 'phy':
            command(lambda: link.set_gfsk(deviation=320000), 'configure')
            command(lambda: link.set_datarate(2000000), 'configure')
            command(lambda: link.set_endianness(api.options['endianness']), 'configure')
            command(lambda: link.set_tx_power(api.options['power']), 'configure')
            command(lambda: link.set_sync_word(SYNC_WORD), 'configure')
            command(lambda: link.set_packet_size(len(FIXTURE)), 'configure')
            # First set_frequency queries supported ranges and then sets the
            # frequency: two SDK reply phases. Subsequent calls use its cache.
            command(lambda: link.set_frequency(targets[0] * 1000000), 'configure', phases=2)
        elif transport == 'esb':
            # Acknowledged Stop disables automatic ACK TX. Wildcard-filter mode
            # provides raw submission acceptance without requiring a peer ACK.
            command(lambda: link.start_sniff(channel=targets[0], address='FF:FF:FF:FF:FF',
                                              show_acknowledgements=False), 'configure')
        else:
            command(lambda: link.set_end_device_mode(targets[0]), 'configure')
        command(link.start, 'start')
        record.value['events'].append({'event': 'rf_packets', 'result': 'start_acknowledged'})
        next_send = clock()
        phases = 3 if transport == 'phy' else 2  # retune+send+dispatch, or send+dispatch
        while state['accepted'] < MAX_FRAMES:
            _wait_until(min(next_send, deadline), clock, wait)
            if deadline - clock() < phases * budget:
                break
            target = targets[state['accepted'] % len(targets)]
            if transport == 'phy':
                command(lambda: link.set_frequency(target * 1000000), 'retune')
                action = lambda: link.send(packet)
            elif transport == 'esb':
                action = lambda: link.send(packet, address=ESB_ADDRESS, channel=target, retransmission_count=1)
            else:
                # send() reparses Dot15d4FCS and can rewrite MAC bytes after its
                # FCS was computed. send_mac uses Dot15d4Raw without that rewrite.
                action = lambda: link.send_mac(packet, channel=target, add_fcs=True)
            sent_at = clock()
            try:
                command(action, 'send')
            except BaseException:
                record.value['events'].append({'event': 'rf_packets', 'result': 'send_unconfirmed',
                                               'accepted': state['accepted'], 'reply_budget_seconds': budget})
                record.save()
                raise
            state['accepted'] += 1
            record.value['events'].append({'event': 'rf_packets', 'result': 'controller_accepted',
                                           'ordinal': state['accepted'],
                                           'frequency_mhz' if transport == 'phy' else 'channel': target})
            record.operation('rf-packet', 'send', gatt.Outcome('queued'), size=len(bytes(packet)), every=1)
            if clock() >= deadline:
                raise Unavailable('The RF deadline was reached during send.', 'rf_packets_deadline_during_send')
            next_send = max(sent_at + 1 / rate, clock())
        if not state['accepted']:
            raise Unavailable('No RF packet submission was acknowledged before the deadline.', 'rf_packets_none_accepted')
        _wait_until(deadline, clock, wait)
        record.value['events'].append({'event': 'rf_packets', 'result': 'deadline_reached', 'accepted': state['accepted'],
                                       'host_elapsed_seconds': round(clock() - requested, 3)})
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            cleanup()
        except BaseException as error:
            if primary is not None:
                primary.bluetooth_cleanup_failure = 'dongle'
                raise primary from error
            raise
