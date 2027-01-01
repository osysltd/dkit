"""The common dispatcher's EMV and open DESFire read scopes, never emulation."""
import copy
import hashlib
import json
import os
from lib.cards import apdu, capture, chameleon_capture, desfire, emv, emv_keys, acquisition, emv_pin


class Refused(RuntimeError):
    pass


def evidence_bytes(value):
    chunks, size = [], 0
    encoder = json.JSONEncoder(default=lambda item: {'hex': bytes(item).hex()})
    for text in encoder.iterencode(value):
        chunk = text.encode()
        size += len(chunk)
        if size > capture.MAX_BYTES:
            raise ValueError('private application evidence exceeds its size limit')
        chunks.append(chunk)
    return b''.join(chunks)


def metadata_nodes(value, limit):
    count = 1
    children = value.values() if isinstance(value, dict) else value if isinstance(value, (list, tuple)) else ()
    for child in children:
        count += metadata_nodes(child, max(0, limit - count))
        if count > limit:
            return limit + 1
    return count


def finish(options, folder, result, state, status, reason=None):
    parameters = {'operation': options.operation, 'seconds': options.seconds,
                  'max_exchanges': options.max_exchanges, 'response_bytes': 1 << 20}
    if options.profile == 'emv':
        discovery = state.setdefault('directory', {'names': [], 'responses': [], 'issues': [], 'coverage': 'unavailable'})
        if status != 'completed':
            discovery['issues'].append({'reason': reason or 'read_incomplete'})
        apps = state.get('apps', [])
        emv_keys.inspect(apps, folder, result)
        path = acquisition.payment(folder, apps, discovery, result,
                                   backend=options.backend, capture_directory=True,
                                   directory_only=options.operation == 'inspect', scope_failure=reason if status != 'completed' else None,
                                   parameters={**parameters, 'directory': options.directory})
        count = len(discovery['names']) if options.operation == 'inspect' else len(apps)
    else:
        value = copy.deepcopy(state)
        responses = value.pop('responses', [])
        artifacts = [('native_responses', evidence_bytes(responses), 'application/json')] if responses else []
        for app in [value.get('picc', {})] + value.get('apps', []):
            app.pop('keyvalues', None)  # Open reading never acquires credentials.
            for file in app.get('files', []):
                if options.operation == 'inspect':
                    for key in ('data', 'data_read', 'value_read'):
                        file.pop(key, None)
                    file.get('value', {}).pop('current', None)
                file.get('record', {}).pop('first', None)
                file.get('record', {}).pop('layout', None)
        value['operation'] = options.operation
        count = len(state.get('apps', []))
        nodes = metadata_nodes(value, capture.MAX_OBJECTS - 16)
        if nodes > capture.MAX_OBJECTS - 16:
            artifacts.append(('application_data', evidence_bytes(value), 'application/json'))
            marker = capture.item('unprojected_metadata', value={'applications': count, 'metadata_nodes_at_least': nodes},
                                  coverage='partial', reason='metadata_unprojected', scope='open_' + options.operation)
            path = acquisition.publish(folder, 'desfire', [marker], artifacts=artifacts, session=result,
                                       backend=options.backend, parameters=parameters)
            status, reason = 'partial' if status == 'completed' else status, reason or 'metadata_unprojected'
        else:
            path, _ = chameleon_capture.preserve(folder, 'desfire', value,
                'complete' if status == 'completed' else 'partial', result, pending=False,
                backend=options.backend, scope='open_' + options.operation, parameters=parameters, artifacts=artifacts)
    summary = {'status': status, 'operation': options.operation, 'backend': options.backend,
               'profile': options.profile, 'capture': path, 'applications': count}
    if options.profile == 'emv' and apps:
        summary['rsa_keys'] = emv_keys.summary(apps)
    if reason:
        summary['reason'] = reason
    result.observe('application.profile', options.profile)
    result.observe('application.operation', options.operation)
    if status != 'completed':
        result.execution = 'failed'
        result.warn(reason or 'read_incomplete')
    return summary


