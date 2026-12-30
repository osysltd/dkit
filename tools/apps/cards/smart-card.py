# Reads a chip card in a USB reader through pcscd. The PIN of a card with keys is optional:
# you type it here, and it is never saved.
import argparse, os, pathlib, re, subprocess, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])) # the folder above apps and lib
from lib import store
from lib.cards import apdu, emv, ndef, opensc_runtime, pcsc_capture, pcsc_ownership, pcsc_transport, private_input
from lib.session import Session

OUT = os.environ.get('OUT') or os.path.expanduser('~/dkit-data')
SELECTED, READER_SNAPSHOT, LEASE = None, (), None
DEADLINE = None
PSE = b'1PAY.SYS.DDF01'
KINDS = (('A000000308000010000100', 'PIV, a card for signing in'), ('A000000397425446590201', 'GIDS, a Windows smart card'),
         ('A000000063504B43532D3135', 'PKCS#15, keys and certificates'), ('D27600012401', 'OpenPGP'),
         ('A0000000871002', 'USIM, a SIM card'), ('A0000002471001', 'passport or identity card'))

def remaining(maximum):
    value = maximum if DEADLINE is None else min(maximum, DEADLINE - time.monotonic())
    if value <= 0:
        raise TimeoutError('smart-card operation deadline reached')
    return value

def readers(timeout=5):
    return pcsc_ownership.inventory(timeout=remaining(timeout))

def wait(seconds=60, wanted=None):
    end, said = time.monotonic() + remaining(seconds), None
    while time.monotonic() < end:
        found = readers(timeout=min(5, max(.001, end - time.monotonic())))
        names = [str(reader) for reader in found]
        if wanted is not None:
            if names.count(wanted) != 1:
                raise ValueError('The selected reader is missing or ambiguous; no other reader is used.')
            found = [reader for reader in found if str(reader) == wanted]
        elif len(found) > 1:
            raise ValueError('More than one reader is connected. Use --list-readers and --reader with its exact name.')
        for reader in found:
            card = pcsc_ownership.Connection(str(reader), timeout=min(25, seconds), deadline=end)
            try:
                card.connect()
                return reader, card
            except pcsc_ownership.NoCard:
                card.__exit__(*sys.exc_info())
                if card.cleanup == 'failed':
                    raise
                need = 'Put the card into the reader ...'
            except pcsc_ownership.Busy:
                card.__exit__(*sys.exc_info())
                raise
            except pcsc_ownership.TransportError as e:
                card.__exit__(*sys.exc_info())
                if card.cleanup == 'failed':
                    raise
                need = 'The card does not answer, turn it over or wipe the chip (%s)' % e
            except BaseException:
                card.__exit__(*sys.exc_info())
                raise
        if not found:
            need = 'Plug in the card reader ...'
        if need != said:
            print(need, flush=True)
            said = need
        time.sleep(0.5)
    sys.exit('No card was read.')

def selection_args(command):
    if command not in ('opensc-tool', 'pkcs15-tool', 'pkcs11-tool'):
        return ()
    names = tuple(str(reader) for reader in readers())
    if not SELECTED or names != READER_SNAPSHOT or names.count(SELECTED) != 1:
        raise ValueError('Reader inventory changed; stop and select the intended reader again.')
    if command == 'pkcs11-tool':
        description = SELECTED[:64].rstrip()
        if not SELECTED.isascii() or sum(name[:64].rstrip() == description for name in names) != 1:
            raise ValueError('The PKCS#11 reader description is ambiguous; no PIN was sent.')
        return ('--slot-description', description)
    if sum(SELECTED in name for name in names) != 1:
        raise ValueError('The OpenSC reader selector is ambiguous; no card command was sent.')
    return ('--reader', SELECTED)

def bank_applications(apdu, result=None):
    found = emv.discover(apdu, PSE)
    if result is not None:
        result.update(found)
    return found['names']

