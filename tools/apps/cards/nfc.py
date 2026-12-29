# The part of nfc.sh that talks to the NFC service nfcd: waits for a card, says what it is, reads
# tags, bank cards and passports, sends APDUs
import contextlib, glob, json, os, pathlib, re, signal, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])) # the folder above apps and lib
from gi.repository import Gio, GLib
from lib import store
from lib.cards import desfire, emv, ndef, passport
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

def nfc(path, interface, method, args=None):
    global bus
    bus = bus or Gio.bus_get_sync(Gio.BusType.SYSTEM)
    return bus.call_sync(NFCD, path, 'org.sailfishos.nfc.' + interface, method, args, None, 0, 10000, None).unpack()

def transmit(tag, cla, ins, p1, p2, data=b'', le=0):
    reply, sw1, sw2 = nfc(tag, 'IsoDep', 'Transmit', GLib.Variant('(yyyyayu)', (cla, ins, p1, p2, data, le)))
    return bytes(reply), sw1 << 8 | sw2

def parse(text):
    b = bytes.fromhex(text.replace(':', ' '))
    if len(b) < 4:
        raise ValueError('at least CLA INS P1 P2 are needed')
    if len(b) == 4:
        return (*b, b'', 0)
    if len(b) == 5:
        return (*b[:4], b'', b[4] or 256)
    data, rest = b[5:5 + b[4]], b[5 + b[4]:]
    if not b[4] or len(data) < b[4] or len(rest) > 1:
        raise ValueError('the length byte %02X does not fit the data' % b[4])
    return (*b[:4], data, (rest[0] or 256) if rest else 0)

def sender(tag): # for the libraries: one APDU, the answer with its two status bytes
    def send(command):
        reply, sw = transmit(tag, *parse(command.hex()))
        if sw >> 8 == 0x6C:
            reply, sw = transmit(tag, *command[:4], b'', sw & 255 or 256)
        while sw >> 8 == 0x61:
            more, sw = transmit(tag, 0, 0xC0, 0, 0, b'', sw & 255 or 256)
            reply += more
            if not more:
                break
        return reply + sw.to_bytes(2, 'big')
    return send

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
            except GLib.Error: # it was lost at this moment
                pass

    def call(self, method, page, args): # the same command again is harmless
        for tries in range(5, -1, -1):
            try:
                answer = nfc(self.path, 'TagType2', method, args)[0]
                if (answer if method == 'Write' else len(answer)) == (4 if method == 'Write' else 16):
                    return answer
            except GLib.Error:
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
    except (GLib.Error, ValueError) as e:
        if len(pages) < 4:
            raise
        lost = e
    uid = (pages[0][:3] + pages[1]).hex().upper()
    if lost: # its size would make the file look like another kind of tag
        print('WARNING: the reading stopped after %d pages. It is not saved for Card dumps.' % len(pages))
    else:
        path = save('nfc-%s-%s.bin' % (uid, now()), b''.join(pages))
        print('%d pages read. Saved: %s' % (len(pages), path))
        print('The icon Card dumps shows its locks and settings.')
    if s:
        s.observe('tag.pages_read', len(pages), 'pages', scope='readable_pages', source='type2_reader',
                  **({'coverage': 'partial', 'reason': 'read_interrupted'} if lost else {}))
        if not lost:
            s.keep(path)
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

def read_type4(send): # NFC data of a card with APDUs, after its application was selected: (message, problem)
    stage, data = 'the description of the data', b''
    def ask(command):
        return emv.good(send(bytes.fromhex(command) if isinstance(command, str) else command))
    def stopped(code, text):
        return data or None, ndef.Problem(code, len(data), text)
    try:
        if ask('00A4000C02E103') is None or not (about := ask('00B000000F')) or len(about) < 15:
            return stopped('read_failed', stage + ' cannot be read')
        if about[2] >> 4 not in (1, 2, 3) or about[7] != 4 or about[8] < 6:
            return stopped('unknown_format', 'the card describes its data in a way this tool does not know')
        stage, most = 'the file with the data', int.from_bytes(about[11:13], 'big')
        if ask(bytes.fromhex('00A4000C02') + about[9:11]) is None:
            return stopped('read_failed', stage + ' cannot be opened')
        size = ask('00B0000002')
        if not size or len(size) < 2:
            return stopped('read_failed', 'the length of the data cannot be read')
        total, step = int.from_bytes(size, 'big'), max(1, min(240, int.from_bytes(about[3:5], 'big')))
        while len(data) < min(total, max(0, most - 2)):
            at = 2 + len(data)
            part = ask(bytes([0, 0xB0, at >> 8 & 0x7F, at & 255, min(step, total - len(data))]))
            if not part:
                return stopped('read_failed', 'the card gave only %d of %d bytes' % (len(data), total))
            data += part
        if len(data) < total:
            return stopped('invalid_length', 'the data should have %d bytes, the file has %d' % (total, most))
        return data, None
    except GLib.Error: # the next command shows that the card is gone
        return stopped('read_interrupted', 'the connection broke off while reading ' + stage)

