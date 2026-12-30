# The part of nfc.sh that talks to the NFC service nfcd: waits for a card, says what it is, reads
# tags, bank cards and passports, sends APDUs
import argparse, contextlib, glob, json, os, pathlib, re, signal, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])) # the folder above apps and lib
try:
    from gi.repository import Gio, GLib
    DBusError = GLib.Error
except ImportError:
    Gio = GLib = None
    class DBusError(Exception):
        pass
from lib import store
from lib.cards import apdu, capture, chameleon_transport, desfire, document_auth, emv, ndef, nfc_capabilities, nfc_capture, nfc_host, nfc_lifecycle, nfc_menu, nfc_profiles, nfc_reader, nfc_apdu, nfc_commands, passport, plus, profile as profiles, type4, nfc_read, type4_reader, type4_relay, type4_relay_runtime
from lib.cards.apdu import parse
from lib.session import Session, closed

NFCD = 'org.sailfishos.nfc.daemon'
OUT = os.environ.get('OUT') or os.path.expanduser('~/dkit-data')
KINDS = {1: 'Type 1', 2: 'Type 2, for example NTAG or MIFARE Ultralight', 4: 'Type 3, FeliCa',
         8: 'ISO 14443-4, type A', 16: 'ISO 14443-4, type B', 32: 'another NFC device'}
CODES = {1: 'type_1', 2: 'type_2', 4: 'type_3_felica', 8: 'iso14443_4_a', 16: 'iso14443_4_b', 32: 'nfc_device'}
APPS = (('payment card', b'2PAY.SYS.DDF01'), ('passport or ID card', bytes.fromhex('A0000002471001')),
        ('NDEF tag', bytes.fromhex('D2760000850101')), ('MIFARE DESFire', bytes.fromhex('D2760000850100')),
        ('FIDO security key', bytes.fromhex('A0000006472F0001')))
BRANDS = {'A000000003': 'Visa', 'A000000004': 'Mastercard', 'A000000025': 'American Express',
          'A000000065': 'JCB', 'A000000152': 'Discover', 'A000000333': 'UnionPay', 'A000000658': 'Mir'}
STATUS = {0x9000: 'OK', 0x6700: 'wrong length', 0x6982: 'not allowed without authentication',
          0x6985: 'not allowed now', 0x6A80: 'wrong data', 0x6A81: 'not supported', 0x6A82: 'not found',
          0x6A86: 'wrong P1 or P2', 0x6B00: 'wrong P1 or P2', 0x6D00: 'unknown command', 0x6E00: 'unknown class'}

bus = None
power_owner = None

class Unavailable(RuntimeError):
    pass

def nfc(path, interface, method, args=None, *, timeout_ms=None):
    global bus
    bus = bus or Gio.bus_get_sync(Gio.BusType.SYSTEM)
    timeout = apdu.remaining_ms()
    if timeout_ms is not None:
        timeout = min(timeout, max(1, timeout_ms))
    return bus.call_sync(NFCD, path, 'org.sailfishos.nfc.' + interface, method, args, None, 0, timeout, None).unpack()

def transmit(tag, cla, ins, p1, p2, data=b'', le=0):
    def send():
        reply, sw1, sw2 = nfc(tag, 'IsoDep', 'Transmit', GLib.Variant('(yyyyayu)', (cla, ins, p1, p2, data, le)))
        return bytes(reply) + bytes((sw1, sw2))
    response = apdu.exchange(apdu.encode(cla, ins, p1, p2, data, le), send)
    return response[:-2], int.from_bytes(response[-2:], 'big')

def sender(tag, *, logical=True): # for the libraries: one APDU, the answer with its two status bytes
    def send(command):
        reply, status = transmit(tag, *parse(command.hex()))
        return reply + status.to_bytes(2, 'big')
    return (lambda command: apdu.logical(command, send)) if logical else send

def save(name, data): # a new file only for its owner, it can hold personal data
    return store.save(os.path.join(OUT, name), data)

def now():
    return time.strftime('%Y%m%d-%H%M%S')

def yes(question):
    return input(question + ' y/N: ').strip().lower() == 'y'

def here():
    state = nfc('/nfc0', 'Adapter', 'GetAll')
    return state[5], state[6]

# --- NTAG and MIFARE Ultralight

class Type2: # a tag whose connection may break off: then it is found again by its serial number
    def __init__(self, path):
        self.path = path
        self.serial = bytes(nfc(path, 'TagType2', 'GetSerial')[0])

    def find(self):
        end = time.time() + 2
        while time.time() < end:
            time.sleep(0.1)
            try:
                for path in here()[1]:
                    if bytes(nfc(path, 'TagType2', 'GetSerial')[0]) == self.serial:
                        self.path = path
                        return
            except DBusError: # it was lost at this moment
                pass

    def call(self, method, page, args): # the same command again is harmless
        for tries in range(5, -1, -1):
            try:
                answer = nfc(self.path, 'TagType2', method, args)[0]
                if (answer if method == 'Write' else len(answer)) == (4 if method == 'Write' else 16):
                    return answer
            except DBusError:
                if not tries:
                    raise
            self.find()
        raise ValueError('the tag refuses page %d, it may be locked' % page)

def read_pages(tag, page): # four pages of 4 bytes
    data = bytes(tag.call('Read', page, GLib.Variant('(uu)', (0, page))))
    return [data[i:i + 4] for i in range(0, 16, 4)]

def write_page(tag, page, data):
    tag.call('Write', page, GLib.Variant('(uuay)', (0, page, data)))

def read_tag(tag, pages=None): # all pages. After the last one a tag goes on with page 0, a page past the end would end the connection
    pages = [] if pages is None else pages # a list of the caller keeps what was read before an error
    pages += read_pages(tag, 0)
    first = pages[:3]
    while len(pages) < 256:
        start = len(pages) - 1
        four = read_pages(tag, start)
        for i in range(1, 4):
            if four[i:] == first[:4 - i] and read_pages(tag, start + i - 1)[1:] == first:
                return pages
            if len(pages) == start + i:
                pages.append(four[i])
    return pages

