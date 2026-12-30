"""Strict emulator intent, source compatibility and explicit limited subsets."""
import copy
import hashlib
import json
import os
import secrets
from lib import store
from lib.cards import capture, capabilities as card_capabilities

FORMAT, VERSION = 'dkit-nfc-profile', 1


def encoded(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def names(values):
    capture.need(isinstance(values, list) and len(values) <= capture.MAX_OBJECTS and all(capture.code(v) for v in values))
    capture.need(len(set(values)) == len(values))


def check(value):
    capture.fields(value, 'format schema_version id revision synthetic application commands requires sources state missing credentials objects subset limitations')
    capture.need(value['format'] == FORMAT and type(value['schema_version']) is int and value['schema_version'] == VERSION)
    capture.need(isinstance(value['id'], str) and capture.HEX_ID.fullmatch(value['id']) is not None)
    capture.need(type(value['revision']) is int and 1 <= value['revision'] <= 1000000 and type(value['synthetic']) is bool)
    capture.fields(value['application'], 'kind version parameters')
    capture.need(capture.code(value['application']['kind']))
    capture.need(value['application']['version'] is None or isinstance(value['application']['version'], str) and 0 < len(value['application']['version']) <= 128)
    capture.need(isinstance(value['application']['parameters'], dict))
    capture.scalar_tree(value['application']['parameters'])
    for key in ('commands', 'requires', 'missing', 'limitations'):
        names(value[key])
    capture.need(bool(value['commands']) and 'only_declared_commands' in value['limitations'])
    capture.need(isinstance(value['credentials'], list) and len(value['credentials']) <= 64)
    capture.need(all(isinstance(v, str) and capture.HEX_ID.fullmatch(v) is not None for v in value['credentials']))
    capture.need(len(set(value['credentials'])) == len(value['credentials']))
    capture.fields(value['state'], 'mode reset_on_deactivation')
    capture.need(value['state']['mode'] in ('stateless', 'volatile') and value['state']['reset_on_deactivation'] is True)
    capture.need(value['subset'] in ('complete', 'limited'))
    capture.need(not value['missing'] or value['subset'] == 'limited')
    capture.need(value['subset'] != 'limited' or 'unimplemented_operations_refused' in value['limitations'])
    capture.need(isinstance(value['sources'], list) and len(value['sources']) <= 64)
    source_objects = set()
    for source in value['sources']:
        capture.fields(source, 'capture_id sha256 objects')
        capture.need(isinstance(source['capture_id'], str) and capture.HEX_ID.fullmatch(source['capture_id']) is not None)
        capture.need(isinstance(source['sha256'], str) and capture.HASH.fullmatch(source['sha256']) is not None)
        names(source['objects'])
        source_objects.update(source['objects'])
    capture.need(isinstance(value['objects'], list) and 0 < len(value['objects']) <= capture.MAX_OBJECTS)
    identifiers = []
    for obj in value['objects']:
        capture.check_item(obj)
        identifiers.append(obj['id'])
        capture.need(obj['coverage'] == 'complete')
        capture.need(obj['origin'] == ('generated' if value['synthetic'] else 'read'))
        capture.need(all(part['origin'] == obj['origin'] and part['data'] is not None for part in obj['ranges']))
    capture.need(len(identifiers) == len(set(identifiers)))
    capture.need(not value['sources'] if value['synthetic'] else bool(value['sources']) and set(identifiers) <= source_objects)
    return value


def base(application, objects, commands, requires, synthetic):
    return {'format': FORMAT, 'schema_version': VERSION, 'id': secrets.token_hex(16), 'revision': 1,
            'synthetic': synthetic, 'application': copy.deepcopy(application), 'commands': list(commands),
            'requires': list(requires), 'sources': [], 'state': {'mode': 'volatile', 'reset_on_deactivation': True},
            'missing': [], 'credentials': [], 'objects': copy.deepcopy(objects), 'subset': 'complete',
            'limitations': ['only_declared_commands']}


def from_capture(value, object_ids, *, commands, requires, limited=False):
    capture.check(value)
    names(object_ids)
    known = {obj['id']: obj for obj in value['objects']}
    usable, missing = [], []
    for identifier in object_ids:
        obj = known.get(identifier)
        if (obj is None or identifier not in value['read'] or obj['coverage'] != 'complete' or obj['origin'] != 'read'
                or any(part['origin'] != 'read' for part in obj['ranges'])):
            missing.append(identifier)
        else:
            usable.append(obj)
    capture.need(not missing or limited, 'capture lacks mandatory observed profile content')
    capture.need(bool(usable), 'capture has no compatible profile content')
    result = base(value['application'], usable, commands, requires, False)
    result['sources'] = [{'capture_id': value['id'], 'sha256': hashlib.sha256(encoded(value)).hexdigest(),
                          'objects': [obj['id'] for obj in usable]}]
    result['missing'] = missing
    if limited:
        result['subset'] = 'limited'
        result['limitations'].append('unimplemented_operations_refused')
    return check(result)


def synthetic(kind, objects, *, commands, requires):
    return check(base({'kind': kind, 'version': None, 'parameters': {}}, objects, commands, requires, True))


def compatibility(value, capabilities):
    check(value)
    card_capabilities.check(capabilities)
    available = {item['id']: item for item in capabilities['capabilities']}
    unsupported, unknown, unqualified = [], [], []
    for requirement in value['requires']:
        item = available.get(requirement)
        if item is None or item['status'] == 'unknown':
            unknown.append(requirement)
        elif item['status'] == 'unsupported':
            unsupported.append(requirement)
        if item is None or not item['qualified']:
            unqualified.append(requirement)
    return {'compatible': not unsupported and not unknown, 'qualified': not unqualified,
            'unsupported': unsupported, 'unknown': unknown, 'unqualified': unqualified,
            'limitations': list(value['limitations'])}


def save(folder, value):
    check(value)
    capture.private_directory(folder)
    raw = encoded(value)
    capture.need(len(raw) <= capture.MAX_JSON)
    return store.save(os.path.join(folder, '%s-r%d.json' % (value['id'], value['revision'])), raw + b'\n', rename=False)


def load(path):
    return check(capture.read_json(path))
