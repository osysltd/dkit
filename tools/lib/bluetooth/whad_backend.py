"""The dongle as an LE client and as a test device, with WHAD 1.2.18. Runs only with the Python of WHAD.

It keeps no bonds and no keys, so with it every test is one without a pairing. Each call to WHAD runs
in a thread of its own with a time limit, because WHAD waits for its own threads for a long time."""
import time

from lib.bluetooth import gatt, peripheral
from lib.bluetooth.problems import Gone, Problem, Unavailable
from lib.bluetooth.radio import INTERFACE
from lib.bluetooth.whad_lifetime import Owner, initialize

ANSWERS = {'InvalidHandleValueError': 0x01, 'ReadNotPermittedError': 0x02, 'WriteNotPermittedError': 0x03, 'InvalidPduError': 0x04,
           'InsufficientAuthenticationError': 0x05, 'UnsupportedRequestError': 0x06, 'InvalidOffsetError': 0x07, 'InsufficientAuthorizationError': 0x08,
           'PrepareQueueFullError': 0x09, 'AttributeNotFoundError': 0x0A, 'AttributeNotLongError': 0x0B, 'InsufficientEncryptionKeySize': 0x0C,
           'InvalidAttrValueLength': 0x0D, 'UnlikelyError': 0x0E, 'InsufficientEncryptionError': 0x0F, 'UnsupportedGroupTypesError': 0x10,
           'InsufficientResourcesError': 0x11}


def translated(e):
    name = type(e).__name__
    if name in ANSWERS:
        return gatt.Denied(ANSWERS[name])
    if name == 'GattTimeoutException':
        return gatt.NoAnswer()
    if isinstance(e, (gatt.Denied, gatt.NoAnswer, gatt.Lost, gatt.NotPossible, Problem)):
        return e
    if name == 'UnsupportedCapability':
        return gatt.NotPossible('not_in_firmware')
    return gatt.Lost() # not connected, not found, or the dongle is gone


def library():
    """The part of WHAD for Bluetooth LE"""
    try:
        import whad.ble
    except ImportError as e:
        raise Unavailable('WHAD is not installed. Run tools/install.sh again.', 'whad_missing') from e
    return whad.ble


def open_device(interface=INTERFACE):
    library()
    from whad.device import WhadDevice
    owner = Owner()
    initialize(lambda: owner.create(lambda: WhadDevice.create(interface), 40), 'device_create')
    return owner


def call(owner, action, seconds):
    try:
        return owner.call(action, seconds)
    except Exception as error:
        raise translated(error) from error


def connection_options(value):
    """Bound the public SDK connection fields used by fixed link-test plans.

    A zero channel map would leave the pinned firmware without a usable hop;
    reserved map bits and zero-valued default-substitution fields are rejected.
    Single-channel maps and noncompliant small interval/hop values remain
    explicit fixture tests, rather than a false claim of general conformance.
    """
    from lib.bluetooth import operations
    operations.fields(value, 'link connection', (), ('channel_map', 'hop_interval', 'hop_increment'))
    out = {}
    if 'channel_map' in value:
        shown = operations.octets(value['channel_map'], 5, 'channel_map')
        if len(shown) != 10 or not 0 < int.from_bytes(bytes.fromhex(shown), 'little') < 1 << 37:
            raise operations.Invalid('channel_map needs five bytes, at least one data channel and no reserved bits.')
        out['channel_map'] = shown
    for name, most in (('hop_interval', 3200), ('hop_increment', 31)):
        if name in value:
            out[name] = operations.number(value[name], 1, most, name)
    return out


def stop_acknowledged(connector=None, *, device=None):
    """One public BLE Stop, including modes configured without SDK Start.

    Central.stop in WHAD1.2.18 drops the base method's return value. Calling
    the public BLE method directly retains its started/trigger transitions.
    When not started (or construction failed), require a real Stop reply from
    the public connector/device command API rather than a guarded no-op.
    Command acceptance is separate from independent physical RF-stop evidence.
    """
    if connector is not None and connector.started:
        return library().BLE.stop(connector) is True
    from whad.helpers import message_filter
    from whad.hub.generic.cmdresult import CommandResult, Success
    endpoint = connector if connector is not None else device
    reply = endpoint.send_command(endpoint.hub.ble.create_stop(), keep=message_filter(CommandResult))
    return isinstance(reply, Success)


