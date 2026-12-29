# The part of chameleon.sh that talks to the device. Another port: chameleon.py /dev/ttyACM1
import glob, json, os, re, sys, time
import serial
from serial.tools import list_ports
import emv

OUT = os.environ.get('OUT') or os.path.expanduser('~/dkit-data')
SOH, EOT, ACK, NAK, ESC = b'\x01', b'\x04', b'\x06', b'\x15', b'\x1b'
BLOCK = 128

class Failed(Exception):
    pass

def command(text): # the answer without its status, or None if there is only a status
    port.reset_input_buffer()
    port.write(text.encode('ascii', 'replace') + b'\r')
    status = port.readline().decode('ascii', 'replace').strip()
    code, _, message = status.partition(':')
    if not code.isdigit():
        raise Failed('no answer to ' + text)
    if code == '101':
        return port.readline().decode('ascii', 'replace').strip()
    if int(code) >= 200:
        raise Failed('%s: %s' % (text, message.lower()))
    return message if code in ('110', '120', '121') else None

def receive(text): # XMODEM from the device
    command(text)
    data, number = b'', 1
    port.write(NAK)
    while True:
        start = port.read(1)
        if start == EOT:
            port.write(ACK)
            return data
        frame = port.read(BLOCK + 3)
        block = frame[2:-1]
        # no NAK for a damaged block: the firmware would go on with the next one
        if start != SOH or len(block) < BLOCK or frame[0] != number or frame[1] != 255 - number or frame[-1] != sum(block) & 255:
            port.write(ESC)
            raise Failed('the transfer stopped after %d bytes, try again' % len(data))
        data += block
        number = number + 1 & 255
        port.write(ACK)

def send(text, data): # XMODEM to the device
    command(text)
    if port.read(1) != NAK:
        port.write(ESC)
        raise Failed('the device does not take the file')
    port.reset_input_buffer()
    for i in range(0, len(data), BLOCK):
        block, number = data[i:i + BLOCK].ljust(BLOCK, b'\0'), i // BLOCK + 1 & 255
        for _ in range(5):
            port.write(SOH + bytes((number, 255 - number)) + block + bytes((sum(block) & 255,)))
            if port.read(1) == ACK:
                break
        else:
            port.write(ESC)
            raise Failed('the transfer stopped after %d bytes' % i)
    port.write(EOT)
    if port.read(1) != ACK:
        raise Failed('the device did not confirm the end of the file')

def ask(text):
    return input(text).strip()

def path(kind, end):
    os.makedirs(OUT, exist_ok=True)
    return '%s/chameleon-%s-%s.%s' % (OUT, kind.lower(), time.strftime('%Y%m%d-%H%M%S'), end)

def choose_slot():
    slot = ask('Slot: ') # 8 or fewer, depends on the firmware
    if not slot.isdigit():
        raise Failed('there is no slot ' + slot)
    command('SETTING=' + slot)

def choose_type():
    types = command('CONFIG=?').split(',')
    for i, name in enumerate(types, 1):
        print('  %2d  %s' % (i, name))
    n = ask('Number: ')
    if not n.isdigit() or not 1 <= int(n) <= len(types):
        raise Failed('there is no type ' + n)
    command('CONFIG=' + types[int(n) - 1])

def save_card():
    size = int(command('MEMSIZE?'))
    if not size:
        raise Failed('there is no card in this slot')
    data = receive('DOWNLOAD')[:size]
    if len(data) < size:
        raise Failed('only %d of %d bytes arrived' % (len(data), size))
    name = path(command('CONFIG?'), 'bin')
    with open(name, 'xb') as f:
        f.write(data)
    print('Saved: ' + name)

def load_card():
    size = int(command('MEMSIZE?'))
    if not size:
        raise Failed('choose the card type first')
    files = sorted(glob.glob(OUT + '/*.bin'))
    for i, name in enumerate(files, 1):
        print('  %2d  %s, %d bytes' % (i, os.path.basename(name), os.path.getsize(name)))
    name = ask('Number or file: ')
    if name.isdigit() and 1 <= int(name) <= len(files):
        name = files[int(name) - 1]
    with open(os.path.expanduser(name), 'rb') as f:
        data = f.read(65536)
    if len(data) != size:
        print('The file has %d bytes, the card type of this slot has %d.' % (len(data), size))
    if ask('This replaces the card in slot %s. Continue? y/N: ' % command('SETTING?')).lower() != 'y':
        return
    send('UPLOAD', data[:size])
    if receive('DOWNLOAD')[:min(size, len(data))] != data[:size]:
        raise Failed('the card in the slot differs from the file')
    command('STORE')
    print('Loaded and stored.')