def show_ndef(message, problem=None, s=None): # message None: there is no field. A problem is shown beside what was read
    found, damage = ndef.records(message or b'')
    problem = problem or damage
    for record in found:
        print('\n'.join(ndef.describe(record)))
    if problem:
        print('WARNING: the NFC data is not complete: %s.' % problem)
        if found:
            print('Only the records before that are shown.')
    elif message is None:
        print('There is no field for NFC data on it.')
    elif not found or [r[0] for r in found] == [0]:
        print('The field for NFC data is empty.')
    if s:
        s.observe('ndef.records', len(found) if message is not None or not problem else None, 'records', scope='ndef_field', source='ndef_reader',
                  **({'coverage': 'partial' if found else 'unknown', 'reason': problem.code} if problem else
                     {} if message is not None else {'coverage': 'unavailable', 'reason': 'no_ndef_field'}))
        if problem:
            s.warn('ndef_incomplete')

def write_ndef(tag, pages, record):
    area = b''.join(pages[4:4 + pages[3][2] * 2])
    start = ndef.find(area).start
    new = area[:start] + ndef.field(ndef.message(*record))
    if len(new) > len(area) + 1: # the end mark may be missing on a full tag
        raise ValueError('it needs %d bytes, the tag has %d' % (len(new) - start, len(area) - start))
    new = new[:len(area)]
    split = lambda d: [d[i:i + 4].ljust(4, b'\0') for i in range(0, len(d), 4)]
    new, empty, first = split(new), split(area[:start] + b'\x03\0\xfe'), start // 4
    # first an empty field, its real length last: if the tag is taken away too early, it has no half data
    order = [(i, empty[i]) for i in range(first, len(empty))] + [(i, new[i]) for i in range(len(empty), len(new))]
    order += [(i, new[i]) for i in range(min(len(empty), len(new)) - 1, first - 1, -1)]
    for i, data in order:
        write_page(tag, 4 + i, data)
    for i in range(first, len(new), 4):
        if read_pages(tag, 4 + i)[:len(new) - i] != new[i:i + 4]:
            raise ValueError('the tag has other data than written, it may be locked')

def ask_record():
    print('  1  link\n  2  text\n  3  Wi-Fi network')
    n = input('Enter = back: ').strip()
    if n == '1':
        url = input('Link: ').strip()
        return ndef.link(url if ':' in url or not url else 'https://' + url) if url else None
    if n == '2':
        words = input('Text: ')
        return ndef.text(words) if words else None
    if n == '3':
        name = input('Name of the network: ')
        password = input('Password, Enter = open network: ') if name else ''
        if password and not 8 <= len(password) <= 63:
            raise ValueError('a Wi-Fi password has 8 to 63 characters')
        return ndef.wifi(name, password) if name else None
    return None

def tag_menu(tag, s=None):
    pages, lost = [], None
    try:
        read_tag(tag, pages)
    except (DBusError, ValueError) as e:
        lost = e
    path = nfc_capture.type2(OUT, pages, bool(lost), s)
    if lost: # its size would make the file look like another kind of tag
        print('WARNING: reading stopped after %d pages. The partial capture is saved: %s' % (len(pages), path))
    else:
        print('%d pages read. Saved: %s' % (len(pages), path))
        print('The icon Card dumps shows its locks and settings.')
    if s:
        s.observe('tag.pages_read', len(pages), 'pages', scope='readable_pages', source='type2_reader',
                  **({'coverage': 'partial', 'reason': 'read_interrupted'} if lost else {}))
    if len(pages) < 4:
        raise lost or ValueError('the tag header is incomplete')
    if pages[3][0] != 0xE1:
        print('It is not prepared for NFC data.')
    elif pages[3][1] >> 4 != 1:
        print('Its NFC data has the format %d.%d, which this tool does not know.' % (pages[3][1] >> 4, pages[3][1] & 15))
        if s:
            s.observe('ndef.records', None, 'records', scope='ndef_field', coverage='unsupported', reason='unknown_format', source='ndef_reader')
    else:
        area = b''.join(pages[4:4 + pages[3][2] * 2])
        field = ndef.find(area, len(area) == pages[3][2] * 8)
        show_ndef(field.message, field.problem, s)
        if pages[3][3] & 15:
            print('It is read only.')
        elif not lost:
            if s:
                s.end()
            write_menu(tag)
    if lost:
        raise lost

def write_menu(tag):
    while input('\nw = write a link, a text or Wi-Fi, Enter = next card: ').strip().lower() == 'w':
        try:
            record = ask_record()
            if not record or not yes('This replaces the NFC data on the tag. Hold it still. Continue?'):
                continue
            write_ndef(tag, read_tag(tag), record)
            print('Written and checked.')
        except ValueError as e:
            print('Not written: %s.' % e)

# --- bank cards and passports

def bank_card(send, s=None, discovery=None):
    print(emv.INSPECTION_NOTICE, flush=True)
    apps = emv.read_card(send) if discovery is None else [app for name in discovery['names']
                                                        if (app := emv.read_application(send, name)) is not None]
    if discovery is not None:
        for app in apps:
            app['discovery'] = {key: value for key, value in discovery.items() if key != 'names'}
    for app in apps:
        print('%s, card %s, valid until %s, %d records' % (ndef.clean(app['label']) or app['aid'], emv.masked(app['number']),
            app['expiry'][2:] + '/' + app['expiry'][:2] if app['expiry'] else '-', len(app['records'])))
        if app.get('coverage') == 'partial':
            print('  Partial read: ' + ', '.join(dict.fromkeys(x['reason'] for x in app['issues'])))
        if app['payments'] is None:
            print('  The card shows no list of payments.')
        else:
            print('  Payments: %d' % len(app['payments']))
            for line in app['payments']:
                print('    ' + ndef.clean(', '.join('%s %s' % x for x in line.items())))
    if s:
        partial = (discovery is not None and (discovery['coverage'] == 'partial' or len(apps) != len(discovery['names']))) or any(app.get('coverage') == 'partial' for app in apps)
        s.observe('payment.applications', len(apps), 'applications', scope='card', source='card_reader',
                  **({'coverage': 'partial', 'reason': 'emv_read_incomplete'} if partial else {}))
    if apps and yes('Save everything, with the full card number?'):
        path = nfc_capture.payment(OUT, apps, discovery, s)
        print('Saved: ' + path)

