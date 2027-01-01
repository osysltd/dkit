# Public EMV inspection. GPO can change card state even when the amount is zero.
# This module sends no PIN, GENERATE AC, issuer script or payment authorization.
import json
import os
import time

PPSE = b'2PAY.SYS.DDF01'
PSE = b'1PAY.SYS.DDF01'
# Mir entries: EFTlab's maintained AID catalog, consulted 2026-12-30:
# https://www.eftlab.com.au/knowledge-base/complete-list-of-application-identifiers-aid
# This bounded list does not enumerate every application of these networks.
KNOWN = ('A0000000031010', 'A0000000041010', 'A0000000043060', 'A0000000032010',
         'A00000002501', 'A0000001523010', 'A0000000651010', 'A000000333010101',
         'A0000006581010', 'A0000006581011', 'A0000006582010')
TERMINAL = {0x9F66: '36004000', 0x9F1A: '0616', 0x5F2A: '0985', 0x9F35: '22',
            0x9F33: 'E0F8C8', 0x9F40: '6000F0A001', 0x9F02: '000000000000', 0x9F03: '000000000000'}
NAMES = {0x9A: 'date', 0x9F21: 'time', 0x9F02: 'amount', 0x9F03: 'cashback', 0x5F2A: 'currency', 0x9F1A: 'country', 0x9C: 'type', 0x9F36: 'counter', 0x9F4E: 'shop', 0x9F27: 'result'}
INSPECTION_NOTICE = 'Public EMV inspection sends GPO: it may change counters or return dynamic data, even at zero amount. No payment is requested.'
MAX_DIRECTORY_RECORDS = 16
MAX_APPLICATIONS = 32
MAX_RECORDS = 256

def lengths(data): # DOL tag/one-byte-length pairs, not BER value lengths
    if len(data) > 1024:
        raise ValueError('DOL exceeds 1024 bytes')
    i = 0
    while i < len(data):
        if data[i] in (0, 0xFF):
            raise ValueError('reserved DOL tag')
        tag, i = tag_at(data, i)
        if i >= len(data):
            raise ValueError('truncated DOL length')
        yield tag, data[i]
        i += 1

def tag_at(data, i):
    if i >= len(data):
        raise ValueError('missing BER tag')
    tag = data[i]
    i += 1
    if tag & 0x1F == 0x1F:
        for _ in range(3):
            if i >= len(data):
                raise ValueError('truncated BER tag')
            tag = tag << 8 | data[i]
            i += 1
            if not data[i - 1] & 0x80:
                return tag, i
        raise ValueError('BER tag exceeds four bytes')
    return tag, i

def tlv(data, strict=False, *, recursive=True):
    """Bounded BER parsing; diagnostics stop at damage, strict readers reject it."""
    count = 0
    def walk(value, depth):
        nonlocal count
        if depth > 16 or len(value) > 16 * 1024 * 1024:
            raise ValueError('BER data exceeds parser limits')
        i = 0
        while i < len(value):
            if value[i] in (0, 0xFF):
                i += 1
                continue
            start = value[i]
            tag, i = tag_at(value, i)
            if i >= len(value):
                raise ValueError('missing BER length')
            size = value[i]
            i += 1
            if size & 0x80:
                n = size & 0x7F
                if not 1 <= n <= 3 or i + n > len(value):
                    raise ValueError('invalid BER length')
                size = int.from_bytes(value[i:i + n], 'big')
                if strict and (size < 128 or n > 1 and value[i] == 0):
                    raise ValueError('nonminimal BER length')
                i += n
            if i + size > len(value):
                raise ValueError('truncated BER value')
            part = value[i:i + size]
            i += size
            count += 1
            if count > 4096:
                raise ValueError('too many BER objects')
            yield tag, part
            if recursive and start & 0x20:
                yield from walk(part, depth + 1)
    try:
        yield from walk(data, 0)
    except ValueError:
        if strict:
            raise

def good(answer):
    return answer[:-2] if answer and answer[-2:] == b'\x90\x00' else None

def response(apdu, command):
    answer = apdu(command)
    if not isinstance(answer, bytes) or len(answer) < 2 or len(answer) > 65538:
        raise ValueError('invalid EMV transport response')
    return answer[:-2], answer[-2:].hex().upper()

def select_command(name):
    if not isinstance(name, bytes) or not 5 <= len(name) <= 16:
        raise ValueError('an application identifier has 5 to 16 bytes')
    return b'\x00\xA4\x04\x00' + bytes((len(name),)) + name + b'\x00'

def select(apdu, name):
    return good(apdu(select_command(name)))