def can_record():
    if 'MF_DETECTION_1K' not in command('CONFIG=?').split(','):
        raise Failed('the firmware on this device cannot record logins')

def record_logins():
    can_record()
    print('The slot becomes a MIFARE Classic card that records how a reader logs in.')
    size = ask('1 = 1K, 4 = 4K, Enter = back: ')
    if size not in ('1', '4'):
        return
    command('CONFIG=MF_DETECTION_%sK' % size)
    command('DETECTION=0')
    print('Hold the device to your reader a few times, connect it again and choose 6.')

def show_logins():
    can_record()
    raw = receive('DETECTION?')
    end, i, logins = int.from_bytes(raw[:2], 'little'), 2, {}
    while i + 4 <= min(end, len(raw)): # each entry: kind, length, two bytes of time, data
        entry = raw[i + 4:i + 4 + raw[i + 1]]
        i += 4 + raw[i + 1]
        if len(entry) == 22 and entry[0] & 0xF2 == 0x60: # key and flags, sector, UID, nt, nr, ar, at
            key = entry[2:6].hex(), entry[1], 'AB'[entry[0] & 1]
            found = logins.setdefault(key, [])
            if entry[6:10] not in [e[:4] for e in found]:
                found.append(entry[6:18])
    if not logins:
        print('No logins were recorded.')
        return
    lines = []
    for (uid, sector, key), found in sorted(logins.items()):
        lines.append('# sector %d, key %s, %d different logins' % (sector, key, len(found)))
        if len(found) > 1: # two logins with the same key are enough to calculate it
            lines.append(' '.join(['mfkey32v2', uid] + [e[n:n + 4].hex() for e in found[:2] for n in (0, 4, 8)]))
        else:
            lines.append('# one more login is needed')
    name = path('logins', 'txt')
    with open(name, 'x') as f:
        f.write('\n'.join(lines) + '\n')
    print('\n'.join(lines) + '\nSaved: ' + name + '\nThe program mfkey32v2 calculates the keys from these lines.')

def known_keys(kind): # from "dkit keys" and your own list, without repeats
    found = {}
    for name in ('my_%s.dic' % kind, '%s_default_keys.dic' % kind):
        try:
            with open(OUT + '/keys/' + name, 'rb') as f:
                found.update((bytes.fromhex(m[1].decode()), 0) for m in re.finditer(rb'^[ \t]*((?:[0-9A-Fa-f]{2})+)(?=\s|#|$)', f.read(), re.M))
        except FileNotFoundError:
            pass
    return list(found)

def reader_slot(): # the reader needs a slot, so take one that has no card
    slot, first = 1, command('SETTING?')
    while True:
        try:
            command('SETTING=%d' % slot)
        except Failed:
            break
        if command('CONFIG?') in ('NONE', 'ISO14443A_READER'):
            return first
        slot += 1
    command('SETTING=' + first)
    raise Failed('all slots hold a card. Empty one: choose it and the card type NONE')

def check_keys():
    if 'ISO14443A_READER' not in command('CONFIG=?').split(','):
        raise Failed('the firmware on this device cannot read cards')
    keys = known_keys('mfc')
    keys = [k for k in keys if len(k) == 6]
    if not keys:
        raise Failed('there are no key lists yet, get them with the icon Key lists or: dkit keys')
    first = reader_slot()
    before = command('CONFIG?')
    try:
        command('CONFIG=ISO14443A_READER')
        ask('Hold your MIFARE Classic card to the device and press Enter. ')
        check_card(keys)
    finally:
        command('CONFIG=' + before)
        command('SETTING=' + first)

def check(kind, block, keys): # UID, SAK and the number of the key or NONE
    for _ in range(20):
        answer = command('CHECK_KEYS %02X%02X' % (kind, block) + b''.join(keys).hex().upper())
        if answer and answer != 'NO CARD':
            return answer.split()
        time.sleep(0.2)
    raise Failed('there is no card, or it was moved')

