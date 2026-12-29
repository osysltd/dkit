# The part of nfc.sh that talks to the NFC service nfcd: waits for a card, says what it is, sends APDUs
import ctypes, os, re, sys, time
from gi.repository import Gio, GLib

NFCD = 'org.sailfishos.nfc.daemon'
OUT = os.environ.get('OUT') or os.path.expanduser('~/dkit-data')
KINDS = {1: 'Type 1', 2: 'Type 2, for example NTAG or MIFARE Ultralight', 4: 'Type 3, FeliCa',
         8: 'ISO 14443-4, type A', 16: 'ISO 14443-4, type B', 32: 'another NFC device'}
APPS = (('payment card', b'2PAY.SYS.DDF01'), ('passport or ID card', bytes.fromhex('A0000002471001')),
        ('NDEF tag', bytes.fromhex('D2760000850101')), ('MIFARE DESFire', bytes.fromhex('D2760000850100')),
        ('FIDO security key', bytes.fromhex('A0000006472F0001')))
BRANDS = {'A000000003': 'Visa', 'A000000004': 'Mastercard', 'A000000025': 'American Express',
          'A000000065': 'JCB', 'A000000152': 'Discover', 'A000000333': 'UnionPay', 'A000000658': 'Mir'}
STATUS = {0x9000: 'OK', 0x6700: 'wrong length', 0x6982: 'not allowed without authentication',
          0x6985: 'not allowed now', 0x6A80: 'wrong data', 0x6A81: 'not supported', 0x6A82: 'not found',
          0x6A86: 'wrong P1 or P2', 0x6B00: 'wrong P1 or P2', 0x6D00: 'unknown command', 0x6E00: 'unknown class'}

bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)

def nfc(path, interface, method, args=None):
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

def here():
    state = nfc('/nfc0', 'Adapter', 'GetAll')
    return state[5], state[6]

def describe(tag):
    interfaces = nfc(tag, 'Tag', 'GetInterfaces')[0]
    kind = nfc(tag, 'Tag', 'GetProtocol')[0]
    print('\nCard: ' + KINDS.get(kind, 'unknown protocol %d' % kind))
    if 'org.sailfishos.nfc.TagType2' in interfaces:
        print('Serial number: ' + bytes(nfc(tag, 'TagType2', 'GetSerial')[0]).hex(' ').upper())
    if 'org.sailfishos.nfc.IsoDep' not in interfaces:
        return False
    for name, aid in APPS:
        reply, sw = transmit(tag, 0, 0xA4, 4, 0, aid, 256)
        if sw != 0x9000:
            continue
        brands = []
        for m in re.finditer(rb'\x4f([\x05-\x10])', reply): # application identifiers in the list of a payment card
            found = reply[m.end():m.end() + m[1][0]].hex().upper()
            brands.append(BRANDS.get(found[:10], found))
        print('Found: ' + name + (', ' + ', '.join(dict.fromkeys(brands)) if brands else ''))
    return True

def known_keys(kind): # from "dkit keys" and your own list, without repeats
    found = {}
    for name in ('my_%s.dic' % kind, '%s_default_keys.dic' % kind):
        try:
            with open(OUT + '/keys/' + name, 'rb') as f:
                found.update((bytes.fromhex(m[1].decode()), 0) for m in re.finditer(rb'^[ \t]*((?:[0-9A-Fa-f]{2})+)(?=\s|#|$)', f.read(), re.M))
        except FileNotFoundError:
            pass
    return list(found)

def cipher(key, data, encrypt): # one block, AES or DES with one to three keys
    c, out = ctypes.CDLL('libcrypto.so.3'), ctypes.create_string_buffer(len(data))
    if len(data) == 16:
        k = ctypes.create_string_buffer(256)
        (c.AES_set_encrypt_key if encrypt else c.AES_set_decrypt_key)(key, 128, k)
        (c.AES_encrypt if encrypt else c.AES_decrypt)(data, out, k)
    else:
        k = [ctypes.create_string_buffer(128) for _ in range(3)]
        for i in range(3):
            c.DES_set_key_unchecked((key * 3)[8 * i:8 * i + 8] if len(key) != 16 else (key + key)[8 * i:8 * i + 8], k[i])
        c.DES_ecb3_encrypt(data, out, *k, int(encrypt))
    return out.raw

def desfire(tag, ins, data=b''): # data and the status byte
    for _ in range(2):
        reply, sw = transmit(tag, 0x90, ins, 0, 0, data, 256)
        if sw != 0x91CA: # it dropped a login that was not finished and wants the command again
            break
    return (reply, sw & 255) if sw >> 8 == 0x91 else (b'', -1)

