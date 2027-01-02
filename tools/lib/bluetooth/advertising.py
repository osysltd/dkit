"""Bounded nonconnectable advertisement fixtures and repeatable playlists."""
import hashlib
import math
import random
import time

from lib.bluetooth import advertisement_backend, advertisement_profiles, operations
from lib.bluetooth.problems import Unavailable

MANAGER, PATH = advertisement_backend.MANAGER, advertisement_backend.PATH
PROFILES, XML = advertisement_profiles.PROFILES, advertisement_backend.XML
properties = advertisement_profiles.properties


def checked(value):
    selectors = ('name', 'model', 'color', 'state', 'action', 'status', 'flags', 'command', 'envelope', 'variant')
    operations.fields(value, 'advertisement', (), ('profile', 'profiles', 'order', 'seed', 'step_seconds', 'rotate_address') + selectors)
    rotate = value.get('rotate_address', False)
    if not isinstance(rotate, bool):
        raise operations.Invalid('rotate_address has to be true or false.')
    if 'profiles' not in value:
        operations.fields(value, 'advertisement', ('profile',), selectors + ('rotate_address',))
        out = advertisement_profiles.checked({key: entry for key, entry in value.items() if key != 'rotate_address'})
        if 'rotate_address' in value:
            out['rotate_address'] = rotate
        return out
    operations.fields(value, 'advertisement playlist', ('profiles',), ('order', 'seed', 'step_seconds', 'rotate_address'))
    profiles = operations.several(value['profiles'], 12, 'advertisement profiles')
    if not profiles:
        raise operations.Invalid('An advertisement playlist needs at least one profile.')
    return {'profiles': [advertisement_profiles.checked(profile) for profile in profiles],
            'order': operations.choice(value.get('order', 'sequential'), ('sequential', 'random'), 'advertisement order'),
            'seed': operations.number(value.get('seed', 0), 0, (1 << 63) - 1, 'advertisement seed'),
            'step_seconds': operations.number(value.get('step_seconds', 3), 1, 30, 'advertisement step_seconds'),
            'rotate_address': rotate}


def validate_backend(value, backend):
    if value.get('rotate_address') and backend != 'whad':
        raise operations.Invalid('Advertising address rotation is available only through the WHAD raw backend.')


def schedule(value, seconds):
    """Finite slots whose sum never exceeds the checked total time limit."""
    if 'profiles' not in value:
        fixture = {key: entry for key, entry in value.items() if key != 'rotate_address'}
        remaining = seconds
        while remaining > 0:
            duration = min(1, remaining) if value.get('rotate_address') else remaining
            yield fixture, duration
            remaining -= duration
        return
    rng, remaining, ordinal = random.Random(value['seed']), seconds, 0
    while remaining > 0:
        index = rng.randrange(len(value['profiles'])) if value['order'] == 'random' else ordinal % len(value['profiles'])
        duration = min(value['step_seconds'], remaining)
        yield value['profiles'][index], duration
        remaining -= duration
        ordinal += 1


def _address(run, step):
    value = bytearray(hashlib.sha256(('%s:%d' % (run, step)).encode('ascii')).digest()[:6])
    value[0] |= 0xC0
    return ':'.join('%02X' % byte for byte in value)


def backends(context):
    selected, bluez, whad = context.plan['backend'], None, None
    if selected in ('whad', 'both'):
        whad = advertisement_backend.Whad(context)
    # Stop autonomous BlueZ advertising before awaiting dongle cleanup.
    if selected in ('bluez', 'both'):
        bluez = advertisement_backend.Bluez(context)
    return [unit for unit in (bluez, whad) if unit is not None]


def serve(context):
    run, value = context.run, context.plan['advertisement']
    validate_backend(value, context.plan['backend'])
    units = backends(context)
    bluez = next((unit for unit in units if unit.name == 'bluez'), None)
    whad = next((unit for unit in units if unit.name == 'whad'), None)
    seconds = context.plan['limits']['advertisement_seconds']
    run.limit('receiver_observation_required')
    if whad:
        run.limit('raw_advertising_host_timed')
        run.limit('raw_advertising_no_scan_response')
    run.save()
    started = time.monotonic()
    deadline = started + seconds
    base_marker = int(run.value['run'][:8], 16)
    for ordinal, (fixture, slot_seconds) in enumerate(schedule(value, seconds), 1):
        left = deadline - time.monotonic()
        if left <= 0:
            break
        duration = min(slot_seconds, left)
        # Startup consumes this slot instead of extending its advertising time.
        end = min(deadline, time.monotonic() + duration)
        marker = '%08x' % ((base_marker + ordinal - 1) & 0xFFFFFFFF)
        address = _address(run.value['run'], ordinal if value.get('rotate_address') else 0)
        for unit in units:
            if end <= time.monotonic():
                raise Unavailable('The shared advertising deadline expired during startup.', 'advertisement_deadline')
            unit.start(fixture, end - time.monotonic(), marker, address=address, slot_seconds=slot_seconds)
            if end <= time.monotonic():
                run.value['events'].append({'event': 'advertisement', 'result': 'startup_deadline',
                                            'backend': unit.name, 'step': ordinal})
                run.limit('advertisement_startup_deadline')
                raise Unavailable('The shared advertising deadline expired during startup.', 'advertisement_deadline')
            if unit.name == 'bluez':
                run.value['events'].append({'event': 'advertisement', 'result': 'registered', 'backend': unit.name,
                                            'profile': fixture['profile'], 'seconds': round(duration, 3),
                                            'label': fixture['name'] + '-' + marker, 'marker': marker, 'step': ordinal})
        run.say('Broadcasting %s for up to %.1f s. No pairing or GATT service is offered.' % (fixture['name'] + '-' + marker, end - time.monotonic()))
        run.save()
        if whad:
            note = {'event': 'advertisement', 'result': 'queued', 'backend': 'whad',
                    'profile': fixture['profile'], 'marker': marker, 'step': ordinal,
                    'submissions': 0, 'address_rotation': bool(value.get('rotate_address'))}
            run.value['events'].append(note)
            run.save()
            try:
                for _ in range(math.ceil(duration / 0.2)):
                    remaining = end - time.monotonic()
                    if remaining <= 0:
                        break
                    whad.pulse(end)
                    wait = min(0.2, max(0, end - time.monotonic()))
                    if bluez:
                        bluez.wait(wait, expected_end=end)
                    elif wait:
                        time.sleep(wait)
            finally:
                note['submissions'] = whad.submitted
                note['result'] = 'submitted' if whad.submitted else 'queued'
        elif bluez:
            bluez.wait(max(0, end - time.monotonic()), expected_end=end)
        for unit in units:
            unit.stop_step()
        run.value['events'].append({'event': 'advertisement', 'result': 'ended', 'step': ordinal,
                                    'elapsed_seconds': round(time.monotonic() - started, 3)})
        run.save()
