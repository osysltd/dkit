"""The plan of an active run: what is done, to which device, what should happen, and the limits.

A plan is data, a JSON file or what the menu puts together. It is checked completely before anything
is changed: a field that is not known, twice there, or out of its range stops it. See tools/README.md."""
import json
import os
import re
import time

from lib.bluetooth.gatt import MOST, NEEDS, full
from lib.bluetooth.problems import Invalid, Problem

FORMAT, VERSION, BIGGEST = 'dkit-bluetooth-plan', 1, 1 << 20
TRANSPORTS, BACKENDS = ('classic', 'le', 'phy', 'esb', 'dot15d4'), ('bluez', 'whad')
# scenario: (transports, role, consents it always needs)
SCENARIOS = {
    'inventory': (('classic', 'le'), 'client', ()), 'access': (('classic', 'le'), 'client', ()), 'transact': (('classic', 'le'), 'client', ()),
    'pairing': (('classic', 'le'), 'client', ('pairing',)), 'capture': (('classic', 'le'), 'observer', ('payload',)),
    'robustness': (('classic', 'le'), 'client', ('robustness',)), 'emulate': (('classic', 'le'), 'server', ('emulation',)),
    'permissions': (('classic',), 'client', ()), 'collect': (('classic',), 'client', ('personal_data',)),
    'pose': (('classic',), 'server', ('emulation', 'pairing')), 'advertise': (('le',), 'server', ('emulation',)),
    'monitor': (('le',), 'observer', ()), 'link-test': (('le',), 'client', ('robustness',)),
    'interference': (('le',), 'observer', ('interference',)),
    'rf-packets': (('phy', 'esb', 'dot15d4'), 'transmitter', ('interference',)),
    'connection-probe': (('le',), 'client', ('robustness', 'emulation'))}
CONSENTS = {'write': 'write to the device', 'pairing': 'pair with the device', 'emulation': 'show itself as another device',
            'payload': 'save what is transferred, which can hold personal data and keys', 'robustness': 'send wrong data to the device on purpose',
            'personal_data': 'copy contacts, calls or messages from the device',
            'interference': 'produce bounded RF interference in the isolated test setup'}
LIMITS = { # name: (default, most)
    'request_seconds': (15, 60), 'pairing_seconds': (150, 600), 'emulation_seconds': (60, 3600), 'cases': (100, 1000), 'per_second': (5, 20),
    'campaign_seconds': (300, 1800), 'capture_seconds': (600, 7200), 'capture_bytes': (100 << 20, 1 << 30), 'records': (50, 5000),
    'advertisement_seconds': (10, 30), 'monitor_seconds': (300, 3600), 'interference_seconds': (3, 10),
    'rf_seconds': (3, 30)}
STATES = ('unpaired', 'paired', 'denied', 'authorized', 'reconnected', 'bond_removed') # in the order they are tested
PROFILES = ('spp', 'opp', 'pbap', 'map', 'hid', 'hfp', 'a2dp', 'pan')
METHODS = (*NEEDS, 'reconnect')
MUTATIONS = ('length', 'value', 'offset', 'order', 'disconnect')
CHANNELS = {'gatt': 'le', 'att': 'le', 'rfcomm': 'classic', 'sdp': 'classic', 'l2cap': 'classic'}
CAPABILITIES = ('NoInputNoOutput', 'DisplayOnly', 'DisplayYesNo', 'KeyboardOnly', 'KeyboardDisplay')
WRITES = ('write', 'write_command', 'write_long')


def pairs(items):
    out = {}
    for key, value in items:
        if key in out:
            raise Invalid('The field %.40r is there twice.' % key)
        out[key] = value
    return out


def fields(value, what, needed, more=()):
    if not isinstance(value, dict):
        raise Invalid('%s has to be an object.' % what)
    for key in value:
        if key not in needed and key not in more:
            raise Invalid('%s has the unknown field %.40r.' % (what, key))
    for key in needed:
        if key not in value:
            raise Invalid('%s has no %s.' % (what, key))
    return value


def choice(value, allowed, what):
    if not isinstance(value, str) or value not in allowed:
        raise Invalid('%s has to be one of: %s.' % (what, ', '.join(allowed)))
    return value


def number(value, least, most, what):
    if isinstance(value, bool) or not isinstance(value, int) or not least <= value <= most:
        raise Invalid('%s has to be a whole number from %d to %d.' % (what, least, most))
    return value