def require_stop(owner, connector):
    if call(owner, lambda: stop_acknowledged(connector, device=owner.device), 4) is not True:
        raise Problem('The firmware refused BLE Stop.', 'whad_stop_refused')


def abilities(device=None):
    """What the firmware says it can do, for capabilities.whad()"""
    Central, owner = library().Central, (device or open_device)()
    made = {}
    def create():
        made['central'] = Central(owner.device)
        return made['central']
    primary = None
    try:
        c = initialize(lambda: owner.call(create, 20), 'central_init')
        tests = {'central': c.can_be_central, 'peripheral': c.can_be_peripheral, 'scan': c.can_scan, 'sniff': c.can_sniff_new_connection}
        found = {name for name, test in tests.items() if test()}
        if c.can_send() and c.support_raw_pdu():
            found.add('raw')
            from lib.bluetooth.advertisement_backend import qualified_firmware
            if qualified_firmware(getattr(owner.device, 'info', None)):
                found.add('advertise')
                if c.can_sniff_advertisements():
                    found.add('connection_probe')
        if c.can_reactive_jam():
            found.add('interference')
        from lib.bluetooth import rf_packets
        from lib.bluetooth.advertisement_backend import qualified_firmware
        info = getattr(owner.device, 'info', None)
        if qualified_firmware(info):
            for transport in rf_packets.DOMAINS:
                if rf_packets.capable(owner.device, transport):
                    found.add('rf_%s_packets' % transport)
                    if rf_packets.buffer_lifetime_qualified(transport, info):
                        found.add('rf_%s_buffers' % transport)
        return found
    except (gatt.Lost, gatt.NoAnswer, gatt.NotPossible) as e:
        primary = Unavailable('The dongle does not tell what it can do.', 'no_dongle')
        raise primary from e
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            owner.close(lambda: stop_acknowledged(made.get('central'), device=owner.device))
        except Problem as cleanup:
            if primary is not None and (not isinstance(primary, Exception) or isinstance(primary, EOFError)):
                primary.bluetooth_cleanup_failure = 'dongle'
                raise primary from cleanup
            failed = Problem('Dongle capability cleanup failed.', 'dongle_cleanup_failed')
            failed.bluetooth_cleanup_failure = 'dongle'
            cause = primary if primary is not None else cleanup
            raise failed from cause


