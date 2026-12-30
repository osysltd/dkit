"""Versioned card observations; immutable files, explicit gaps and local integrity."""
import copy
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import stat
import time
from lib import session, store

FORMAT, VERSION = 'dkit-card-capture', 1
MAX_JSON, MAX_BYTES, MAX_OBJECTS = 8 << 20, 16 << 20, 4096
COVERAGE = ('complete', 'partial', 'unavailable', 'unknown')
ORIGINS = ('read', 'generated', 'reconstructed', 'unknown', 'unread')
CODE = re.compile(r'[a-z0-9][a-z0-9_.-]{0,127}')
HEX_ID = re.compile(r'[0-9a-f]{32}')
HASH = re.compile(r'[0-9a-f]{64}')


class Invalid(ValueError):
    pass


def need(condition, reason='invalid card capture'):
    if not condition:
        raise Invalid(reason)


def code(value):
    return isinstance(value, str) and CODE.fullmatch(value) is not None


def integer(value, maximum=MAX_BYTES):
    return type(value) is int and 0 <= value <= maximum


def fields(value, expected):
    need(isinstance(value, dict) and set(value) == set(expected.split()))


def scalar_tree(value, depth=0, budget=None):
    budget = [32768] if budget is None else budget
    budget[0] -= 1
    need(depth <= 16 and budget[0] >= 0, 'observation is too deeply nested or large')
    if value is None or type(value) in (bool, int):
        need(type(value) is not int or abs(value) < 1 << 63)
    elif type(value) is float:
        need(math.isfinite(value))
    elif isinstance(value, str):
        need(len(value) <= 65536)
    elif isinstance(value, (list, dict)):
        if isinstance(value, dict):
            need(all(isinstance(key, str) and len(key) <= 128 for key in value))
        for item in value.values() if isinstance(value, dict) else value:
            scalar_tree(item, depth + 1, budget)
    else:
        need(False, 'observation is not JSON data')


def item(identifier, *, value=None, data=None, length=None, ranges=None, origin='read',
         coverage='complete', reason=None, kind='data', scope='application', stability='unknown'):
    if data is not None:
        data = bytes(data)
        length = len(data)
        ranges = [{'offset': 0, 'length': length, 'origin': origin, 'data': data.hex(), 'reason': None}] if length else []
    result = {'id': identifier, 'kind': kind, 'scope': scope, 'coverage': coverage, 'reason': reason,
              'origin': origin, 'stability': stability, 'value': value, 'byte_length': length, 'ranges': ranges or []}
    check_item(result)
    return result


def check_item(value):
    fields(value, 'id kind scope coverage reason origin stability value byte_length ranges')
    need(all(code(value[key]) for key in ('id', 'kind', 'scope')))
    need(value['coverage'] in COVERAGE and value['origin'] in ORIGINS)
    need(value['stability'] in ('stable', 'dynamic', 'unknown'))
    need(value['reason'] is None if value['coverage'] == 'complete' else code(value['reason']))
    need(isinstance(value['ranges'], list) and len(value['ranges']) <= MAX_OBJECTS)
    size = value['byte_length']
    if size is None:
        need(not value['ranges'])
        scalar_tree(value['value'])
        need(value['value'] is not None or value['coverage'] != 'complete')
        if value['origin'] in ('unknown', 'unread'):
            need(value['value'] is None and value['coverage'] != 'complete')
    else:
        need(integer(size) and value['value'] is None)
        offset, gaps = 0, False
        for part in value['ranges']:
            fields(part, 'offset length origin data reason')
            need(integer(part['offset']) and part['offset'] == offset and integer(part['length']) and part['length'] > 0)
            offset += part['length']
            need(offset <= size and part['origin'] in ORIGINS)
            if part['origin'] in ('unknown', 'unread'):
                need(part['data'] is None and code(part['reason']))
                gaps = True
            else:
                need(isinstance(part['data'], str) and re.fullmatch('[0-9a-f]*', part['data']) is not None)
                need(len(part['data']) == part['length'] * 2 and part['reason'] is None)
        need(offset == size)
        need(not gaps or value['coverage'] != 'complete')
    return value