def read_emv(options, send, state):
    directory = state.setdefault('directory', {})
    emv.discover(send, emv.PSE if options.directory == 'pse' else emv.PPSE,
                 fallback=options.operation == 'read', observed=directory)
    if options.operation == 'inspect':
        return ('completed', None) if directory['coverage'] == 'complete' else ('partial', 'directory_incomplete')
    if not directory['names']:
        return 'unavailable', 'no_configured_application'
    for aid in directory['names']:
        current = {}
        state.setdefault('apps', []).append(current)
        emv.read_application(send, aid, observed=current)
        emv_pin.follow_up(options, send, current)
    complete = directory['coverage'] == 'complete' and all(app['coverage'] == 'complete' for app in state['apps'])
    return ('completed', None) if complete else ('partial', 'application_read_incomplete')


def show_emv(summary):
    """Render the saved evidence after reader cleanup, without putting it in summaries."""
    if summary.get('profile') != 'emv' or summary.get('operation') != 'read' or not summary.get('capture'):
        return
    record = capture.load(summary['capture'])
    for artifact in record['artifacts']:
        if artifact['role'] != 'application_data':
            continue
        path = os.path.join(os.path.dirname(summary['capture']), artifact['path'])
        with capture.private_file(path) as file:
            raw = file.read(artifact['byte_length'] + 1)
        capture.need(len(raw) == artifact['byte_length'] and hashlib.sha256(raw).hexdigest() == artifact['sha256'],
                     'artifact integrity check failed')
        emv.show(json.loads(raw))


def read_desfire(options, send, state):
    responses = []
    def native(instruction, data=b''):
        reply = apdu.response_bytes(send(apdu.encode(0x90, instruction, 0, 0, data, 0)))
        responses.append({'instruction': instruction, 'data': reply[:-2].hex(), 'status': reply[-2:].hex()})
        if reply[-2] != 0x91:
            raise Refused('application_refused')
        return reply[:-2], reply[-1]
    chip = desfire.Card(native)
    state['responses'] = responses
    version = chip.version()
    if version is None:
        raise Refused('version_unavailable')
    state['version'] = version
    if version[0] != 4 or version[1] & 15 != 1:
        raise Refused('not_desfire')
    applications = chip.applications()
    if applications is not None and any(len(aid) != 3 for aid in applications):
        raise Refused('malformed_application_list')
    desfire.reveal(chip, version, b'', b'', applications, read_data=options.operation == 'read', observed=state)
    complete = (applications is not None and not state['unavailable_apps']
                and state['picc'].get('keys_known') is True and state['picc'].get('settings_complete') is True)
    for app in state['apps']:
        complete = complete and app.get('files_read') and app.get('keys_known') and app.get('settings_complete') is True
        complete = complete and all(file.get('settings_complete') is True for file in app.get('files', []))
        if options.operation == 'read':
            complete = complete and all(file.get('value_read') if file['type'] == 2 else file.get('data_read')
                                        for file in app.get('files', []))
    return ('completed', None) if complete else ('partial', 'open_scope_incomplete')


def failed_capture(error, options, folder, result, state, status, reason):
    try:
        error.nfc_result = finish(options, folder, result, state, status, reason)
    except Exception as capture_error:
        error.capture_failure = type(capture_error).__name__


def exchange(options, folder, result, send, interrupted=()):
    if options.profile == 'emv' and options.operation == 'read' and not options.allow_state_change:
        raise ValueError('EMV read requires --allow-state-change')
    state = {}
    try:
        status, reason = (read_emv if options.profile == 'emv' else read_desfire)(options, send, state)
    except (KeyboardInterrupt, SystemExit) as error:
        failed_capture(error, options, folder, result, state, 'interrupted', 'interrupted')
        raise
    except Refused as error:
        status, reason = 'refused', str(error)
    except (TimeoutError, OSError, apdu.MalformedResponse) + interrupted as error:
        status, reason = 'partial', 'transport_timeout' if isinstance(error, TimeoutError) else 'transport_failed'
    except BaseException as error:
        failed_capture(error, options, folder, result, state, 'partial', 'operation_failed')
        raise
    return finish(options, folder, result, state, status, reason)


def absent(options, folder, result, reason):
    return finish(options, folder, result, {}, 'timeout' if reason in ('no_tag', 'deadline_reached') else 'unavailable', reason)
