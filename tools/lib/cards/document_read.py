"""Explicit ICAO public inspection and supplied-credential document reading."""
import dataclasses
import datetime
import json
import os
import re

from lib.cards import apdu, capture, document_auth, document_chip, acquisition, passport


CHECKS = ('structure', 'hashes', 'signature', 'trust') + document_auth.PROOFS


@dataclasses.dataclass(repr=False)
class Access:
    method: str
    secret: bytes = None
    can: str = None
    trust_store: str = None


def prepare(options):
    """Validate one private snapshot before any reader or RF operation."""
    path = getattr(options, 'access_file', None)
    groups = getattr(options, 'groups', None)
    trust = getattr(options, 'trust_store', None)
    allowed = getattr(options, 'allow_sensitive_read', False)
    if options.operation == 'inspect':
        if path is not None or groups is not None or trust is not None or allowed:
            raise ValueError('document inspection does not accept credentials or read consent')
        return None
    if options.operation != 'read' or not allowed or not path:
        raise ValueError('document reading requires --allow-sensitive-read and --access-file')
    if isinstance(groups, str):
        if not re.fullmatch(r'(?:1|2|11|12)(?:,(?:1|2|11|12))*', groups):
            raise ValueError('document groups must be a distinct subset of 1,2,11,12')
        groups = [int(value) for value in groups.split(',')]
    groups = [1, 2] if groups is None else groups
    if (not isinstance(groups, (list, tuple)) or not groups
            or any(type(value) is not int or value not in passport.USEFUL for value in groups)
            or len(groups) != len(set(groups))):
        raise ValueError('document groups must be a distinct subset of 1,2,11,12')
    options.groups = list(groups)
    try:
        with capture.private_file(path) as stream:
            before = os.fstat(stream.fileno())
            if before.st_uid != os.getuid() or before.st_mode & 0o077 or before.st_size > 4096:
                raise ValueError()
            raw = stream.read(4097)
            after = os.fstat(stream.fileno())
        if len(raw) > 4096 or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError()
        value = json.loads(raw, object_pairs_hook=capture.pairs)
        if not isinstance(value, dict):
            raise ValueError()
        if value.get('method') == 'can' and set(value) == {'method', 'can'}:
            if not isinstance(value['can'], str) or not re.fullmatch(r'\d{6}', value['can'], flags=re.ASCII):
                raise ValueError()
            access = Access('can', can=value['can'])
        elif value.get('method') == 'mrz' and set(value) == {'method', 'number', 'birth', 'expiry'}:
            if not isinstance(value['number'], str) or not re.fullmatch(r'[A-Z0-9]{1,9}', value['number']):
                raise ValueError()
            for name in ('birth', 'expiry'):
                if not isinstance(value[name], str) or not re.fullmatch(r'[0-9]{6}', value[name]):
                    raise ValueError()
                datetime.date(2000 + int(value[name][:2]), int(value[name][2:4]), int(value[name][4:]))
            access = Access('mrz', secret=passport.printed(value['number'], value['birth'], value['expiry']))
        else:
            raise ValueError()
    except (OSError, ValueError, UnicodeError, RecursionError):
        raise ValueError('invalid private document access file') from None
    if trust is not None:
        try:
            if not document_auth.read_file(trust, 4 * document_auth.MAX_SOD):
                raise ValueError()
        except (OSError, ValueError):
            raise ValueError('document trust bundle is unavailable') from None
        access.trust_store = trust
    return access


def deadline(options):
    values = [options.deadline] if hasattr(options, 'deadline') else []
    current = apdu.CURRENT_BUDGET.get()
    while current is not None:
        values.append(current.deadline)
        current = current.parent
    return min(values) if values else None


def parameters(options):
    return {'operation': options.operation, 'seconds': options.seconds,
            'max_exchanges': options.max_exchanges, 'response_bytes': 1 << 20,
            'groups': list(options.groups) if options.operation == 'read' else []}


def finish_read(options, folder, result, doc, access_info, status, reason=None, proofs=None):
    complete = {number: data for number, data in doc.files.items() if number not in doc.errors}
    authentication = document_auth.verify(complete, requested=doc.requested,
        trust_store=options.document_access.trust_store, deadline=0 if status == 'interrupted' else deadline(options),
        proofs=proofs, card_security=doc.card_security)
    authentication['access'] = access_info
    authentication['read_errors'] = {str(number): 'read_incomplete' for number in doc.errors}
    path = acquisition.document(folder, doc, authentication, session=result,
                               backend=options.backend, parameters=parameters(options))
    summary = {'status': status, 'read_status': status, 'operation': 'read', 'profile': 'document',
               'backend': options.backend, 'capture': path,
               'requested_groups': list(doc.requested), 'complete_groups': sorted(n for n in complete if n),
               'verification': {name: authentication[name] for name in CHECKS}}
    if reason:
        summary['reason'] = reason
    method = access_info.get('method')
    result.observe('document.access_method', method.lower() if method else None,
                   **({} if method else {'coverage': 'unavailable', 'reason': 'access_not_established'}))
    for name in CHECKS:
        result.observe('document.' + name, authentication[name]['status'])
    if status != 'completed':
        result.execution = 'failed'
    return summary


