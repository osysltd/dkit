# The part of reports.sh that shows the records of earlier runs and saved files, compares two
# of them and exports a record without personal data. It needs no device and no network, and
# it opens recordings only for reading.
import argparse, datetime, html, json, os, pathlib, re, shutil, sys, textwrap
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])) # the folder above apps and lib
from lib import session, store
from lib.cards import carddump, capabilities as card_capabilities
from lib.reports import results
from lib.session import Damaged

ROOT = session.data_root()
NEWEST = 30 # in the list, more with --all
STATES = ('running', 'abandoned', 'completed', 'interrupted', 'failed')
NAMES = { # code: what it means on the screen
    'card.type': 'Card', 'classic.blocks_read': 'Blocks read', 'classic.blocks_saved': 'Blocks in the file', 'classic.keys_known': 'Known keys',
    'desfire.applications': 'Applications', 'desfire.keys_checked': 'Keys checked', 'desfire.keys_known': 'Known keys',
    'document.groups_compared': 'Data groups compared with their checksum', 'document.mismatches': 'Data groups that do not fit',
    'document.group_list': 'List of the data groups', 'document.issuer_signature': 'Signature of the issuer',
    'document.chip_authentication': 'Chip Authentication', 'document.active_authentication': 'Active Authentication',
    'document.groups_listed': 'Data groups on the chip', 'document.groups_saved': 'Data groups saved', 'ndef.records': 'NFC records',
    'payment.applications': 'Payment applications', 'payment.records': 'Records of the card',
    'payment.keys_checked': 'RSA keys checked', 'payment.keys_weak': 'Weak RSA keys', 'type2.pages_saved': 'Pages in the file',
    'scan.devices': 'Devices', 'scan.named': 'Devices with a name', 'scan.seconds': 'Length', 'gatt.values_read': 'Values read', 'gatt.services': 'Services',
    'sdp.records': 'Services', 'recording.files': 'Files', 'capture.packets': 'Packets', 'capture.packets_shortened': 'Packets saved only in part',
    'capture.seconds': 'Length', 'capture.dropped': 'Lost packets, as the file reports', 'capture.pauses': 'Pauses over %d s' % results.capture.PAUSE,
    'capture.times_backwards': 'Times that go backwards', 'capture.interfaces': 'Interfaces', 'capture.signal_lowest': 'Weakest signal',
    'capture.signal_highest': 'Strongest signal', 'capture.signal_mean': 'Mean signal', 'file.format': 'Format', 'file.size': 'Size',
    'bluetooth.scenario': 'Test', 'bluetooth.transport': 'Kind of Bluetooth', 'bluetooth.backend': 'Done with', 'bluetooth.operations': 'Operations',
    'bluetooth.rules_satisfied': 'As expected', 'bluetooth.rules_violated': 'NOT as expected', 'bluetooth.rules_inconclusive': 'No conclusion possible',
    'bluetooth.cases': 'Cases sent', 'bluetooth.campaign_end': 'Ended because', 'bluetooth.events': 'Events'}
NAMES.update({'apdu.exchanges': 'APDU commands sent or attempted', 'apdu.replies': 'APDU replies received',
              'apdu.errors': 'APDU exchanges without a complete reply', 'apdu.execution': 'APDU run'})
NAMES.update({'application.kind': 'Application kind', 'application.objects_read': 'Application objects read',
              'application.coverage': 'Application coverage'})
CLEANUP = {'not_required': 'nothing had to be put back', 'pending': 'NOT YET PUT BACK', 'restored': 'everything was put back',
           'failed': 'NOT EVERYTHING WAS PUT BACK', 'unknown': 'not known if everything was put back'}
FILES = {'present': 'there', 'changed': 'CHANGED since', 'missing': 'not there any more',
         'refused': 'refused: unsafe path or inaccessible file', 'unverifiable': 'no stable trusted checksum is available'}

words = lambda text: text.replace('_', ' ').replace('.', ' ')

def say(text, indent=6): # long lines continue below
    print('\n'.join(textwrap.wrap(text, max(30, shutil.get_terminal_size().columns), subsequent_indent=' ' * indent) or ['']))

def title(o):
    name = NAMES.get(o['code'], words(o['code'])[:1].upper() + words(o['code'])[1:])
    return name if o['code'] in NAMES or o['scope'] == 'operation' else '%s (%s)' % (name, words(o['scope']))