def login(tag, ins, no, key): # True if the key is right
    challenge, status = desfire(tag, ins, bytes([no]))
    if status != 0xAF:
        raise ValueError('the card answers the login with %02X' % (status & 255))
    size = 16 if ins == 0xAA else 8
    xor = lambda a, b: bytes(x ^ y for x, y in zip(a, b))
    blocks = lambda d: [d[i:i + size] for i in range(0, len(d), size)]
    plain = b''.join(xor(cipher(key, b, False), iv) for b, iv in zip(blocks(challenge), [bytes(size)] + blocks(challenge)))
    # the oldest login decrypts what it sends, the others encrypt
    last, answer = bytes(size) if ins == 0x0A else challenge[-size:], b''
    for b in blocks(os.urandom(len(challenge)) + plain[1:] + plain[:1]):
        last = cipher(key, xor(b, last), ins != 0x0A)
        answer += last
    return desfire(tag, 0xAF, answer)[1] == 0

def key_kind(tag, no): # the login that the card accepts for this key, 0: none of them
    for ins in (0x0A, 0x1A, 0xAA):
        challenge, status = desfire(tag, ins, bytes([no]))
        if status == 0xAF:
            return [ins]
        if status == 0x40: # there is no such key
            return None
    return [0]

def check_keys(tag):
    keys = known_keys('mfdes')
    if not keys:
        print('There are no key lists yet, get them with the icon Key lists or: dkit keys')
        return
    # the lowest bits of a DES key do not count
    masked = lambda k: bytes(b & 0xFE for b in k)
    lists = {0x0A: {masked(k * 2 if len(k) == 8 else k): k for k in keys if len(k) in (8, 16)},
             0x1A: {masked(k): k for k in keys if len(k) == 24}, 0xAA: {k: k for k in keys if len(k) == 16}}
    desfire(tag, 0x5A, bytes(3))
    apps, status = desfire(tag, 0x6A)
    while status == 0xAF:
        more, status = desfire(tag, 0xAF)
        apps += more
    if status:
        print('The card does not list its applications without a login.')
        more = input('Application, six hex digits as the card sends them, Enter = only the card: ').strip()
        apps = bytes.fromhex(more)
        if len(apps) not in (0, 3):
            raise ValueError('an application has six hex digits')
    print('%d applications. Keep the card still, Ctrl+C ends it.' % (len(apps) // 3))
    names, found, total = {0x0A: 'DES', 0x1A: '3K3DES', 0xAA: 'AES'}, {}, 0
    for aid in [bytes(3)] + [apps[i:i + 3] for i in range(0, len(apps), 3)]:
        title = 'Application ' + aid.hex().upper() if any(aid) else 'Card'
        if desfire(tag, 0x5A, aid)[1]:
            print(title + ': cannot be selected')
            continue
        for no in range(14 if any(aid) else 1):
            kind = key_kind(tag, no)
            if not kind:
                break
            total += 1
            ins = kind[0]
            tries = [k for k in found if k in lists.get(ins, {})] + list(lists.get(ins, {})) # keys found before come first
            right = next((k for k in dict.fromkeys(tries) if login(tag, ins, no, k)), None)
            print('%s, key %d, %s: %s' % (title, no, names.get(ins, 'no usual login'), lists[ins][right].hex().upper() if right else 'not in the lists'), flush=True)
            if right:
                found[right] = 0
                desfire(tag, 0x5A, aid) # ends the login
    print('%d keys checked. A known key should be replaced.' % total)

def talk(tag, is_desfire):
    while True:
        text = input('APDU, or k for known DESFire keys> ' if is_desfire else 'APDU> ').strip()
        if not text:
            return False
        if is_desfire and text.lower() == 'k':
            try:
                check_keys(tag)
            except ValueError as e:
                print('Stopped: %s' % e)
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

def main():
    print('Test only cards you own. Hold the card to the back of the phone and keep it there.')
    print('APDUs are typed in hex, for example 00A4040007A000000247100100 selects the passport application.')
    print('Replies can contain the card number. Nothing is saved. An empty line or Ctrl+C ends it.')
    print('\nWaiting for a card ...', flush=True)
    since = None
    while True:
        present, tags = here()
        if not present:
            since = None
        elif tags or time.time() - (since or time.time()) > 2:
            try:
                if tags and describe(tags[0]):
                    if not talk(tags[0], desfire(tags[0], 0x60)[1] == 0xAF):
                        return
                else:
                    print('This card does not understand APDUs. Try another one.' if tags else
                          '\nA card that nfcd does not know, for example MIFARE Classic.')
                    while here()[0]:
                        time.sleep(0.3)
            except GLib.Error as e:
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

try:
    nfc('/', 'Daemon', 'RequestMode', GLib.Variant('(uu)', (2, 5))) # reader mode while this runs
    main()
except (KeyboardInterrupt, EOFError):
    print()
except GLib.Error as e:
    sys.exit('The NFC service nfcd does not answer: ' + e.message)