def day(text): # as YYMMDD
    text = text.strip()
    m = re.fullmatch(r'(\d\d?)\.(\d\d?)\.(?:\d\d)?(\d\d)', text)
    text = '%s%02d%02d' % (m[3], int(m[2]), int(m[1])) if m else text
    if not re.fullmatch(r'\d\d(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])', text):
        raise ValueError('a date is written as DD.MM.YYYY or YYMMDD')
    return text

def report_document(doc, result, s, authentication=None): # only summary outcomes, no document contents
    checked, open_ = len(result.match) + len(result.mismatch), len(result.unread) + len(result.no_reference)
    reason = '_'.join(['%d_unread' % len(result.unread)] * bool(result.unread) + ['%d_without_reference' % len(result.no_reference)] * bool(result.no_reference))
    s.observe('document.groups_compared', checked, 'groups', scope='requested_groups', requested=len(doc.requested), source='document_summary',
              **({'coverage': 'partial' if checked else 'unavailable', 'reason': reason or 'nothing_requested'} if open_ or not checked else {}))
    s.observe('document.mismatches', len(result.mismatch) if checked else None, 'groups', scope='compared_groups', source='document_summary',
              **({} if checked else {'coverage': 'unavailable', 'reason': 'nothing_compared'}))
    s.observe('document.group_list', 'assumed' if doc.assumed else 'advertised', scope='document', source='document_summary',
              **({'evidence': 'inferred', 'coverage': 'unknown', 'reason': 'list_not_readable'} if doc.assumed else {}))
    if authentication is None:
        s.observe('document.issuer_signature', None, scope='document', coverage='unavailable', evidence='unknown', reason='not_performed', source='document_summary')
    else:
        for field, code in (('structure', 'sod_structure'), ('signature', 'issuer_signature'), ('trust', 'signer_trust')):
            value = authentication[field]
            s.observe('document.' + code, value['status'], scope='document', source='passive_authentication',
                      **({'coverage': 'unavailable', 'reason': value.get('reason', 'unverifiable')}
                         if value['status'] in ('unavailable', 'unverifiable') else {}))
        method = authentication['access']['method']
        s.observe('document.access_method', method.lower() if isinstance(method, str) else method,
                  scope='document', source='card_reader')
    if result.mismatch:
        s.warn('document_mismatch')