def output(*command, text=''): # opensc knows many cards with keys and certificates
    class QueryText(str):
        pass
    command = (command[0],) + selection_args(command[0]) + command[1:]
    try:
        runner = opensc_runtime.run if command[0] in ('opensc-tool', 'pkcs15-tool', 'pkcs11-tool') else subprocess.run
        extra = {'selected': SELECTED, 'lease': LEASE} if runner is opensc_runtime.run else {}
        r = runner(command, capture_output=True, text=True, timeout=remaining(25), input=text, **extra)
    except subprocess.TimeoutExpired as error:
        if getattr(error, 'pcsc_cleanup', {}).get('status') == 'failed':
            raise
        value = QueryText('')
        value.complete = False
        return value
    value = QueryText(r.stdout.strip())
    value.complete = r.returncode == 0
    return value

def objects(*options, pin=None): # what the card lists through PKCS#11, and the error if it did not
    r = opensc_runtime.run(('pkcs11-tool',) + selection_args('pkcs11-tool') + options + ('--list-objects',), selected=SELECTED, lease=LEASE, capture_output=True, text=True, timeout=remaining(60),
        env=dict(os.environ, DKIT_PIN=pin or '')) # not in the arguments, which every user can see
    # the number after "Data object" is new in every session
    text = re.sub(r'^(Data object) \d+', r'\1', r.stdout, flags=re.M)
    found = [o.strip() for o in re.split(r'^(?=\S.* [Oo]bject)', text, flags=re.M) if ' object' in o.split('\n')[0].lower()]
    return found, r.stderr if r.returncode or 'CKR_' in r.stderr else ''

def content(kind, name, pin): # of one object, in hex
    try:
        r = opensc_runtime.run(('pkcs11-tool',) + selection_args('pkcs11-tool') + ('--login', '--pin', 'env:DKIT_PIN', '--read-object', '--type', kind, '--label', name), selected=SELECTED, lease=LEASE,
            capture_output=True, timeout=remaining(60), env=dict(os.environ, DKIT_PIN=pin))
    except subprocess.TimeoutExpired as error:
        if getattr(error, 'pcsc_cleanup', {}).get('status') == 'failed':
            raise
        return ''
    return r.stdout.hex() if r.returncode == 0 else ''

def tries_left(text):
    found = re.search(r'Tries left\s*: (\d+)', text)
    return int(found.group(1)) if found else None

def ask_pin(pins, show): # the text for the report: what the card shows only with its PIN
    left, before = tries_left(pins), None
    print('\nThis card has a PIN. A wrong one uses up a try, and without tries the card is blocked.')
    while True:
        if left == 0:
            show('  The PIN is blocked.')
            return []
        try:
            print('Tries left: %s' % ('unknown' if left is None else left))
            pin = private_input.line('PIN of this card, Enter = go on without it: ',
                                     deadline=time.monotonic() + remaining(60))
            if not pin:
                return []
            if left is not None and left < 3 and private_input.line(
                    'Only %d left. Type yes to send this PIN: ' % left,
                    deadline=time.monotonic() + remaining(60)).strip().lower() != 'yes':
                continue
        except (EOFError, KeyboardInterrupt) as error:
            if getattr(error, 'input_cleanup_failed', False):
                raise
            print()
            return []
        if before is None:
            before, _ = objects()
        try:
            after, error = objects('--login', '--pin', 'env:DKIT_PIN', pin=pin)
        except subprocess.TimeoutExpired as error:
            if getattr(error, 'pcsc_cleanup', {}).get('status') == 'failed':
                raise
            show('  The card did not answer to the PIN.')
            return []
        if not error:
            break
        code = re.search(r'CKR_\w+', error)
        code = code.group() if code else 'no reason given'
        now = tries_left(output('pkcs15-tool', '--list-pins'))
        if code == 'CKR_PIN_INCORRECT' and left is not None: # some cards do not tell the new number
            now = left - 1 if now is None else min(now, left - 1)
        left = now
        show('  The PIN was not accepted (%s)' % code)
        if code not in ('CKR_PIN_INCORRECT', 'CKR_PIN_LEN_RANGE', 'CKR_PIN_INVALID'):
            return []
    new = [o for o in after if o not in before]
    show('  With the PIN  %d more objects' % len(new) if new else '  With the PIN  nothing more than without it')
    details = []
    for o in new:
        label = re.search(r'^\s*label:\s*(.+)', o, re.M)
        name = label.group(1).strip().strip("'") if label else ''
        show('    %s%s' % (o.split('\n')[0], ', ' + name if name else ''))
        kind = {'Data': 'data', 'Cert': 'cert'}.get(o[:4]) # a private key never leaves the card
        details.append(o)
        if kind and name:
            details.append('  content:        ' + (content(kind, name, pin) or 'not readable'))
    return ['', 'Only with the PIN:'] + details if new else []