# --- bank cards and passports

def bank_card(send, s=None):
    apps = emv.read_card(send)
    for app in apps:
        print('%s, card %s, valid until %s, %d records' % (ndef.clean(app['label']) or app['aid'], emv.masked(app['number']),
            app['expiry'][2:] + '/' + app['expiry'][:2] if app['expiry'] else '-', len(app['records'])))
        if app['payments'] is None:
            print('  The card shows no list of payments.')
        else:
            print('  Payments: %d' % len(app['payments']))
            for line in app['payments']:
                print('    ' + ndef.clean(', '.join('%s %s' % x for x in line.items())))
    if s:
        s.observe('payment.applications', len(apps), 'applications', scope='card', source='card_reader')
    if apps and yes('Save everything, with the full card number?'):
        path = save('bank-card-%s.json' % now(), json.dumps(apps, indent=1))
        print('Saved: ' + path)
        if s:
            s.keep(path)

def day(text): # as YYMMDD
    text = text.strip()
    m = re.fullmatch(r'(\d\d?)\.(\d\d?)\.(?:\d\d)?(\d\d)', text)
    text = '%s%02d%02d' % (m[3], int(m[2]), int(m[1])) if m else text
    if not re.fullmatch(r'\d\d(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])', text):
        raise ValueError('a date is written as DD.MM.YYYY or YYMMDD')
    return text

def report_document(doc, result, s): # only numbers, nothing of the document
    checked, open_ = len(result.match) + len(result.mismatch), len(result.unread) + len(result.no_reference)
    reason = '_'.join(['%d_unread' % len(result.unread)] * bool(result.unread) + ['%d_without_reference' % len(result.no_reference)] * bool(result.no_reference))
    s.observe('document.groups_compared', checked, 'groups', scope='requested_groups', requested=len(doc.requested), source='document_summary',
              **({'coverage': 'partial' if checked else 'unavailable', 'reason': reason or 'nothing_requested'} if open_ or not checked else {}))
    s.observe('document.mismatches', len(result.mismatch) if checked else None, 'groups', scope='compared_groups', source='document_summary',
              **({} if checked else {'coverage': 'unavailable', 'reason': 'nothing_compared'}))
    s.observe('document.group_list', 'assumed' if doc.assumed else 'advertised', scope='document', source='document_summary',
              **({'evidence': 'inferred', 'coverage': 'unknown', 'reason': 'list_not_readable'} if doc.assumed else {}))
    s.observe('document.issuer_signature', None, scope='document', coverage='unavailable', evidence='unknown', reason='not_performed', source='document_summary')
    if result.mismatch:
        s.warn('document_mismatch')