def read_passport(send, s=None, trust_store=None):
    print('The chip opens only with what is printed on the document. What you type is not saved.')
    print('  1  document number and dates\n  2  the 6 digits on the front of an identity card (CAN)')
    n, secret, can = input('Enter = back: ').strip(), None, None
    if n == '1':
        number = re.sub(r'[\s<-]', '', input('Document number: ')).upper()
        if not re.fullmatch('[0-9A-Z]+', number):
            raise ValueError('a document number has letters and digits')
        secret = passport.printed(number, day(input('Date of birth: ')), day(input('Valid until: ')))
    elif n == '2':
        can = input('CAN: ').strip()
        if not re.fullmatch(r'\d{6}', can):
            raise ValueError('the CAN has six digits')
    else:
        return
    print('Reading, keep the document still ...', flush=True)
    try:
        safe, how = passport.open_card(send, secret, can)
    except passport.AccessUnavailable as e:
        if s:
            s.observe('document.access_method', None, scope='document', coverage='unsupported',
                      reason=e.code, source='card_reader')
        raise
    last = [None]
    def progress(group, done, total): # the photo takes a while
        if group == 2 and done * 10 // total != last[0]:
            last[0] = done * 10 // total
            print('  photo %d%%' % (done * 100 // total), flush=True)
    doc = passport.read_all(safe, progress, (DBusError,))
    files = doc.files
    print('Opened with %s.' % how)
    lines = passport.mrz(files.get(1, b''))
    for group in (11, 12):
        lines += passport.more_details(files.get(group, b''))
    for line in lines:
        print('  %-16s%s' % (line[0], ndef.clean(line[1])))
    result = passport.compare(doc)
    authentication = document_auth.verify({n: value for n, value in files.items() if n not in doc.errors},
                                          requested=doc.requested, trust_store=trust_store)
    authentication['access'] = safe.access_info
    authentication['read_errors'] = {str(n): reason for n, reason in doc.errors.items()}
    print('\n'.join(passport.explain(doc, result, authentication)))
    print('\n'.join(document_auth.explain(authentication)))
    selected = safe.access_info['selected']
    if selected:
        print('Access variant: %s %s %s; project implementation, verified with vectors/simulation.' % (
            selected['mapping'], selected['cipher'], selected['curve']))
    if s:
        report_document(doc, result, s, authentication)
    picture = passport.photo(files.get(2, b''))
    if files and yes('Save the data%s?' % (' and the photo' if picture else '')):
        path = nfc_capture.document(OUT, doc, authentication, picture, s)
        print('Private document capture saved: ' + path)

# --- cards with APDUs

def describe(tag, s=None): # None if it is no card with APDUs, otherwise the names of what was found
    interfaces = nfc(tag, 'Tag', 'GetInterfaces')[0]
    kind = nfc(tag, 'Tag', 'GetProtocol')[0]
    print('\nCard: ' + KINDS.get(kind, 'unknown protocol %d' % kind))
    if s:
        s.observe('card.type', CODES.get(kind), scope='card', source='nfcd', **({} if kind in CODES else
                  {'coverage': 'unsupported', 'reason': 'unknown_protocol'}))
    if 'org.sailfishos.nfc.TagType2' in interfaces:
        tag = Type2(tag)
        print('Serial number: ' + tag.serial.hex(' ').upper())
        tag_menu(tag, s)
        return None
    if 'org.sailfishos.nfc.IsoDep' not in interfaces:
        if kind in (1, 4):
            print('It is recognized, but this tool cannot read this type. "dkit reports capabilities" lists what it can do.')
        else:
            print('This card does not understand APDUs. Try another one.')
        return None
    names = []
    for name, aid in APPS:
        if name == 'payment card':
            continue # Bounded directory and configured discovery is shared with PC/SC below.
        reply, sw = transmit(tag, 0, 0xA4, 4, 0, aid, 256)
        if sw != 0x9000:
            continue
        names.append(name)
        print('Found: ' + name)
        if name == 'NDEF tag':
            message, problem = type4_reader.read(sender(tag), select_application=False, interrupted=(DBusError,))
            item = capture.item('ndef', data=message, scope='ndef_file', stability='stable',
                                coverage='partial' if problem and message is not None else 'unavailable' if message is None else 'complete',
                                origin='unread' if message is None else 'read', reason=problem.code if problem else 'not_available' if message is None else None)
            nfc_capture.publish(OUT, 'type4', [item], session=s, technology='iso14443_b' if kind == 16 else 'iso14443_a')
            show_ndef(message, problem, s)
    discovery = emv.discover(sender(tag))
    print('Payment discovery: %s (%s; directory %s).' % (discovery['status'], discovery['source'], discovery['directory']))
    if s:
        s.observe('payment.discovery', discovery['status'], scope='configured_or_directory_applications', source='card_reader',
                  **({'coverage': 'partial', 'reason': 'discovery_incomplete'} if discovery['coverage'] == 'partial' else {}))
    if discovery['names']:
        names.append('payment card')
        brands = [BRANDS.get(aid.hex().upper()[:10], aid.hex().upper()) for aid in discovery['names']]
        print('Found: payment card, ' + ', '.join(dict.fromkeys(brands)))
        bank_card(sender(tag), s, discovery)
    return names

def known_keys(kind): # every dkit key list for this card type (all Proxmark dicts) and your own, without repeats
    found = {}
    pats = ('my_%s.dic' % kind, 'my_%s_*.dic' % kind, '%s.dic' % kind, '%s_*.dic' % kind)
    for path in sorted({p for pat in pats for p in glob.glob(OUT + '/keys/' + pat)}):
        try:
            with open(path, 'rb') as f:
                found.update((bytes.fromhex(m[1].decode()), 0) for m in re.finditer(rb'^[ \t]*((?:[0-9A-Fa-f]{2})+)(?=\s|#|$)', f.read(), re.M))
        except FileNotFoundError:
            pass
    return list(found)

def desfire_command(tag, ins, data=b''): # data and the status byte
    reply, sw = transmit(tag, 0x90, ins, 0, 0, data, 256)
    return (reply, sw & 255) if sw >> 8 == 0x91 else (b'', -1)

def report_keys(results, s, reason=None):
    more = {'coverage': 'partial', 'reason': reason} if reason else {}
    if s:
        s.observe('desfire.keys_checked', len(results), 'keys', scope='listed_applications', source='key_check', **more)
        s.observe('desfire.keys_known', sum(r[3] is not None for r in results), 'keys', scope='listed_applications', source='key_check', **more)

def check_keys(tag, s=None):
    keys = known_keys('mfdes')
    if not keys:
        print('There are no key lists yet, get them with the icon Key lists or: dkit keys')
        return
    card = desfire.Card(lambda ins, data: desfire_command(tag, ins, data))
    if desfire.can_lock(card.version()) and not yes(desfire.RISK % len(keys)):
        print('The keys were not tried.')
        if s:
            s.observe('desfire.keys_checked', None, 'keys', scope='listed_applications', source='key_check', coverage='unavailable', reason='declined')
        return
    apps = card.applications()
    if apps is None:
        print('The card does not list its applications without a login.')
        aid = bytes.fromhex(input('Application, six hex digits as the card sends them, Enter = only the card: ').strip())
        if len(aid) not in (0, 3):
            raise ValueError('an application has six hex digits')
        apps = [aid] if aid else []
    print('%d applications. Keep the card still, Ctrl+C ends it.' % len(apps))
    results = []
    try:
        for result in card.check(apps, keys, lambda aid: print(desfire.title(aid) + ': cannot be selected')):
            results.append(result)
            print(desfire.line(*result), flush=True)
    except BaseException:
        report_keys(results, s, 'stopped')
        raise
    report_keys(results, s)
    print('%d keys checked. A known key should be replaced.' % len(results))

def talk(tag, names, is_desfire, s, trust_store=None): # until an empty line
    more = [text for text, good in (('p reads the passport', 'passport or ID card' in names), ('k checks for known DESFire keys', is_desfire)) if good]
    print('Type an APDU' + ''.join(', ' + text for text in more) + '. Enter ends it.')
    while True:
        text = input('> ').strip()
        if not text:
            return
        if text.lower() == 'k' and is_desfire or text.lower() == 'p' and 'passport or ID card' in names:
            try:
                check_keys(tag, s) if text.lower() == 'k' else read_passport(sender(tag), s, trust_store)
            except (ValueError, passport.Refused) as e:
                print('Stopped: %s.' % e)
            continue
        try:
            command = parse(text)
        except ValueError as e:
            print('Not an APDU: %s' % e)
            continue
        reply, sw = transmit(tag, *command)
        if reply:
            print(reply.hex(' ').upper())
            print(''.join(chr(c) if 32 <= c < 127 else '.' for c in reply))
        note = STATUS.get(sw) or {0x61: '%d more bytes, get them with 00C00000%02X' % (sw & 255, sw & 255),
                                  0x6C: 'wrong Le, use %02X' % (sw & 255)}.get(sw >> 8, '')
        print('SW %04X %s' % (sw, note))

def record(): # The invocation's lease settles only its own records after cleanup.
    s = Session('nfc', 'nfc', OUT, interruptions=(DBusError,), required=True)
    s.know('adapter_model', 'built-in NFC', 'nfcd')
    if power_owner is not None:
        power_owner.track(s)
    return s


@contextlib.contextmanager
def operation(lease, *, apdu_log=None):
    """Persist the invocation before power/mode changes; end before settlement."""
    global power_owner
    result = record()
    logs = contextlib.ExitStack()
    try:
        result.observe('screen.dependency', 'unlocked_idle_inhibited')
        if apdu_log is not None:
            logs.enter_context(nfc_reader.journal(apdu_log, result, OUT))
        with nfc_lifecycle.ScreenInhibitor(Gio, GLib) as screen:
            if apdu.CURRENT_BUDGET.get():
                apdu.CURRENT_BUDGET.get().check()
            with lease:
                lease.screen = screen
                power_owner = lease
                lease.track(result)
                with result:
                    result.observe('screen.initial_locked', False)
                    result.observe('screen.inhibition', 'owned_during_operation')
                    try:
                        yield result
                    except BaseException:
                        logs.__exit__(*sys.exc_info())
                        raise
                    else:
                        logs.close()
    except BaseException:
        logs.__exit__(*sys.exc_info())
        if not result.ended:
            result.cleanup = 'unknown' if getattr(lease, 'state', None) else 'not_required'
            result.__exit__(*sys.exc_info())
        raise
    finally:
        logs.close()
        power_owner = None

def desfire_candidate(tag, names, session):
    header, status = desfire_command(tag, 0x60)
    family = plus.version_family(header) if status in (0, 0xAF) else None
    if family == 'mifare_plus':
        names[:] = [name for name in names if name != 'MIFARE DESFire']
        if 'MIFARE Plus' not in names:
            names.append('MIFARE Plus')
        print('Found: MIFARE Plus. Card/sector security level is not established by GetVersion.')
        print('Supplied-key SL3 reading is available through dkit proxmark plus; phone emulation is not implemented.')
        session.observe('plus.family', 'mifare_plus', scope='card', source='get_version')
        session.observe('plus.hardware_version', '%d.%d' % (header[3], header[4]), scope='card', source='get_version')
        session.observe('plus.security_level', None, scope='card', source='get_version', coverage='unknown', reason='not_established')
    return family == 'desfire'

def main(trust_store=None, full=False):
    print('Test only cards you own. Hold the card to the back of the phone and keep it there.')
    print('APDUs are typed in hex, for example 00A4040007A000000247100100 selects the passport application.')
    print('Full private APDU journaling is enabled; it can contain card numbers, PINs and keys.' if full else
          'Summary logging is enabled. Explicit card captures remain private; raw APDU diagnostics are disabled.')
    print('\nWaiting for a card ...', flush=True)
    since = None
    while True:
        present, tags = here()
        if not present:
            since = None
        elif tags or time.time() - (since or time.time()) > 2:
            try:
                if tags:
                    with record() as s, (apdu.Run(s, 'nfcd', OUT) if full else contextlib.nullcontext()):
                        names = describe(tags[0], s)
                        if names is not None:
                            talk(tags[0], names, desfire_candidate(tags[0], names, s), s, trust_store)
                            return
                if not tags:
                    print('\nA card that nfcd does not know, for example MIFARE Classic.')
                while here()[0]:
                    time.sleep(0.3)
            except ValueError as e: # an answer that does not fit
                print('Not read: %s.' % e)
                time.sleep(1)
                continue
            except DBusError as e:
                if here()[0]:
                    print('No answer: ' + e.message)
                    time.sleep(1)
                    continue
                print('The card was removed.')
            since = None
            print('\nWaiting for a card ...', flush=True)
        else:
            since = since or time.time()
        time.sleep(0.2)

def power(value=None):
    global bus
    bus = bus or Gio.bus_get_sync(Gio.BusType.SYSTEM)
    args = GLib.Variant('(ss)', ('org.neard.Adapter', 'Powered')) if value is None else GLib.Variant(
        '(ssv)', ('org.neard.Adapter', 'Powered', GLib.Variant('b', value)))
    answer = bus.call_sync('org.neard', '/nfc0', 'org.freedesktop.DBus.Properties',
                           'Get' if value is None else 'Set', args, None, 0, apdu.remaining_ms(), None).unpack()
    if value is None:
        result = answer[0]
        return result.unpack() if hasattr(result, 'unpack') else result

def identity():
    global bus
    bus = bus or Gio.bus_get_sync(Gio.BusType.SYSTEM)
    return '|'.join(bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                                 'org.freedesktop.DBus', 'GetNameOwner', GLib.Variant('(s)', (name,)),
                                 None, 0, apdu.remaining_ms(), None).unpack()[0] for name in ('org.neard', NFCD))

def host_application(tag, lease):
    owner = bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                          'org.freedesktop.DBus', 'GetNameOwner', GLib.Variant('(s)', (NFCD,)),
                          None, 0, 3000, None).unpack()[0]
    application = nfc_host.Application(bus, owner, tag)
    lease.defer(application.close)
    return application