def discover(apdu, directory=PPSE, *, fallback=True, observed=None):
    """Directory inspection and SELECT only; never GPO. Transport errors propagate."""
    out = observed if observed is not None else {}
    out.update(names=[], entries=[], source='directory', directory='present',
               coverage='complete', issues=[], status='found', responses=[])
    def issue(reason, **detail):
        out['coverage'] = 'partial'
        out['issues'].append({'reason': reason, **detail})
    def entries(data, template):
        outer = list(tlv(data, strict=True, recursive=False))
        if len(outer) != 1 or outer[0][0] != template:
            raise ValueError('invalid directory response template')
        parts = list(tlv(data, strict=True))
        groups = [v for t, v in parts if t == 0x61]
        for group in groups:
            tags = dict(tlv(group, strict=True))
            aid, priority = tags.get(0x4F), tags.get(0x87, b'\0')
            if not aid or not 5 <= len(aid) <= 16 or len(priority) != 1 or priority[0] & 0x70:
                issue('malformed_directory_entry')
                continue
            if aid in out['names']:
                continue
            if len(out['names']) >= MAX_APPLICATIONS:
                issue('application_limit')
                break
            out['names'].append(aid)
            out['entries'].append({'aid': aid.hex().upper(), 'priority': priority[0] & 15,
                                   'confirmation_required': bool(priority[0] & 128)})
        return dict(parts)
    data, status = response(apdu, select_command(directory))
    out['responses'].append({'scope': 'directory', 'data': data.hex(), 'status': status})
    if status == '9000':
        sfi = None
        try:
            tags = entries(data, 0x6F)
            if directory == PSE:
                candidate = tags.get(0x88)
                if not candidate or len(candidate) != 1 or not 1 <= candidate[0] <= 30:
                    raise ValueError('invalid PSE directory SFI')
                sfi = candidate[0]
        except ValueError:
            out['directory'] = 'malformed'
            issue('malformed_directory')
        if sfi is not None:
            for number in range(1, MAX_DIRECTORY_RECORDS + 1):
                data, status = response(apdu, record_command(sfi, number))
                out['responses'].append({'scope': 'directory_record', 'record': number, 'data': data.hex(), 'status': status})
                if status == '6A83':
                    break
                if status != '9000':
                    issue('directory_record_refused', status=status)
                    break
                try:
                    entries(data, 0x70)
                except ValueError:
                    out['directory'] = 'malformed'
                    issue('malformed_directory_record')
                    break
            else:
                issue('directory_record_limit')
    elif status in ('6A82', '6A83'):
        out['directory'] = 'absent'
    else:
        out['directory'] = 'refused'
        issue('directory_refused', status=status)
    if not out['names'] and fallback:
        out['source'] = 'configured'
        for name in map(bytes.fromhex, KNOWN):
            data, status = response(apdu, select_command(name))
            out['responses'].append({'scope': 'configured_application', 'aid': name.hex(), 'data': data.hex(), 'status': status})
            if status == '9000':
                out['names'].append(name)
            elif status not in ('6A82', '6A83'):
                issue('application_select_refused', status=status)
        out['status'] = 'found' if out['names'] else 'not_found_in_configured_list'
    return out

def terminal_values():
    return {**TERMINAL, 0x9A: time.strftime('%y%m%d'), 0x9F37: os.urandom(4).hex()}

def options_command(pdol, terminal):
    data = b''
    for tag, size in lengths(pdol):
        value = bytes.fromhex(terminal.get(tag, ''))
        if len(data) + size > 252:
            raise ValueError('PDOL does not fit a short APDU')
        data += value[:size].rjust(size, b'\0')
    length = bytes((len(data),)) if len(data) < 128 else bytes((0x81, len(data)))
    data = b'\x83' + length + data
    return b'\x80\xA8\x00\x00' + bytes((len(data),)) + data + b'\x00'

def options(apdu, pdol):
    return good(apdu(options_command(pdol, terminal_values())))

def record_command(sfi, number):
    if not 1 <= sfi <= 30 or not 1 <= number <= 255:
        raise ValueError('invalid EMV record address')
    return bytes((0x00, 0xB2, number, sfi << 3 | 4, 0x00))

def read_record(apdu, sfi, number):
    return good(apdu(record_command(sfi, number)))

def afl_records(files):
    if len(files) % 4:
        raise ValueError('truncated AFL')
    records = []
    for i in range(0, len(files), 4):
        file, first, last, authenticated = files[i:i + 4]
        if file & 7 or not 1 <= file >> 3 <= 30 or not 1 <= first <= last or authenticated > last - first + 1:
            raise ValueError('invalid AFL entry')
        records.extend((file >> 3, n) for n in range(first, last + 1))
        if len(records) > MAX_RECORDS:
            raise ValueError('AFL exceeds record limit')
    return list(dict.fromkeys(records))

