"""One unsynchronized initial BLE connection fixture, with separate health owners.

Native ConnectTo supports selected connection parameters and hardware reply timing.
This raw path emits one initial advertising-channel frame immediately; it cannot
reproduce an advertising-TIFS response or a timed, stateful vulnerability case.
No managed central session or target acknowledgement follows from raw acceptance.
"""
import hashlib
import os
import struct
import time

from lib import session
from lib.bluetooth import gatt, operations, whad_backend
from lib.bluetooth.advertisement_backend import qualified_firmware, whad_library
from lib.bluetooth.problems import Invalid, Problem, Unavailable

PRESETS = ('reference', 'window-size-zero', 'window-offset-range', 'latency-range', 'supervision-relation')
ADV_AA, RAW_SECONDS, CLEANUP_SECONDS = 0x8E89BED6, 10, 4
# Existing Client bounds: create40, connector20, two connect(patience+5),
# retry Stop4, MTU5, discover60, read(patience), close4.
HEALTH_FIXED_SECONDS, RAW_OPEN_SECONDS = 143, 52


class Deadline(Exception):
    """The host budget no longer admits an operation and its cleanup."""


def required_consents():
    return {'robustness', 'emulation'}


def checked(value):
    operations.fields(value, 'connection_probe', ('probe', 'preset', 'channel'))
    return {'probe': operations.selector(value['probe'], 'connection_probe.probe'),
            'preset': operations.choice(value['preset'], PRESETS, 'connection preset'),
            'channel': operations.number(value['channel'], 37, 39, 'advertising channel')}


def peer_checked(value):
    operations.fields(value, 'connection peer', ('address', 'address_type'))
    return {'address': operations.address(value['address']),
            'address_type': operations.choice(value['address_type'], ('public', 'random'), 'address type')}