class Client:
    supports = {'read', 'read_long', 'write', 'write_long', 'write_command', 'subscribe'}
    name = 'whad'

    def __init__(self, address, random, patience=15, *, device=None, connection=None):
        self.connection = connection_options({} if connection is None else connection)
        Central = library().Central
        self.to, self.patience, self.generation, self.mtu, self.news, self.peer = (address, random), patience, 0, 23, [], None
        self.subscription_error = False
        self.owner = (device or open_device)()
        self.device = self.owner.device
        self.central = None
        def create():
            self.central = Central(self.device)
            return self.central
        try:
            initialize(lambda: self.owner.call(create, 20), 'central_init')
            self.open()
        except BaseException as primary:
            try:
                self.close()
            except Problem as cleanup:
                if not isinstance(primary, Exception) or isinstance(primary, EOFError):
                    primary.bluetooth_cleanup_failure = 'dongle'
                    raise primary from cleanup
                failed = Problem('%s; %s' % (type(primary).__name__, cleanup), 'dongle_cleanup_failed')
                failed.bluetooth_cleanup_failure = 'dongle'
                raise failed from primary
            raise

    def open(self):
        options = dict(self.connection)
        if 'channel_map' in options:
            from whad.hub.ble import ChannelMap
            options['channel_map'] = ChannelMap.from_bytes(bytes.fromhex(options['channel_map']))
        def connect():
            self.central.start()
            return self.central.connect(self.to[0], random=self.to[1], timeout=self.patience, **options)
        for left in (1, 0): # a connection does not always work at once
            try:
                self.peer = call(self.owner, connect, self.patience + 5)
                break
            except gatt.Lost:
                if not left:
                    raise
                require_stop(self.owner, self.central)
        self.mtu = max(23, call(self.owner, self.peer.get_mtu, 5) or 23)

    def reconnect(self):
        call(self.owner, self.peer.disconnect, 4)
        require_stop(self.owner, self.central)
        self.generation += 1
        self.open()

    def close(self):
        self.owner.close(lambda: self.peer.disconnect() if self.peer else None,
                         lambda: stop_acknowledged(self.central, device=self.device))
        if self.subscription_error:
            raise Problem('Notification subscription cleanup failed.', 'subscription_cleanup_failed')

    def attributes(self):
        call(self.owner, self.peer.discover, 60)
        return gatt.numbered([(str(s.uuid), [
            (str(c.uuid), c.value_handle, int(c.properties), [(gatt.full(d.type_uuid), d.handle) for d in c.descriptors()], None)
            for c in s.characteristics()]) for s in self.peer.services()])

    def ask(self, action):
        return call(self.owner, action, self.patience)

    def read(self, attribute, offset=0, long=False):
        return bytes(self.ask(lambda: self.peer.read(attribute.handle, offset=offset or None, long=long)) or b'')

    def write(self, attribute, value):
        if not self.ask(lambda: self.peer.write(attribute.handle, value)):
            raise gatt.NoAnswer

    def write_long(self, attribute, value):
        if len(value) <= self.mtu - 3:
            raise gatt.NotPossible('too_short_for_long_write') # WHAD chooses the way by the length
        self.write(attribute, value)

    def command(self, attribute, value):
        self.ask(lambda: self.peer.write_command(attribute.handle, value))

    def subscribe(self, attribute, seconds):
        setting = next((h for u, h in attribute.descriptors if u == gatt.full('2902')), None)
        if setting is None:
            raise gatt.NotPossible('no_subscription_setting')
        kind, out = 'notify' if attribute.properties & 16 else 'indicate', []
        before = (bytes(self.ask(lambda: self.peer.read(setting)) or b'') + b'\0\0')[:2]
        characteristic = next(c for s in self.peer.services() for c in s.characteristics() if c.value_handle == attribute.handle)
        characteristic.gatt.register_notification_callback(attribute.handle, lambda _handle, value, indication=False: out.append((kind, bytes(value))) if len(out) < 1000 else None)
        primary = None
        try:
            self.ask(lambda: self.peer.write(setting, b'\1\0' if kind == 'notify' else b'\2\0'))
            time.sleep(seconds)
        except BaseException as error:
            primary = error
            raise
        finally:
            cleanup = None
            for action in (lambda: self.ask(lambda: self.peer.write(setting, before)),
                           lambda: characteristic.gatt.unregister_notification_callback(attribute.handle)):
                try:
                    action()
                except Exception as error:
                    cleanup = cleanup or error
            if cleanup is not None:
                self.subscription_error = True
                if primary is not None and (not isinstance(primary, Exception) or isinstance(primary, EOFError)):
                    raise primary from cleanup
                cause = primary if primary is not None else cleanup
                raise Problem('Notification subscription cleanup failed.', 'subscription_cleanup_failed') from cause
        return list(out)

    def security(self):
        return 'none' # it has no keys