def wait_host_ready():
    # neard Powered is the requested value; this interface reports actual state.
    deadline = time.monotonic() + 5
    loop, connection = GLib.MainLoop(), bus
    ready, failure, timer, subscription = False, None, None, None

    def expired():
        nonlocal failure, timer
        timer = None
        failure = RuntimeError('NFC adapter was not ready before the deadline')
        loop.quit()
        return False

    def check(*unused):
        nonlocal ready, failure
        try:
            remaining = int((deadline - time.monotonic()) * 1000)
            if remaining <= 0:
                raise RuntimeError('NFC adapter was not ready before the deadline')
            state = nfc('/nfc0', 'Adapter', 'GetAll', timeout_ms=remaining)
            if time.monotonic() >= deadline:
                raise RuntimeError('NFC adapter was not ready before the deadline')
            if len(state) < 5 or type(state[1]) is not bool or type(state[2]) is not bool or type(state[4]) is not int:
                raise RuntimeError('NFC returned an invalid adapter state')
            if not state[1]:
                raise RuntimeError('NFC adapter is disabled')
            ready = state[2] and state[4] == 8
        except Exception as error:
            failure = error
        if ready or failure is not None:
            loop.quit()

    try:
        subscription = connection.signal_subscribe(NFCD, 'org.sailfishos.nfc.Adapter', None,
                                                   '/nfc0', None, Gio.DBusSignalFlags.NONE, check)
        timer = GLib.timeout_add(5000, expired)
        check()
        if not ready and failure is None:
            loop.run()
    except BaseException as error:
        failure = error
    finally:
        cleanup_errors = []
        try:
            if timer is not None:
                GLib.source_remove(timer)
        except Exception as error:
            cleanup_errors.append('timer: ' + str(error))
        try:
            if subscription is not None:
                connection.signal_unsubscribe(subscription)
        except Exception as error:
            cleanup_errors.append('subscription: ' + str(error))
        if cleanup_errors:
            print('NFC readiness cleanup failed: ' + '; '.join(cleanup_errors), file=sys.stderr)
            if failure is None:
                failure = RuntimeError('NFC readiness cleanup failed')
    if failure is not None:
        raise failure
    if not ready:
        raise RuntimeError('NFC adapter readiness wait ended before completion')