def coverage(requested, read, objects, errors):
    if not requested:
        return 'unknown'
    states = {value['id']: value['coverage'] for value in objects}
    if not errors and set(requested) <= set(read) and all(states.get(key) == 'complete' for key in requested):
        return 'complete'
    return 'partial' if read else 'unavailable'


def make(backend, application, requested, objects, *, discovered, read, version=None, technology='unknown', errors=()):
    value = {'format': FORMAT, 'schema_version': VERSION, 'id': secrets.token_hex(16), 'acquired_at': session.utc(),
             'backend': {'id': backend, 'version': version},
             'application': {'kind': application, 'version': None, 'parameters': {}},
             'radio': {'technology': technology, 'observations': {}},
             'requested': list(requested), 'discovered': list(discovered), 'read': list(read),
             'objects': copy.deepcopy(objects), 'errors': list(errors), 'artifacts': []}
    value['coverage'] = coverage(value['requested'], value['read'], value['objects'], value['errors'])
    return check(value)


def check(value):
    fields(value, 'format schema_version id acquired_at backend application radio requested discovered read objects coverage errors artifacts')
    need(value['format'] == FORMAT and type(value['schema_version']) is int and value['schema_version'] == VERSION)
    need(isinstance(value['id'], str) and HEX_ID.fullmatch(value['id']) is not None)
    try:
        need(isinstance(value['acquired_at'], str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value['acquired_at']) is not None)
        time.strptime(value['acquired_at'], '%Y-%m-%dT%H:%M:%SZ')
    except (ValueError, TypeError):
        raise Invalid('invalid acquisition time') from None
    fields(value['backend'], 'id version')
    need(code(value['backend']['id']))
    need(value['backend']['version'] is None or isinstance(value['backend']['version'], str) and 0 < len(value['backend']['version']) <= 256)
    fields(value['application'], 'kind version parameters')
    need(code(value['application']['kind']))
    need(value['application']['version'] is None or isinstance(value['application']['version'], str) and 0 < len(value['application']['version']) <= 128)
    need(isinstance(value['application']['parameters'], dict))
    scalar_tree(value['application']['parameters'])
    fields(value['radio'], 'technology observations')
    need(value['radio']['technology'] in ('unknown', 'iso14443_a', 'iso14443_b', 'iso15693', 'felica'))
    need(isinstance(value['radio']['observations'], dict))
    scalar_tree(value['radio']['observations'])
    for key in ('requested', 'discovered', 'read'):
        need(isinstance(value[key], list) and len(value[key]) <= MAX_OBJECTS and all(code(v) for v in value[key]))
        need(len(value[key]) == len(set(value[key])))
    need(isinstance(value['objects'], list) and len(value['objects']) <= MAX_OBJECTS)
    for obj in value['objects']:
        check_item(obj)
    identifiers = [obj['id'] for obj in value['objects']]
    need(len(identifiers) == len(set(identifiers)))
    need(set(value['read']) <= set(value['discovered']) <= set(identifiers))
    available = {obj['id'] for obj in value['objects'] if obj['coverage'] in ('complete', 'partial') and obj['origin'] not in ('generated', 'reconstructed', 'unread')}
    need(set(value['read']) <= available)
    need(isinstance(value['errors'], list) and len(value['errors']) <= MAX_OBJECTS)
    for error in value['errors']:
        fields(error, 'scope reason')
        need(code(error['scope']) and code(error['reason']))
    need(value['coverage'] == coverage(value['requested'], value['read'], value['objects'], value['errors']))
    need(isinstance(value['artifacts'], list) and len(value['artifacts']) <= MAX_OBJECTS)
    seen, size = set(), 0
    for artifact in value['artifacts']:
        fields(artifact, 'id path role media_type byte_length sha256')
        need(isinstance(artifact['id'], str) and HEX_ID.fullmatch(artifact['id']) is not None and artifact['id'] not in seen)
        need(artifact['path'] == 'artifacts/' + artifact['id'] + '.bin')
        need(code(artifact['role']) and artifact['media_type'] in ('application/octet-stream', 'application/json', 'text/plain'))
        need(integer(artifact['byte_length']) and isinstance(artifact['sha256'], str) and HASH.fullmatch(artifact['sha256']) is not None)
        seen.add(artifact['id'])
        size += artifact['byte_length']
    need(size <= 4 * MAX_BYTES)
    return value