def text(value, most, what):
    if not isinstance(value, str) or not 0 < len(value) <= most or not value.isprintable():
        raise Invalid('%s has to be a text of up to %d characters.' % (what, most))
    return value


def octets(value, most, what):
    if not isinstance(value, str) or not re.fullmatch('([0-9A-Fa-f]{2})*', value) or len(value) > 2 * most:
        raise Invalid('%s has to be up to %d bytes in hex.' % (what, most))
    return value.lower()


def several(value, most, what):
    if not isinstance(value, list) or len(value) > most:
        raise Invalid('%s has to be a list of up to %d.' % (what, most))
    return value


def address(value, what='The address'):
    if not isinstance(value, str) or not re.fullmatch('([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}', value) or value.upper() in ('00:00:00:00:00:00', 'FF:FF:FF:FF:FF:FF'):
        raise Invalid('%s has to look like 12:34:56:78:9A:BC.' % what)
    return value.upper()


def selector(value, what):
    fields(value, what, ('service', 'characteristic'), ('service_instance', 'characteristic_instance'))
    out = {'service': full(value['service']), 'characteristic': full(value['characteristic'])}
    for key in ('service_instance', 'characteristic_instance'):
        if key in value:
            out[key] = number(value[key], 1, 1000, key)
    return out


def operation(value, transport, scenario, i):
    what = 'Operation %d' % i
    if transport == 'classic':
        fields(value, what, ('profile',), ('marker',))
        return {'profile': choice(value['profile'], PROFILES, 'The profile'), 'marker': text(value.get('marker', 'DKIT-TEST-MARKER'), 64, 'The marker')}
    fields(value, what, ('method',), ('at', 'value', 'offset', 'seconds', 'repeat', 'expected', 'verify', 'ignore_properties'))
    out = {'method': choice(value['method'], METHODS, 'The method')}
    if out['method'] == 'reconnect':
        if len(value) > 1:
            raise Invalid('%s: reconnect has no other fields.' % what)
        return out
    out['at'] = selector(value.get('at'), what)
    if (out['method'] in WRITES) != ('value' in value):
        raise Invalid('%s: a value belongs to a write, and only there.' % what)
    if 'value' in value:
        out['value'] = octets(value['value'], MOST, 'The value')
    if 'offset' in value:
        if out['method'] != 'read':
            raise Invalid('%s: an offset belongs to read.' % what)
        out['offset'] = number(value['offset'], 0, MOST, 'offset')
    if 'seconds' in value:
        if out['method'] != 'subscribe':
            raise Invalid('%s: seconds belong to subscribe.' % what)
        out['seconds'] = number(value['seconds'], 1, 600, 'seconds')
    if 'repeat' in value:
        out['repeat'] = number(value['repeat'], 1, 100, 'repeat')
    if 'ignore_properties' in value:
        if value['ignore_properties'] is not True:
            raise Invalid('ignore_properties can only be true.')
        out['ignore_properties'] = True
    if 'verify' in value: # an independent look at the state of the fixture
        v = fields(value['verify'], 'verify', ('at', 'value'), ('wait_ms',))
        out['verify'] = {'at': selector(v['at'], 'verify'), 'value': octets(v['value'], MOST, 'verify.value'), 'wait_ms': number(v.get('wait_ms', 0), 0, 10000, 'wait_ms')}
    if 'expected' in value:
        out['expected'] = choice(value['expected'], ('accepted', 'rejected'), 'expected')
    return out


def rule(value, transport, i):
    what = 'Rule %d' % i
    common = ('state', 'expected')
    if transport == 'classic':
        fields(value, what, ('profile', *common))
        out = {'profile': choice(value['profile'], PROFILES, 'The profile'), 'access': 'use'}
    else:
        fields(value, what, ('at', 'access', *common), ('value', 'verify'))
        out = {'at': selector(value['at'], what), 'access': choice(value['access'], ('read', 'write', 'write_command', 'subscribe'), 'access')}
        if (out['access'] in WRITES) != ('value' in value):
            raise Invalid('%s: a value belongs to a write, and only there.' % what)
        if 'value' in value:
            out['value'] = octets(value['value'], MOST, 'The value')
        if 'verify' in value:
            out['verify'] = operation({'method': 'read', 'at': value['at'], 'verify': value['verify']}, 'le', '', i)['verify']
    out['state'] = choice(value['state'], STATES, 'state')
    out['expected'] = choice(value['expected'], ('allow', 'deny'), 'expected')
    return out


