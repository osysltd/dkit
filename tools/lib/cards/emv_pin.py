"""Optional, one-attempt owner PIN verification and incremental EMV readback."""
import copy
import json
import sys
from lib.cards import apdu, emv, emv_pin_crypto, private_input


class InvalidPIN(ValueError):
    pass


def methods(app):
    """The CVM list advertises methods; it does not prove interface acceptance."""
    try:
        value = bytes.fromhex(app.get('tags', {}).get('8E', ''))
    except ValueError:
        return set()
    if len(value) < 10 or len(value) % 2:
        return set()
    return {value[index] & 0x3F for index in range(8, len(value), 2)}


def capability(app):
    declared = methods(app)
    if declared & {4, 5}:
        return 'offline_enciphered_advertised'
    if declared & {1, 3}:
        return 'offline_plaintext_advertised'
    if 2 in declared:
        return 'online_pin_requires_issuer'
    return 'local_pin_not_advertised'


def tries(app):
    try:
        value = bytes.fromhex(app.get('tags', {}).get('9F17', ''))
        return value[0] if len(value) == 1 and value[0] <= 15 else None
    except ValueError:
        return None


def verify(exact, pin, key=None):
    """EMV Book 3 format 2, one exact VERIFY; no PIN in journals or retries."""
    if not isinstance(pin, str) or not 4 <= len(pin) <= 12 or any(char not in '0123456789' for char in pin):
        raise InvalidPIN('PIN must contain 4..12 ASCII digits; nothing was sent')
    block = bytearray.fromhex(('2%X' % len(pin) + pin).ljust(16, 'F'))
    token = apdu.ACTIVE.set(None)
    try:
        data = emv_pin_crypto.encipher(exact, block, key) if key else block
        answer = apdu.response_bytes(exact(apdu.encode(0, 0x20, 0, 0x88 if key else 0x80, data)))
        return answer[-2:].hex().upper()
    finally:
        block[:] = bytes(len(block))
        apdu.ACTIVE.reset(token)