def main():
    global SELECTED, READER_SNAPSHOT, LEASE, DEADLINE
    parser = argparse.ArgumentParser(description='Read the explicitly selected PC/SC card.')
    parser.add_argument('--reader')
    parser.add_argument('--list-readers', action='store_true')
    parser.add_argument('--seconds', type=int, default=120, help='whole operation deadline, including PIN input, 1..3600 seconds')
    args = parser.parse_args()
    if not 1 <= args.seconds <= 3600:
        raise ValueError('smart-card duration must be 1..3600 seconds')
    if args.list_readers:
        for reader in readers(): print(str(reader))
        return
    with Session('smartcard', 'smart-card', OUT, required=True) as s:
        card = None
        DEADLINE = time.monotonic() + args.seconds
        try:
            reader, card = wait(args.seconds, wanted=args.reader)
            s.cleanup = 'pending'
            try:
                with card:
                    LEASE = card.lease
                    SELECTED, READER_SNAPSHOT = str(reader), tuple(str(item) for item in readers())
                    report(reader, card, s)
            finally:
                s.cleanup = card.cleanup
                failure = sys.exc_info()[1]
                provider_failed = getattr(failure, 'pcsc_cleanup', {}).get('status') == 'failed'
                if provider_failed:
                    s.cleanup = 'failed'
                if s.cleanup == 'failed':
                    s.warn('pcsc_cleanup_failed')
                    s.observe('pcsc.cleanup_errors', len(card.cleanup_errors) + int(provider_failed), scope='connection', source='pcsc')
        except BaseException as error:
            if (getattr(error, 'pcsc_cleanup', {}).get('status') == 'failed'
                    or getattr(error, 'input_cleanup_failed', False)):
                s.cleanup = 'failed'
            raise
        finally:
            LEASE = None
            DEADLINE = None
            if card is not None:
                card.__exit__(*sys.exc_info())

def report(reader, card, s):
    record, failed = pcsc_capture.Inventory(), False
    try:
        read_report(reader, card, s, record)
    except BaseException:
        failed = True
        record.fail('read_interrupted')
        raise
    finally:
        try:
            path = record.save(OUT, s)
            print('\nPrivate capture saved: ' + path)
        except (OSError, ValueError):
            if not failed:
                raise
            s.warn('capture_not_saved')
            print('The interrupted capture could not be saved.')