def campaign(value, transport):
    fields(value, 'campaign', ('channel', 'seed', 'mutations', 'base'), ('at', 'probe', 'port', 'count'))
    out = {'channel': choice(value['channel'], CHANNELS, 'channel'), 'seed': number(value['seed'], 0, (1 << 63) - 1, 'seed')}
    if CHANNELS[out['channel']] != transport:
        raise Invalid('The channel %s does not belong to %s.' % (out['channel'], transport))
    out['mutations'] = [choice(m, MUTATIONS, 'mutations') for m in several(value['mutations'], len(MUTATIONS), 'mutations')]
    if not out['mutations'] or len(set(out['mutations'])) != len(out['mutations']):
        raise Invalid('mutations needs at least one, each once.')
    if 'offset' in out['mutations'] and out['channel'] != 'gatt':
        raise Invalid('The mutation offset is only for gatt.')
    bases = several(value['base'], 20, 'base')
    out['base'] = [octets(b, MOST, 'base') for b in bases]
    if not bases or 'order' in out['mutations'] and len(bases) < 2:
        raise Invalid('base needs at least one message, two for the mutation order.')
    if out['channel'] == 'gatt':
        out['at'] = selector(value.get('at'), 'campaign.at')
    elif 'at' in value:
        raise Invalid('at is only for gatt.')
    if (out['channel'] in ('rfcomm', 'l2cap')) != ('port' in value):
        raise Invalid('port is needed for rfcomm and l2cap, and only there.')
    if 'port' in value:
        out['port'] = number(value['port'], 1, 30 if out['channel'] == 'rfcomm' else 0xffff, 'port')
        if out['channel'] == 'l2cap' and (not out['port'] & 1 or out['port'] & 0x100 or out['port'] < 0x1001):
            raise Invalid('An L2CAP port for tests is odd, from 0x1001, and its second byte is even.')
    if out['channel'] == 'att' and any(b[:2] not in ALLOWED_ATT for b in out['base']):
        raise Invalid('att takes requests of the client without signatures: the first byte is one of %s.' % ', '.join(sorted(ALLOWED_ATT)))
    if transport == 'le':
        p = fields(value.get('probe'), 'probe', ('at',), ('value',))
        out['probe'] = {'at': selector(p['at'], 'probe'), **({'value': octets(p['value'], MOST, 'probe.value')} if 'value' in p else {})}
    elif 'probe' in value:
        raise Invalid('The state of a classic device is always probed with its own service, there is no probe.')
    if 'count' in value:
        out['count'] = number(value['count'], 1, LIMITS['cases'][1], 'count')
    return out


ALLOWED_ATT = {'02', '04', '06', '08', '0a', '0c', '0e', '10', '12', '16', '18', '52'} # nothing with a signature


def identity(value):
    fields(value, 'identity', ('name',), ('class',))
    out = {'name': text(value['name'], 60, 'The name')}
    if 'class' in value:
        out['class'] = number(value['class'], 0, 0xffffff, 'class')
    return out


NEEDED = ('format', 'schema_version', 'scenario', 'transport', 'backend', 'role', 'adapter', 'peers', 'policy', 'operations', 'limits', 'consent', 'recovery')
OPTIONAL = ('fixture', 'campaign', 'identity', 'pairing', 'profiles', 'capture', 'advertisement', 'monitor', 'link_test', 'interference',
            'rf_packets', 'connection_probe')