def payments(apdu, entry, issues=None, *, observed=None, entries=None):
    issues = issues if issues is not None else []
    state = observed if observed is not None else {}
    state.update(status='not_advertised', entry=entry.hex(), records={})
    if not entry:
        return None
    if len(entry) != 2 or not 11 <= entry[0] <= 30:
        state['status'] = 'malformed_entry'
        issues.append({'reason': 'malformed_log_entry'})
        return None
    out = entries if entries is not None else []
    state['status'] = 'reading'
    if not entry[1]:
        state['status'] = 'complete'
        return out
    layout, status = response(apdu, bytes.fromhex('80CA9F4F00'))
    state.update(format=layout.hex(), format_status=status)
    if status != '9000' or not layout:
        state['status'] = 'format_refused' if status != '9000' else 'malformed_format'
        issues.append({'reason': 'log_format_unavailable', 'status': status})
        return None
    try:
        layout = dict(tlv(layout, strict=True)).get(0x9F4F)
        fields = list(lengths(layout)) if layout else []
    except ValueError:
        state['status'] = 'malformed_format'
        issues.append({'reason': 'malformed_log_format'})
        return None
    if not fields:
        state['status'] = 'malformed_format'
        issues.append({'reason': 'malformed_log_format'})
        return None
    for number in range(1, entry[1] + 1):
        record, status = response(apdu, record_command(entry[0], number))
        state['records'][str(number)] = {'data': record.hex(), 'status': status}
        if status != '9000' or len(record) < sum(size for _, size in fields):
            state['status'] = 'partial'
            issues.append({'reason': 'log_record_unread', 'status': status, 'record': number})
            continue
        out.append(payment_fields(record, fields))
    if state['status'] == 'reading':
        state['status'] = 'complete'
    return out


def payment_fields(record, fields):
    i, line = 0, {}
    for tag, size in fields:
        value, i = record[i:i + size], i + size
        line[NAMES.get(tag, '%X' % tag)] = (value.decode('latin-1').strip(' \0')
                                         if tag == 0x9F4E else value.hex())
    return line

