"""Backend ownership for nonconnectable advertisement format fixtures."""
import math
import time

from lib.bluetooth import advertisement_profiles
from lib.bluetooth.bluez_backend import BLUEZ, BusError
from lib.bluetooth.problems import Problem, Unavailable

MANAGER = 'org.bluez.LEAdvertisingManager1'
PATH = '/dkit/test_advertisement'
XML = '''<node><interface name="org.bluez.LEAdvertisement1"><method name="Release"/>
<property name="Type" type="s" access="read"/><property name="LocalName" type="s" access="read"/>
<property name="Timeout" type="q" access="read"/><property name="ServiceUUIDs" type="as" access="read"/>
<property name="ManufacturerData" type="a{qv}" access="read"/><property name="ServiceData" type="a{sv}" access="read"/>
</interface></node>'''


class Bluez:
    name = 'bluez'

    def __init__(self, context):
        self.bus, self.adapter = context.bus, context.adapter
        self.exported = self.pending = None
        self.released, self.active, self.failure = False, False, None
        if MANAGER not in self.bus.objects().get(self.adapter.path, {}) or not self.adapter.get('Powered'):
            raise Unavailable('BLE advertising is unavailable on this adapter.', 'advertising_unavailable')
        context.run.close_with('advertisement', self.close)

    def start(self, fixture, seconds, marker, *, address=None, slot_seconds=None):
        if self.failure:
            raise self.failure
        shown = advertisement_profiles.properties(fixture, min(30, max(1, math.ceil(seconds))), self.bus.variant, marker)
        owner = self.bus.owner()
        self.released = False

        def request(sender, _interface, method, _values, reply):
            if sender != owner or method != 'Release':
                reply.error('org.bluez.Error.NotAuthorized')
            else:
                self.released = True
                reply.value()

        self.exported = self.bus.export(PATH, XML, request, lambda _interface, name: shown[name])
        self.active = True
        timeout = min(10, seconds)
        self.pending = self.bus.start(BLUEZ, self.adapter.path, MANAGER, 'RegisterAdvertisement', '(oa{sv})', PATH, {}, seconds=timeout)
        self.bus.wait(timeout, lambda: self.pending.done)
        try:
            if not self.pending.done:
                raise BusError('NoReply')
            self.pending.result()
        except BusError as error:
            raise Unavailable('BlueZ refused the test advertisement (%s).' % error.name,
                              'advertisement_' + error.kind) from error

    def wait(self, seconds, expected_end=None):
        started = time.monotonic()
        self.bus.wait(seconds, lambda: self.released)
        end = expected_end if expected_end is not None else started + seconds
        if self.released and time.monotonic() + 0.25 < end:
            raise Unavailable('BlueZ released the advertisement before the test ended.', 'advertisement_released_early')

    def stop_step(self):
        self.close()

    def close(self):
        if self.pending is not None and not self.pending.done:
            try:
                self.pending.cancel()
            except Exception:
                self.failure = Problem('The pending advertisement could not be cancelled.', 'advertisement_cleanup_failed')
        if self.active:
            self.active = False
            try:
                if not self.released:
                    self.bus.call(BLUEZ, self.adapter.path, MANAGER, 'UnregisterAdvertisement', '(o)', PATH)
            except BusError as error:
                if error.name not in ('DoesNotExist', 'UnknownObject'):
                    self.failure = Problem('The BlueZ advertisement could not be removed.', 'advertisement_cleanup_failed')
            finally:
                if self.exported is not None:
                    end, self.exported = self.exported, None
                    try:
                        end()
                    except Exception:
                        self.failure = Problem('The advertising object could not be removed.', 'advertisement_cleanup_failed')
        if self.failure:
            raise self.failure


def whad_library():
    try:
        from scapy.layers.bluetooth4LE import BTLE_ADV
        from whad.ble.connector.base import BLE
        from whad.helpers import message_filter
        from whad.hub.ble import Direction
        from whad.hub.generic.cmdresult import CommandResult, Success
    except ImportError as error:
        raise Unavailable('WHAD is not installed. Run tools/install.sh again.', 'whad_missing') from error
    return BLE, BTLE_ADV, Direction.UNKNOWN, CommandResult, Success, message_filter


DKIT_FIRMWARE_URL = ('https://github.com/whad-team/butterfly#dkit-'
                     'd4480d8ffbdeb0949fe98affa371ff8552c8a5e04d6599e347b8e2481354253f')


def qualified_firmware(info):
    # Informational input identity; neither URL is binary attestation or RF proof.
    try:
        return (info is not None and info.version_str == '1.1.6' and info.whad_version == 2 and
                info.fw_author == 'Romain Cayre' and
                info.fw_url in ('https://github.com/whad-team/butterfly', DKIT_FIRMWARE_URL))
    except (AttributeError, UnicodeError, ValueError):
        return False