def pairs(values):
    result = {}
    for key, value in values:
        need(key not in result, 'duplicate JSON field')
        result[key] = value
    return result


def reject_links(path):
    absolute = os.path.abspath(path)
    part = os.path.sep
    for name in absolute.split(os.path.sep)[1:]:
        part = os.path.join(part, name)
        try:
            need(not stat.S_ISLNK(os.lstat(part).st_mode), 'linked path is not allowed')
        except FileNotFoundError:
            break
    return absolute


def private_file(path):
    """Reject linked path components before opening a bounded regular local file."""
    absolute = reject_links(path)
    descriptor = os.open(absolute, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    file = os.fdopen(descriptor, 'rb')
    if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
        file.close()
        raise Invalid('input must be a regular file')
    return file


def private_directory(path):
    reject_links(path)
    store.folder(path)
    info = os.lstat(path)
    need(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
         'destination must be an owner-only directory')


def read_json(path):
    with private_file(path) as file:
        raw = file.read(MAX_JSON + 1)
    need(len(raw) <= MAX_JSON, 'JSON input exceeds the limit')
    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: need(False, 'non-finite JSON number'))
    except (ValueError, RecursionError, UnicodeError):
        raise Invalid('invalid JSON input') from None


def load(path):
    value = check(read_json(path))
    for artifact in value['artifacts']:
        target = os.path.join(os.path.dirname(os.path.abspath(path)), artifact['path'])
        with private_file(target) as file:
            data = file.read(artifact['byte_length'] + 1)
        need(len(data) == artifact['byte_length'] and hashlib.sha256(data).hexdigest() == artifact['sha256'], 'artifact integrity check failed')
    return value


def save(folder, record, artifacts=()):
    """Publish a complete new bundle. No updates, network references or decompression."""
    value = copy.deepcopy(check(record))
    need(not value['artifacts'], 'new artifacts must be supplied as bytes')
    private_directory(folder)
    stage = os.path.join(folder, '.capture-' + secrets.token_hex(16))
    os.mkdir(stage, 0o700)
    try:
        for role, data, media_type in artifacts:
            data, identifier = bytes(data), secrets.token_hex(16)
            need(len(data) <= MAX_BYTES)
            relative = 'artifacts/' + identifier + '.bin'
            store.save(os.path.join(stage, relative), data, rename=False)
            value['artifacts'].append({'id': identifier, 'path': relative, 'role': role, 'media_type': media_type,
                                       'byte_length': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
        check(value)
        encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False) + '\n'
        need(len(encoded.encode()) <= MAX_JSON)
        manifest = store.save(os.path.join(stage, 'capture.json'), encoded, rename=False)
        load(manifest)
        destination = os.path.join(folder, value['id'])
        store.move_new(stage, destination)
        store.sync_folder(destination)
        return os.path.join(destination, 'capture.json')
    finally:
        if os.path.isdir(stage):
            shutil.rmtree(stage)


def compare(first, second):
    check(first)
    check(second)
    result = {'comparable': False, 'reason': 'scope_mismatch', 'changed': [], 'coverage_changes': [], 'uncompared': []}
    if first['application'] != second['application'] or set(first['requested']) != set(second['requested']) or first['radio']['technology'] != second['radio']['technology']:
        return result
    result.update(comparable=True, reason='same_scope')
    left, right = ({obj['id']: obj for obj in value['objects']} for value in (first, second))
    for key in sorted(set(left) | set(right)):
        a, b = left.get(key), right.get(key)
        if not a or not b or a['coverage'] != b['coverage']:
            result['coverage_changes'].append(key)
        if (not a or not b or a['stability'] != 'stable' or b['stability'] != 'stable'
                or a['coverage'] != 'complete' or b['coverage'] != 'complete' or a['origin'] != 'read' or b['origin'] != 'read'):
            result['uncompared'].append(key)
        elif any(a[field] != b[field] for field in ('kind', 'scope', 'origin', 'value', 'byte_length', 'ranges')):
            result['changed'].append(key)
    return result