def read_report(reader, card, s, record):
    screen, details = record.text, record.details
    def show(text, full=None):
        print(ndef.clean(text), flush=True)
        screen.append(full or text)
    show('Selected PC/SC reader.', 'Reader  %s' % reader)
    atr = bytes(card.getATR())
    show('ATR received.', 'ATR     %s' % atr.hex(' ').upper())
    record.observe('atr', data=atr)
    apdu = pcsc_transport.sender(card)
    discovery = {}
    names = bank_applications(apdu, discovery)
    record.observe('application_directory', value=discovery, coverage=discovery['coverage'],
                   reason='discovery_incomplete' if discovery['coverage'] == 'partial' else None)
    show('Payment discovery: %s (%s; directory %s).' % (discovery['status'], discovery['source'], discovery['directory']))
    s.observe('payment.discovery', discovery['status'], scope='configured_or_directory_applications', source='card_reader',
              **({'coverage': 'partial', 'reason': 'discovery_incomplete'} if discovery['coverage'] == 'partial' else {}))
    if names:
        show('Kind    bank card')
        show(emv.INSPECTION_NOTICE)
        read_count, partial = 0, discovery['coverage'] == 'partial'
        for name in names:
            identifier = 'application.' + name.hex()
            record.request(identifier)
            app = emv.read_application(apdu, name)
            if not app:
                partial = True
                record.observe(identifier, coverage='unavailable', reason='application_not_read')
                show('  An application could not be read.')
                continue
            read_count += 1
            record.observe(identifier, value=app, coverage=app['coverage'],
                           reason='application_partial' if app['coverage'] == 'partial' else None)
            line = '  %-16s %%s  valid to %s  %d records' % (app['label'] or app['aid'], app['expiry'] or '-', len(app['records']))
            show('  Application %d: %d records captured.' % (read_count, len(app['records'])), line % (app['number'] or '-'))
            if app.get('coverage') == 'partial':
                partial = True
                show('  Partial read: ' + ', '.join(dict.fromkeys(x['reason'] for x in app['issues'])))
            details += ['', app['aid']] + ['  %s = %s' % x for x in sorted(app['tags'].items())]
            for p in app['payments'] or []:
                details.append('  payment ' + ', '.join('%s %s' % x for x in p.items()))
        s.observe('card.type', 'payment_card', scope='card')
        s.observe('payment.applications', read_count, 'applications', scope='card', requested=len(names),
                  **({'coverage': 'partial', 'reason': 'emv_read_incomplete'} if partial else {}))
        card.handoff()
    else:
        found = []
        for aid, text in KINDS:
            selected = emv.select(apdu, bytes.fromhex(aid)) is not None
            if selected:
                found.append(text)
                record.observe('application.' + aid.lower(), value={'kind': text})
            else:
                record.observe('application.' + aid.lower(), coverage='unavailable', reason='application_not_selected', exists=False)
        card.handoff()
        s.observe('card.applications_known', len(found), 'applications', scope='card', requested=len(KINDS))
        name = output('opensc-tool', '--name')
        show('Kind    smart card', 'Kind    %s' % (name if name and 'nsupported' not in name else ', '.join(found) or 'unknown'))
        for text in found:
            show('  has   ' + text)
        for what, option in (('certificates', '--list-certificates'), ('keys', '--list-keys'), ('PINs', '--list-pins')):
            text = output('pkcs15-tool', option)
            complete = getattr(text, 'complete', True)
            record.observe('opensc.' + what.lower(), value=text if text else None,
                           coverage='complete' if text and complete else 'partial' if text else 'unavailable',
                           reason=None if text and complete else 'query_incomplete' if text else 'query_unavailable')
            count = sum(line.startswith(('X.509', 'Private', 'PIN')) for line in text.splitlines())
            if count:
                show('  %-13s %d' % (what, count))
                details += ['', text]
            for number in re.findall(r'^\s*ID\s*: (\w+)', text, re.M) if what == 'certificates' else ():
                pem = output('pkcs15-tool', '--read-certificate', number)
                about = output('openssl', 'x509', '-noout', '-subject', '-issuer', '-dates', '-ext', 'extendedKeyUsage,subjectAltName', text=pem)
                for line in about.splitlines():
                    show('    Certificate detail captured.', '    ' + line.strip())
                details += ['', pem]
            if what == 'PINs' and count:
                details += ask_pin(text, lambda message: show('    Protected object captured.', message) if message.startswith('    ') else show(message))

try:
    main()
except KeyboardInterrupt:
    sys.exit('\nStopped.')
except pcsc_ownership.Busy as e:
    print('The selected reader is busy.', file=sys.stderr)
    if hasattr(e, 'pcsc_cleanup'):
        print('PC/SC cleanup failed.', file=sys.stderr)
    sys.exit(4)
except pcsc_ownership.TransportError as e:
    if hasattr(e, 'pcsc_cleanup'):
        print('PC/SC cleanup failed.', file=sys.stderr)
    sys.exit('The card was pulled out or stopped answering: %s' % e)
except Exception as e:
    if 'pcsc' in type(e).__module__.lower() or 'smartcard' in type(e).__module__:
        sys.exit('The smart card service does not answer: %s' % e)
    raise
