"""One fixed, nonconnectable test advertisement with a BlueZ lifetime limit.

This is a format fixture, not a pairing peripheral or an advertisement flood.
It neither rotates addresses nor changes the adapter's name, visibility or bonds.
"""
import time

from lib.bluetooth import advertisements, operations
from lib.bluetooth.bluez_backend import BLUEZ, BusError
from lib.bluetooth.problems import Unavailable

MANAGER = 'org.bluez.LEAdvertisingManager1'
PATH = '/dkit/test_advertisement'
PROFILES = ('synthetic', 'swift-pair')
XML = '''<node><interface name="org.bluez.LEAdvertisement1"><method name="Release"/>
<property name="Type" type="s" access="read"/><property name="LocalName" type="s" access="read"/>
<property name="Timeout" type="q" access="read"/>
<property name="ServiceUUIDs" type="as" access="read"/>
<property name="ManufacturerData" type="a{qv}" access="read"/></interface></node>'''


def checked(value):
    operations.fields(value, 'advertisement', ('profile',), ('name',))
    profile = operations.choice(value['profile'], PROFILES, 'advertisement profile')
    name = operations.text(value.get('name', 'DKITTEST'), 19, 'advertisement name')
    maximum = 8 if profile == 'synthetic' else 12
    if len(name.encode('utf-8')) > maximum:
        raise operations.Invalid('This profile allows at most %d UTF-8 bytes for its name.' % maximum)
    return {'profile': profile, 'name': name}


def properties(fixture, seconds, variant, marker):
    """Leave room for flags within the 31-byte legacy advertising limit."""
    label = fixture['name'] + '-' + marker
    out = {'Type': ('s', 'broadcast'), 'LocalName': ('s', label), 'Timeout': ('q', seconds),
           'ServiceUUIDs': ('as', []), 'ManufacturerData': ('a{qv}', {})}
    if fixture['profile'] == 'synthetic':
        out['ServiceUUIDs'] = ('as', [advertisements.TEST_UUID])
        out['ManufacturerData'] = ('a{qv}', {0xFFFF: variant('ay', bytes.fromhex(marker))})
    else:
        # Microsoft Beacon ID, LE-only subscenario, reserved RSSI; no device identity or keys.
        out['ManufacturerData'] = ('a{qv}', {0x0006: variant('ay', b'\x03\x00\x80' + label.encode('utf-8'))})
    return out


def serve(context):
    bus, adapter, run = context.bus, context.adapter, context.run
    if MANAGER not in bus.objects().get(adapter.path, {}) or not adapter.get('Powered'):
        raise Unavailable('BLE advertising is unavailable on this adapter.', 'advertising_unavailable')
    seconds = context.plan['limits']['advertisement_seconds']
    fixture = context.plan['advertisement']
    # A stable marker for this run refreshes both controller buffers. On the X23,
    # removing a set clears controller data but leaves the kernel payload cache.
    marker = run.value['run'][:8]
    shown = properties(fixture, seconds, bus.variant, marker)
    owner, released = bus.owner(), [False]

    def request(sender, _interface, method, _values, reply):
        if sender != owner or method != 'Release':
            reply.error('org.bluez.Error.NotAuthorized')
        else:
            released[0] = True
            reply.value()

    end = bus.export(PATH, XML, request, lambda _interface, name: shown[name])
    run.close_with('advertisement_object', end)

    def stop():
        if not released[0]:
            try:
                bus.call(BLUEZ, adapter.path, MANAGER, 'UnregisterAdvertisement', '(o)', PATH)
            except BusError as error:
                if error.name not in ('DoesNotExist', 'UnknownObject'):
                    raise

    run.close_with('advertisement', stop)
    call = bus.start(BLUEZ, adapter.path, MANAGER, 'RegisterAdvertisement', '(oa{sv})', PATH, {}, seconds=10)
    bus.wait(10, lambda: call.done)
    try:
        if not call.done:
            raise BusError('NoReply')
        call.result()
    except BusError as error:
        raise Unavailable('BlueZ refused the test advertisement (%s).' % error.name, 'advertisement_' + error.kind) from error
    run.value['events'].append({'event': 'advertisement', 'result': 'registered', 'profile': fixture['profile'],
                                'seconds': seconds, 'label': shown['LocalName'][1], 'marker': marker})
    run.limit('receiver_observation_required')
    run.save()
    run.say('Broadcasting %s for up to %d s. No pairing or GATT service is offered.' % (shown['LocalName'][1], seconds))
    started = time.monotonic()
    bus.wait(seconds, lambda: released[0])
    elapsed = time.monotonic() - started
    if released[0] and elapsed + 0.25 < seconds:
        raise Unavailable('BlueZ released the advertisement before the test ended.', 'advertisement_released_early')
    run.value['events'].append({'event': 'advertisement', 'result': 'ended', 'elapsed_seconds': round(elapsed, 3)})