def checked(value):
    """The plan with all defaults, or Invalid"""
    fields(value, 'The plan', NEEDED, OPTIONAL)
    if value['format'] != FORMAT or value['schema_version'] != VERSION or isinstance(value['schema_version'], bool):
        raise Invalid('This is no plan of version %d.' % VERSION)
    out = {'format': FORMAT, 'schema_version': VERSION, 'scenario': choice(value['scenario'], SCENARIOS, 'scenario')}
    name = out['scenario']
    transports, role, consents = SCENARIOS[name]
    transport = out['transport'] = choice(value['transport'], transports, 'transport')
    backends = ('whad',) if name in ('link-test', 'interference', 'rf-packets', 'connection-probe') else (*BACKENDS, 'both') if name == 'advertise' else BACKENDS if transport == 'le' and name != 'pairing' else BACKENDS[:1]
    out['backend'] = choice(value['backend'], backends, 'backend')
    out['role'] = choice(value['role'], (role,), 'role')
    if value['adapter'] is not None and not (isinstance(value['adapter'], str) and re.fullmatch('hci[0-9]{1,3}|uart[0-9]{1,3}|([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}', value['adapter'])):
        raise Invalid('adapter is a name like hci0, an address, or null.')
    out['adapter'] = value['adapter']
    out['peers'] = []
    for peer in several(value['peers'], 20, 'peers'):
        fields(peer, 'A peer', ('address', 'address_type'))
        kind = choice(peer['address_type'], ('public', 'random') if transport == 'le' else ('public',), 'address_type')
        out['peers'].append({'address': address(peer['address']), 'address_type': kind})
    if len({p['address'] for p in out['peers']}) != len(out['peers']):
        raise Invalid('A peer is there twice.')
    targetless = name in ('advertise', 'monitor', 'interference', 'rf-packets')
    if targetless and out['peers']:
        raise Invalid('This scenario observes or broadcasts; peers must be empty.')
    if name == 'capture' and len(out['peers']) > 1 or not targetless and name not in ('capture', 'emulate') and len(out['peers']) != 1 or name == 'emulate' and not out['peers']:
        raise Invalid('This scenario needs %s.' % ('at least one peer' if name == 'emulate' else 'exactly one peer, the device under test' if name != 'capture' else 'no more than one peer'))
    out['policy'] = [rule(r, transport, i) for i, r in enumerate(several(value['policy'], 200, 'policy'), 1)]
    out['operations'] = [operation(o, transport, name, i) for i, o in enumerate(several(value['operations'], 200, 'operations'), 1)]
    for key, scenarios in (('policy', ('access', 'permissions')), ('operations', ('transact',))):
        if bool(out[key]) != (name in scenarios):
            raise Invalid('%s belongs to %s, and is needed there.' % (key, ' and '.join(scenarios)))
    fields(value['limits'], 'limits', (), LIMITS)
    out['limits'] = {k: number(value['limits'].get(k, default), 1, most, k) for k, (default, most) in LIMITS.items()}
    out['consent'] = sorted({choice(c, CONSENTS, 'consent') for c in several(value['consent'], len(CONSENTS), 'consent')})
    r = fields(value['recovery'], 'recovery', ('fixture_reset',))
    out['recovery'] = {'fixture_reset': text(r['fixture_reset'], 300, 'fixture_reset')}
    if name == 'advertise':
        from lib.bluetooth import advertising
        out['advertisement'] = advertising.checked(value.get('advertisement'))
        advertising.validate_backend(out['advertisement'], out['backend'])
    elif 'advertisement' in value:
        raise Invalid('advertisement belongs only to the advertise scenario.')
    if name == 'monitor':
        from lib.bluetooth import advertisement_watch
        out['monitor'] = advertisement_watch.checked(value.get('monitor', {}))
    if name == 'link-test':
        from lib.bluetooth import link_tests
        out['link_test'] = link_tests.checked(value.get('link_test', {}))
    if name == 'interference':
        from lib.bluetooth import interference
        out['interference'] = interference.checked(value.get('interference', {}))
    if name == 'rf-packets':
        from lib.bluetooth import rf_packets
        out['rf_packets'] = rf_packets.checked(value.get('rf_packets'), transport)
    if name == 'connection-probe':
        from lib.bluetooth import connection_probe
        out['connection_probe'] = connection_probe.checked(value.get('connection_probe'))
    for key, scenario in (('monitor', 'monitor'), ('link_test', 'link-test'), ('interference', 'interference'),
                          ('rf_packets', 'rf-packets'), ('connection_probe', 'connection-probe')):
        if key in value and name != scenario:
            raise Invalid('%s belongs only to %s.' % (key, scenario))
    for key, scenarios, check in (('campaign', ('robustness',), lambda v: campaign(v, transport)), ('identity', ('pose',), identity)):
        if (key in value) != (name in scenarios) and not (key == 'identity' and name == 'emulate' and transport == 'classic'):
            raise Invalid('%s belongs to %s, and is needed there.' % (key, ' and '.join(scenarios)))
        if key in value:
            out[key] = check(value[key])
    if name == 'emulate':
        if transport == 'le':
            from lib.bluetooth import peripheral # it needs this file, too
            out['fixture'] = peripheral.checked(value.get('fixture'), out['backend'])
        else:
            out['profiles'] = [choice(p, PROFILES, 'profiles') for p in several(value.get('profiles'), len(PROFILES), 'profiles')]
            if not out['profiles'] or len(set(out['profiles'])) != len(out['profiles']):
                raise Invalid('profiles needs at least one, each once.')
    if name == 'collect':
        out['profiles'] = [choice(p, ('pbap', 'map'), 'profiles') for p in several(value.get('profiles', ['pbap', 'map']), 2, 'profiles')]
    for key, scenarios in (('fixture', name == 'emulate' and transport == 'le'), ('profiles', name == 'collect' or name == 'emulate' and transport == 'classic')):
        if key in value and not scenarios:
            raise Invalid('%s does not belong to this scenario.' % key)
    p = fields(value.get('pairing', {}), 'pairing', (), ('capability', 'keep_bond'))
    if p and name not in ('pairing', 'access', 'permissions'):
        raise Invalid('pairing does not belong to this scenario.')
    if not isinstance(p.get('keep_bond', False), bool):
        raise Invalid('keep_bond is true or false.')
    out['pairing'] = {'capability': choice(p.get('capability', 'DisplayYesNo'), CAPABILITIES, 'capability'), 'keep_bond': p.get('keep_bond', False)}
    if value.get('capture', False) not in (True, False) or value.get('capture') and (out['backend'] not in ('bluez', 'both') or name == 'capture'):
        raise Invalid('capture is true or false, and records what the adapter does during another scenario.')
    out['capture'] = bool(value.get('capture', False))
    missing = sorted(needed(out) - set(out['consent']))
    out['missing_consent'] = missing
    return out