def host_mode(lease):
    mode = nfc('/', 'Daemon', 'RequestMode', GLib.Variant('(uu)', (8, 7)))[0]
    lease.defer(lambda: nfc('/', 'Daemon', 'ReleaseMode', GLib.Variant('(u)', (mode,))))
    technology = nfc('/', 'Daemon', 'RequestTechs', GLib.Variant('(uu)', (1, 6)))[0]
    lease.defer(lambda: nfc('/', 'Daemon', 'ReleaseTechs', GLib.Variant('(u)', (technology,))))
    wait_host_ready()

def emulate(profile, lease):
    if hasattr(profile, 'intent'):
        intent, intent_path = profile.intent, profile.intent_path
    else:
        intent = profiles.synthetic('type4', [capture.item('ndef', data=profile.message, origin='generated', scope='ndef_file')],
                                    commands=['select', 'read_binary'] + (['update_binary'] if profile.writable else []),
                                    requires=['short_apdu', 'card_emulation', 'type4_writable' if profile.writable else 'type4_readonly'])
        intent['application']['parameters'] = {'writable': profile.writable}
        intent_path = profiles.save(os.path.join(OUT, 'profiles'), intent)
    def commit(value):
        return save('nfc-type4-%s.ndef' % now(), value)
    tag = type4.Tag(profile.message, commit if profile.writable else None)
    application = host_application(tag, lease)
    with record() as result:
        result.keep(intent_path)
        try:
            application.start()
            host_mode(lease)
            print('Type 4 NFC-A application registered for up to %g seconds. Ctrl+C stops it.' % profile.duration)
            print('Reader routing remains unverified until this application receives requests.')
            print('Writable; accepted messages are saved privately.' if profile.writable else 'Read-only; the message stays unchanged.')
            application.run(profile.duration)
        finally:
            for name, value in (('sessions', application.sessions), ('selections', application.selections), ('commands', application.calls),
                                ('responses_delivered', application.delivered), ('responses_failed', application.failed),
                                ('responses_pending', len(application.pending)), ('writes_committed', tag.commits)):
                result.observe('type4.' + name, value, 'count')
            if application.pending:
                result.warn('type4_delivery_unconfirmed')
            if not application.sessions:
                result.warn('type4_no_reader_observed')
            elif not application.calls:
                result.warn('type4_no_apdu_observed')
            for path in tag.artifacts:
                result.keep(path)
            print('Reader sessions: %d; delivered: %d; failed: %d; unconfirmed: %d.' % (
                application.sessions, application.delivered, application.failed, len(application.pending)))

def relay(options, lease, source_module):
    path = pathlib.Path(__file__).with_name('chameleon.py')
    with record() as result, apdu.Run(result, 'nfcd', OUT) as reader_log, apdu.Run(result, 'chameleon', OUT) as source_log:
        # Refuse unwritable private logs before opening the source or exporting HCE.
        reader_log.start()
        source_log.start()
        with type4_relay_runtime.source(path, options.chameleon, OUT, source_log, result, source_module) as source:
            tag = type4_relay.Tag(source, reader_log)
            application = host_application(tag, lease)
            try:
                application.start()
                host_mode(lease)
                print('Public Type 4/NDEF relay for up to %d seconds. Ctrl+C stops it.' % options.duration)
                print('Only NDEF selection and bounded public reads are forwarded; private logs are enabled.')
                application.run(options.duration)
            finally:
                application.close()
                for name, value in (('sessions', application.sessions), ('forwarded', tag.forwarded),
                                    ('denied', tag.denied), ('responses_delivered', application.delivered),
                                    ('responses_failed', application.failed), ('responses_pending', len(application.pending))):
                    result.observe('type4_relay.' + name, value, 'count')
                if application.pending:
                    result.warn('type4_relay_delivery_unconfirmed')
                if not application.calls:
                    result.warn('type4_relay_no_apdu_observed')
                print('Relay sessions: %d; forwarded: %d; denied: %d; delivered: %d; failed: %d.' % (
                    application.sessions, tag.forwarded, tag.denied, application.delivered, application.failed))

def menu():
    print('NFC: no active dkit operation. Backend: nfcd. External application state: unknown.')
    print('1  capabilities (passive)\n2  inspect/read a card (reader)\n3  saved captures\n'
          '4  emulation profiles\n5  activate a saved Type 4 profile (listener)\n6  manual APDU diagnostics (full private log)')
    print('Active operations stop with Ctrl+C. Profile emulation has a finite duration.')
    choice = input('Number, Enter = exit: ').strip()
    if not choice:
        return None
    if choice == '1': return ['capabilities']
    if choice == '2': return nfc_menu.read_arguments()
    if choice == '6': return ['diagnose', '--full']
    if choice == '3': return ['captures']
    if choice == '4':
        print('1 list\n2 show\n3 import\n4 export\n5 create a text profile\n6 create a URL profile')
        operation = input('Number: ').strip()
        if operation == '1': return ['profiles', 'list']
        if operation == '2': return ['profiles', 'show', input('Profile ID[@revision]: ').strip()]
        if operation == '3': return ['profiles', 'import', input('Profile file: ').strip()]
        if operation == '4': return ['profiles', 'export', input('Profile ID[@revision]: ').strip(), input('New output file: ').strip()]
        if operation in ('5', '6'):
            return ['profiles', 'create', '--text' if operation == '5' else '--url', input('Value: ')]
        raise ValueError('unknown profile operation')
    if choice == '5':
        return ['emulate', '--backend', 'nfcd', '--profile', input('Profile ID[@revision]: ').strip(), '--duration',
                input('Duration in seconds, Enter = 120: ').strip() or '120']
    raise ValueError('unknown NFC operation')

