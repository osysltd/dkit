"""Per-application counts with generated aliases and no card payloads or identifiers."""
import re

KINDS = {'payment', 'emv_read_phase', 'type4', 'type2', 'type5', 'felica', 'ntag215', 'mifare_classic',
         'desfire', 'document', 'document_inspection', 'card_inventory', 'mifare_plus_sl3',
         'mifare_plus_inventory', 'unknown'}


def capture_applications(record):
    objects = {item['id']: item for item in record['objects']}
    ids = list(dict.fromkeys(record['requested'] + record['discovered']))
    groups = {}
    for identifier in ids:
        if identifier.startswith('application.'):
            group = identifier
        else:
            match = re.match(r'metadata\.apps\.[0-9]+(?=\.|$)', identifier)
            group = match[0] if match else 'card_metadata'
        groups.setdefault(group, []).append(identifier)
    output, number = [], 0
    for group, members in groups.items():
        metadata = group == 'card_metadata' and len(groups) > 1
        if not metadata:
            number += 1
        alias = 'card_metadata' if metadata else 'application_%d' % number
        read = sum(identifier in record['read'] for identifier in members)
        complete = read == len(members) and all(objects.get(identifier, {}).get('coverage') == 'complete' for identifier in members)
        state = 'complete' if complete else 'partial' if read else 'unavailable'
        kind = record['application']['kind']
        output.append({'alias': alias, 'kind': kind if kind in KINDS else 'unknown',
                       'coverage': state, 'objects_read': read, 'objects_total': len(members)})
    return output


def payment_applications(apps):
    output = []
    for number, app in enumerate(apps, 1):
        read, missing = len(app.get('records', {})), len(app.get('unread_records', {}))
        state = app.get('coverage', 'unknown')
        output.append({'alias': 'application_%d' % number, 'kind': 'payment',
                       'coverage': state if state in ('complete', 'partial', 'unavailable') else 'unknown',
                       'objects_read': read + 1, 'objects_total': read + missing + 1})
    return output


def observations(result, applications):
    result.application_results = applications
    for item in applications:
        more = {} if item['coverage'] == 'complete' else {'coverage': item['coverage'], 'reason': 'application_scope_incomplete'}
        result.say('application.kind', item['kind'], scope=item['alias'])
        result.say('application.objects_read', item['objects_read'], 'objects', scope=item['alias'],
                   requested=item['objects_total'], **more)
        result.say('application.coverage', item['coverage'], scope=item['alias'], **more)
