# Says what a saved file is and how much it holds, without the hardware that made it. Opens
# files only for reading. A file that is not known is shown with its size and nothing else.
#
# Accepted files:
#   MIFARE Classic   .bin/.mfd with 320, 1024, 2048 or 4096 bytes, and JSON of Proxmark3 "mfc v2", "mfc v3"
#   Type 2           pages of MIFARE Ultralight and NTAG, also with the header of Proxmark3, and JSON "mfu"
#   LF cards         JSON of Proxmark3: t55x7, t5555, EM4205/EM4305, EM4469/EM4569, EM4X50, hitag2, hitags, hitagu
#   DESFire          JSON of Proxmark3 "mfdes v1" and "mfdes v2", and the key checks of Chameleon
#   documents        the folder passport-* of NFC
#   Bluetooth        tables (scans/*.json), reports (bt-*.txt, ble-*.txt) and the evidence of tests
#                    (bluetooth/<run>/assessment.json)
#   captures         PCAP and PCAPNG, see capture.py
import datetime, json, os, re
from lib.bluetooth import assessment, btreport
from lib.cards import apdu, carddump, origins, passport, capture as card_capture, profile, capabilities as card_capabilities
from lib.reports import capture, card_summary
from lib.session import SMALL, Damaged, observation

LF = {'t55x7': 'T55x7', 't5555': 'T5555 (Q5)', 'EM4205/EM4305': 'EM4205 or EM4305', 'EM4469/EM4569': 'EM4469 or EM4569',
      'EM4X50': 'EM4x50', 'hitag2': 'Hitag 2', 'hitags': 'Hitag S', 'hitagu': 'Hitag u'}
HF = {'mfc v2': 'MIFARE Classic', 'mfc v3': 'MIFARE Classic', 'mfu': 'MIFARE Ultralight or NTAG',
      'mfdes v1': 'MIFARE DESFire', 'mfdes v2': 'MIFARE DESFire'}
WHEN = re.compile(r'(?<!\d)(20\d\d)([01]\d)([0-3]\d)-([0-2]\d)([0-5]\d)([0-5]\d)(?!\d)') # a serial number before it can look like a date
BLUETOOTH_LINKS = (187, 201, 251, 254, 256)
BLUETOOTH = ('bluetooth', 'bt-grab', 'nrf52840') # the tools that make tests
GIVEN = {'read', 'observed', 'advertised'} # states that say what the card or device has given
# Software format catalog only. Runtime advertisements and qualification are separate.
NFC_TYPES = (
    ('Type 1', 'yes, by nfcd', 'no', 'no'),
    ('Type 2: NTAG, MIFARE Ultralight', 'yes', 'pages, NFC data, writing', 'simulated tags on the X23'),
    ('Type 3: FeliCa', 'yes, by nfcd', 'no', 'no'),
    ('Type 4: cards with APDUs', 'yes', 'NFC data reading and bounded emulation, bank cards, documents, DESFire keys', 'see versioned qualification'),
    ('Type 5: ISO 15693', 'no', 'no', 'no'))

class Result:
    def __init__(self, path, form, domain, title, source=None, inferred=None):
        self.path, self.format, self.domain, self.title, self.source = path, form, domain, title, source
        self.inferred = inferred # why the format is only a conclusion, or None if the file says it
        self.observations, self.warnings = [], []
        self.when = saved_at(path)
        self.items, self.layout = None, None # {label: (state, value)}, only for formats whose parts can be compared
        self.application_results = []

    def say(self, code, value=None, unit=None, **more):
        more.setdefault('source', 'saved_file')
        self.observations.append(observation(code, value, unit, **more))

    def warn(self, code):
        if code not in self.warnings:
            self.warnings.append(code)

def saved_at(path): # from the name, a file has no other time that can be trusted
    m = WHEN.search(os.path.basename(path)) or WHEN.search(os.path.basename(os.path.dirname(path)))
    return '%s-%s-%s %s:%s' % m.groups()[:5] if m else None

