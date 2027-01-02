"""Named, independently serialized legacy advertising format fixtures.

Run markers identify these fixtures. Explicit vendor fixture commands are
preserved, not interpreted. No profile establishes receiver UI or effects.
"""
import uuid

from lib.bluetooth import advertisements, operations

PROFILES = ('synthetic', 'swift-pair', 'fast-pair', 'apple-nearby-info',
            'apple-proximity-pair', 'apple-nearby-action', 'samsung-buds', 'samsung-watch', 'name',
            'lovespouse', 'apple-malformed')
FAST_PAIR = '0000fe2c-0000-1000-8000-00805f9b34fb'
LOVESPOUSE_SERVICE = '0000ae8f-0000-1000-8000-00805f9b34fb'
ROBUSTNESS_PROFILES = frozenset(('lovespouse', 'apple-malformed'))
MODELS = {'fast-pair': 3, 'apple-proximity-pair': 2, 'samsung-buds': 3, 'samsung-watch': 1}
OPTIONS = {'fast-pair': ('model',), 'apple-proximity-pair': ('model', 'color', 'state'),
           'samsung-buds': ('model',), 'samsung-watch': ('model',),
           'apple-nearby-action': ('action', 'flags'), 'apple-nearby-info': ('action', 'status', 'flags'),
           'lovespouse': ('command', 'envelope'), 'apple-malformed': ('variant', 'action', 'flags')}
REQUIRED = {'lovespouse': ('command',), 'apple-malformed': ('variant', 'action', 'flags')}


def checked(value):
    operations.fields(value, 'advertisement profile', ('profile',), ('name', 'model', 'color', 'state', 'action', 'status', 'flags',
                                                                   'command', 'envelope', 'variant'))
    profile = operations.choice(value['profile'], PROFILES, 'advertisement profile')
    required = REQUIRED.get(profile, ())
    operations.fields(value, 'advertisement profile', ('profile',) + required, ('name',) + OPTIONS.get(profile, ()))
    name = operations.text(value.get('name', 'DKITTEST'), 19, 'advertisement name')
    maximum = 12 if profile == 'swift-pair' else 8
    if len(name.encode('utf-8')) > maximum:
        raise operations.Invalid('This profile allows at most %d UTF-8 bytes for its name.' % maximum)
    out = {'profile': profile, 'name': name}
    if profile in MODELS:
        size = MODELS[profile]
        out['model'] = operations.octets(value.get('model', '00' * size), size, 'advertisement model')
        if len(out['model']) != size * 2:
            raise operations.Invalid('This profile needs exactly %d model bytes in hex.' % size)
    if profile == 'apple-proximity-pair':
        out['state'] = operations.choice(value.get('state', 'new'), ('paired', 'new', 'tag'), 'advertisement state')
        out['color'] = operations.number(value.get('color', 0), 0, 255, 'advertisement color')
    if profile in ('apple-nearby-action', 'apple-nearby-info'):
        out['action'] = operations.number(value.get('action', 0), 0, 15 if profile.endswith('info') else 255, 'advertisement action')
        out['flags'] = operations.number(value.get('flags', 0xC0 if profile.endswith('action') else 0), 0, 255, 'advertisement flags')
    if profile == 'apple-nearby-info':
        out['status'] = operations.number(value.get('status', 0), 0, 15, 'advertisement status')
    if profile == 'lovespouse':
        out['command'] = operations.octets(value['command'], 3, 'fixture command')
        if len(out['command']) != 6:
            raise operations.Invalid('This profile requires exactly three explicit fixture-command bytes in hex.')
        out['envelope'] = operations.choice(value.get('envelope', 'extended'), ('compact', 'extended'), 'advertisement envelope')
    if profile == 'apple-malformed':
        out['variant'] = operations.choice(value['variant'], ('action-info-tail', 'truncated-action'), 'malformed advertisement variant')
        for key in ('action', 'flags'):
            out[key] = operations.number(value[key], 0, 255, 'advertisement ' + key)
    return out


def required_consents(value):
    """Metadata for checked individual fixtures and checked playlists."""
    entries = value.get('profiles', (value,))
    return {'emulation', 'robustness'} if any(entry['profile'] in ROBUSTNESS_PROFILES for entry in entries) else {'emulation'}


def _field(kind, value):
    return bytes((len(value) + 1, kind)) + value