def merge_tags(app, data):
    try:
        parts = list(emv.tlv(data, strict=True))
    except ValueError:
        app['issues'].append({'reason': 'malformed_after_pin_data'})
        return
    for tag, value in parts:
        if not tag & 0x20 << 8 * ((tag.bit_length() - 1) // 8):
            app['tags'].setdefault('%X' % tag, value.hex())
    tags = app['tags']
    if not app.get('number') and '5A' in tags:
        app['number'] = tags['5A'].rstrip('f')
    if not app.get('expiry') and '5F24' in tags:
        app['expiry'] = tags['5F24'][:4]
    if not app.get('label') and '50' in tags:
        app['label'] = bytes.fromhex(tags['50']).decode('latin-1').strip()


def retry_read(send, app):
    """Retry inaccessible reads without SELECT or GPO, preserving PIN state."""
    for address in app.get('requested_records', []):
        if address in app['records']:
            continue
        sfi, number = map(int, address.split('.'))
        data, status = emv.response(send, emv.record_command(sfi, number))
        app['read_phase']['record_status'][address] = status
        if status != '9000':
            app['unread_records'][address] = {'status': status, 'data': data.hex()}
            continue
        app['records'][address] = data.hex()
        app['unread_records'].pop(address, None)
        merge_tags(app, data)
    for tag in (0x9F36, 0x9F13, 0x9F17, 0x9F4D):
        key = '%X' % tag
        if app.get('auxiliary', {}).get(key, {}).get('status') == '9000':
            continue
        if tag == 0x9F4D and ('9F4D' in app['tags'] or 'DF60' in app['tags']):
            continue
        data, status = emv.response(send, bytes((0x80, 0xCA, tag >> 8, tag & 255, 0)))
        app['auxiliary'][key] = {'data': data.hex(), 'status': status}
        if status == '9000':
            merge_tags(app, data)
    entry = bytes.fromhex(app['tags'].get('9F4D') or app['tags'].get('DF60') or '')
    previous = copy.deepcopy(app.get('history', {}))
    observed, issues = {}, []
    try:
        emv.payments(send, entry, issues, observed=observed)
    finally:
        records = previous.get('records', {}).copy()
        unread = {str(issue['record']) for issue in issues if issue['reason'] == 'log_record_unread'}
        for key, value in observed.get('records', {}).items():
            if (value['status'] == '9000' and key not in unread) or records.get(key, {}).get('status') != '9000':
                records[key] = value
        app['history'] = {**previous, **observed, 'records': records}
        if app['history'].get('status') == 'reading':
            app['history']['status'] = 'partial'
        fields = log_fields(app['history'])
        if fields:
            app['payments'] = [emv.payment_fields(bytes.fromhex(value['data']), fields)
                               for _, value in sorted(records.items(), key=lambda item: int(item[0]))
                               if value['status'] == '9000' and len(value['data']) // 2 >= sum(size for _, size in fields)]
    app['issues'] = [issue for issue in app.get('issues', []) if not (
        issue['reason'] == 'record_refused' and '%d.%d' % (issue['sfi'], issue['record']) in app['records'] or
        issue['reason'] == 'log_record_unread' and records.get(str(issue['record']), {}).get('status') == '9000' or
        issue['reason'] in ('log_format_unavailable', 'malformed_log_format') and app['history'].get('status') == 'complete')]
    app['issues'] += issues
    app['coverage'] = 'partial' if app['issues'] else 'complete'


def log_fields(history):
    try:
        layout = bytes.fromhex(history.get('format', ''))
        fields = dict(emv.tlv(layout, strict=True)).get(0x9F4F, b'')
        return list(emv.lengths(fields)) if fields else []
    except ValueError:
        return []


def additions(before, app):
    old_history = before.get('history', {}).get('records', {})
    return {'tags': sorted(set(app['tags']) - set(before['tags'])),
            'records': sorted(set(app['records']) - set(before['records'])),
            'history_records': sorted(key for key, value in app.get('history', {}).get('records', {}).items()
                                      if value['status'] == '9000' and old_history.get(key, {}).get('status') != '9000'),
            'auxiliary': sorted(key for key, value in app.get('auxiliary', {}).items()
                                if value['status'] == '9000' and before.get('auxiliary', {}).get(key, {}).get('status') != '9000')}


def follow_up(options, send, app):
    if options.json or not sys.stdin.isatty() or app.get('coverage') == 'unavailable':
        return
    support = capability(app)
    state = app['pin_read'] = {'status': support, 'initial_displayed': False}
    if support not in ('offline_plaintext_advertised', 'offline_enciphered_advertised'):
        return
    if options.backend not in ('nfcd', 'pcsc'):
        state['status'] = 'interface_not_supported'
        return
    if options.backend == 'pcsc' and not getattr(options, 'contact', False):
        state['status'] = 'contact_not_confirmed'
        return
    exact = getattr(send, 'exact', None)
    if exact is None:
        state['status'] = 'exact_transport_unavailable'
        return
    left = tries(app)
    if left == 0:
        state['status'] = 'blocked'
        return
    key = None
    if support == 'offline_enciphered_advertised':
        try:
            key = emv_pin_crypto.trusted_key(app)
        except emv_pin_crypto.Unavailable:
            state['status'] = 'encryption_key_unavailable'
            return
        state['method'] = 'enciphered'
    # Show public data before collecting any credential; final output is a delta.
    app.pop('pin_read')
    emv.show([app])
    app['pin_read'] = state
    state['initial_displayed'] = True
    state['status'] = 'skipped'
    print('An incorrect PIN consumes a try and can block the PIN. Tries left: %s.' %
          ('unknown' if left is None else left))
    try:
        if options.backend == 'nfcd':
            print('Enciphered offline PIN is advertised, but NFC acceptance is unverified.' if key else
                  'Offline plaintext PIN is advertised, but NFC acceptance is unverified. The PIN would be sent unencrypted over radio.')
            if private_input.line('Type yes for ONE NFC verification attempt, Enter = skip: ',
                                  deadline=options.deadline).strip().lower() != 'yes':
                return
        if left is not None and left < 3:
            if private_input.line('Only %d tries left. Type yes to continue, Enter = skip: ' % left,
                                  deadline=options.deadline).strip().lower() != 'yes':
                return
        pin = private_input.line('PIN of this card, Enter = no PIN / skip: ', deadline=options.deadline)
        if not pin:
            return
        try:
            status = verify(exact, pin, key)
        finally:
            pin = None
    except private_input.Unavailable:
        state['status'] = 'hidden_input_unavailable'
        return
    except InvalidPIN:
        state['status'] = 'invalid_pin_input'
        return
    except emv_pin_crypto.Unavailable:
        state['status'] = 'encryption_unavailable'
        return
    except (KeyboardInterrupt, EOFError, TimeoutError):
        state['status'] = 'interrupted'
        raise
    state['status_word'] = status
    if status != '9000':
        state['status'] = 'rejected'
        if status.startswith('63C'):
            state['tries_left'] = int(status[-1], 16)
            if not state['tries_left']:
                state['status'] = 'blocked'
        elif status in ('6983', '6984'):
            state['status'] = 'blocked'
        return
    state['status'] = 'accepted'
    before = copy.deepcopy(app)
    try:
        retry_read(send, app)
    finally:
        state['additions'] = additions(before, app)


def show_new(app):
    state = app['pin_read']
    print('After PIN: %s.' % json.dumps(state['status']))
    if state['status'] != 'accepted':
        if 'tries_left' in state:
            print('Tries left: %d.' % state['tries_left'])
        return
    new = state.get('additions', {})
    values = {key: {name: app.get(key, {})[name] for name in new.get(key, [])}
              for key in ('tags', 'records', 'auxiliary')}
    values['history_records'] = {name: app['history']['records'][name] for name in new.get('history_records', [])}
    fields = log_fields(app.get('history', {}))
    if fields:
        values['history_records'] = {name: {**value, 'fields': emv.payment_fields(bytes.fromhex(value['data']), fields)}
                                     for name, value in values['history_records'].items()}
    if not any(values.values()):
        print('No additional data became readable after PIN verification.')
    else:
        print('Additional data obtained after PIN (previously shown data omitted):')
        print(json.dumps(values, indent=2, ensure_ascii=True))


def explanation(state):
    return {'online_pin_requires_issuer': 'Online PIN needs issuer verification; no PIN was requested.',
            'encryption_key_unavailable': 'The PIN encryption key could not be authenticated against the local CAPK store. No PIN was requested.',
            'local_pin_not_advertised': 'A supported local PIN method was not advertised; no PIN was requested.',
            'contact_not_confirmed': 'Optional PC/SC PIN requires an inserted contact card confirmed with --contact.',
            'interface_not_supported': 'Optional PIN is not implemented for this interface.',
            'exact_transport_unavailable': 'An exact credential transport is unavailable; no PIN was requested.',
            'blocked': 'The card reports that its PIN is blocked; no PIN was requested.'}.get(state['status'],
                'Optional PIN status: ' + json.dumps(state['status']))