def check_card(keys):
    uid, sak, _ = check(0x60, 0, [])
    sectors = {'09': 5, '08': 16, '88': 16, '28': 16, '19': 32, '18': 40, '38': 40, '98': 40}.get(sak)
    if not sectors:
        raise Failed('the card %s with SAK %s is not a MIFARE Classic' % (uid, sak))
    print('Card %s with %d sectors, %d known keys. Ctrl+C ends it.' % (uid, sectors, len(keys)))
    found, lines = {}, []
    for sector in range(sectors):
        block = 4 * sector if sector < 32 else 128 + 16 * (sector - 32)
        for name, kind in (('A', 0x60), ('B', 0x61)):
            tries, right = list(dict.fromkeys([*found, *keys])), None # keys found before come first
            for i in range(0, len(tries), 40):
                print('\rSector %d, key %s: %d of %d ' % (sector, name, i, len(tries)), end='', flush=True)
                now, _, number = check(kind, block, tries[i:i + 40])
                if now != uid:
                    raise Failed('this is another card')
                if number != 'NONE':
                    right = tries[i + int(number)]
                    found[right] = 0
                    break
            line = 'Sector %d, key %s: %s' % (sector, name, right.hex().upper() if right else 'not in the lists')
            print('\r' + line.ljust(50))
            lines.append(line)
    name = path('keys', 'txt')
    with open(name, 'x') as f:
        f.write('Card %s\n%s\n' % (uid, '\n'.join(lines)))
    print('Saved: ' + name)

SECTORS = {'09': 5, '08': 16, '88': 16, '28': 16, '19': 32, '18': 40, '38': 40, '98': 40}

def sector_block(sector): # the first block of a sector and how many blocks it has
    return (4 * sector, 4) if sector < 32 else (128 + 16 * (sector - 32), 16)

def read_blocks(first, count, kind, key): # one READ_MF, a list of blocks or None
    answer = command('READ_MF %02X%02X%02X%s' % (kind, first, count, key.hex().upper()))
    if answer and answer != 'NO DATA' and len(answer) == count * 32:
        return [bytes.fromhex(answer[i * 32:i * 32 + 32]) for i in range(count)]
    return None

def read_sector(first, count, keyA, keyB): # a list of count blocks, each the bytes or None
    for kind, key in ((0x60, keyA), (0x61, keyB)):
        if not key:
            continue
        out = []
        for i in range(0, count, 15): # READ_MF reads at most 15 blocks at once
            part = read_blocks(first + i, min(15, count - i), kind, key)
            if part is None:
                break
            out += part
        if len(out) == count:
            return out
    blocks = [] # a sector can mix the rights of key A and B, so try each block on its own
    for b in range(count):
        one = None
        for kind, key in ((0x60, keyA), (0x61, keyB)):
            if key and (one := read_blocks(first + b, 1, kind, key)):
                one = one[0]
                break
        blocks.append(one if isinstance(one, bytes) else None)
    return blocks

def find_sector_keys(sector, keys, found, uid): # key A and B of one sector from the lists
    first, _ = sector_block(sector)
    out = {}
    for name, kind in (('A', 0x60), ('B', 0x61)):
        tries = list(dict.fromkeys([*found.values(), *keys])) # keys found before come first
        for i in range(0, len(tries), 40):
            now, _, number = check(kind, first, tries[i:i + 40])
            if now != uid:
                raise Failed('this is another card')
            if number != 'NONE':
                out[name] = found[sector, name] = tries[i + int(number)]
                break
    return out.get('A'), out.get('B')

def read_classic(uid, sectors, keys, say): # the dump, the found keys and the number of unread blocks
    say('MIFARE Classic, %d sectors. Looking for keys and reading.' % sectors)
    dump = bytearray((1024 if sectors <= 16 else 4096))
    found, unread = {}, 0
    for sector in range(sectors):
        first, count = sector_block(sector)
        keyA, keyB = find_sector_keys(sector, keys, found, uid)
        blocks = read_sector(first, count, keyA, keyB) if (keyA or keyB) else [None] * count
        for b, block in enumerate(blocks):
            if block is None:
                unread += 1
            else:
                dump[(first + b) * 16:(first + b) * 16 + 16] = block
        trailer = bytearray(dump[(first + count - 1) * 16:(first + count - 1) * 16 + 16])
        if blocks[count - 1] is None: # the card did not give the trailer: default rights
            trailer[6:10] = b'\xff\x07\x80\x69'
        if keyA:
            trailer[0:6] = keyA # a read of the trailer hides key A
        if keyB:
            trailer[10:16] = keyB
        dump[(first + count - 1) * 16:(first + count - 1) * 16 + 16] = trailer
        say('  sector %2d: key A %s, key B %s' % (sector,
            keyA.hex().upper() if keyA else '-', keyB.hex().upper() if keyB else '-'))
    return bytes(dump), found, unread

