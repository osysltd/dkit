"""Manage immutable local NFC profiles; execute only the maintained Type 4 engine."""
import json
import os
import pathlib
import re
from types import SimpleNamespace
from lib import store
from lib.cards import capture, ndef, profile, type4

SELECTOR = re.compile(r'([0-9a-f]{32})(?:@([1-9][0-9]{0,5}|1000000))?')
READ_COMMANDS = ['select', 'read_binary']


def folder(root):
    value = os.path.join(root, 'profiles')
    capture.private_directory(value)
    return value


def inventory(root):
    directory = pathlib.Path(folder(root))
    files = sorted(directory.glob('*.json'))
    if len(files) > 1024:
        raise ValueError('too many profiles; choose an explicit file for review')
    for path in files:
        value = profile.load(path)
        if path.name != '%s-r%d.json' % (value['id'], value['revision']):
            raise ValueError('profile filename does not match its identity')
        yield path, value


def load(root, selector):
    match = SELECTOR.fullmatch(selector)
    if not match:
        raise ValueError('profile selector must be ID or ID@REVISION')
    identity, revision = match.groups()
    best = None
    for path, value in inventory(root):
        if value['id'] == identity and (revision is None or value['revision'] == int(revision)):
            if best is None or value['revision'] > best['revision']:
                best = value
    if best is None:
        raise ValueError('profile was not found')
    return best


def summary(value):
    return {'id': value['id'], 'revision': value['revision'], 'application': value['application']['kind'],
            'synthetic': value['synthetic'], 'subset': value['subset'], 'commands': value['commands'],
            'requires': value['requires'], 'missing': value['missing'], 'limitations': value['limitations']}


def content(value):
    profile.check(value)
    if value['application']['kind'] != 'type4' or value['credentials']:
        raise ValueError('only a public Type 4/NDEF profile can use this engine')
    writable = value['application']['parameters'].get('writable', False)
    if type(writable) is not bool or set(value['application']['parameters']) - {'writable'}:
        raise ValueError('invalid Type 4 write permission')
    expected = READ_COMMANDS + (['update_binary'] if writable else [])
    if value['commands'] != expected or value['missing']:
        raise ValueError('the profile declares an unsupported Type 4 command set or incomplete content')
    required = {'short_apdu', 'card_emulation', 'type4_writable' if writable else 'type4_readonly'}
    if set(value['requires']) != required:
        raise ValueError('Type 4 profile requirements do not match the engine')
    if len(value['objects']) != 1 or value['objects'][0]['id'] != 'ndef':
        raise ValueError('Type 4 needs exactly one ndef object')
    obj = value['objects'][0]
    raw = bytearray()
    for part in obj['ranges']:
        if part['offset'] != len(raw) or part['data'] is None:
            raise ValueError('NDEF ranges must be contiguous and known')
        raw.extend(bytes.fromhex(part['data']))
    return type4.validate(raw), writable


def activation(root, selector, capabilities, duration=120, allow_write=False):
    if type(duration) is not int or not 1 <= duration <= 1800:
        raise ValueError('duration must be 1..1800 seconds')
    value = load(root, selector)
    message, writable = content(value)
    result = profile.compatibility(value, capabilities)
    if not result['compatible']:
        raise ValueError('profile requirements are not supported or known')
    if writable and not allow_write:
        raise ValueError('writable profile needs --allow-write for this run')
    path = os.path.join(folder(root), '%s-r%d.json' % (value['id'], value['revision']))
    return SimpleNamespace(message=message, writable=writable, duration=duration, intent=value,
                           intent_path=path, compatibility=result)


def create(root, arguments):
    if arguments[:1] == ['--capture']:
        if len(arguments) != 2:
            raise ValueError('use profiles create --capture FILE')
        observed = capture.load(arguments[1])
        if observed['application']['kind'] != 'type4':
            raise ValueError('only a Type 4 capture can create this profile')
        value = profile.from_capture(observed, ['ndef'], commands=READ_COMMANDS,
                                     requires=['short_apdu', 'card_emulation', 'type4_readonly'])
        value['application']['parameters']['writable'] = False
        content(value)
    else:
        options = type4.options(arguments)
        value = profile.synthetic('type4', [capture.item('ndef', data=options.message, origin='generated', scope='ndef_file')],
                                  commands=READ_COMMANDS + (['update_binary'] if options.writable else []),
                                  requires=['short_apdu', 'card_emulation', 'type4_writable' if options.writable else 'type4_readonly'])
        value['application']['parameters'] = {'writable': options.writable}
    return profile.save(folder(root), value), value


def manage(arguments, root, say=print):
    """File-only command dispatcher. Never opens a device or activates a profile."""
    if not arguments:
        raise ValueError('use profiles list, show, create, import or export')
    action, rest = arguments[0], arguments[1:]
    if action == 'list' and not rest:
        say(json.dumps([summary(value) for _, value in inventory(root)], sort_keys=True))
    elif action == 'show' and len(rest) == 1:
        value = load(root, rest[0])
        say(json.dumps(summary(value), sort_keys=True))
        if value['application']['kind'] == 'type4':
            data, _ = content(value)
            records, problem = ndef.records(data)
            for record in records:
                for line in ndef.describe(record):
                    say(ndef.clean(line))
    elif action == 'create':
        path, value = create(root, rest)
        say(json.dumps({**summary(value), 'path': path}, sort_keys=True))
    elif action == 'import' and len(rest) == 1:
        value = profile.load(rest[0])
        path = profile.save(folder(root), value)
        say(json.dumps({**summary(value), 'path': path}, sort_keys=True))
    elif action == 'export' and len(rest) == 2:
        value = load(root, rest[0])
        path = store.save(rest[1], profile.encoded(value) + b'\n', rename=False)
        say(json.dumps({'id': value['id'], 'revision': value['revision'], 'path': path}, sort_keys=True))
    else:
        raise ValueError('use profiles list | show ID[@REV] | create OPTIONS | import FILE | export ID[@REV] FILE')
    return 0