def valid_access_address(value):
    """LE1M data-AA validity, Core5.4 Vol6 PartB2.1.2; no existing link reused."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 1 << 32:
        return False
    bits = format(value, '032b')
    return (bin(value ^ ADV_AA).count('1') > 1 and len(set(value.to_bytes(4, 'little'))) > 1 and
            '0000000' not in bits and '1111111' not in bits and
            sum(a != b for a, b in zip(bits, bits[1:])) <= 24 and
            sum(a != b for a, b in zip(bits[:6], bits[1:6])) >= 2)


def fixture(spec, peer, nonce):
    """Independently encode one fixed36-byte wire fixture; nonce is process-private.

    Core5.4 Vol6 PartB2.3.3.1/4.5.1-3: interval6..3200, window size
    1..min(8,interval-1), offset0..interval, latency0..499, timeout10..3200
    with timeout*4 > (latency+1)*interval. Each nonreference preset changes
    only its named field; all byte lengths and backing remain valid.
    """
    spec, peer = checked(spec), peer_checked(peer)
    if not isinstance(nonce, bytes) or len(nonce) != 16:
        raise Invalid('The private fixture nonce needs sixteen bytes.')
    target = bytes.fromhex(peer['address'].replace(':', ''))

    def derive(label, counter=0):
        return hashlib.sha256(b'DKIT-CONNECTION-PROBE\0' + label + nonce + counter.to_bytes(2, 'little')).digest()

    for counter in range(128):
        identity = bytearray(derive(b'owned-initiator', counter)[:6])
        identity[0] |= 0xC0
        lower = int.from_bytes(identity, 'big') & ((1 << 46) - 1)
        if lower not in (0, (1 << 46) - 1) and bytes(identity) != target:
            break
    else:
        raise Unavailable('A valid owned fixture identity could not be generated.', 'connection_probe_identity_failed')
    for counter in range(128):
        access_address = int.from_bytes(derive(b'owned-access-address', counter)[:4], 'little')
        if valid_access_address(access_address):
            break
    else:
        raise Unavailable('A valid fixture access address could not be generated.', 'connection_probe_access_address_failed')
    window, offset, interval, latency, timeout = 1, 0, 40, 0, 100
    name = spec['preset']
    if name == 'window-size-zero':
        window = 0
    elif name == 'window-offset-range':
        offset = interval + 1
    elif name == 'latency-range':
        latency = 500
    elif name == 'supervision-relation':
        timeout = 10
    header = 0x45 | (0x80 if peer['address_type'] == 'random' else 0)
    raw = (bytes((header, 34)) + bytes(identity)[::-1] + target[::-1] +
           struct.pack('<I', access_address) + derive(b'owned-crc-init')[:3] +
           struct.pack('<BHHHH', window, offset, interval, latency, timeout) +
           bytes.fromhex('ffffffff1f') + bytes((7,)))
    if len(raw) != 36 or raw[1] != len(raw) - 2:
        raise Invalid('The initial connection fixture has invalid backing.')
    return raw


class Closing:
    """A completed phase can remain in Run cleanup without closing it twice."""
    def __init__(self, action):
        self.action, self.done = action, False

    def __call__(self):
        if not self.done:
            if self.action() is False:
                raise Problem('Connection fixture cleanup was refused.', 'connection_probe_cleanup_failed')
            self.done = True


def close_preserving(close, primary=None):
    try:
        close()
    except BaseException as cleanup:
        if primary is not None:
            primary.bluetooth_cleanup_failure = 'dongle'
            raise primary from cleanup
        raise


class RawSession:
    """Pinned ButteRFly unknown-direction handler, never an active central.

    Stop/configuration and the single submission share a bounded host window.
    Owner serializes final Stop behind a late worker; an uncompleted stop keeps
    the device quarantined. The window is not a firmware watchdog/RF deadline.
    """
    def __init__(self, context, spec, peer, *, clock=time.monotonic, device=None, library=None, nonce=os.urandom):
        self.spec, self.peer, self.clock = checked(spec), peer_checked(peer), clock
        self.run, self.link, self.owner = context.run, None, None
        self.initial_stop_acknowledged = self.stop_acknowledged = False
        self.attempted = self.submitted = 0
        self.stage, self.close_reported = 'opening', False
        self.frame = fixture(self.spec, self.peer, nonce(16))
        connector, self.packet, self.direction, self.result_type, self.success, self.message_filter = (library or whad_library)()
        self.owner = (device or whad_backend.open_device)()
        self.run.close_with('connection_probe_transport', self.close)

        def create():
            self.link = connector(self.owner.device)
            return self.link
        try:
            self.owner.call(create, 10)
            if not qualified_firmware(self.owner.device.info):
                raise Unavailable('Initial raw fixtures need the qualified ButteRFly firmware family/version.',
                                  'connection_probe_firmware_unqualified')
            supported = self.owner.call(lambda: bool(self.link.can_send() and self.link.support_raw_pdu() and
                                                     self.link.can_sniff_advertisements()), 2)
            if not supported:
                raise Unavailable('The firmware lacks the required raw advertising primitives.', 'connection_probe_unsupported')
        except BaseException as primary:
            close_preserving(self.close, primary)
            raise
        self.stage = 'opened'

    def _event(self, stage, result):
        self.run.value['events'].append({'event': 'connection_probe', 'stage': stage, 'result': result})

    def _stop(self):
        if self.link is None:
            return True
        reply = self.link.send_command(self.link.hub.ble.create_stop(), self.message_filter(self.result_type))
        return isinstance(reply, self.success)

    def _call(self, action, stage, deadline):
        remaining = deadline - self.clock() - CLEANUP_SECONDS
        if remaining <= 0:
            raise Deadline()
        self.stage = stage

        def guarded():
            # A timed-out caller cannot prevent a late Python worker starting.
            # Check again in that worker before configuration or transmission.
            if deadline - self.clock() <= CLEANUP_SECONDS:
                raise Deadline()
            return action()
        return self.owner.call(guarded, min(2, remaining))

    def submit(self, deadline):
        if self.attempted or self.stage != 'opened':
            raise Invalid('An initial fixture session permits one submission attempt.')
        deadline = min(deadline, self.clock() + RAW_SECONDS)
        if not isinstance(self.frame, bytes) or len(self.frame) != 36 or self.frame[1] != 34:
            raise Invalid('The initial connection fixture has invalid backing.')
        pdu = self.packet(self.frame)
        if bytes(pdu) != self.frame:
            raise Invalid('The initial connection fixture changed during packet encoding.')
        self.initial_stop_acknowledged = self._call(self._stop, 'initial_stop', deadline)
        self._event('initial_stop', 'acknowledged' if self.initial_stop_acknowledged else 'refused')
        if not self.initial_stop_acknowledged:
            raise Unavailable('The controller refused initial Stop.', 'connection_probe_initial_stop_refused')
        configured = self._call(lambda: self.link.sniff_advertisements(channel=self.spec['channel'],
                                                                       bd_address=self.peer['address']), 'configure', deadline)
        if not configured:
            raise Unavailable('The controller refused the initial fixture mode.', 'connection_probe_configuration_refused')

        def send():
            self.attempted = 1
            # The pinned SDK adds the outer AA/CRC. No encryption argument.
            return self.link.send_pdu(pdu, conn_handle=self.spec['channel'], direction=self.direction, access_address=ADV_AA)
        accepted = self._call(send, 'send', deadline)
        self.submitted = int(bool(accepted))
        return bool(accepted)

    def close(self):
        if self.owner is None:
            return

        def stop():
            self.stop_acknowledged = self._stop() if self.link is not None else False
            if self.link is not None:
                self._event('final_stop', 'acknowledged' if self.stop_acknowledged else 'refused')
            return self.stop_acknowledged if self.link is not None else True
        try:
            self.owner.close(stop)
        except BaseException:
            self.run.value.get('campaign', {})['raw_cleanup'] = 'failed'
            raise
        self.run.value.get('campaign', {})['raw_cleanup'] = 'closed'
        if not self.close_reported:
            self._event('cleanup', 'closed')
            self.close_reported = True
        self.frame = None


def default_client(context):
    peer = peer_checked(context.plan['peers'][0])
    return whad_backend.Client(peer['address'], peer['address_type'] == 'random',
                               context.plan['limits']['request_seconds'], connection={})


def health(context, spec, phase, client_factory):
    client = client_factory(context)
    close = Closing(client.close)
    context.run.close_with('connection_probe_' + phase, close)
    primary = None
    try:
        database = gatt.Database(client)
        attribute = database.find(spec['probe'])
        return 'healthy', bytes(client.read(attribute))
    except gatt.Denied:
        return 'denied', None
    except gatt.NoAnswer:
        return 'no_answer', None
    except gatt.Lost:
        return 'lost', None
    except gatt.Stale:
        return 'missing', None
    except BaseException as error:
        primary = error
        raise
    finally:
        close_preserving(close, primary)


def run(context, *, client_factory=default_client, raw_factory=RawSession, clock=time.monotonic):
    plan, record = context.plan, context.run
    if (plan.get('backend'), plan.get('transport'), plan.get('role'), plan.get('scenario')) != (
            'whad', 'le', 'client', 'connection-probe'):
        raise Unavailable('Initial raw connection fixtures need WHAD, LE and the connection-probe client scenario.',
                          'connection_probe_backend_unsupported')
    peers = operations.several(plan.get('peers'), 1, 'connection peers')
    if len(peers) != 1:
        raise Invalid('An initial connection fixture needs one explicit peer.')
    peer, spec = peer_checked(peers[0]), checked(plan.get('connection_probe'))
    consents = {operations.choice(value, operations.CONSENTS, 'consent') for value in
                operations.several(plan.get('consent'), len(operations.CONSENTS), 'consent')}
    if not required_consents() <= consents:
        raise Invalid('Initial connection fixtures require robustness and emulation consent.')
    limits = plan['limits']
    request = operations.number(limits['request_seconds'], 1, 60, 'request seconds')
    seconds = min(300, operations.number(limits['campaign_seconds'], 1, 1800, 'campaign seconds'))
    deadline, reserve = clock() + seconds, HEALTH_FIXED_SECONDS + 3 * request
    note = record.value['campaign'] = {'channel': 'le_initial_connection', 'fixture': 'UNSYNCHRONIZED_FIXTURE',
                                      'preset': spec['preset'], 'rf_channel': spec['channel'], 'frame_bytes': 36,
                                      'planned': 1, 'attempted': 0, 'attempted_pdus': 0, 'submitted_pdus': 0, 'baseline': 'not_attempted',
                                      'recovery': 'not_attempted', 'raw_cleanup': 'not_required',
                                      'submission_result': 'not_attempted',
                                      'initial_stop_acknowledged': False, 'stop_acknowledged': False,
                                      'receiver_observation': 'not_measured', 'reason': 'running'}
    for limitation in ('no_tifs_alignment', 'no_central_session_from_raw', 'no_remote_ack',
                       'receiver_observation_required', 'raw_firmware_metadata_only', 'll_lengths_fully_backed_max40'):
        record.limit(limitation)
    raw = None
    try:
        if deadline - clock() < reserve:
            note['reason'] = 'insufficient_recovery_budget'
            return
        note['baseline'], baseline = health(context, spec, 'baseline', client_factory)
        if note['baseline'] != 'healthy':
            note['reason'] = 'baseline_' + note['baseline']
            return
        if deadline - clock() < reserve + RAW_OPEN_SECONDS + RAW_SECONDS + CLEANUP_SECONDS:
            note['reason'] = 'insufficient_recovery_budget'
            return
        raw = raw_factory(context, spec, peer, clock=clock)
        close = Closing(raw.close)
        record.close_with('connection_probe_raw', close)
        primary, outcome = None, None
        started = clock()
        try:
            accepted = raw.submit(deadline - reserve)
            note['reason'] = 'controller_accepted' if accepted else 'local_refusal'
            note['submission_result'] = note['reason']
            outcome = gatt.Outcome('queued' if accepted else 'local_error', error=None if accepted else 'local_refusal')
        except Deadline:
            note['reason'] = 'raw_window_expired'
        except gatt.NoAnswer:
            note['reason'], outcome = 'submission_timeout', gatt.Outcome('timeout', error='submission_timeout')
            note['submission_result'] = 'timeout'
        except gatt.Lost:
            note['reason'], outcome = 'transport_lost', gatt.Outcome('lost', error='transport_lost')
            note['submission_result'] = 'transport_lost'
        except Unavailable as error:
            note['reason'] = error.reason
        except BaseException as error:
            primary = error
            note['submission_result'] = 'interrupted' if isinstance(error, session.Session.interruptions) else 'failed'
            raise
        finally:
            try:
                close_preserving(close, primary)
                note['raw_cleanup'] = 'closed'
            except BaseException:
                note['raw_cleanup'] = 'failed'
                raise
            finally:
                # A late worker can start after the call timeout but before the
                # serialized closer joins it. Snapshot counts after that join.
                note['attempted_pdus'], note['submitted_pdus'] = raw.attempted, raw.submitted
                note['attempted'] = raw.attempted
                note['initial_stop_acknowledged'] = raw.initial_stop_acknowledged
                note['stop_acknowledged'] = raw.stop_acknowledged
            # Evidence storage failure must not bypass physical-resource cleanup.
            if outcome is not None and raw.attempted:
                outcome.seconds = round(max(0, clock() - started), 3)
                record.operation('initial-connect-fixture', 'le_initial_connection', outcome, size=36)
        if deadline - clock() < reserve:
            note['recovery'] = 'budget_exhausted'
        else:
            note['recovery'], current = health(context, spec, 'recovery', client_factory)
            if note['recovery'] == 'healthy' and current != baseline:
                note['recovery'] = 'changed'
    except BaseException as error:
        note['reason'] = 'stopped' if isinstance(error, session.Session.interruptions) else 'failed'
        raise
    finally:
        if not note['attempted_pdus']:
            record.limit('nothing_was_sent')
        elif not note['submitted_pdus']:
            record.limit('controller_acceptance_not_confirmed')
        record.save()
    context.say('Initial fixture: %d controller-accepted; unsynchronized, without a managed central session.' % note['submitted_pdus'])