def described(o): # one observation as text
    value = o['value']
    if value is None:
        text = 'not known'
    else:
        text = {True: 'yes', False: 'no'}[value] if isinstance(value, bool) else words(value) if isinstance(value, str) else '%g' % value if isinstance(value, float) else str(value)
        if 'requested' in o:
            text += ' of %g' % o['requested']
        if o.get('unit'):
            text += ' ' + {'dbm': 'dBm', 'db': 'dB'}.get(o['unit'], words(o['unit']))
    notes = [] if o['coverage'] == 'complete' else [o['coverage']]
    if o['evidence'] != 'observed' and value is not None:
        notes.append(o['evidence'])
    if o.get('reason'):
        notes.append(words(o['reason']))
    return text + (' (%s)' % ', '.join(notes) if notes else '')

def when(utc): # in the time of the phone
    if not utc:
        return 'time not known'
    return datetime.datetime.strptime(utc, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M')

# --- the records

def pick(domain=None, source=None, status=None, since=None, until=None, every=False):
    problems = []
    found = session.summaries(ROOT, None if every or any((domain, source, status, since, until)) else NEWEST, problems)
    found = [m for m in found if domain in (None, m['domain']) and source in (None, m['tool']) and status in (None, m['state'])
             and (not since or when(m['start_utc'])[:10] >= since) and (not until or when(m['start_utc'])[:10] <= until)]
    for name, why in problems:
        say('Left out: record %s, %s' % (name[:8], why))
    return found

def show_list(found):
    if not found:
        print('There are no records%s.' % (' yet, or none fits' if os.path.isdir(ROOT) else ': there is no folder ' + ROOT))
    for i, m in enumerate(found, 1):
        line = '%2d  %s  %s  %s, %s' % (i, m['id'][:8], when(m['start_utc']), m['tool'], m['state'])
        if m['coverage'] != 'complete':
            line += ', coverage ' + m['coverage']
        if m['cleanup'] not in ('restored', 'not_required'):
            line += ', ' + CLEANUP[m['cleanup']]
        if m['warnings']:
            line += ', %d warnings' % len(m['warnings'])
        say(line)

def full_id(text): # the first characters are enough
    fits = [name for name in session.ids(ROOT) if name.startswith(text.lower())]
    if len(text) < 4 or len(fits) != 1:
        raise Damaged('there %s %.40s' % ('are several records' if len(text) >= 4 and fits else 'is no record or file', text))
    return fits[0]

def show_record(name, thorough=False):
    m, hardware, observations, problems = session.details(ROOT, name)
    print('\nRecord %s, %s with %s' % (name[:8], m['domain'], m['tool']))
    say('%s%s, %s' % (when(m['start_utc']), '' if m['elapsed_seconds'] is None else ', %g s' % m['elapsed_seconds'], {
        'running': 'still running', 'abandoned': 'ended without a result, for example killed'}.get(m['state'], m['state'])))
    say('Afterwards: ' + CLEANUP[m['cleanup']])
    for text in problems:
        say('WARNING: ' + text)
    for code in m['warnings']:
        say('WARNING: ' + words(code))
    print()
    for o in observations:
        say('%s: %s' % (title(o), described(o)))
    if not observations:
        print('It has no results.')
    if m['artifacts']:
        print('\nFiles:')
    counts = dict.fromkeys(('verified', 'changed', 'missing', 'refused', 'unverifiable'), 0)
    for a in m['artifacts']:
        state = session.file_state(ROOT, a, thorough)
        counts['verified' if state == 'present' else state] += 1
        text = FILES[state]
        if thorough and state == 'present':
            text = 'unchanged' if a['sha256'] else 'same size, no checksum was recorded'
        say('  %s: %s' % (session.plain(a['path'], 200), text))
    known = [(k, v) for k, v in hardware.items() if v[0]]
    if known:
        print('\nWith:')
        for key, (value, source) in known:
            say('  %s: %s (%s)' % (words(key), value, words(source)))
    print()
    if thorough:
        say('Verified: {verified}, changed: {changed}, missing: {missing}, refused: {refused}, '
            'unverifiable: {unverifiable}.'.format(**counts))
        if counts['changed'] or counts['missing'] or counts['refused']:
            return 1
        return 2 if not counts['verified'] or counts['unverifiable'] or problems or m['state'] in ('running', 'abandoned') else 0
    return 0

# --- saved files

def show_file(path):
    r = results.read(path)
    print('\n%s' % session.plain(os.path.basename(os.path.normpath(path)), 200))
    say('%s, from %s, %s' % (r.title, r.source or 'an unknown source', r.when or 'time not known'))
    for code in r.warnings:
        say('WARNING: ' + words(code))
    for o in r.observations:
        say('%s: %s' % (title(o), described(o)))
    if r.format == 'document':
        row = lambda numbers: ', '.join(map(str, numbers)) or 'none'
        say('Data groups that fit their checksum: %s. Not in the folder: %s.' % (row(r.groups.match), row(r.groups.unread)))
        say('Names, numbers and pictures are not shown here. The signature of the issuer was not checked.')
    if r.format == 'capture':
        for i, one in enumerate(r.quality.interfaces, 1):
            if one.longest:
                say('Longest pause on interface %d: %.1f s. That alone does not mean that packets were lost.' % (i, one.longest))
    if r.format == 'bluetooth_assessment':
        for name, (_, value) in r.items.items():
            say('  %s: %s' % (session.plain(name, 200), words(value if isinstance(value, str) else value[0])), 4)
    if r.format == 'apdu_result':
        for step in r.apdu_steps:
            say('  %d: %s, SW %s, %s ms' % (step['ordinal'], words(step['reason']),
                '%04X' % step['status'] if step['status'] is not None else 'not received',
                step['elapsed_ms'] if step['elapsed_ms'] is not None else 'not known'), 4)
    if r.format in ('classic', 'type2') and not path.endswith('.json'):
        print('Its data: dkit mfdread FILE')
    print()

def show_files(domain):
    found = results.catalog(ROOT, domain)
    if not found:
        print('There are no files with a known format in %s.' % ROOT)
    group = None
    for r, size in sorted(found, key=lambda x: (x[0].domain, x[0].format)):
        if group != (r.domain, r.format):
            group = r.domain, r.format
            print('\n%s, %s:' % (r.domain, words(r.format)))
        say('  %s  %s, %s%s' % (session.plain(os.path.relpath(r.path, ROOT), 200), r.title, r.source or 'source not known',
                                '' if r.when else ', time not known'), 4)

# --- two of them

def side(name): # (what it is, the values, complete?) of a record or a file
    if os.path.exists(name):
        r = results.read(name)
        return r, getattr(r, 'partial', False)
    m, _, observations, _ = session.details(ROOT, full_id(name))
    if m['state'] in ('running', 'abandoned'):
        raise Damaged('record %s has no result' % name[:8])
    return (m, observations), m['coverage'] != 'complete'

def compare(first, second):
    (a, cut_a), (b, cut_b) = side(first), side(second)
    if isinstance(a, results.Result) != isinstance(b, results.Result):
        raise Damaged('a record and a file cannot be compared, import the file first')
    if isinstance(a, results.Result):
        out = results.compare(a, b)
        parts = a.items is not None
    else:
        if (a[0]['domain'], a[0]['tool']) != (b[0]['domain'], b[0]['tool']):
            raise Damaged('these records are from different tools: %s and %s' % (a[0]['tool'], b[0]['tool']))
        x, y = results.facts(a[1]), results.facts(b[1])
        out, parts = results.compare_items(x, y), False
    print('\nChanged: %d, the same: %d, only in the first: %d, only in the second: %d, not comparable: %d' % tuple(
        map(len, (out.changed, out.unchanged, out.first, out.second, out.open))))
    mark = lambda name: name + (' (not known if the card gave it)' if name in out.unverified else '')
    for text, names in (('Changed', [mark(n) for n in out.changed]), ('Only in the first', out.first), ('Only in the second', out.second),
                        ('Not comparable', ['%s: %s' % x for x in out.open])):
        if names:
            print('\n%s:' % text)
        for name in names[:200]:
            say('  ' + session.plain(name, 200), 4)
        if len(names) > 200:
            print('  ... and %d more' % (len(names) - 200))
    if (out.first and cut_b) or (out.second and cut_a):
        say('\nOne of them is not complete, so what is missing there may still exist.')
    if parts and out.unverified and not out.changed:
        say('The same bytes, but it is not recorded for all of them that the card gave them.')
    say('\nThis does not show if both are from the same card or device.')

# --- a file becomes a record

def add(path): # only the summary, the file stays where it is
    r = results.read(path)
    if r.format == 'unknown':
        raise Damaged('this format is not supported, so there is nothing to import')
    with session.Session(r.domain, 'reports', ROOT) as s:
        s.hardware = {} # what made the file is not known
        s.observations = r.observations
        s.warnings = [*r.warnings, 'imported_history_unknown']
        if os.path.isfile(path) and os.path.realpath(path).startswith(os.path.realpath(ROOT) + os.sep):
            s.keep(path)
        else:
            s.warn('source_not_in_data_folder')
    if not s.id:
        raise Damaged('the record was not saved')
    print('Imported as record %s. The time of the record is now, not the time of the file.' % s.id[:8])
    return s.id

# --- for others: only what is in this list, nothing that names a person, card, device or place

PRIVATE = re.compile(r'([0-9a-f]{2}[:-]){3,}[0-9a-f]{2}|[0-9a-f]{12,}|(?<!\d)(?!20[2-9]\d[01]\d[0-3]\d(?!\d))\d{7,}|[\\/@]|https?:', re.I) # the date of a build is not private

def public(text): # free text from outside
    text = session.plain(text, 80)
    return '(removed)' if PRIVATE.search(text) else text

def model(name):
    m, hardware, observations, problems = session.details(ROOT, name)
    version = m['tool_version'] # normally the short checksum from tools/install.sh, which looks like an address
    states = []
    for artifact in m['artifacts']:
        state = session.file_state(ROOT, artifact)
        states.append('unverifiable' if state == 'present' and artifact['digest'] != 'known' else state)
    return {'format': 'dkit-report', 'schema_version': 1,
            'run': {'domain': m['domain'], 'tool': m['tool'], 'tool_version': version and (version if re.fullmatch('[0-9a-f]{12}', version) else public(version)), 'start_utc': m['start_utc'],
                    'elapsed_seconds': m['elapsed_seconds'], 'execution': m['state'], 'cleanup': m['cleanup'], 'coverage': m['coverage']},
            'warnings': [*m['warnings'], *(['record_damaged'] if problems else [])],
            'hardware': {k: {'value': public(v), 'evidence_source': source} for k, (v, source) in hardware.items() if v},
            'observations': [{k: o[k] for k in ('code', 'scope', 'coverage', 'evidence', 'value', 'unit', 'requested', 'reason', 'source') if k in o} for o in observations],
            'files': {state: states.count(state) for state in FILES if state in states}}

def page(report): # the same as HTML, without scripts and without anything to load
    e = lambda x: html.escape('' if x is None else str(x), quote=True)
    table = lambda head, rows: '<table><tr>%s</tr>%s</table>' % (''.join('<th>%s</th>' % e(h) for h in head), ''.join(
        '<tr>%s</tr>' % ''.join('<td>%s</td>' % e(c) for c in row) for row in rows))
    run = report['run']
    body = ['<h1>%s with %s</h1>' % (e(run['domain']), e(run['tool'])), table(('Run', ''), [(words(k), v) for k, v in run.items() if v is not None])]
    if report['warnings']:
        body.append('<h2>Warnings</h2><ul>%s</ul>' % ''.join('<li>%s</li>' % e(words(w)) for w in report['warnings']))
    body.append('<h2>Results</h2>' + table(('What', 'Result', 'Code', 'Source'), [(title(o), described(o), o['code'], words(o['source'])) for o in report['observations']]))
    if report['hardware']:
        body.append('<h2>With</h2>' + table(('What', 'Value', 'Known from'), [(words(k), v['value'], words(v['evidence_source'])) for k, v in report['hardware'].items()]))
    body.append('<h2>Files</h2>' + table(('State', 'Number'), [(words(k), v) for k, v in report['files'].items()] or [('none', 0)]))
    return ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
            'content="default-src \'none\'; style-src \'unsafe-inline\'"><meta name="viewport" content="width=device-width"><title>dkit report</title><style>'
            'body{font:16px sans-serif;max-width:60em;margin:1em auto;padding:0 1em;color:#222;background:#fff}table{border-collapse:collapse;width:100%}'
            'th,td{border-bottom:1px solid #ccc;padding:.3em .5em;text-align:left;vertical-align:top;overflow-wrap:anywhere}</style></head><body>\n'
            + '\n'.join(body) + '\n</body></html>\n')