def slots(): # the numbers of all slots of the device
    first, found = command('SETTING?'), []
    n = 1
    while True:
        try:
            command('SETTING=%d' % n)
        except Failed:
            break
        found.append(n)
        n += 1
    command('SETTING=' + first)
    return found

def ring_slot(every, reader): # the next slot for a card, the oldest when they are all full
    store = OUT + '/auto/ring'
    caps = [s for s in every if s != int(reader)]
    try:
        with open(store) as f:
            index = int(f.read())
    except (OSError, ValueError):
        index = 0
    os.makedirs(OUT + '/auto', exist_ok=True)
    with open(store, 'w') as f:
        f.write(str(index + 1))
    return caps[index % len(caps)]

def keep_card(slot, size, dump): # write the dump into an emulation slot
    command('SETTING=%d' % slot)
    command('CONFIG=MF_CLASSIC_%s' % size)
    if int(command('MEMSIZE?')) != len(dump):
        raise Failed('the slot does not take %d bytes' % len(dump))
    send('UPLOAD', dump)
    command('STORE')

def led_blink(): # let the green LED blink on card traffic while the auto mode works
    try:
        before = command('LEDGREEN?')
        command('LEDGREEN=CODEC_RX')
        return before
    except Failed:
        return None

# ISO 14443-4, needs a firmware that waits long enough: 2026-12-28+Classic6 or newer. The
# field stays on between two SEND, so the phone can send the blocks one by one.

def crc_a(data):
    crc = 0x6363
    for x in data:
        x ^= crc & 255
        x ^= x << 4 & 255
        crc = crc >> 8 ^ x << 8 ^ x << 3 ^ x >> 4
    return bytes((crc & 255, crc >> 8 & 255))

def frame(data, crc=True): # the answer of the card or None
    answer = command('SEND ' + (data + crc_a(data) if crc else data).hex().upper())
    if not answer or not re.fullmatch('(?:[0-9A-F]{2})+', answer):
        return None
    port.readline() # number of bits
    if port.readline().strip() != b'PARITY OK':
        return None
    answer = bytes.fromhex(answer)
    if not crc:
        return answer
    return answer[:-2] if len(answer) > 2 and crc_a(answer[:-2]) == answer[-2:] else None

def select_card(): # True if a card is selected
    command('FIELD=0')
    time.sleep(0.02)
    command('FIELD=1')
    time.sleep(0.02)
    # the first frame goes out before the card has power
    if not any(frame(b'\x52', False) for _ in range(3)):
        return False
    for level in (0x93, 0x95, 0x97):
        part = frame(bytes((level, 0x20)), False)
        if not part or len(part) != 5:
            return False
        sak = frame(bytes((level, 0x70)) + part)
        if not sak:
            return False
        if not sak[0] & 4:
            return True
    return False

class IsoCard:
    def __init__(self):
        for _ in range(30):
            self.ats = frame(b'\xE0\x40') if select_card() else None # blocks of up to 48 bytes fit into SEND
            if self.ats:
                break
        else:
            raise Failed('the card does not answer to ISO 14443-4 commands')
        self.number = 0
        size = self.ats[1] & 15 if len(self.ats) > 1 else 2
        self.size = (16, 24, 32, 40, 48, 64)[min(size, 5)] - 3

    def block(self, data): # one block and its answer, repeated if it was damaged
        answer = frame(data)
        for _ in range(4):
            while answer and answer[0] & 0xF7 == 0xF2: # the card asks for more time
                answer = frame(answer[:1] + bytes((answer[-1] & 0x3F,)))
            if answer:
                return answer
            answer = frame(bytes((0xB2 | self.number,)))
            if answer and answer[0] == 0xA2 | (self.number ^ 1): # it has not seen the block
                answer = frame(data)
        raise Failed('the card was moved')

    def apdu(self, data):
        while len(data) > self.size:
            answer = self.block(bytes((0x12 | self.number,)) + data[:self.size])
            if answer[0] != 0xA2 | self.number:
                raise Failed('the card does not take a long command')
            data = data[self.size:]
            self.number ^= 1
        answer, out = self.block(bytes((0x02 | self.number,)) + data), b''
        while True:
            if answer[0] & 0xEE != 0x02 or answer[0] & 1 != self.number:
                raise Failed('the card answers out of order')
            out += answer[1:]
            self.number ^= 1
            if not answer[0] & 0x10:
                return out
            answer = self.block(bytes((0xA2 | self.number,)))

    def __call__(self, data): # an APDU, with the rest of a long answer and the right length
        out = self.apdu(data)
        if len(out) == 2 and out[0] == 0x6C:
            out = self.apdu(data[:-1] + out[1:])
        while len(out) >= 2 and out[-2] == 0x61:
            out = out[:-2] + self.apdu(b'\x00\xC0\x00\x00' + out[-1:])
        return out