def needed(plan):
    """What the user has to agree to for this plan"""
    out = set(SCENARIOS[plan['scenario']][2])
    if plan['scenario'] == 'advertise':
        from lib.bluetooth import advertisement_profiles
        out.update(advertisement_profiles.required_consents(plan['advertisement']))
    if any(o.get('method') in WRITES for o in plan['operations']) or any(r['access'] in WRITES for r in plan['policy']):
        out.add('write')
    if any(r['state'] != 'unpaired' for r in plan['policy']):
        out.add('pairing')
    if plan['transport'] == 'classic' and {'opp', 'spp', 'hfp', 'a2dp'} & {x['profile'] for x in plan['operations'] + plan['policy']}:
        out.add('write') # these send something to the device
    if plan['transport'] == 'classic' and (plan['policy'] or plan['operations']):
        out.add('pairing') # the kernel authenticates the link for a profile, and that can pair
    if any('paired' in (c['read'], c['write']) for s in plan.get('fixture', {}).get('services', ()) for c in s['characteristics']):
        out.add('pairing')
    if plan['capture']:
        out.add('payload')
    return out


def load(path):
    try:
        if not os.path.isfile(path):
            raise Invalid('There is no plan %s.' % path)
        with open(path, 'rb') as f:
            data = f.read(BIGGEST + 1)
    except OSError as e:
        raise Invalid('The plan cannot be read: %s' % e.strerror) from e
    if len(data) > BIGGEST:
        raise Invalid('The plan is too big.')
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=pairs, parse_constant=lambda _: 1 / 0)
    except (ValueError, RecursionError, ZeroDivisionError):
        raise Invalid('The plan is no valid JSON.') from None


def draft(scenario, transport, backend, peers=(), **more):
    """A plan of the menu or of the options, still to be checked"""
    return {'format': FORMAT, 'schema_version': VERSION, 'scenario': scenario, 'transport': transport, 'backend': backend, 'role': SCENARIOS[scenario][1],
            'adapter': None, 'peers': [{'address': a, 'address_type': t} for a, t in peers], 'policy': [], 'operations': [], 'limits': {}, 'consent': [],
            'recovery': {'fixture_reset': 'none needed'}, **more}


class Expired(Problem):
    def __init__(self):
        super().__init__('The time for this run is over.', 'time_limit')


class Pace:
    """Not more than some operations in a second, and an end"""
    def __init__(self, per_second, seconds=None, clock=time.monotonic, sleep=time.sleep):
        self.gap, self.clock, self.sleep, self.last = 1 / per_second, clock, sleep, None
        self.end = None if seconds is None else clock() + seconds

    def next(self):
        if self.last is not None:
            left = self.last + self.gap - self.clock()
            if left > 0:
                self.sleep(left)
        if self.end is not None and self.clock() >= self.end:
            raise Expired
        self.last = self.clock()
