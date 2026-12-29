# Reads a chip card in a USB reader through pcscd. The PIN of a card with keys is optional:
# you type it here, and it is never saved.
import getpass, os, pathlib, re, subprocess, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])) # the folder above apps and lib
from lib import store
from lib.cards import emv
from lib.session import Session
from smartcard.CardConnection import CardConnection
from smartcard.Exceptions import CardConnectionException, NoCardException
from smartcard.System import readers

OUT = os.environ.get('OUT') or os.path.expanduser('~/dkit-data')
PSE = b'1PAY.SYS.DDF01'
KINDS = (('A000000308000010000100', 'PIV, a card for signing in'), ('A000000397425446590201', 'GIDS, a Windows smart card'),
         ('A000000063504B43532D3135', 'PKCS#15, keys and certificates'), ('D27600012401', 'OpenPGP'),
         ('A0000000871002', 'USIM, a SIM card'), ('A0000002471001', 'passport or identity card'))

def wait(seconds=60):
    end, said = time.time() + seconds, None
    while time.time() < end:
        found = readers()
        for reader in found:
            card = reader.createConnection()
            try:
                card.connect()
                return reader, card
            except NoCardException:
                need = 'Put the card into the reader ...'
            except CardConnectionException as e:
                need = 'The card does not answer, turn it over or wipe the chip (%s)' % e
        if not found:
            need = 'Plug in the card reader ...'
        if need != said:
            print(need, flush=True)
            said = need
        time.sleep(0.5)
    sys.exit('No card was read.')

def sender(card):
    t0 = card.getProtocol() == CardConnection.T0_protocol
    def apdu(command):
        command = list(command)
        if t0 and len(command) > 5 and len(command) == 6 + command[4]:
            command.pop() # T=0 has no length of the answer after data
        data, a, b = card.transmit(command)
        if a == 0x6C:
            data, a, b = card.transmit(command[:4] + [b])
        while a == 0x61:
            more, a, b = card.transmit([command[0] & 0x03, 0xC0, 0, 0, b])
            data += more
        return bytes(data) + bytes((a, b))
    return apdu

def bank_applications(apdu): # from the directory of the chip, or the well-known ones
    answer = emv.select(apdu, PSE)
    if not answer:
        return []
    file, names = dict(emv.tlv(answer)).get(0x88, b'\x01')[0], []
    for number in range(1, 17):
        record = emv.read_record(apdu, file, number)
        if not record:
            break
        names += [v for t, v in emv.tlv(record) if t == 0x4F]
    return list(dict.fromkeys(names))

def output(*command, text=''): # opensc knows many cards with keys and certificates
    try:
        r = subprocess.run(command, capture_output=True, text=True, timeout=25, input=text)
    except subprocess.TimeoutExpired:
        return ''
    return r.stdout.strip()

def objects(*options, pin=None): # what the card lists through PKCS#11, and the error if it did not
    r = subprocess.run(('pkcs11-tool',) + options + ('--list-objects',), capture_output=True, text=True, timeout=60,
        env=dict(os.environ, DKIT_PIN=pin or '')) # not in the arguments, which every user can see
    # the number after "Data object" is new in every session
    text = re.sub(r'^(Data object) \d+', r'\1', r.stdout, flags=re.M)
    found = [o.strip() for o in re.split(r'^(?=\S.* [Oo]bject)', text, flags=re.M) if ' object' in o.split('\n')[0].lower()]
    return found, r.stderr if r.returncode or 'CKR_' in r.stderr else ''

def content(kind, name, pin): # of one object, in hex
    try:
        r = subprocess.run(('pkcs11-tool', '--login', '--pin', 'env:DKIT_PIN', '--read-object', '--type', kind, '--label', name),
            capture_output=True, timeout=60, env=dict(os.environ, DKIT_PIN=pin))
    except subprocess.TimeoutExpired:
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
            pin = getpass.getpass('PIN of this card, Enter = go on without it: ')
            if not pin:
                return []
            if left is not None and left < 3 and input('Only %d left. Type yes to send this PIN: ' % left).strip().lower() != 'yes':
                continue
        except (EOFError, KeyboardInterrupt):
            print()
            return []
        if before is None:
            before, _ = objects()
        try:
            after, error = objects('--login', '--pin', 'env:DKIT_PIN', pin=pin)
        except subprocess.TimeoutExpired:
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
    reader, card = wait()
    with Session('smartcard', 'smart-card', OUT) as s:
        report(reader, card, s)

def report(reader, card, s):
    screen, details = [], []
    def show(text, full=None):
        print(text, flush=True)
        screen.append(full or text)
    show('Reader  %s' % reader)
    show('ATR     %s' % bytes(card.getATR()).hex(' ').upper())
    apdu = sender(card)
    names = bank_applications(apdu)
    if names:
        show('Kind    bank card')
        for name in names:
            app = emv.read_application(apdu, name)
            if not app:
                show('  %s  does not open' % name.hex().upper())
                continue
            line = '  %-16s %%s  valid to %s  %d records' % (app['label'] or app['aid'], app['expiry'] or '-', len(app['records']))
            show(line % emv.masked(app['number']), line % (app['number'] or '-'))
            details += ['', app['aid']] + ['  %s = %s' % x for x in sorted(app['tags'].items())]
            for p in app['payments'] or []:
                details.append('  payment ' + ', '.join('%s %s' % x for x in p.items()))
        s.observe('card.type', 'payment_card', scope='card')
        s.observe('payment.applications', len(names), 'applications', scope='card')
        card.disconnect()
    else:
        found = [text for aid, text in KINDS if emv.select(apdu, bytes.fromhex(aid)) is not None]
        card.disconnect()
        s.observe('card.applications_known', len(found), 'applications', scope='card', requested=len(KINDS))
        name = output('opensc-tool', '--name')
        show('Kind    %s' % (name if name and 'nsupported' not in name else ', '.join(found) or 'unknown'))
        for text in found:
            show('  has   ' + text)
        for what, option in (('certificates', '--list-certificates'), ('keys', '--list-keys'), ('PINs', '--list-pins')):
            text = output('pkcs15-tool', option)
            count = sum(line.startswith(('X.509', 'Private', 'PIN')) for line in text.splitlines())
            if count:
                show('  %-13s %d' % (what, count))
                details += ['', text]
            for number in re.findall(r'^\s*ID\s*: (\w+)', text, re.M) if what == 'certificates' else ():
                pem = output('pkcs15-tool', '--read-certificate', number)
                about = output('openssl', 'x509', '-noout', '-subject', '-issuer', '-dates', '-ext', 'extendedKeyUsage,subjectAltName', text=pem)
                for line in about.splitlines():
                    show('    ' + line.strip())
                details += ['', pem]
            if what == 'PINs' and count:
                details += ask_pin(text, show)
    path = store.save('%s/smart-card-%s.txt' % (OUT, time.strftime('%Y%m%d-%H%M%S')), '\n'.join(screen + details) + '\n')
    s.keep(path)
    print('\nSaved, with all details: ' + path)

try:
    main()
except KeyboardInterrupt:
    sys.exit('\nStopped.')
except CardConnectionException as e:
    sys.exit('The card was pulled out or stopped answering: %s' % e)
except Exception as e:
    if 'pcsc' in type(e).__module__.lower() or 'smartcard' in type(e).__module__:
        sys.exit('The smart card service does not answer: %s' % e)
    raise