def read_passport(send, s=None):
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
    safe, how = passport.open_card(send, secret, can)
    last = [None]
    def progress(group, done, total): # the photo takes a while
        if group == 2 and done * 10 // total != last[0]:
            last[0] = done * 10 // total
            print('  photo %d%%' % (done * 100 // total), flush=True)
    doc = passport.read_all(safe, progress, (GLib.Error,))
    files = doc.files
    print('Opened with %s.' % how)
    lines = passport.mrz(files.get(1, b''))
    for group in (11, 12):
        lines += passport.more_details(files.get(group, b''))
    for line in lines:
        print('  %-16s%s' % (line[0], ndef.clean(line[1])))
    result = passport.compare(doc)
    print('\n'.join(passport.explain(doc, result)))
    if s:
        report_document(doc, result, s)
    picture = passport.photo(files.get(2, b''))
    if files and yes('Save the data%s?' % (' and the photo' if picture else '')):
        folder = 'passport-' + now()
        paths = [save('%s/%s.bin' % (folder, 'DG%d' % number if number else 'SOD'), data) for number, data in files.items()]
        if picture:
            paths.append(save('%s/photo.%s' % (folder, picture[0]), picture[1]))
        for path in paths if s else ():
            s.keep(path)
        print('Saved in %s/%s, only your user can read it.' % (OUT, folder))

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
        reply, sw = transmit(tag, 0, 0xA4, 4, 0, aid, 256)
        if sw != 0x9000:
            continue
        names.append(name)
        brands = []
        for m in re.finditer(rb'\x4f([\x05-\x10])', reply): # application identifiers in the list of a payment card
            found = reply[m.end():m.end() + m[1][0]].hex().upper()
            brands.append(BRANDS.get(found[:10], found))
        print('Found: ' + name + (', ' + ', '.join(dict.fromkeys(brands)) if brands else ''))
        if name == 'NDEF tag':
            show_ndef(*read_type4(sender(tag)), s)
    if 'payment card' in names:
        bank_card(sender(tag), s)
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

def talk(tag, names, is_desfire): # until an empty line
    more = [text for text, good in (('p reads the passport', 'passport or ID card' in names), ('k checks for known DESFire keys', is_desfire)) if good]
    print('Type an APDU' + ''.join(', ' + text for text in more) + '. Enter ends it.')
    while True:
        text = input('> ').strip()
        if not text:
            return
        if text.lower() == 'k' and is_desfire or text.lower() == 'p' and 'passport or ID card' in names:
            try:
                with record() as s:
                    check_keys(tag, s) if text.lower() == 'k' else read_passport(sender(tag), s)
            except (ValueError, passport.Refused) as e:
                print('Stopped: %s.' % e)
            continue
        try:
            apdu = parse(text)
        except ValueError as e:
            print('Not an APDU: %s' % e)
            continue
        reply, sw = transmit(tag, *apdu)
        if reply:
            print(reply.hex(' ').upper())
            print(''.join(chr(c) if 32 <= c < 127 else '.' for c in reply))
        note = STATUS.get(sw) or {0x61: '%d more bytes, get them with 00C00000%02X' % (sw & 255, sw & 255),
                                  0x6C: 'wrong Le, use %02X' % (sw & 255)}.get(sw >> 8, '')
        print('SW %04X %s' % (sw, note))

def record(): # the chip is switched off again by nfc.sh, which then completes the record
    s = Session('nfc', 'nfc', OUT, interruptions=(GLib.Error,))
    s.know('adapter_model', 'built-in NFC', 'nfcd')
    s.cleanup = 'pending' if os.environ.get('DKIT_CHIP') == 'ours' else 'not_required'
    return s

def main():
    print('Test only cards you own. Hold the card to the back of the phone and keep it there.')
    print('APDUs are typed in hex, for example 00A4040007A000000247100100 selects the passport application.')
    print('Replies can contain the card number. A tag is saved, of other cards only what you agree to. Ctrl+C ends it.')
    print('\nWaiting for a card ...', flush=True)
    since, tried = None, False
    while True:
        present, tags = here()
        if not present:
            since, tried = None, False
        elif tags or time.time() - (since or time.time()) > 2:
            try:
                if tags:
                    # a card that stays there after an error is tried again, but recorded once
                    with contextlib.nullcontext() if tried else record() as s:
                        tried = True
                        names = describe(tags[0], s)
                    if names is not None:
                        talk(tags[0], names, desfire_command(tags[0], 0x60)[1] == 0xAF)
                        return
                if not tags:
                    print('\nA card that nfcd does not know, for example MIFARE Classic.')
                while here()[0]:
                    time.sleep(0.3)
            except ValueError as e: # an answer that does not fit
                print('Not read: %s.' % e)
                time.sleep(1)
                continue
            except GLib.Error as e:
                if here()[0]:
                    print('No answer: ' + e.message)
                    time.sleep(1)
                    continue
                print('The card was removed.')
            since, tried = None, False
            print('\nWaiting for a card ...', flush=True)
        else:
            since = since or time.time()
        time.sleep(0.2)

if __name__ == '__main__':
    for number in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(number, closed)
    try:
        nfc('/', 'Daemon', 'RequestMode', GLib.Variant('(uu)', (2, 5))) # reader mode while this runs
        main()
    except (KeyboardInterrupt, EOFError):
        print()
    except GLib.Error as e:
        sys.exit('The NFC service nfcd does not answer: ' + e.message)
    except OSError as e:
        sys.exit('The file was not saved: %s' % e)
