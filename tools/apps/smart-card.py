# Reads a chip card in a USB reader through pcscd. Only commands that need no PIN.
import os, re, subprocess, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'lib'))
import emv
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

def main():
    reader, card = wait()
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
        card.disconnect()
    else:
        found = [text for aid, text in KINDS if emv.select(apdu, bytes.fromhex(aid)) is not None]
        card.disconnect()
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
    os.makedirs(OUT, exist_ok=True)
    path = '%s/smart-card-%s.txt' % (OUT, time.strftime('%Y%m%d-%H%M%S'))
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as f:
        f.write('\n'.join(screen + details) + '\n')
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