def local_time(utc): # the same form for a file that says it itself
    try:
        return datetime.datetime.strptime(utc, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M')
    except (TypeError, ValueError):
        return None

def source_of(path): # the tool, from where its files are
    name, folder = os.path.basename(path), os.path.basename(os.path.dirname(path))
    for start, tool in (('bt-', 'bluetooth'), ('ble-', 'nrf52840'), ('nfc-', 'nfc'), ('bank-card-', 'nfc'), ('passport-', 'nfc'), ('channel-', 'airodump'),
                        ('pmkid-', 'hcxdumptool'), ('kismet-', 'kismet'), ('MF_', 'chameleon'), ('smart-card-', 'smart-card')):
        if name.startswith(start) and WHEN.search(name):
            return tool
    return {'auto': 'chameleon', 'proxmark3': 'proxmark'}.get(folder)

# --- which file is it?

def classic_like(data): # the access bits of a sector have an inverted copy
    good = [None not in carddump.access(blocks[-1]) for _, blocks in carddump.sectors(data)]
    return len(data) in carddump.CLASSIC and sum(good) * 2 > len(good)

def type2_like(data): # the serial number has two check bytes
    parts = carddump.split_ultralight(data)
    return bool(parts) and carddump.xor(parts[1][0]) == 0x88 and carddump.xor(parts[1][1] + parts[1][2][:1]) == 0

def json_kind(value):
    if isinstance(value, dict):
        kind = value.get('FileType')
        if value.get('Created') == 'proxmark3' and isinstance(kind, str):
            if kind in LF:
                return 'pm3_lf', 'rfid', LF[kind] + ', 125 kHz'
            if kind in HF:
                return {'mfc': 'classic', 'mfu': 'type2', 'mfd': 'desfire'}[kind[:3]], 'rfid', HF[kind]
            return 'pm3_other', 'rfid', 'Proxmark3 file "%s", its contents are not supported' % carddump.text_of(kind.encode()[:30])
        if value.get('format') == assessment.FORMAT:
            return 'bluetooth_assessment', 'bluetooth', 'Bluetooth test'
        if value.get('format') == apdu.FORMAT:
            return 'apdu_result', 'nfc', 'APDU exchange result'
        if value.get('format') == card_capture.FORMAT:
            return 'card_capture', 'nfc', 'card capture'
        if value.get('format') == profile.FORMAT:
            return 'nfc_profile', 'nfc', 'emulator profile'
        if value.get('format') == 'dkit-nfc-capabilities':
            return 'nfc_capabilities', 'nfc', 'NFC capability evidence'
        if isinstance(value.get('devices'), list) and isinstance(value.get('source'), str) and isinstance(value.get('start'), (int, float)):
            return 'bluetooth_table', 'bluetooth', 'Bluetooth table'
    if isinstance(value, list) and value and all(isinstance(a, dict) and isinstance(a.get('records'), (list, dict)) and 'aid' in a for a in value):
        return 'payment_card', 'nfc', 'bank card'
    return None

def first_link(data): # the link type in the header of a PCAP file. PCAPNG has it later, that is only known after reading
    order = 'big' if data[:1] == b'\xa1' else 'little'
    return None if data[:4] == b'\n\r\r\n' else int.from_bytes(data[20:24], order)

def identify(path): # (Result without contents, the contents as far as they are needed)
    if os.path.isdir(path):
        names = [n for n in os.listdir(path) if re.fullmatch(r'(DG([1-9]|1[0-6])|SOD)\.bin', n)]
        if not names:
            raise Damaged('this folder is no saved document')
        return Result(path, 'document', 'nfc', 'passport or identity card', 'nfc'), names
    source = source_of(path)
    if not os.path.isfile(path):
        raise Damaged('it is no file')
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        data = f.read(min(size, 1 << 16))
        if capture.is_capture(data):
            return Result(path, 'capture', 'bluetooth' if first_link(data) in BLUETOOTH_LINKS else 'wifi', 'recording of packets', source), None
        if size <= SMALL:
            data += f.read()
    if size <= SMALL:
        if data[:1] in (b'{', b'['):
            try:
                value = json.loads(data.decode('utf-8'))
                kind = json_kind(value)
            except (ValueError, RecursionError):
                kind = None
            if kind:
                made = 'proxmark' if isinstance(value, dict) and value.get('Created') == 'proxmark3' else source
                r = Result(path, *kind, made)
                if r.format in ('bluetooth_assessment', 'apdu_result'):
                    allowed = BLUETOOTH if r.format == 'bluetooth_assessment' else ('nfc', 'chameleon')
                    r.source = value.get('tool') if value.get('tool') in allowed else None
                    r.when = local_time(value.get('start_utc'))
                return r, value
        elif data[:10] == b'Bluetooth ':
            text = data.decode('utf-8', 'replace')
            if btreport.is_report(text):
                return Result(path, 'bluetooth_report', 'bluetooth', 'report about a Bluetooth device', source), text
        elif data[:5] == b'Card ' and path.endswith('.txt') and re.match(rb'Card [0-9A-F]+\n(  )?(sector|Card, key|Application)', data):
            return Result(path, 'key_check', 'rfid', 'checked keys of a card', source or 'chameleon'), data.decode('utf-8', 'replace')
        elif size in carddump.CLASSIC and (origins.load(path, data)[0] or classic_like(data)):
            why = None if origins.load(path, data)[0] else 'valid_sector_ends'
            return Result(path, 'classic', 'rfid', carddump.CLASSIC[size][0], source, why), data
        elif type2_like(data):
            return Result(path, 'type2', 'rfid', 'MIFARE Ultralight or NTAG', source, 'valid_check_bytes'), data
    return Result(path, 'unknown', None, 'not a supported format', source), None

# --- the contents

def blocks_of(value): # the numbered blocks of a Proxmark3 file, a damaged one is None
    found = value.get('blocks')
    out = {}
    for number, text in (found.items() if isinstance(found, dict) else ()):
        if number.isdecimal() and len(number) < 5:
            out[int(number)] = bytes.fromhex(text) if isinstance(text, str) and re.fullmatch('([0-9A-Fa-f]{2})+', text) else None
    return dict(sorted(out.items()))

def classic(r, value):
    kinds, damaged = None, 0
    if isinstance(value, dict): # "??" for bytes that Proxmark3 did not read becomes None
        blocks = blocks_of(value)
        size = 16 * (max(blocks) + 1 if blocks else 0)
        if size not in carddump.CLASSIC:
            r.warn('unknown_layout')
            r.say('classic.blocks_saved', len(blocks), 'blocks', scope='card', coverage='unknown', reason='unknown_layout')
            return
        damaged = sum(not b or len(b) != 16 for b in blocks.values()) + size // 16 - len(blocks)
        data = b''.join(b if b and len(b) == 16 else bytes(16) for b in (blocks.get(i) for i in range(size // 16)))
        lost = {i for i in range(size // 16) if not blocks.get(i) or len(blocks[i]) != 16}
        kinds = [k for i in range(size // 16) for k in ['unread' if i in lost else 'unknown'] * 16]
        r.title = carddump.CLASSIC[size][0]
    else:
        data = value
        kinds, why = origins.load(r.path, data)
        if why:
            r.warn('origins_not_usable')
        kinds = kinds or ['unknown'] * len(data)
    r.layout, r.items = 'classic_%d' % len(data), {}
    for first, blocks in carddump.sectors(data):
        for i, block in enumerate(blocks):
            number, at = first + i, (first + i) * 16
            parts = (('key A', 0, 6), ('access bits', 6, 10), ('key B', 10, 16)) if i == len(blocks) - 1 else (('', 0, 16),)
            for name, a, b in parts:
                found = set(kinds[at + a:at + b])
                state = next(k for k in ('unread', 'unknown', 'reconstructed', 'read') if k in found)
                r.items[('block %d %s' % (number, name)).strip()] = state, block[a:b]
    total, unread = len(data) // 16, sum(kinds[i + 6:i + 10] != ['read'] * 4 for i in range(0, len(data), 16)) # keys at the end of a sector never count
    if 'unknown' in kinds:
        r.say('classic.blocks_saved', total - damaged, 'blocks', scope='card', requested=total, coverage='unknown', reason='origins_not_recorded')
    else:
        r.say('classic.blocks_read', total - unread, 'blocks', scope='card', requested=total, **(
            {'coverage': 'partial', 'reason': 'blocks_not_readable'} if unread else {}))

def type2(r, value):
    if isinstance(value, dict):
        blocks = blocks_of(value)
        pages = [blocks.get(i) for i in range(max(blocks) + 1)] if blocks else []
        name, total = 'MIFARE Ultralight or NTAG', None
    else:
        header, pages = carddump.split_ultralight(value)
        name, total = carddump.ultralight_type(header, pages)
        r.title = name
    r.items = {'page %d' % i: ('unknown', page) if page and len(page) == 4 else ('unread', b'') for i, page in enumerate(pages)}
    r.layout = 'type2_%s' % (total or len(pages))
    good = sum(state != 'unread' for state, _ in r.items.values())
    if total and good < total:
        r.say('type2.pages_saved', good, 'pages', scope='card', requested=total, coverage='partial', reason='pages_missing')
    else:
        r.say('type2.pages_saved', good, 'pages', scope='card', coverage='unknown', reason='origins_not_recorded')

def low_frequency(r, value):
    blocks = blocks_of(value)
    good = sum(bool(b) for b in blocks.values())
    r.say('lf.blocks_saved', good, 'blocks', scope='card', coverage='unknown', reason='origins_not_recorded')
    card = value.get('Card') if isinstance(value.get('Card'), dict) else {}
    r.say('lf.config_saved', any(isinstance(card.get(k), str) for k in ('ConfigBlock', 'Config', 'Configuration')), scope='card')

def desfire(r, value):
    card = value.get('Card') if isinstance(value.get('Card'), dict) else {}
    for code, unit, names in (('desfire.version_saved', None, ('VersionHW', 'VersionSW')), ('desfire.applications', 'applications', ())):
        if names:
            r.say(code, all(isinstance(card.get(n), str) for n in names), unit, scope='card')
            continue
        apps = value.get('Applications')
        if isinstance(apps, dict):
            r.say(code, len(apps), unit, scope='card')
        else:
            r.say(code, None, scope='card', coverage='unavailable', reason='refused_by_card' if card.get('AppListRefused') else 'not_in_file')

def key_check(r, text):
    lines = [line for line in text.split('\n')[1:] if ': ' in line or ' key ' in line]
    r.say('keys.checked', len(lines), 'keys', scope='card')
    r.say('keys.known', sum(not line.endswith('lists') for line in lines), 'keys', scope='card')

def payment(r, value): # only how much there is, never what it says
    r.say('payment.applications', len(value), 'applications', scope='card')
    r.say('payment.records', sum(len(a['records']) for a in value), 'records', scope='card')
    card_summary.observations(r, card_summary.payment_applications(value))

def document(r, names):
    files = {}
    for name in names:
        with open(os.path.join(r.path, name), 'rb') as f:
            files[0 if name == 'SOD.bin' else int(name[2:-4])] = f.read(SMALL)
    listed = sorted(passport.signed_hashes(files.get(0, b''))[1])
    doc = passport.Document(listed or sorted(n for n in files if n), not listed)
    doc.files = files
    r.groups, r.listed = passport.compare(doc), listed
    checked, open_ = len(r.groups.match) + len(r.groups.mismatch), len(r.groups.unread) + len(r.groups.no_reference)
    if listed:
        r.say('document.groups_listed', len(listed), 'groups', scope='document')
    else:
        r.say('document.groups_listed', None, scope='document', coverage='unavailable', reason='no_usable_checksum_list')
    r.say('document.groups_saved', sum(n > 0 for n in files), 'groups', scope='document')
    r.say('document.groups_compared', checked, 'groups', scope='requested_groups', requested=checked + open_, **(
        {'coverage': 'partial' if checked else 'unavailable', 'reason': 'groups_missing' if r.groups.unread else 'no_usable_checksum_list'} if open_ else {}))
    if checked:
        r.say('document.mismatches', len(r.groups.mismatch), 'groups', scope='compared_groups')
    if r.groups.mismatch:
        r.warn('document_mismatch')

def table(r, value):
    devices = [d for d in value['devices'] if isinstance(d, dict)]
    r.say('scan.devices', len(devices), 'devices', scope='surroundings')
    r.say('scan.named', sum(bool(d.get('name')) for d in devices), 'devices', scope='surroundings')
    if isinstance(value.get('end'), (int, float)) and value['end'] >= value['start']:
        r.say('scan.seconds', value['end'] - value['start'], 'seconds', scope='surroundings')

def bluetooth(r, text):
    report = btreport.parse(text)
    more = {} if report.complete else {'coverage': 'partial', 'reason': 'report_not_complete'}
    if report.encrypted:
        r.warn('connection_was_encrypted')
    r.items, r.layout, r.partial = {btreport.label(k): v for k, v in report.items.items()}, 'bluetooth_report', not report.complete
    r.say('gatt.services', report.services, 'services', scope='device', **more)
    r.say('gatt.values_read', report.values, 'values', scope='device', requested=report.values + report.locked, **more)
    r.say('gatt.advertised', sum(k[0] == 'announced' for k in report.items), 'fields', scope='device')

def test(r, value): # the verdicts can be compared, but only with a run that expected the same
    assessment.check(value)
    r.title = 'Bluetooth test: %s over %s' % (value['scenario'], value['transport'])
    r.items, r.layout, r.partial = assessment.parts(value), assessment.layout(value), value['coverage'] != 'complete'
    r.observations += assessment.observations(value, 'saved_file')
    if value['cleanup']['status'] in ('failed', 'unknown', 'pending'):
        r.warn('cleanup_' + value['cleanup']['status'])

def apdu_result(r, value):
    apdu.check(value)
    r.title = 'APDU exchange: %s (%s)' % (value['execution'], value['backend'])
    r.apdu_steps = value['steps']
    r.partial = value['coverage'] != 'complete'
    r.observations += apdu.observations(value)
    # Commands are private and are deliberately absent from the result. Comparing
    # byte positions or status sequences cannot establish equivalent requests.
    if r.partial:
        r.warn('apdu_exchange_incomplete')

def packets(r, _):
    try:
        q = r.quality = capture.quality(r.path)
    except capture.Damaged as e:
        raise Damaged(str(e)) from None
    if any(i.link in BLUETOOTH_LINKS for i in q.interfaces):
        r.domain = 'bluetooth'
    r.title = '%s with %s' % (q.format.upper(), ', '.join(dict.fromkeys(capture.LINKS.get(i.link, 'link type %d' % i.link) for i in q.interfaces)) or 'no interface')
    tail = {'coverage': 'partial', 'reason': 'file_%s' % q.tail} if q.tail else {}
    if q.tail:
        r.warn('file_' + q.tail)
    r.say('capture.packets', q.packets, 'packets', scope='file', **tail)
    r.say('capture.interfaces', len(q.interfaces), 'interfaces', scope='file', **tail)
    r.say('capture.packets_shortened', q.shortened, 'packets', scope='file', **tail)
    if q.seconds is None:
        r.say('capture.seconds', None, scope='file', coverage='unavailable', reason='no_times')
    else:
        r.say('capture.seconds', round(q.seconds, 3), 'seconds', scope='file', **(tail or ({'coverage': 'partial', 'reason': 'packets_without_time'} if q.untimed else {})))
        r.say('capture.times_backwards', sum(i.backwards for i in q.interfaces), 'steps', scope='file', **tail)
        r.say('capture.pauses', sum(i.pauses for i in q.interfaces), 'pauses', scope='file', **tail)
    count, known = q.dropped
    if count is None:
        r.say('capture.dropped', None, scope='file', coverage='unavailable', evidence='unknown', reason='no_counters')
    else:
        r.say('capture.dropped', count, 'packets', scope='file', **({} if known and not tail else {'coverage': 'partial', 'reason': 'not_for_all_interfaces' if not known else tail['reason']}))
    units = {}
    for i in q.interfaces:
        for unit, (low, high, total, n) in i.signal.items():
            units.setdefault(unit, []).append((low, high, total, n))
    for unit, parts in units.items(): # dB and dBm are never put together
        n = sum(p[3] for p in parts)
        more = {} if n == q.packets and not tail else {'coverage': 'partial', 'reason': 'not_for_all_packets'}
        for name, number in (('lowest', min(p[0] for p in parts)), ('highest', max(p[1] for p in parts)), ('mean', round(sum(p[2] for p in parts) / n, 1))):
            r.say('capture.signal_' + name, number, unit.lower(), scope='signal_in_' + unit.lower(), **more)
    if not units:
        r.say('capture.signal_mean', None, scope='signal', coverage='unavailable', reason='not_in_file')

def captured_card(r, _):
    value = card_capture.load(r.path)
    r.card_capture, r.when = value, local_time(value['acquired_at'])
    r.source = value['backend']['id'] if value['backend']['id'] in ('nfcd', 'pcsc', 'chameleon', 'proxmark') else None
    r.partial = value['coverage'] != 'complete'
    more = {} if not r.partial else {'coverage': value['coverage'], 'reason': 'requested_scope_incomplete'}
    r.say('capture.objects_read', len(value['read']), 'objects', scope='requested_scope', requested=len(value['requested']), **more)
    r.say('capture.artifacts_verified', len(value['artifacts']), 'files', scope='local_integrity')
    r.say('capture.coverage', value['coverage'], scope='requested_scope', **more)
    card_summary.observations(r, card_summary.capture_applications(value))


def saved_profile(r, _):
    value = profile.load(r.path)
    r.profile = value
    r.say('profile.synthetic', value['synthetic'], scope='profile')
    r.say('profile.commands', len(value['commands']), 'commands', scope='declared_subset')
    r.say('profile.missing_objects', len(value['missing']), 'objects', scope='declared_subset')
    r.say('profile.revision', value['revision'], scope='profile')
    r.say('profile.activated', None, scope='profile', coverage='unavailable', reason='saved_intent_only')


def saved_capabilities(r, _):
    value = card_capabilities.check(card_capture.read_json(r.path))
    r.say('capabilities.advertised', sum(item['status'] == 'supported' for item in value['capabilities']), 'capabilities')
    r.say('capabilities.qualified', sum(item['qualified'] for item in value['capabilities']), 'capabilities')
    r.say('capabilities.unknown', sum(item['status'] == 'unknown' for item in value['capabilities']), 'capabilities')


READERS = {'classic': classic, 'type2': type2, 'pm3_lf': low_frequency, 'desfire': desfire, 'key_check': key_check, 'payment_card': payment,
           'document': document, 'bluetooth_table': table, 'bluetooth_assessment': test, 'bluetooth_report': bluetooth, 'capture': packets,
           'apdu_result': apdu_result, 'card_capture': captured_card, 'nfc_profile': saved_profile, 'nfc_capabilities': saved_capabilities}

def read(path):
    """The Result of a file, Damaged if it is not what it says"""
    r, contents = identify(path)
    if r.format in READERS:
        try:
            READERS[r.format](r, contents)
        except (KeyError, TypeError, AttributeError, IndexError, ValueError) as e:
            raise e if isinstance(e, Damaged) else Damaged('its contents are damaged') from None
        r.say('file.format', r.format, scope='file', **({'evidence': 'inferred', 'reason': r.inferred} if r.inferred else {}))
    else:
        r.say('file.format', None, scope='file', coverage='unsupported', reason='format_not_supported')
        size = os.path.getsize(path)
        r.say('file.size', size, 'bytes', scope='file')
    return r

# --- two of them

def facts(observations): # {label: (state, value, unit)}
    out = {}
    for o in observations:
        out.setdefault('%s (%s)' % (o['code'], o['scope']), (o['coverage'] if o['value'] is not None else 'unavailable', o['value'], o.get('unit')))
    return out

class Comparison:
    def __init__(self):
        self.changed, self.unchanged, self.first, self.second, self.open = [], [], [], [], [] # open: [(label, why)]
        self.unverified = set() # both have a value, but it is not known if the card gave it

def compare_items(a, b): # {label: (state, value)}: what cannot be compared is said, never guessed
    out = Comparison()
    for name in dict.fromkeys([*a, *b]):
        if name not in b:
            out.first.append(name)
        elif name not in a:
            out.second.append(name)
        elif a[name][0] in ('unread', 'unavailable') or b[name][0] in ('unread', 'unavailable'):
            which = [n for n, x in (('the first', a), ('the second', b)) if x[name][0] in ('unread', 'unavailable')]
            out.open.append((name, 'no value in ' + ' and '.join(which)))
        elif a[name][2:] != b[name][2:]:
            out.open.append((name, 'different units'))
        else:
            (out.unchanged if a[name][1] == b[name][1] else out.changed).append(name)
            if not {a[name][0], b[name][0]} <= GIVEN | {'complete', 'partial'}:
                out.unverified.add(name)
    return out

def compare(a, b): # two Results: a Comparison, or Damaged with the reason why it makes no sense
    if a.format == b.format == 'card_capture':
        comparison = card_capture.compare(a.card_capture, b.card_capture)
        if not comparison['comparable']:
            raise Damaged('the captures have different applications, requested scopes or radio technologies')
        out = Comparison()
        out.changed = comparison['changed']
        out.open = [(key, 'dynamic, unknown, missing or incomplete observation') for key in comparison['uncompared']]
        out.open += [(key, 'coverage changed') for key in comparison['coverage_changes'] if key not in comparison['uncompared']]
        out.unchanged = sorted((set(a.card_capture['read']) & set(b.card_capture['read'])) - set(out.changed) - set(comparison['uncompared']))
        return out
    if a.format in ('nfc_profile', 'nfc_capabilities') or b.format in ('nfc_profile', 'nfc_capabilities'):
        raise Damaged('saved profiles and capability advertisements are not observed card contents')
    if a.format == 'apdu_result' or b.format == 'apdu_result':
        raise Damaged('APDU summaries do not establish that the same commands were sent; compare the private journals')
    if a.format != b.format or a.format not in READERS:
        raise Damaged('these are different or unsupported formats: %s and %s' % (a.title, b.title))
    if a.layout != b.layout and a.format == 'bluetooth_assessment':
        raise Damaged('these tests expected different things: %s and %s' % (a.layout, b.layout))
    if a.layout != b.layout:
        raise Damaged('the cards have a different layout: %s and %s' % (a.title, b.title))
    return compare_items(a.items, b.items) if a.items is not None else compare_items(facts(a.observations), facts(b.observations))

# --- all saved files

def catalog(root, domain=None): # [(Result without contents, size)], what has a known format, by its time and name
    out, runs = [], []
    try:
        runs = sorted(os.path.join('bluetooth', e.name) for e in os.scandir(os.path.join(root, 'bluetooth')) if e.is_dir(follow_symlinks=False))
    except OSError:
        pass
    for base in ('captures', 'auto/captures'):
        try:
            for entry in os.scandir(os.path.join(root, base)):
                if entry.is_dir(follow_symlinks=False) and card_capture.HEX_ID.fullmatch(entry.name):
                    runs.append(os.path.join(base, entry.name))
        except OSError:
            pass
    for folder in ('', 'auto', 'proxmark3', 'scans', 'profiles', *runs):
        try:
            entries = sorted(os.scandir(os.path.join(root, folder)), key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            if e.is_symlink() or e.name.endswith('.meta.json') or e.is_dir() and not e.name.startswith('passport-'):
                continue
            try:
                r = identify(e.path)[0]
            except (OSError, Damaged):
                continue
            if r.format != 'unknown' and domain in (None, r.domain):
                out.append((r, 0 if e.is_dir() else e.stat().st_size))
    return sorted(out, key=lambda x: (x[0].when or '', x[0].path), reverse=True)