class Whad:
    """Pinned ButteRFly raw advertising submission, without a connectable mode.

    Its DirectionUnknown raw-send contract interprets connection_handle as the
    radio channel. Firmware metadata identifies this supported family/version;
    it cannot establish that the exact repository patchset is installed.
    """
    name = 'whad'

    def __init__(self, context, *, device=None, library=None):
        from lib.bluetooth import whad_backend
        from lib.bluetooth.whad_lifetime import initialize
        connector, self.packet, self.direction, self.command_result, self.success, self.message_filter = (library or whad_library)()
        self.owner = (device or whad_backend.open_device)()
        self.link = self.current = None
        self.run, self.stop_acknowledged, self.stop_recorded = context.run, False, False
        context.run.close_with('advertisement_dongle', self.close)
        def create():
            self.link = connector(self.owner.device)
            return self.link
        initialize(lambda: self.owner.call(create, 10), 'advertiser_init')
        if not qualified_firmware(self.owner.device.info):
            raise Unavailable('Raw advertising needs the qualified ButteRFly firmware family/version.',
                              'advertisement_firmware_unqualified')
        if not self.owner.call(lambda: bool(self.link.can_send() and self.link.support_raw_pdu()), 2):
            raise Unavailable('The dongle firmware cannot submit raw advertisements.', 'advertisement_raw_unsupported')
        context.run.limit('raw_advertising_firmware_metadata_only')

    def start(self, fixture, seconds, marker, *, address, slot_seconds=None):
        self.submitted = 0
        slot = seconds if slot_seconds is None else slot_seconds
        if isinstance(slot, bool) or not isinstance(slot, (int, float)) or not 1 <= slot <= 30:
            raise ValueError('The checked advertising slot must be from one to thirty seconds.')
        # Five logical shares: startup, three full replies and dispatch reserve.
        # This allocation is not a physical transport-latency guarantee.
        self.reply_budget = min(1, slot / 5)
        self.group_budget = 4 * self.reply_budget
        shown = advertisement_profiles.frame(fixture, marker)
        address_bytes = bytes.fromhex(address.replace(':', ''))
        if len(address_bytes) != 6 or address_bytes[0] & 0xC0 != 0xC0:
            raise ValueError('The fixture needs a static-random advertiser address.')
        raw = bytes((0x42, len(shown['primary']) + 6)) + address_bytes[::-1] + shown['primary']
        self.current = self.packet(raw)
        if bytes(self.current) != raw:
            raise Problem('The WHAD advertisement did not retain its encoded frame.', 'advertisement_encoding_failed')

    def pulse(self, deadline):
        from lib.bluetooth import gatt
        if deadline - time.monotonic() < self.group_budget:
            return 0
        submitted = 0
        for channel in (37, 38, 39):
            requested = time.monotonic()
            remaining = deadline - requested
            if remaining < self.reply_budget:
                break
            wait_seconds = self.reply_budget
            try:
                # Do not provide encrypt: WHAD 1.2.18 treats even False as True.
                sent = self.owner.call(lambda channel=channel: self.link.send_pdu(
                    self.current, conn_handle=channel, direction=self.direction, access_address=0x8E89BED6), wait_seconds)
            except gatt.NoAnswer as error:
                self.run.value['events'].append({'event': 'advertisement_send_diagnostic', 'result': 'timeout',
                                                'backend': 'whad', 'remaining_seconds': round(remaining, 9),
                                                'wait_seconds': round(wait_seconds, 9),
                                                'elapsed_seconds': round(max(0, time.monotonic() - requested), 9)})
                raise Unavailable('Raw advertisement submission timed out.', 'advertisement_send_timeout') from error
            except Exception as error:
                if isinstance(error, Problem):
                    raise
                raise Unavailable('The dongle failed to submit the advertisement.', 'advertisement_send_failed') from error
            if not sent:
                raise Unavailable('The dongle refused the advertisement.', 'advertisement_send_refused')
            submitted += 1
            self.submitted += 1
        return submitted

    def stop_step(self):
        self.current = None

    def close(self):
        self.current = None
        # rawInject reloads the previous radio configuration, which enables RX.
        # BLE.stop() would skip Stop because this connector never called Start.
        # Owner invokes this callback only after its pending worker has ended.
        self.owner.close(self.unconditional_stop)
        if self.stop_acknowledged and not self.stop_recorded:
            self.run.value['events'].append({'event': 'advertisement', 'result': 'stop_acknowledged', 'backend': 'whad'})
            self.stop_recorded = True

    def unconditional_stop(self):
        if self.link is None:
            return True
        reply = self.link.send_command(self.link.hub.ble.create_stop(), self.message_filter(self.command_result))
        self.stop_acknowledged = isinstance(reply, self.success)
        return self.stop_acknowledged