def execute(arguments):
    global power_owner
    if arguments in (['help'], ['-h'], ['--help']):
        print('dkit nfc: interactive menu\n'
              'dkit nfc capabilities [--backend nfcd|pcsc|chameleon] [--json]\n'
              'dkit nfc read | captures\n'
              'dkit nfc read|inspect --backend nfcd|pcsc|chameleon --profile type4|emv|desfire|document [--reader NAME|--port PORT] [--seconds N] [--max-exchanges N] [--full]\n'
              'EMV inspect reads only the directory; EMV read requires --allow-state-change and saves private data. [--directory ppse|pse]\n'
              'Document inspect is public; read requires --allow-sensitive-read --access-file FILE [--groups 1,2,11,12] [--trust-store FILE]. Full logs include sensitive wire APDUs.\n'
              'Read/inspect save private captures; --full separately enables raw APDU diagnostics.\n'
              'dkit nfc diagnose [--full]\n'
              'dkit nfc profiles list | show ID[@REV] | create OPTIONS | import FILE | export ID[@REV] FILE\n'
              'dkit nfc emulate --backend nfcd --profile ID[@REV] [--duration SECONDS] [--allow-write]\n'
              'dkit nfc emulate --backend nfcd --url URL | --text TEXT | --vcard FILE | --ndef FILE\n'
              'dkit nfc relay --chameleon PORT --private-log [--duration SECONDS]\n'
              'dkit nfc verify-document CAPTURE [--trust-store FILE] [--json]\n'
              'dkit nfc recover --backend nfcd|pcsc|chameleon [--reader NAME|--port PORT] [--allow-state-change]\n'
              'dkit nfc recover --backend pcsc --inventory [--allow-state-change]\n'
              'dkit nfc apdu --backend ID --allow-state-change [--reader NAME|--port PORT] [--logical] [--seconds N] [--max-exchanges N] [--full]')
        return 0
    if not arguments:
        arguments = menu()
        if arguments is None:
            return 0
    if arguments[:1] == ['profiles']:
        return nfc_profiles.manage(arguments[1:], OUT)
    if arguments == ['captures']:
        files = sorted(pathlib.Path(OUT, 'captures').glob('*/capture.json'))
        if len(files) > 1024:
            raise ValueError('too many captures; use Reports filters')
        for path in files:
            value = capture.load(path)
            print(json.dumps({'id': value['id'], 'application': value['application']['kind'],
                              'coverage': value['coverage'], 'read': len(value['read']), 'requested': len(value['requested'])}))
        return 0
    backend_options = None
    if arguments[:1] in (['emulate'], ['recover']):
        backend_options, rest = nfc_commands.backend(arguments[1:], arguments[0])
        arguments = [arguments[0], *rest]
        if arguments == ['recover'] and backend_options.backend != 'nfcd':
            prepared = ({'reader': backend_options.reader} if backend_options.backend == 'pcsc' else
                        nfc_reader.prepare(backend_options, pathlib.Path(__file__).with_name('chameleon.py')))
            return nfc_read.emit(nfc_commands.recover(backend_options, prepared, OUT))
    apdu_options = None
    if arguments[:1] == ['apdu']:
        apdu_options = nfc_apdu.options(arguments[1:])
        batch = nfc_apdu.commands(apdu_options)
        if apdu_options.backend != 'nfcd':
            prepared = nfc_reader.prepare(apdu_options, pathlib.Path(__file__).with_name('chameleon.py'))
            if Gio is None:
                raise Unavailable('active NFC readers need python3-gi and an unlocked desktop')
            return nfc_read.emit(nfc_apdu.external(apdu_options, batch, prepared, OUT, Gio, GLib))
    full = False
    if arguments[:1] == ['diagnose']:
        if arguments[1:] not in ([], ['--full']):
            raise ValueError('use dkit nfc diagnose [--full]')
        full = '--full' in arguments
        arguments = []
    read_options = None
    if arguments[:1] in (['read'], ['inspect']) and len(arguments) > 1:
        read_options = nfc_read.options(arguments[1:], arguments[0])
        if read_options.backend != 'nfcd':
            prepared = nfc_reader.prepare(read_options, pathlib.Path(__file__).with_name('chameleon.py'))
            if Gio is None:
                raise Unavailable('active NFC readers need python3-gi and an unlocked desktop')
            return nfc_read.emit(nfc_read.external(read_options, prepared, OUT, Gio, GLib))
    if arguments == ['read']:
        arguments = []
    if arguments[:1] == ['verify-document']:
        parser = argparse.ArgumentParser(prog='dkit nfc verify-document')
        parser.add_argument('directory')
        parser.add_argument('--trust-store')
        parser.add_argument('--json', action='store_true')
        options = parser.parse_args(arguments[1:])
        result = document_auth.verify_folder(options.directory, trust_store=options.trust_store)
        print(json.dumps(result, indent=2)) if options.json else print('\n'.join(document_auth.explain(result)))
        if result['structure']['status'] == 'invalid' or result['signature']['status'] == 'invalid' or result['hashes']['status'] == 'mismatch':
            return 1
        return 0 if result['hashes']['status'] == 'match' and result['signature']['status'] == 'valid' and result['trust']['status'] == 'trusted' else 2
    trust_store = None
    if arguments[:1] == ['--trust-store']:
        if len(arguments) != 2:
            raise ValueError('use dkit nfc --trust-store ROOTS.pem')
        trust_store, arguments = arguments[1], []
    if arguments[:1] == ['capabilities']:
        parser = argparse.ArgumentParser(prog='dkit nfc capabilities')
        parser.add_argument('--backend', choices=['nfcd', 'pcsc', 'chameleon'], default='nfcd')
        parser.add_argument('--json', action='store_true')
        options = parser.parse_args(arguments[1:])
        capabilities = nfc_capabilities.collect(backend=options.backend)
        print(json.dumps(capabilities, indent=2)) if options.json else nfc_capabilities.show(capabilities)
        return
    capabilities = None
    if arguments[:1] == ['emulate'] and '--profile' in arguments:
        parser = argparse.ArgumentParser(prog='dkit nfc emulate --backend nfcd --profile')
        parser.add_argument('--profile', required=True)
        parser.add_argument('--duration', type=int, default=120)
        parser.add_argument('--allow-write', action='store_true')
        options = parser.parse_args(arguments[1:])
        capabilities = nfc_capabilities.collect()
        profile = nfc_profiles.activation(OUT, options.profile, capabilities, options.duration, options.allow_write)
    else:
        profile = type4.options(arguments[1:]) if arguments[:1] == ['emulate'] else None
    relay_options = type4_relay_runtime.options(arguments[1:]) if arguments[:1] == ['relay'] else None
    source_module = chameleon_transport.validate(pathlib.Path(__file__).with_name('chameleon.py'),
                        relay_options.chameleon) if relay_options else None
    if Gio is None:
        raise Unavailable('NFC needs python3-gi; capability inspection remains available')
    if profile or relay_options:
        capabilities = capabilities or nfc_capabilities.collect()
        ready = next(item for item in capabilities['capabilities'] if item['id'] == 'card_emulation')
        if ready['status'] != 'supported' or not (capabilities['supported_technologies'] or 0) & 1:
            raise Unavailable('nfcd does not advertise the required Type 4 NFC-A host interface')
    token = None
    bounded_options = apdu_options or read_options
    if bounded_options:
        remaining = bounded_options.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('APDU invocation deadline reached')
        token = apdu.CURRENT_BUDGET.set(apdu.Budget(apdu.Limits(seconds=remaining, exchanges=bounded_options.max_exchanges)))
    try:
        lease = nfc_lifecycle.Lease(lambda: power(), power, identity, OUT)
        if arguments == ['recover']:
            restored = lease.recover()
            return nfc_read.emit({'status': 'completed', 'operation': 'recover', 'backend': 'nfcd',
                                    'reason': 'restored' if restored else 'no_pending_state'})
        if arguments and not profile and not relay_options and not read_options and not apdu_options:
            raise ValueError('use dkit nfc --help for the supported operations')
        summary = None
        try:
            with operation(lease, apdu_log=apdu_options) as invocation:
                invocation.observe('operation.role', 'listener' if profile or relay_options else 'reader')
                if profile:
                    emulate(profile, lease)
                    return
                if relay_options:
                    relay(relay_options, lease, source_module)
                    return
                cookie = nfc('/', 'Daemon', 'RequestMode', GLib.Variant('(uu)', (2, 5)))[0]
                lease.defer(lambda: nfc('/', 'Daemon', 'ReleaseMode', GLib.Variant('(u)', (cookie,))))
                if apdu_options:
                    summary = nfc_apdu.nfcd(apdu_options, batch, OUT, record, here, sender, (DBusError,))
                    invocation.execution = 'completed' if summary['status'] == 'completed' else 'failed'
                elif read_options:
                    summary = nfc_read.nfcd(read_options, OUT, record, here, sender, (DBusError,))
                    invocation.execution = 'completed' if summary['status'] == 'completed' else 'failed'
                else:
                    main(trust_store, full)
        except BaseException as error:
            if summary is not None:
                error.nfc_result = summary
            raise
        if summary is not None:
            return nfc_read.emit(summary)
    finally:
        if token is not None:
            apdu.CURRENT_BUDGET.reset(token)