def finish_inspect(options, folder, result, state, status, reason=None):
    objects = [capture.item('application', value={'icao': True}) if state.get('selected') else
               capture.item('application', coverage='unavailable', origin='unread', reason='application_not_observed')]
    raw = state.get('card_access')
    objects.append(capture.item('card_access', data=raw,
        coverage='complete' if state.get('access_complete') else 'partial' if raw is not None else 'unavailable',
        origin='read' if raw is not None else 'unread',
        reason=None if state.get('access_complete') else 'card_access_unavailable', scope='public_access_metadata'))
    objects.append(capture.item('access_variants', value=state['offers']) if 'offers' in state else
                   capture.item('access_variants', coverage='unavailable', origin='unread', reason='card_access_not_parsed'))
    observed = (['application'] if state.get('selected') else []) + (['card_access'] if raw is not None else [])
    if 'offers' in state:
        observed.append('access_variants')
    path = acquisition.publish(folder, 'document_inspection', objects, session=result,
                               backend=options.backend, parameters=parameters(options), discovered=observed, read=observed)
    summary = {'status': status, 'operation': 'inspect', 'profile': 'document', 'backend': options.backend,
               'capture': path, 'application_selected': bool(state.get('selected')),
               'access_variants': state.get('offers')}
    if reason:
        summary['reason'] = reason
    if status != 'completed':
        result.execution = 'failed'
    return summary


def inspect(options, folder, result, send, interrupted):
    state = {}
    try:
        selected = apdu.response_bytes(send(apdu.encode(0, 0xA4, 0, 0x0C, b'\x3f\0')))[-2:] == b'\x90\0'
        if not selected:
            selected = apdu.response_bytes(send(apdu.encode(0, 0xA4, 0, 0x0C)))[-2:] == b'\x90\0'
        if selected:
            try:
                state['card_access'] = passport.read_file(send, passport.CARD_ACCESS,
                    lost=(TimeoutError, OSError, apdu.MalformedResponse) + interrupted)
                state['access_complete'] = state['card_access'] is not None
            except passport.IncompleteFile as error:
                state['card_access'] = error.partial
                state['access_complete'] = False
                if error.lost:
                    return finish_inspect(options, folder, result, state, 'partial', 'inspection_interrupted')
            if state.get('access_complete'):
                state['offers'] = passport.access_info(state['card_access'])
        reply = apdu.response_bytes(send(apdu.encode(0, 0xA4, 4, 0x0C, passport.APPLICATION)))
        state['selected'] = reply[-2:] == b'\x90\0'
    except (KeyboardInterrupt, SystemExit) as error:
        if getattr(error, 'document_partial', None) is not None:
            state['card_access'] = error.document_partial
            state['access_complete'] = False
        try:
            error.nfc_result = finish_inspect(options, folder, result, state, 'interrupted', 'interrupted')
        except Exception as capture_error:
            error.capture_failure = type(capture_error).__name__
        raise
    except (passport.Refused, OSError, TimeoutError, apdu.MalformedResponse) + interrupted:
        return finish_inspect(options, folder, result, state, 'partial', 'inspection_incomplete')
    status = 'completed' if state.get('selected') and state.get('access_complete') else 'partial' if state.get('selected') else 'unavailable'
    return finish_inspect(options, folder, result, state, status,
                          None if status == 'completed' else 'inspection_incomplete')


def exchange(options, folder, result, send, interrupted=()):
    if options.operation == 'inspect':
        return inspect(options, folder, result, send, interrupted)
    access = options.document_access
    if not isinstance(access, Access) or not options.allow_sensitive_read:
        raise ValueError('document access was not prepared')
    doc = passport.Document([], True, options.groups)
    info, proofs = {'method': None, 'credential_source': access.method.upper()}, {}
    lost = (TimeoutError, OSError, apdu.MalformedResponse) + interrupted
    try:
        safe, _ = passport.open_card(send, access.secret, access.can)
        info = safe.access_info
        passport.read_all(safe, lost=lost, requested=options.groups, observed=doc)
        document_chip.perform(safe, doc, proofs, lost)
    except (KeyboardInterrupt, SystemExit) as error:
        try:
            error.nfc_result = finish_read(options, folder, result, doc, info, 'interrupted', 'interrupted', proofs)
        except Exception as capture_error:
            error.capture_failure = type(capture_error).__name__
        raise
    except passport.AccessUnavailable as error:
        return finish_read(options, folder, result, doc, info, 'unavailable', error.code)
    except passport.Refused:
        return finish_read(options, folder, result, doc, info, 'refused', 'document_access_refused')
    except lost:
        return finish_read(options, folder, result, doc, info, 'partial', 'read_interrupted', proofs)
    except BaseException as error:
        try:
            error.nfc_result = finish_read(options, folder, result, doc, info, 'partial', 'operation_failed', proofs)
        except Exception as capture_error:
            error.capture_failure = type(capture_error).__name__
        raise
    status = 'completed' if all(n in doc.files and n not in doc.errors for n in [0, *doc.requested]) else 'partial'
    return finish_read(options, folder, result, doc, info, status, None if status == 'completed' else 'read_incomplete', proofs)


def absent(options, folder, result, reason):
    if options.operation == 'inspect':
        return finish_inspect(options, folder, result, {}, 'unavailable', reason)
    return finish_read(options, folder, result, passport.Document([], True, options.groups),
                       {'method': None}, 'unavailable', reason)
