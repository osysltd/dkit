"""NFC read results expressed as common captures, without protocol changes."""
import json
import os
from lib.cards import capture


def publish(folder, kind, objects, *, requested=None, discovered=None, read=None, artifacts=(), session=None, technology='unknown', errors=(), backend='nfcd', parameters=None):
    requested = [obj['id'] for obj in objects] if requested is None else requested
    discovered = [obj['id'] for obj in objects] if discovered is None else discovered
    read = [obj['id'] for obj in objects if obj['coverage'] in ('complete', 'partial')] if read is None else read
    value = capture.make(backend, kind, requested, objects, discovered=discovered, read=read,
                         technology=technology, errors=errors)
    if parameters is not None:
        value['application']['parameters'] = parameters
    path = capture.save(os.path.join(folder, 'captures'), value, artifacts)
    if session:
        session.keep(path)
        session.observe('capture.coverage', value['coverage'], scope='capture', source=backend, coverage=value['coverage'],
                        **({'reason': 'requested_scope_incomplete'} if value['coverage'] != 'complete' else {}))
        session.observe('storage.phone', True, scope='capture', source=backend)
    return path


def type2(folder, pages, interrupted=False, session=None):
    data = b''.join(pages)
    objects = [capture.item('pages', scope='readable_pages', origin='unread', coverage='unavailable', reason='read_interrupted')] if interrupted and not pages else [capture.item('pages', data=data, scope='readable_pages', stability='stable',
                            coverage='partial' if interrupted else 'complete', reason='read_interrupted' if interrupted else None)]
    role = 'partial_memory' if interrupted else 'native_image'
    return publish(folder, 'type2', objects, artifacts=[(role, data, 'application/octet-stream')],
                   session=session, technology='iso14443_a')


def payment(folder, apps, discovery=None, session=None, *, backend='nfcd', capture_directory=False,
            directory_only=False, scope_failure=None, parameters=None):
    objects, artifacts = [], []
    if capture_directory:
        observed = bool(discovery.get('responses'))
        value = {key: item for key, item in discovery.items() if key != 'responses'}
        value['names'] = [name.hex() for name in discovery.get('names', [])]
        value['response_statuses'] = [item['status'] for item in discovery.get('responses', [])]
        raw = json.dumps(discovery.get('responses', [])).encode()
        capture.need(len(raw) <= capture.MAX_BYTES, 'directory evidence exceeds its size limit')
        artifacts.append(('directory_data', raw, 'application/json'))
        coverage = discovery.get('coverage', 'unavailable') if observed else 'unavailable'
        objects.append(capture.item('directory', value=value if observed else None,
                       coverage=coverage, origin='read' if observed else 'unread',
                       reason=None if coverage == 'complete' else 'directory_incomplete', scope='directory'))
    for app in apps:
        coverage = app.get('coverage', 'partial')
        value = {'aid': app['aid'], 'read_phase': app.get('read_phase'), 'issues': app.get('issues', []),
                 'requested_records': app.get('requested_records', []),
                 'record_bytes': {key: len(raw) // 2 for key, raw in app.get('records', {}).items()}} if capture_directory else app
        objects.append(capture.item('application.' + app['aid'].lower(), value=value,
                                    coverage=coverage, reason='application_partial' if coverage != 'complete' else None))
    requested = [] if directory_only else ['application.' + aid.hex() for aid in discovery['names']] if discovery else [obj['id'] for obj in objects]
    if capture_directory:
        requested.insert(0, 'directory')
    if scope_failure:
        objects.append(capture.item('requested_scope', coverage='unavailable', origin='unread', reason=scope_failure))
        requested.append('requested_scope')
    errors = [{'scope': 'discovery', 'reason': issue['reason']} for issue in discovery.get('issues', [])] if discovery else []
    raw = json.dumps(apps).encode()
    if capture_directory:
        capture.need(len(raw) <= capture.MAX_BYTES, 'application evidence exceeds its size limit')
    artifacts.append(('application_data', raw, 'application/json'))
    return publish(folder, 'payment', objects, requested=requested, errors=errors,
                   artifacts=artifacts, session=session,
                   backend=backend, parameters=parameters)


def document(folder, doc, authentication, picture=None, session=None, *, backend='nfcd', parameters=None):
    objects, artifacts = [], []
    for number, data in doc.files.items():
        identifier = 'sod' if number == 0 else 'dg' + str(number)
        partial = number in doc.errors
        objects.append(capture.item(identifier, value={'bytes_observed': len(data)},
                                    coverage='partial' if partial else 'complete', reason='read_incomplete' if partial else None,
                                    scope='document_file'))
        artifacts.append(('document_' + identifier, data, 'application/octet-stream'))
    observed = [obj['id'] for obj in objects]
    advertised = list(dict.fromkeys(doc.listed)) if not doc.assumed else []
    for number in advertised:
        identifier = 'dg' + str(number)
        if identifier not in observed:
            objects.append(capture.item(identifier, coverage='unavailable', origin='unread',
                           reason='read_incomplete' if number in doc.requested or number in doc.errors else 'not_requested', scope='document_file'))
    discovered = list(dict.fromkeys(observed + ['dg' + str(number) for number in advertised]))
    requested = ['sod' if number == 0 else 'dg' + str(number) for number in doc.requested]
    if 'sod' not in requested:
        requested.insert(0, 'sod')
    errors = [{'scope': 'sod' if number == 0 else 'dg' + str(number), 'reason': 'read_incomplete'} for number in doc.errors]
    if doc.card_security:
        artifacts.append(('document_card_security', doc.card_security, 'application/octet-stream'))
    artifacts.append(('document_authentication', json.dumps(authentication).encode(), 'application/json'))
    if picture:
        artifacts.append(('document_photo', picture[1], 'application/octet-stream'))
    parameters = dict(parameters or {}, group_list='assumed' if doc.assumed else 'advertised',
                      advertised_groups=None if doc.assumed else list(doc.listed),
                      group_list_complete=doc.listing_complete, group_list_error=doc.listing_error)
    return publish(folder, 'document', objects, requested=requested, errors=errors, artifacts=artifacts,
                   session=session, backend=backend, parameters=parameters, discovered=discovered, read=observed)
