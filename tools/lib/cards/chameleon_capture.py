"""Map Chameleon observations into the common capture format, without credentials."""
import copy
import json
import os
import re
import secrets
from lib import store
from lib.cards import capture, carddump


def preserve(folder, kind, fields, coverage='partial', session=None, image=None, data=None, kinds=None, pending=True, artifacts=(), backend='chameleon', scope='card', parameters=None, technology='iso14443_a'):
    objects, credentials = [], {}

    def observe(path, value, origin='read'):
        if isinstance(value, dict):
            if not value:
                objects.append(capture.item(path, value={}, origin=origin, stability='unknown'))
            for key, child in value.items():
                name = re.sub('[^a-z0-9_.-]', '_', str(key).lower())
                if key == 'keyvalues':
                    credentials[path + '.keyvalues'] = child
                else:
                    if key == 'apps' and value.get('applications_read') is False and not child:
                        child = None
                    if key == 'files' and value.get('files_read') is False and not child:
                        child = None
                    if key in ('settings', 'keys', 'keytype') and value.get('keys_known') is False:
                        child = None
                    if key == 'value' and value.get('value_read') is False and isinstance(child, dict):
                        child = dict(child, current=None)
                    child_origin = origin
                    if kind == 'desfire' and (key in ('generation', 'atqa') or key.startswith('emulator_')):
                        child_origin = 'generated'
                    elif kind == 'desfire' and key in ('capacity_estimate_bytes', 'capacity_source', 'capacity_confidence', 'generation_source', 'generation_confidence'):
                        child_origin = 'reconstructed'
                    elif kind == 'payment' and key == 'rsa_keys': # calculated from the records
                        child_origin = 'reconstructed'
                    observe(path + '.' + name, child, child_origin)
            if value.get('data_read') is False and 'data' not in value:
                observe(path + '.data', None)
        elif isinstance(value, (tuple, list)):
            if not value:
                objects.append(capture.item(path, value=[], origin=origin, stability='unknown'))
            for number, child in enumerate(value):
                observe(path + '.' + str(number), child, origin)
        elif value is None:
            objects.append(capture.item(path, coverage='unavailable', origin='unread', reason='not_read'))
        else:
            stable = kind == 'desfire' and ('.files.' in path and path.rsplit('.', 1)[-1] not in ('data_read', 'value_read', 'reason')
                                           or path.rsplit('.', 1)[-1] in ('aid', 'settings', 'keys', 'keytype', 'reported_generation', 'generation_code', 'capacity_code'))
            options = {'data': value} if isinstance(value, bytes) else {'value': value}
            objects.append(capture.item(path, origin=origin, stability='stable' if stable else 'unknown', **options))

    observe('metadata', copy.deepcopy(fields))
    if data is not None:
        data = bytes(data)
        kinds = list(kinds) if kinds is not None else ['read'] * len(data)
        capture.need(len(kinds) == len(data), 'origins do not match the observed bytes')
        if kind == 'mifare_classic':
            for first, blocks in carddump.sectors(data):
                trailer = (first + len(blocks) - 1) * 16
                for start in (trailer, trailer + 10):
                    if all(origin in ('read', 'reconstructed') for origin in kinds[start:start + 6]):
                        credentials['memory.' + str(start)] = data[start:start + 6]
                    kinds[start:start + 6] = ['unread'] * 6
        spans = []
        for offset, origin in enumerate(kinds):
            if spans and spans[-1]['origin'] == origin:
                spans[-1]['length'] += 1
            else:
                spans.append({'offset': offset, 'length': 1, 'origin': origin})
        for span in spans:
            known = span['origin'] not in ('unknown', 'unread')
            span['data'] = data[span['offset']:span['offset'] + span['length']].hex() if known else None
            span['reason'] = None if known else 'not_read'
        missing = any(origin in ('unknown', 'unread') for origin in kinds)
        objects.append(capture.item('memory', length=len(data), ranges=spans, origin='unknown' if missing else 'read',
                                    coverage='partial' if missing else 'complete', reason='not_read' if missing else None,
                                    scope='declared_memory', stability='stable'))
    if credentials:
        identifier = secrets.token_hex(16)
        capture.private_directory(os.path.join(folder, 'credentials'))
        private = {'format': 'dkit-private-credentials', 'schema_version': 1, 'id': identifier, 'values': credentials}
        raw = json.dumps(private, sort_keys=True, default=lambda value: {'hex': bytes(value).hex()}) + '\n'
        store.save(os.path.join(folder, 'credentials', identifier + '.json'), raw, rename=False)
        objects.append(capture.item('credential_reference', value=identifier, kind='credential_reference'))
    requested = [obj['id'] for obj in objects if obj['origin'] not in ('generated', 'reconstructed')]
    marker = 'full_card' if scope == 'card' else 'scope_result'
    if coverage != 'complete':
        objects.append(capture.item(marker, coverage='unavailable', origin='unread', reason='scope_not_complete', scope=scope))
        requested.append(marker)
    discovered = [obj['id'] for obj in objects if obj['id'] != marker]
    read = [obj['id'] for obj in objects if obj['coverage'] in ('complete', 'partial') and obj['origin'] not in ('unread', 'generated', 'reconstructed')]
    version = getattr(session, 'hardware', {}).get('firmware_version', (None, None))[0]
    record = capture.make(backend, kind, requested, objects, discovered=discovered, read=read,
                          technology=technology if backend == 'chameleon' else 'unknown', version=version)
    if parameters is not None:
        record['application']['parameters'] = parameters
    stored = [('native_image', bytes(image), 'application/octet-stream')] if image is not None else []
    path = capture.save(os.path.join(folder, 'captures'), record, stored + list(artifacts))
    saved = capture.load(path)
    if session:
        session.keep(path)
        session.observe('capture.coverage', saved['coverage'], scope='capture', source=backend, coverage=saved['coverage'],
                        **({'reason': 'requested_scope_incomplete'} if saved['coverage'] != 'complete' else {}))
        session.observe('storage.phone', True, scope='capture', source=backend)
        if pending:
            session.observe('slot.storage', None, scope='capture', source='chameleon', coverage='unavailable', reason='archive_not_supported')
    image_path = os.path.join(os.path.dirname(path), saved['artifacts'][0]['path']) if saved['artifacts'] else None
    return path, image_path


def native(folder, kind, fields, image, session=None, coverage='complete', data=None, kinds=None, source=None, **more):
    extra = [('application_data', source, 'application/json')] if source is not None else []
    path, image_path = preserve(folder, kind, fields, coverage, session, image, data, kinds, pending=False, artifacts=extra, **more)
    if session and image_path:
        session.keep(image_path)
    return image_path or path