def desfire(card, say): # what a DESFire shows without a key, False if it is another card
    def native(code, data=b''):
        out, answer = b'', card(bytes((0x90, code, 0, 0)) + (bytes((len(data),)) + data if data else b'') + b'\0')
        while answer[-2:] == b'\x91\xAF':
            out, answer = out + answer[:-2], card(b'\x90\xAF\0\0\0')
        return out + answer[:-2] if answer[-2:] == b'\x91\0' else None
    version = native(0x60)
    if not version or len(version) < 28:
        return False
    if version[1] & 15 != 1:
        say('  NXP card of type %02X, version %d.%d' % (version[1], version[3], version[4]))
        return True
    name = {0: 'DESFire', 1: 'DESFire EV1', 0x12: 'DESFire EV2', 0x33: 'DESFire EV3'}.get(version[3], 'DESFire, version %02X' % version[3])
    say('  %s, %d bytes' % (name, 1 << (version[5] >> 1)))
    apps = native(0x6A)
    if apps is None:
        say('  The list of applications needs a key.')
    else:
        say('  Applications: ' + (' '.join(apps[i:i + 3][::-1].hex().upper() for i in range(0, len(apps), 3)) or 'none'))
    return True

def bank_card(card, uid, say): # False if it is another card
    apps = emv.read_card(card)
    for app in apps:
        say('  %s %s, card %s, valid until %s, %d records' % (app['aid'], app['label'], emv.masked(app['number']),
            app['expiry'][2:] + '/' + app['expiry'][:2] if app['expiry'] else '-', len(app['records'])))
        lines = app['payments']
        if lines is None:
            say('  The card shows no list of payments.')
        else:
            say('  Payments: %d' % len(lines))
            for line in lines:
                say('    ' + ', '.join('%s %s' % x for x in line.items()))
    if apps:
        name = '%s/auto/%s-%s.json' % (OUT, uid, time.strftime('%Y%m%d-%H%M%S'))
        os.makedirs(OUT + '/auto', exist_ok=True)
        with open(name, 'x', opener=lambda p, f: os.open(p, f, 0o600)) as f:
            json.dump(apps, f, indent=1)
        say('  Bank card, saved: ' + name)
    return bool(apps)

def handle_iso(uid, say): # reads and logs, there is no copy
    try:
        card = IsoCard()
        say('  ISO 14443-4, ATS ' + card.ats.hex().upper())
        # two kinds of card, and a wrong command may close the connection, so start again between them
        if not desfire(card, say) and not bank_card(IsoCard(), uid, say):
            say('  Not a DESFire and not a bank card.')
    finally:
        command('FIELD=0')

def handle_card(uid, sak, keys, every, reader, say):
    say('%s  card UID %s SAK %s' % (time.strftime('%H:%M:%S'), uid, sak))
    sectors = SECTORS.get(sak)
    if not sectors:
        if int(sak, 16) & 0x20:
            handle_iso(uid, say)
        else:
            say('  This type of card is only logged.')
        return
    dump, found, unread = read_classic(uid, sectors, keys, say)
    size = '1K' if sectors <= 16 else '4K'
    name = '%s/auto/%s-%s.bin' % (OUT, uid, time.strftime('%Y%m%d-%H%M%S'))
    os.makedirs(OUT + '/auto', exist_ok=True)
    with open(name, 'xb') as f:
        f.write(dump)
    slot = ring_slot(every, reader)
    keep_card(slot, size, dump)
    command('SETTING=%s' % reader)
    command('CONFIG=ISO14443A_READER')
    say('  %d of %d keys, %d blocks unread. Slot %d and %s.'
        % (len(found), sectors * 2, unread, slot, name))