def entry(arguments):
    failure = None
    try:
        return execute(arguments) or 0
    except (KeyboardInterrupt, EOFError) as error:
        failure = error
        code, reason, detail = 130, 'interrupted', 'Stopped.'
    except SystemExit as error:
        failure = error
        if error.code in (0, None):
            return 0
        code = 2 if isinstance(error.code, int) else 1
        reason = 'invalid_input' if code == 2 else 'operation_failed'
        detail = 'Invalid command arguments.' if code == 2 else str(error)
    except nfc_lifecycle.Busy as error:
        failure = error
        code, reason, detail = 4, 'busy', str(error)
    except nfc_commands.UnsupportedRole as error:
        failure = error
        code, reason, detail = 3, 'unsupported_role', str(error)
    except nfc_reader.TransportFailed as error:
        failure = error
        code, reason, detail = 1, 'transport_failed', str(error)
    except (Unavailable, nfc_reader.Unavailable, DBusError) as error:
        failure = error
        code, reason, detail = 3, 'dependency_unavailable', str(error)
    except apdu.MalformedResponse as error:
        failure = error
        code, reason, detail = 1, 'malformed_response', 'The transport returned a malformed response.'
    except ValueError as error:
        failure = error
        code, reason, detail = 2, 'invalid_input', str(error)
    except TimeoutError as error:
        failure = error
        code, reason, detail = 1, 'transport_timeout', 'The operation timed out.'
    except OSError as error:
        failure = error
        code, reason, detail = 1, 'local_io_failed', str(error)
    except RuntimeError as error:
        failure = error
        code, reason, detail = 1, 'operation_failed', 'The operation failed.'
    transport_reason = getattr(failure, 'transport_reason', None)
    if code == 1 and isinstance(transport_reason, str) and transport_reason in ('rf_lost', 'malformed_response'):
        reason = transport_reason
        detail = 'The NFC transport failed (%s).' % reason
    summary = getattr(failure, 'nfc_result', None)
    if getattr(failure, 'pcsc_cleanup', {}).get('status') == 'failed':
        failure.reader_cleanup = 'failed'
    if getattr(failure, 'reader_cleanup_only', False) and code != 130:
        reason = 'cleanup_failed'
    if '--json' in arguments or summary is not None or arguments[:1] in (['apdu'], ['emulate'], ['recover']):
        final = dict(summary or {})
        if summary is not None:
            final['exchange_status' if summary.get('operation') == 'apdu' else 'read_status'] = summary['status']
        final.update(status='failed' if code != 130 else 'interrupted', reason=reason)
        if getattr(failure, 'reader_cleanup', None) == 'failed':
            final['cleanup'] = 'failed'
        print(json.dumps(final))
    else:
        print('NFC: ' + detail, file=sys.stderr)
    return code

if __name__ == '__main__':
    for number in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(number, closed)
    sys.exit(entry(sys.argv[1:]))