def export(name, form, agreed=False):
    report = model(name)
    if report['run']['execution'] in ('running', 'abandoned'):
        raise Damaged('this record has no result')
    print('\nThis goes into the file:')
    for key, value in report['run'].items():
        say('  %s: %s' % (words(key), value))
    for code in report['warnings']:
        say('  WARNING: ' + words(code))
    for o in report['observations']:
        say('  %s: %s' % (title(o), described(o)))
    for key, value in report['hardware'].items():
        say('  %s: %s' % (words(key), value['value']))
    say('  files: ' + (', '.join('%d %s' % (n, words(k)) for k, n in report['files'].items()) or 'none'))
    say('Not in it: the recordings, their names and places, numbers of cards and addresses of devices. Nothing is sent anywhere.')
    if not agreed and input('Save the redacted report? Type yes: ').strip().lower() != 'yes':
        print('Nothing was saved.')
        return None
    text = json.dumps(report, ensure_ascii=False, indent=1) + '\n' if form == 'json' else page(report)
    path = store.save(os.path.join(ROOT, 'sessions', name, 'report.' + form), text)
    print('Saved: ' + path)
    return path

# --- the menu

def menu():
    found = pick()
    show_list(found)
    say('\nShow session observations and artifact status, compare recorded results, or export a redacted HTML/JSON report.')
    print('Number: Session results\nTwo numbers: Compare results\ne NUMBER: Export report\n'
          'f: Saved captures and dumps\nt: NFC capabilities\nEnter: Exit')
    while True:
        try:
            words_ = input('> ').split()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not words_:
            return
        try:
            if words_ == ['f']:
                show_files(None)
                print('\nInspect a saved file by its absolute path or a path relative to dkit-data.')
                path = input('File path (Enter = back): ').strip()
                if path:
                    show_file(os.path.join(ROOT, path))
                continue
            if words_ == ['t']:
                capabilities()
                continue
            numbers = [w for w in words_ if w != 'e']
            if not 1 <= len(numbers) <= 2 or not all(n.isdecimal() and 1 <= int(n) <= len(found) for n in numbers) or len(words_) > 2:
                print('Type one or two numbers of the list.')
                continue
            ids = [found[int(n) - 1]['id'] for n in numbers]
            if 'e' in words_:
                export(ids[0], 'json' if input('Report format: html or json, Enter = html: ').strip() == 'json' else 'html')
            elif len(ids) == 2:
                compare(*ids)
            else:
                show_record(ids[0])
        except (OSError, Damaged, carddump.Failed) as e:
            say('Not done: %s.' % (getattr(e, 'strerror', None) or e))