def frame(fixture, marker):
    """Structured BlueZ fields and the matching raw nonconnectable primary data.

    Broadcast advertisements omit Flags. In BlueZ 5.88 the explicit LocalName
    goes into scan response; raw WHAD sends no scan response. The name-only
    fixture puts that same label in its raw primary advertisement instead.
    """
    profile = fixture['profile']
    stamp = bytes.fromhex(marker)
    if len(stamp) != 4:
        raise ValueError('The advertising run marker must have four bytes.')
    label = fixture['name'] + '-' + marker
    out = {'label': label, 'services': [], 'makers': {}, 'data': {}}
    if profile == 'synthetic':
        out['services'] = [advertisements.TEST_UUID]
        out['makers'][0xFFFF] = stamp
    elif profile == 'swift-pair':
        out['makers'][6] = bytes((3, 0, 0x80)) + label.encode('utf-8')
    elif profile == 'fast-pair':
        out['data'][FAST_PAIR] = bytes.fromhex(fixture['model'])
        out['makers'][0xFFFF] = stamp
    elif profile == 'apple-nearby-info':
        out['makers'][0x004C] = bytes((0x10, 5, fixture['status'] << 4 | fixture['action'], fixture['flags'])) + stamp[:3]
    elif profile == 'apple-nearby-action':
        out['makers'][0x004C] = bytes((0x0F, 5, fixture['flags'], fixture['action'])) + stamp[:3]
    elif profile == 'apple-proximity-pair':
        state = {'paired': 1, 'new': 7, 'tag': 5}[fixture['state']]
        out['makers'][0x004C] = (bytes((7, 25, state)) + bytes.fromhex(fixture['model']) +
                                 bytes((0x55, 0x55, 5, stamp[0], fixture['color'], 0)) + stamp * 4)
    elif profile == 'samsung-buds':
        header = bytes((0x42, 9, 0x81, 2, 0x14, 0x15, 3, 0x21, 1, 9))
        trailer = bytes((6, 0x3C, 0x94, 0x8E, 0, 0, 0, 0, 0xC7, 0))
        model = bytes.fromhex(fixture['model'])
        out['makers'][0x0075] = header + model[:2] + bytes((1, model[2])) + trailer
    elif profile == 'samsung-watch':
        out['makers'][0x0075] = bytes((1, 0, 2, 0, 1, 1, 0xFF, 0, 0, 0x43)) + bytes.fromhex(fixture['model'])
        out['makers'][0xFFFF] = stamp
    elif profile == 'lovespouse':
        body = bytes((0x6D, 0xB6, 0x43, 0xCE, 0x97, 0xFE, 0x42, 0x7C)) + bytes.fromhex(fixture['command'])
        if fixture['envelope'] == 'extended':
            body = bytes((0xFF, 0xFF, 0)) + body + bytes((3, 3, 0x8F, 0xAE))
        else:
            out['services'] = [LOVESPOUSE_SERVICE]
        out['makers'][0x00FF] = body
        out['makers'][0xFFFF] = stamp
    elif profile == 'apple-malformed':
        action = bytes((fixture['flags'], fixture['action']))
        if fixture['variant'] == 'action-info-tail':
            out['makers'][0x004C] = bytes((0x0F, 5)) + action + stamp[:3] + bytes((0, 0, 0x10, 5)) + stamp
        else:
            out['makers'][0x004C] = bytes((0x0F, 7)) + action + stamp
    elif profile != 'name':
        raise ValueError('Unknown advertising profile.')
    primary = b''
    for service in out['services']:
        if service.startswith('0000') and service.endswith('-0000-1000-8000-00805f9b34fb'):
            primary += _field(3, int(service[4:8], 16).to_bytes(2, 'little'))
        else:
            primary += _field(7, uuid.UUID(service).int.to_bytes(16, 'little'))
    for company, value in out['makers'].items():
        primary += _field(0xFF, company.to_bytes(2, 'little') + value)
    for service, value in out['data'].items():
        primary += _field(0x16, int(service[:8], 16).to_bytes(2, 'little') + value)
    if profile == 'name':
        primary = _field(9, label.encode('utf-8'))
    if len(primary) > 31 or len(label.encode('utf-8')) + 2 > 31:
        raise ValueError('The profile exceeds the legacy advertisement size.')
    out['primary'] = primary
    return out


def properties(fixture, seconds, variant, marker):
    shown = frame(fixture, marker)
    return {'Type': ('s', 'broadcast'), 'LocalName': ('s', shown['label']), 'Timeout': ('q', seconds),
            'ServiceUUIDs': ('as', shown['services']),
            'ManufacturerData': ('a{qv}', {key: variant('ay', value) for key, value in shown['makers'].items()}),
            'ServiceData': ('a{sv}', {key: variant('ay', value) for key, value in shown['data'].items()})}