def serve(run, plan, say=print, *, exercise=None, device=None):
    """Advertise the fixture until the plan expires or the local client finishes."""
    Peripheral = library().Peripheral
    from whad.ble.exceptions import HookReturnGattError, HookReturnValue
    from whad.ble.profile import Characteristic, GenericProfile, PrimaryService
    from whad.ble.profile.advdata import AdvCompleteLocalName, AdvCompServiceUuid16List, AdvCompServiceUuid128List, AdvDataFieldList, AdvFlagsField
    from whad.ble.profile.attribute import UUID
    fixture, there, dongle = peripheral.Fixture(plan['fixture'], plan['peers']), {'peer': None, 'gone': False}, {}
    names = {}

    def refused(e, request): # the client only takes an error for the request it has sent, and WHAD would say it was a read
        return HookReturnGattError(request, None, e.number)

    class Profile(GenericProfile):
        def on_connect(self, conn_handle):
            peer = str(dongle['link'].remote_peer).split()[0].upper() if 'link' in dongle else ''
            there['peer'] = peer
            fixture.connection(peer, True)
            known = peer in fixture.peers
            say('  %s has connected%s' % (peer, '' if known else ', is not in the plan and gets nothing. If it is your test device, start again with this address'))

        def on_disconnect(self, conn_handle):
            fixture.connection(there['peer'] or '', False)
            there['peer'], there['gone'] = None, True

        def on_characteristic_read(self, service, characteristic, offset=0, length=0):
            try:
                value, delay = fixture.read(names[characteristic.value_handle], there['peer'] or '', offset)
            except peripheral.Refusal as e:
                raise refused(e, 0x0C if offset else 0x0A) from e
            time.sleep(delay / 1000)
            raise HookReturnValue(value) # what WHAD itself holds of the value does not count

        def on_characteristic_write(self, service, characteristic, offset=0, value=b'', without_response=False):
            try:
                time.sleep(fixture.write(names[characteristic.value_handle], there['peer'] or '', value, offset, without_response) / 1000)
            except peripheral.Refusal as e:
                if not without_response: # a command gets no answer
                    raise refused(e, 0x12) from e

        def on_characteristic_subscribed(self, service, characteristic, notification=False, indication=False):
            fixture.subscribe(names[characteristic.value_handle], there['peer'] or '', True)

        def on_characteristic_unsubscribed(self, service, characteristic):
            fixture.subscribe(names[characteristic.value_handle], there['peer'] or '', False)

    content = {}
    for i, s in enumerate(plan['fixture']['services']):
        content['service%d' % i] = PrimaryService(UUID(gatt.brief(s['uuid'])), **{'c%03d' % j: Characteristic(
            UUID(gatt.brief(c['uuid'])), value=bytes.fromhex(c['value']), properties=sum(gatt.RIGHTS[p] for p in c['properties']))
            for j, c in enumerate(s['characteristics'])})
    profile = type('FixtureProfile', (Profile,), content)()
    models = {}
    for i, s in enumerate(plan['fixture']['services']):
        for j, c in enumerate(s['characteristics']):
            model = getattr(getattr(profile, 'service%d' % i), 'c%03d' % j)
            names[model.value_handle], models[c['id']] = c['id'], model

    def changed(name, value):
        if {'notify', 'indicate'} & set(fixture.all[name]['properties']):
            if there['peer'] in fixture.peers:
                models[name].value = value # WHAD sends it to the subscriber
                fixture.log('notified', name, there['peer'], 'accepted', len(value)) # by WHAD, not confirmed by the client
    fixture.changed = changed
    short = [UUID(gatt.brief(u)) for u in plan['fixture']['advertise'] if len(gatt.brief(u)) == 4]
    long = [UUID(u) for u in plan['fixture']['advertise'] if len(gatt.brief(u)) != 4][:1] # more do not fit
    fields = [AdvFlagsField()] + ([AdvCompServiceUuid16List(*short)] if short else []) + ([AdvCompServiceUuid128List(*long)] if long else [])
    shown = {'adv_data': AdvDataFieldList(*fields), 'scan_data': AdvDataFieldList(AdvCompleteLocalName(plan['fixture']['name'].encode()))}

    def announce():
        """Listens for a moment first: after a client got lost the firmware does not announce anything otherwise, not even
        for the next program"""
        link = dongle['link']

        def work():
            stop = lambda: stop_acknowledged(link)
            for action in (stop, link.enable_scan_mode, link.start, stop, lambda: link.enable_peripheral_mode(**shown), link.start):
                if not action():
                    raise gatt.Lost
        call(owner, work, 20)
    owner = (device or open_device)()
    run.close_with('dongle', lambda: owner.close(lambda: stop_acknowledged(dongle.get('link'), device=owner.device)))
    def create():
        dongle['link'] = Peripheral(owner.device, profile=profile, **shown)
        return dongle['link']
    try:
        initialize(lambda: owner.call(create, 20), 'peripheral_init')
        announce()
    except gatt.NotPossible as e:
        raise Unavailable('The firmware of the dongle cannot be a device.', 'not_in_firmware') from e
    except (gatt.Lost, gatt.NoAnswer) as e:
        raise Gone('The dongle does not begin to announce the fixture.', 'dongle_lost') from e
    if exercise is not None:
        return exercise()
    say('\n"%s" is there for %d seconds. Connect to it with the app under test. Ctrl+C ends it.' % (plan['fixture']['name'], plan['limits']['emulation_seconds']))
    try:
        end = time.monotonic() + plan['limits']['emulation_seconds']
        while time.monotonic() < end:
            time.sleep(0.2)
            if there['peer'] and there['peer'] not in fixture.peers:
                link = dongle['link']
                call(owner, lambda: link.disconnect(link.conn_handle), 4)
                there['peer'] = None
            if there['gone']: # it does not begin again by itself
                there['gone'] = False
                try:
                    announce()
                except (gatt.Lost, gatt.NoAnswer) as e:
                    raise Gone('The dongle does not announce the fixture again after a connection.', 'dongle_lost') from e
    finally:
        from lib.bluetooth.gatt_server import record
        record(run, fixture)