def capabilities():
    card_capabilities.show(card_capabilities.collect())
    print('\nSoftware format catalog (does not establish hardware support):')
    for name, known, decoded, _ in results.NFC_TYPES:
        print(name)
        say('  recognized: %s. Read: %s.' % (known, decoded), 4)

def main(args):
    if not args:
        return menu()
    day = lambda text: datetime.date.fromisoformat(text).isoformat()
    p = argparse.ArgumentParser(prog='dkit reports', description='Inspect saved session results and artifacts. Without a command, open the results menu.')
    sub = p.add_subparsers(dest='command', required=True)
    c = sub.add_parser('list', help='list session results, newest first')
    c.add_argument('--domain', choices=session.DOMAINS)
    c.add_argument('--source', help='name of the tool, for example cards')
    c.add_argument('--status', choices=STATES)
    c.add_argument('--since', type=day, metavar='YYYY-MM-DD')
    c.add_argument('--until', type=day, metavar='YYYY-MM-DD')
    c.add_argument('--all', action='store_true', help='not only the newest %d' % NEWEST)
    for name, text in (('show', 'show observations and artifact status for a record or file'), ('verify', 'verify saved artifact checksums for one session')):
        sub.add_parser(name, help=text).add_argument('what', metavar='ID' if name == 'verify' else 'ID|FILE')
    c = sub.add_parser('compare', help='compare observations in two records or two saved files')
    c.add_argument('first')
    c.add_argument('second')
    c = sub.add_parser('export', help='save a redacted HTML or JSON session report')
    c.add_argument('what', metavar='ID')
    c.add_argument('form', choices=('html', 'json'))
    c.add_argument('--yes', action='store_true', help='save the report without the confirmation prompt')
    c = sub.add_parser('files', help='list saved captures and dumps with recognized formats')
    c.add_argument('--domain', choices=session.DOMAINS)
    sub.add_parser('import', help='create a session summary from an existing file').add_argument('what', metavar='FILE')
    sub.add_parser('capabilities', help='inspect NFC backend evidence and software formats')
    o = p.parse_args(args)
    if o.command == 'list':
        show_list(pick(o.domain, o.source, o.status, o.since, o.until, o.all))
    elif o.command == 'files':
        show_files(o.domain)
    elif o.command == 'show' and os.path.exists(o.what):
        show_file(o.what)
    elif o.command in ('show', 'verify'):
        return show_record(full_id(o.what), o.command == 'verify')
    elif o.command == 'import':
        add(o.what)
    elif o.command == 'compare':
        compare(o.first, o.second)
    elif o.command == 'export':
        export(full_id(o.what), o.form, o.yes)
    else:
        capabilities()

if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, Damaged, carddump.Failed) as error:
        sys.exit('Not done: %s.' % (getattr(error, 'strerror', None) or error))
    except (KeyboardInterrupt, EOFError):
        print()
        sys.exit(130)