def read_application(apdu, name, *, auxiliary=True, observed=None):
    out = observed if observed is not None else {}
    out.update(aid=name.hex().upper(), answer='', options='', records={}, unread_records={},
               label='', number='', expiry='', tags={}, payments=None, auxiliary={}, history={'status': 'not_requested'},
               coverage='unavailable', issues=[], read_phase={'select_status': None, 'gpo_status': None,
                                                            'gpo_command': None, 'record_status': {}})
    answer, status = response(apdu, select_command(name))
    out['answer'], out['read_phase']['select_status'] = answer.hex(), status
    if status != '9000':
        out['issues'].append({'reason': 'select_refused', 'status': status})
        return None
    issues, records, unread, terminal = [], {}, {}, terminal_values()
    read_phase = {'select_status': status, 'gpo_status': None, 'gpo_command': None, 'record_status': {}}
    out.update(coverage='partial', issues=issues, records=records, unread_records=unread, read_phase=read_phase)
    def parse(data, context):
        try:
            parts = list(tlv(data, strict=True))
            if context in ('fci', 'gpo'):
                roots = (0x6F,) if context == 'fci' else (0x77, 0x80)
                if not parts or parts[0][0] not in roots:
                    raise ValueError('invalid EMV response template')
            return dict(parts)
        except ValueError:
            issues.append({'reason': 'malformed_' + context})
            return {}
    tags = parse(answer, 'fci')
    def refresh():
        track = tags.get(0x57, b'').hex().split('d')
        out.update(label=tags.get(0x50, b'').decode('latin-1').strip(),
                   number=tags[0x5A].hex().rstrip('f') if 0x5A in tags else track[0],
                   expiry=tags[0x5F24].hex()[:4] if 0x5F24 in tags else (track[1][:4] if len(track) > 1 else ''),
                   tags={'%X' % t: v.hex() for t, v in tags.items()
                         if not t & 0x20 << 8 * ((t.bit_length() - 1) // 8)})
    refresh()
    first = b''
    command = None
    try:
        if tags:
            command = options_command(tags.get(0x9F38, b''), terminal)
    except ValueError:
        issues.append({'reason': 'malformed_pdol'})
    if command is not None:
        first, status = response(apdu, command)
        out['options'] = first.hex()
        read_phase.update(gpo_status=status, gpo_command=command.hex())
        if status != '9000':
            issues.append({'reason': 'gpo_refused', 'status': status})
        else:
            found = parse(first, 'gpo')
            if 0x80 in found:
                if len(found[0x80]) < 2:
                    issues.append({'reason': 'malformed_gpo'})
                    found = {}
                else:
                    found = {0x82: found[0x80][:2], 0x94: found[0x80][2:]}
            if 0x82 not in found or len(found[0x82]) != 2 or 0x94 not in found:
                issues.append({'reason': 'incomplete_gpo'})
            tags.update(found)
            refresh()
    try:
        addresses = afl_records(tags.get(0x94, b''))
    except ValueError:
        addresses = []
        issues.append({'reason': 'malformed_afl'})
    out['requested_records'] = ['%d.%d' % address for address in addresses]
    for sfi, number in addresses:
        record, status = response(apdu, record_command(sfi, number))
        read_phase['record_status']['%d.%d' % (sfi, number)] = status
        if status != '9000':
            issues.append({'reason': 'record_refused', 'status': status, 'sfi': sfi, 'record': number})
            unread['%d.%d' % (sfi, number)] = {'status': status, 'data': record.hex()}
            continue
        records['%d.%d' % (sfi, number)] = record.hex()
        for tag, value in parse(record, 'record').items():
            tags.setdefault(tag, value)
        refresh()
    for tag in ((0x9F36, 0x9F13, 0x9F17, 0x9F4D) if auxiliary else ()):
        if tag == 0x9F4D and (tag in tags or 0xDF60 in tags):
            continue
        value, status = response(apdu, bytes((0x80, 0xCA, tag >> 8, tag & 255, 0)))
        out['auxiliary']['%X' % tag] = {'data': value.hex(), 'status': status}
        if status == '9000' and value:
            tags.update(parse(value, 'get_data'))
            refresh()
    if auxiliary:
        entry = tags.get(0x9F4D) or tags.get(0xDF60) or b''
        out['payments'] = [] if entry else None
        try:
            history = payments(apdu, entry, issues, observed=out['history'], entries=out['payments'])
        except BaseException:
            out['history']['status'] = 'partial'
            raise
        out['payments'] = history
    out.update({'coverage': 'partial' if issues else 'complete', 'issues': issues,
            'read_phase': read_phase,
            'wallet': {'origin': 'origin_unknown', 'origin_evidence': None, 'account_number_kind': 'unknown',
                       'production_integration': 'not_implemented'},
            'operation': {'name': 'public_inspection', 'gpo_may_change_state': True,
                          'terminal_profile': 'dkit-zero-amount-v1',
                          'parameters': {'%X' % t: v for t, v in terminal.items()}}})
    return out

def read_card(apdu, *, observed=None, after=None): # only the directory and bounded configured application list
    apps, discovery = observed if observed is not None else [], discover(apdu)
    for name in discovery['names']:
        app = {}
        apps.append(app)
        read_application(apdu, name, observed=app)
        if after is not None:
            after(app)
        app['discovery'] = {key: value for key, value in discovery.items() if key != 'names'}
    return apps

def masked(number): # for the screen and the log
    return number[:6] + '*' * (len(number) - 10) + number[-4:] if len(number) > 10 else number or '-'


def show(apps):
    """Explicit full terminal view; escape card-controlled text, never truncate data."""
    print('EMV card data (sensitive; includes the full card number):')
    for app in apps:
        from lib.cards import emv_pin
        if app.get('pin_read', {}).get('initial_displayed'):
            emv_pin.show_new(app)
            continue
        if app.get('pin_read'):
            print(emv_pin.explanation(app['pin_read']))
        history = app.get('history', {})
        meanings = {'complete': 'all advertised records read', 'not_advertised': 'the card exposes no log entry',
                    'format_refused': 'the card refused the log format', 'malformed_format': 'invalid log format',
                    'malformed_entry': 'invalid log entry', 'partial': 'incomplete; see record statuses below',
                    'not_requested': 'not requested'}
        print('Transaction history: %s.' % meanings.get(history.get('status'), 'unknown'))
        refusals = {item['status'] for item in history.get('records', {}).values() if item['status'] != '9000'}
        for status in sorted(refusals):
            description = {'6982': 'security status not satisfied', '6985': 'conditions of use not satisfied',
                           '6A83': 'record not found'}.get(status, 'record unavailable')
            print('  Log read: %s (SW %s).' % (description, json.dumps(status)))
        # Key diagnostics are derived separately, rather than read from the card.
        print(json.dumps({key: value for key, value in app.items() if key != 'rsa_keys'}, indent=2, ensure_ascii=True))