def auto():
    if 'ISO14443A_READER' not in command('CONFIG=?').split(','):
        raise Failed('the firmware on this device cannot read cards')
    keys = [k for k in known_keys('mfc') if len(k) == 6]
    if not keys:
        raise Failed('there are no key lists yet, get them with the icon Key lists or: dkit keys')
    every = slots()
    reader = command('SETTING?')
    before = command('CONFIG?')
    os.makedirs(OUT + '/auto', exist_ok=True)
    log = open('%s/auto/log-%s.txt' % (OUT, time.strftime('%Y%m%d-%H%M%S')), 'a')

    def say(message):
        print(message)
        log.write(message + '\n')
        log.flush()

    green = led_blink()
    try:
        command('CONFIG=ISO14443A_READER')
        say('Auto mode. Hold a card to the device; it reads, clones and logs. Ctrl+C ends it.')
        seen = None
        while True:
            answer = command('CHECK_KEYS 6000')
            here = answer.split() if answer and answer != 'NO CARD' else None
            if not here:
                seen = None
                time.sleep(0.3)
                continue
            # four bytes that begin with 08 are random, some cards show others every time
            name = 'random' if len(here[0]) == 8 and here[0][:2] == '08' else here[0]
            if name == seen: # the same card is still on the device
                time.sleep(0.3)
                continue
            seen = name
            try:
                handle_card(here[0], here[1], keys, every, reader, say)
            except Failed as e:
                say('  not done: %s.' % e)
            command('SETTING=%s' % reader)
            command('CONFIG=ISO14443A_READER')
    finally:
        if green:
            try:
                command('LEDGREEN=' + green)
            except Failed:
                pass
        command('SETTING=%s' % reader)
        command('CONFIG=' + before)
        log.close()

def type_commands():
    print('For example HELP, UID?, UID=RANDOM, RBUTTON?. Enter goes back.')
    while True:
        text = ask('> ')
        if not text:
            return
        word = text.upper().split('=')[0].split(' ')[0]
        if word in ('UPLOAD', 'DOWNLOAD', 'LOGDOWNLOAD', 'DETECTION?'):
            print('This transfers a file, use the menu.')
            continue
        if word in ('UPGRADE', 'RESET'): # both disconnect it without an answer
            port.write(word.encode() + b'\r')
            port.flush()
            raise SystemExit('The device disconnects.' + (
                ' To write the firmware see /opt/chameleon-mini/README.md.' if word == 'UPGRADE' else ''))
        try:
            print(command(text) or 'OK')
        except Failed as e:
            print(e)

MENU = (('auto: read, clone and log cards', auto),
        ('another slot', choose_slot), ('card type of this slot', choose_type), ('save the card to a file', save_card),
        ('load a card from a file', load_card), ('record the logins of a reader', record_logins),
        ('show the recorded logins', show_logins),
        ('check a MIFARE Classic card for known keys', check_keys), ('type commands', type_commands))

def main():
    print(command('VERSION?'))
    while True:
        print('\nSlot %s, %s' % (command('SETTING?'), command('CONFIG?')), end='')
        try:
            uid = command('UID?')
        except Failed:
            uid = ''
        print(', UID ' + uid if uid.isalnum() else '') # without a card some versions answer "NO UID."
        for i, (text, _) in enumerate(MENU, 1):
            print('  %d  %s' % (i, text))
        n = ask('Enter = end: ')
        if not n:
            return
        try:
            if not n.isdigit() or not 1 <= int(n) <= len(MENU):
                raise Failed('there is no ' + n)
            MENU[int(n) - 1][1]()
        except (Failed, ValueError) as e:
            print('Not done: %s.' % e)
        except OSError as e:
            if isinstance(e, serial.SerialException):
                raise
            print('Not done: %s.' % e)

if len(sys.argv) > 1:
    name = sys.argv[1]
else:
    found = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x16D0, 0x04B2)]
    if not found:
        sys.exit('No ChameleonMini or ChameleonTiny was found. Connect it, the Mini switched on.\n'
                 'If it is in its bootloader, see /opt/chameleon-mini/README.md.')
    name = found[0]
try:
    with serial.Serial(name, 115200, timeout=6) as port:
        port.write(ESC) # drops a command or transfer that was not finished
        main()
except (KeyboardInterrupt, EOFError):
    print()
except (Failed, serial.SerialException) as e:
    sys.exit('The connection to the device ended: %s.' % e)
