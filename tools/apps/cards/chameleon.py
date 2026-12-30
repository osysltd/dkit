# The part of chameleon.sh that talks to the device. Another port: chameleon.py /dev/ttyACM1
import contextlib, glob, json, os, pathlib, re, signal, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])) # the folder above apps and lib
import serial
from serial.tools import list_ports
from lib import store
from lib.cards import apdu, carddump, chlog, chameleon_import, chameleon_sniff, chameleon_slots, chameleon_capture as captures, desfire, desfire_image, emv, emv_image, iso_dep, origins, profile_eligibility
from lib.session import Session, closed

OUT = os.environ.get('OUT') or os.path.expanduser('~/dkit-data')
SOH, EOT, ACK, NAK, ESC = b'\x01', b'\x04', b'\x06', b'\x15', b'\x1b'
BLOCK = 128

class Failed(Exception):
    pass

_slot_manager = None

def slot_manager():
    global _slot_manager
    folder = os.path.join(OUT, 'auto')
    if _slot_manager is None or _slot_manager.folder != folder:
        def identity():
            name = getattr(globals().get('port'), 'port', None)
            return next((p.serial_number for p in list_ports.comports()
                         if p.device == name and getattr(p, 'serial_number', None)), None)
        _slot_manager = chameleon_slots.Slots(lambda t: command(t), lambda t, d: send(t, d),
                                             lambda t: receive(t), folder, Failed, identity)
    return _slot_manager

def reader_operation(function):
    def run(s=None):
        with slot_manager().reader(s):
            return function(s)
    return run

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

class Line(str): # a line for the screen, with another text for the log: keys, payments and UIDs do not belong there
    def __new__(cls, text, log):
        line = super().__new__(cls, text)
        line.log = log
        return line

def path(kind, end):
    return '%s/chameleon-%s-%s.%s' % (OUT, kind.lower(), time.strftime('%Y%m%d-%H%M%S'), end)

def choose_slot():
    slot = ask('Slot: ') # 8 or fewer, depends on the firmware
    if not slot.isdigit():
        raise Failed('there is no slot ' + slot)
    command('SETTING=' + slot)

def choose_type():
    slot_manager().writable()
    types = command('CONFIG=?').split(',')
    for i, name in enumerate(types, 1):
        print('  %2d  %s' % (i, name))
    n = ask('Number: ')
    if not n.isdigit() or not 1 <= int(n) <= len(types):
        raise Failed('there is no type ' + n)
    command('CONFIG=' + types[int(n) - 1])

def save_origins(name, data, kinds, source): # the card is saved in any case
    try:
        origins.save(name, data, kinds, source)
    except (OSError, ValueError) as e:
        print('WARNING: it was not saved which bytes the card gave: %s. Card dumps will show them as not verified.' % (getattr(e, 'strerror', None) or e))
        return False
    return True

def save_card(s=None):
    size = int(command('MEMSIZE?'))
    if not size:
        raise Failed('there is no card in this slot')
    data = receive('DOWNLOAD')[:size]
    if len(data) < size:
        raise Failed('only %d of %d bytes arrived' % (len(data), size))
    config = command('CONFIG?')
    name = store.save(path(config, 'bin'), data)
    print('Saved: ' + name)
    if config.startswith('MF_CLASSIC') and len(data) in carddump.CLASSIC: # what is in a slot can have gaps, too
        save_origins(name, data, ['unknown'] * len(data), 'chameleon_slot')
    if s:
        s.observe('slot.bytes_saved', len(data), 'bytes', scope='slot', source='chameleon', requested=size)
        s.keep(name)

def load_card():
    slot_manager().writable()
    size = int(command('MEMSIZE?'))
    if not size:
        raise Failed('choose the card type first')
    files = sorted(glob.glob(OUT + '/*.bin'))
    for i, name in enumerate(files, 1):
        print('  %2d  %s, %d bytes' % (i, os.path.basename(name), os.path.getsize(name)))
    name = ask('Number or file: ')
    if name.isdigit() and 1 <= int(name) <= len(files):
        name = files[int(name) - 1]
    data, proof = chameleon_import.load(name, command('CONFIG?'), size)
    print('Native image check: %s. This does not establish credential authenticity.' % proof.replace('_', ' '))
    if ask('This replaces the card in slot %s. Continue? y/N: ' % command('SETTING?')).lower() != 'y':
        return
    slot_manager().write(int(command('SETTING?')), command('CONFIG?'), data, replace=True)
    print('Loaded and stored.')

def can_record():
    if 'MF_DETECTION_1K' not in command('CONFIG=?').split(','):
        raise Failed('the firmware on this device cannot record logins')

def record_logins():
    slot_manager().writable()
    can_record()
    print('The slot becomes a MIFARE Classic card that records how a reader logs in.')
    size = ask('1 = 1K, 4 = 4K, Enter = back: ')
    if size not in ('1', '4'):
        return
    if command('CONFIG?') != 'NONE' and not agreed('This replaces the selected saved card. Continue?'):
        return
    slot_manager().detection_mode('MF_DETECTION_%sK' % size)
    print('Hold the device to your reader a few times, connect it again and choose '
          '"show the recorded logins".')

def show_logins(s=None):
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
    if s:
        s.observe('reader.logins', sum(map(len, logins.values())), 'logins', scope='device_log', source='chameleon')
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
    name = store.save(path('logins', 'txt'), '\n'.join(lines) + '\n')
    if s:
        s.keep(name)
    print('\n'.join(lines) + '\nSaved: ' + name + '\nThe program mfkey32v2 calculates the keys from these lines.')

SNIFF_NAMES = chameleon_sniff.SNIFF_NAMES
parse_sniff_stream = chameleon_sniff.parse_sniff_stream

@reader_operation
def live_sniff(s=None):
    failed = [False]
    def restore(record, *commands):
        ok = put_back(record, *commands)
        failed[0] = failed[0] or not ok
        return ok
    result = chameleon_sniff.live_sniff(port, command, ask, OUT, restore, serial.SerialException, s)
    if failed[0]:
        raise Failed('sniffer cleanup is incomplete')
    return result

def device_log(s=None): # download the whole device log, accumulate it on the phone, free the device
    if command('LOGMODE?') == 'OFF':
        print('Logging is off on the device. Switch it on with LOGMODE=MEMORY to record new '
              'activity (emulation, reader and sniffer); downloading now returns only stored data.')
    command('LOGSTORE')  # flush the volatile part into FRAM so entries in flight are not missed
    raw = receive('LOGDOWNLOAD')
    new = list(chlog.decode(raw))
    if not new:
        print('The device log is empty. Set LOGMODE=MEMORY, emulate or sniff a card, then download again.')
        return
    binp = store.save(path('log', 'bin'), raw)  # the raw download, kept as evidence
    jsonl, text = chlog.paths(OUT)
    before = chlog.load(jsonl)
    merged = chlog.accumulate(before, new, time.strftime('%Y-%m-%dT%H:%M:%S'))
    chlog.write(jsonl, text, merged)
    command('LOGCLEAR')  # only now that the store is written: free the device so logging continues
    cats = ', '.join('%s %d' % kv for kv in sorted(chlog.counts(merged).items()))
    print('Downloaded %d entries, %d new. The phone log now holds %d (%s).\n  Raw: %s\n  Readable: %s'
          % (len(new), len(merged) - len(before), len(merged), cats, binp, text))
    if s:
        s.observe('device_log.entries', len(merged), 'entries', scope='device_log', source='chameleon')
        s.keep(binp)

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

def reader_slot():
    first = command('SETTING?')
    try:
        command('SETTING=1')
        if command('CONFIG?') not in ('NONE', 'ISO14443A_READER'):
            raise Failed('reserved slot 1 is unavailable')
        return first
    except BaseException:
        command('SETTING=' + first)
        raise

def put_back(s, *commands): # the settings from before. s gets the result for the record of this run
    left = []
    for text in commands:
        try:
            command(text)
            name, _, expected = text.partition('=')
            if name in ('SETTING', 'CONFIG', 'LOGMODE', 'LEDGREEN') and command(name + '?') != expected:
                left.append(text)
        except Exception: # serial drivers can also raise low-level terminal errors
            left.append(text)
    if left:
        print('Not set back on the device: %s' % ', '.join(left))
    if s:
        s.cleanup = 'failed' if left else 'restored'
    return not left

@reader_operation
def check_keys(s=None):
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
        check_card(keys, s)
    finally:
        put_back(s, 'CONFIG=' + before, 'SETTING=' + first)

def check(kind, block, keys): # UID, SAK and the number of the key or NONE
    for _ in range(20):
        answer = command('CHECK_KEYS %02X%02X' % (kind, block) + b''.join(keys).hex().upper())
        if answer and answer != 'NO CARD':
            return answer.split()
        time.sleep(0.2)
    raise Failed('there is no card, or it was moved')

def check_card(keys, s=None):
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
    name = store.save(path('keys', 'txt'), 'Card %s\n%s\n' % (uid, '\n'.join(lines)))
    print('Saved: ' + name)
    if s:
        s.observe('classic.keys_known', sum(not line.endswith('lists') for line in lines), 'keys', scope='sector_keys', requested=len(lines), source='key_check')
        s.keep(name)

SECTORS = {'09': 5, '08': 16, '88': 16, '28': 16, '19': 32, '18': 40, '38': 40, '98': 40}

def sector_block(sector): # the first block of a sector and how many blocks it has
    return (4 * sector, 4) if sector < 32 else (128 + 16 * (sector - 32), 16)

def dump_size(sectors): # the bytes of a dump with this many sectors
    first, count = sector_block(sectors - 1)
    return (first + count) * 16

def clone_config(sak, uid): # the emulation card type that matches the read card
    sectors = SECTORS.get(sak)
    if sectors == 5: # MIFARE Classic Mini has a 4 byte UID only
        return 'MF_CLASSIC_MINI_4B'
    base = 'MF_CLASSIC_1K' if sectors <= 16 else 'MF_CLASSIC_4K'
    return base + ('_7B' if len(uid) == 14 else '') # 14 hex digits: a 7 byte UID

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

def trailer_origins(read, keyA, keyB): # one kind for each byte of the last block of a sector
    first = ['reconstructed' if keyA else 'unread'] * 6 # a card never shows key A
    if read is None:
        return first + ['reconstructed'] * 4 + ['reconstructed' if keyB else 'unread'] * 6
    rights = carddump.access(read)[3]
    shown = 'read' if rights in carddump.KEY_B_IS_DATA else 'unread' if rights else 'unknown'
    return first + ['read'] * 4 + [shown if not keyB or shown == 'read' and read[10:] == keyB else 'reconstructed'] * 6

def read_classic(uid, sectors, keys, say): # the dump, where each byte is from, the found keys and the unread block numbers
    say('MIFARE Classic, %d sectors. Looking for keys and reading.' % sectors)
    dump, kinds = bytearray(dump_size(sectors)), []
    found, unread = {}, []
    for sector in range(sectors):
        first, count = sector_block(sector)
        keyA, keyB = find_sector_keys(sector, keys, found, uid)
        blocks = read_sector(first, count, keyA, keyB) if (keyA or keyB) else [None] * count
        missing = []
        for b, block in enumerate(blocks):
            if block is None:
                unread.append(first + b)
                missing.append(first + b)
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
        for block in blocks[:-1]:
            kinds += ['unread' if block is None else 'read'] * 16
        kinds += trailer_origins(blocks[-1], keyA, keyB)
        gaps = ', blocks %s stay zero' % ' '.join(map(str, missing)) if missing else ''
        say(Line('  sector %2d: key A %s, key B %s%s' % (sector,
            keyA.hex().upper() if keyA else '-', keyB.hex().upper() if keyB else '-', gaps),
            '  sector %2d: key A %s, key B %s%s' % (sector, 'known' if keyA else '-', 'known' if keyB else '-', gaps)))
    return bytes(dump), kinds, found, unread

def slots(): # the numbers of all slots of the device
    return list(slot_manager().inventory())

def empty_slots(caps): # the slots in caps whose card type is NONE, the active slot restored
    return [n for n, value in slot_manager().inventory(caps).items() if n != 1 and value['config'] == 'NONE']

def next_slot(every, reader): # a free slot if there is one, else the oldest by the ring counter
    return slot_manager().select(every)

def keep_card(slot, config, dump): # write the dump into an emulation slot
    slot_manager().write(slot, config, dump)

def recover_slot():
    print('Previous slot restored and verified.' if slot_manager().recover() else 'No pending slot update for this device.')

def store_slot(every, reader, config, dump, say, s=None):
    try:
        slot = next_slot(every, reader)
        keep_card(slot, config, dump)
        if s:
            s.observe('slot.storage', True, scope='capture', source='chameleon')
        return slot
    except (Failed, OSError) as error:
        say('  Phone copy preserved; slot storage is pending: %s.' % error)
        if s:
            s.observe('slot.storage', None, scope='capture', source='chameleon', coverage='unavailable', reason='storage_pending')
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

class IsoCard(iso_dep.Card):
    def __init__(self):
        super().__init__(frame, select_card, Failed)

def native(card, code, data=b''): # one DESFire command: its answer and the status byte
    answer = card(bytes((0x90, code, 0, 0)) + (bytes((len(data),)) + data if data else b'') + b'\0')
    return (answer[:-2], answer[-1]) if answer[-2:-1] == b'\x91' else (b'', -1)

def agreed(question): # no answer is a no. Asked for each card again
    try:
        return input(question + ' y/N: ').strip().lower() == 'y'
    except EOFError:
        print()
        return False

def desfire_config(card): # the emulation config that fits the revealed card; all four take 8192 bytes
    if card.get('generation', 1) >= 2:
        return 'MF_DESFIRE_4KEV2'
    if card.get('generation', 1) == 1:
        small = len(card.get('version', b'')) >= 6 and card['version'][5] == 0x16
        return 'MF_DESFIRE_2KEV1' if small else 'MF_DESFIRE_4KEV1'
    return 'MF_DESFIRE'

def show_desfire(card, uid, keys, every, reader, say, s=None): # reveals, clones into a slot and emulates a DESFire, False if it is another card
    chip = desfire.Card(lambda ins, data: native(card, ins, data))
    version = chip.version()
    if version is None:
        return False
    if version[1] & 15 != 1:
        say('  NXP card of type %02X, version %d.%d' % (version[1], version[3], version[4]))
        return True
    name = {0: 'DESFire', 1: 'DESFire EV1', 0x12: 'DESFire EV2', 0x33: 'DESFire EV3'}.get(version[3], 'DESFire, version %02X' % version[3])
    identity = desfire.reported_identity(version)
    estimate = identity['capacity_estimate_bytes']
    say('  %s, capacity code %02X, %s' % (name, version[5], 'estimated %d bytes' % estimate if estimate is not None else 'size unknown'))
    say('  Project emulator subset: %s; current hardware qualification is separate.' % (identity['emulator_subset'] or 'not established'))
    apps = chip.applications()
    if s:
        s.observe('card.type', 'mifare_desfire', scope='card', source='chameleon')
        s.observe('desfire.applications', None if apps is None else len(apps), 'applications', scope='card', source='chameleon',
                  **({'coverage': 'unavailable', 'reason': 'needs_a_key'} if apps is None else {}))
    if apps is None:
        say('  The list of applications needs a key.')
    else:
        say('  Applications: ' + (' '.join(aid[::-1].hex().upper() for aid in apps) or 'none'))
    picture, counts = desfire.reveal(chip, version, b'\x03\x44', card.ats, apps, say) # everything readable without a key
    if keys and desfire.can_lock(version) and not agreed(desfire.RISK % len(keys)):
        say('  Its keys were not tried.')
        if s:
            s.observe('desfire.keys_checked', None, 'keys', scope='listed_applications', source='key_check', coverage='unavailable', reason='declined')
    elif keys:
        recovered = check_desfire(chip, uid, apps or [], keys, say, s)
        desfire.with_keys(picture, recovered) # the found keys go into the image
        desfire.read_protected(chip, picture, recovered, say) # and unlock file content behind them
    else:
        say('  Its keys are not checked: there are no key lists yet, get them with the icon Key lists.')
    clone_desfire(picture, uid, every, reader, say, s)
    return True

def clone_desfire(picture, uid, every, reader, say, s=None): # write the revealed card into a slot and emulate it
    eligible = profile_eligibility.desfire(picture)
    if not eligible['eligible']:
        name = chameleon_slots.capture(os.path.join(OUT, 'auto'), 'desfire', picture, session=s)
        say('  DESFire capture saved; native image refused: %s. Slot storage is pending.' % ', '.join(eligible['reasons']))
        return
    try:
        image = desfire_image.build(picture)
    except ValueError:
        chameleon_slots.capture(os.path.join(OUT, 'auto'), 'desfire', picture, session=s)
        say('  DESFire capture saved; it does not fit the native slot. Slot storage is pending.')
        return
    name = captures.native(os.path.join(OUT, 'auto'), 'desfire', picture, image, s)
    config = desfire_config(picture)
    if config not in command('CONFIG=?').split(','):
        say('  Not cloned: this firmware has no %s.' % config)
        if s:
            s.observe('desfire.cloned', None, scope='card', source='chameleon', coverage='unavailable', reason='no_config')
            s.observe('slot.storage', None, scope='capture', source='chameleon', coverage='unavailable', reason='archive_not_supported')
        return
    slot = store_slot(every, reader, config, image, say, s)
    if slot is None:
        return
    say(Line('  Cloned into slot %d as %s, emulating. Saved %s' % (slot, config, name),
             '  Cloned into slot %d as %s, emulating.' % (slot, config)))
    if s:
        s.observe('desfire.cloned', slot, 'slot', scope='card', source='chameleon')

def check_desfire(chip, uid, apps, keys, say, s=None): # tries the known keys, as for a MIFARE Classic
    say('  Checking %d known keys for the card and %d applications. Keep it still.' % (len(keys), len(apps)))
    lines, known, reason, found = [], 0, 'stopped', {}
    def tell(aid, no, ins, key): # the applications in the same byte order as in the list above
        nonlocal known
        known += key is not None
        entry = found.setdefault(bytes(aid), {'type': 0, 'count': 0, 'keys': {}, 'ins': ins}) # for the emulation image
        entry['count'] = max(entry['count'], no + 1)
        if ins in desfire.INS_TYPE:
            entry['type'], entry['ins'] = desfire.INS_TYPE[ins], ins
        if key is not None:
            entry['keys'][no] = key
        text = desfire.line(aid[::-1], no, ins, key)
        lines.append(text)
        say(Line('  ' + text, '  ' + text.rpartition(':')[0] + (': known' if key else ': not in the lists')))
    try:
        for result in chip.check(apps, keys, lambda aid: say('  %s: cannot be selected' % desfire.title(aid[::-1]))):
            tell(*result)
        reason = None
    except desfire.Stopped as e:
        say('  Stopped: %s.' % e)
    finally: # what was found stays, also if the card is taken away
        if lines:
            name = store.save('%s/auto/%s-%s-keys.txt' % (OUT, uid, time.strftime('%Y%m%d-%H%M%S')), 'Card %s\n%s\n' % (uid, '\n'.join(lines)))
            say(Line('  %d of %d keys are known, saved: %s' % (known, len(lines), name), '  %d of %d keys are known.' % (known, len(lines))))
        if s:
            more = {'coverage': 'partial', 'reason': reason} if reason else {}
            s.observe('desfire.keys_checked', len(lines), 'keys', scope='listed_applications', source='key_check', **more)
            s.observe('desfire.keys_known', known, 'keys', scope='listed_applications', source='key_check', **more)
            if lines:
                s.keep(name)
    return found

EMV_CONFIG = 'EMV_REPLAY' # the firmware configuration that replays a captured bank card's read phase


def clone_emv(apps, uid, ppse, ats, every, reader, say, s=None, *, directory_status=None):
    name, _ = captures.preserve(os.path.join(OUT, 'auto'), 'payment',
        {'uid': uid, 'applications': apps, 'directory': {'data': ppse, 'status': directory_status}}, session=s,
        artifacts=[('application_data', json.dumps(apps).encode(), 'application/json')], pending=False)
    say(Line('  Bank card, saved: ' + name, '  Bank card, saved.'))
    eligible = profile_eligibility.emv_read_phase(apps, ppse, directory_status)
    if not eligible['eligible']:
        say('  Native read-phase image refused: %s. Original capture retained.' % ', '.join(eligible['reasons']))
        if s:
            s.observe('emv.cloned', None, scope='card', source='chameleon', coverage='unavailable', reason=eligible['reasons'][0])
        return
    try:
        image = emv_image.build(apps, uid=bytes.fromhex(uid), ats=ats, ppse=ppse)
    except ValueError as e:
        say('  Not written to a slot: %s.' % e)
        if s:
            s.observe('emv.cloned', None, scope='card', source='chameleon', coverage='unavailable', reason='does_not_fit')
        return
    name = captures.native(os.path.join(OUT, 'auto'), 'emv_read_phase', {'uid': uid}, image, s, coverage='partial')
    if EMV_CONFIG not in command('CONFIG=?').split(','):
        say(Line('  Read phase saved: %s. This firmware has no %s, so no slot emulates it.' % (name, EMV_CONFIG),
                 '  Read phase saved. This firmware has no %s, so no slot emulates it.' % EMV_CONFIG))
        if s:
            s.observe('emv.cloned', None, scope='card', source='chameleon', coverage='unavailable', reason='no_config')
            s.observe('slot.storage', None, scope='capture', source='chameleon', coverage='unavailable', reason='archive_not_supported')
        return
    slot = store_slot(every, reader, EMV_CONFIG, image, say, s)
    if slot is None:
        return
    say(Line('  Read phase cloned into slot %d as %s, emulating. Not a working payment card. Saved %s'
             % (slot, EMV_CONFIG, name),
             '  Read phase cloned into slot %d as %s, emulating. Not a working payment card.' % (slot, EMV_CONFIG)))
    if s:
        s.observe('emv.cloned', slot, 'slot', scope='card', source='chameleon')


def bank_card(card, uid, every, reader, say, s=None): # False if it is another card
    ppse, directory_status = emv.response(card, emv.select_command(emv.PPSE))
    say('  Reading public payment data can change card counters; no payment is requested.')
    apps = emv.read_card(card)
    for app in apps:
        say(Line('  %s %s, card %s, valid until %s, %d records' % (app['aid'], app['label'], emv.masked(app['number']),
            app['expiry'][2:] + '/' + app['expiry'][:2] if app['expiry'] else '-', len(app['records'])),
            '  payment application, %d records' % len(app['records'])))
        lines = app['payments']
        if lines is None:
            say('  The card shows no list of payments.')
        else:
            say('  Payments: %d' % len(lines))
            for line in lines:
                say(Line('    ' + ', '.join('%s %s' % x for x in line.items()), ''))
    if apps:
        if s:
            s.observe('card.type', 'payment_card', scope='card', source='chameleon')
            s.observe('payment.applications', len(apps), 'applications', scope='card', source='card_reader')
        clone_emv(apps, uid, ppse, getattr(card, 'ats', b''), every, reader, say, s, directory_status=directory_status)
    return bool(apps)

NTAG_PAGES = {0x11: 135} # GET_VERSION storage-size byte -> page count. 0x11 = NTAG215 (540 bytes)

def read_ntag(pages): # the full dump by raw READ (0x30), four pages at a time; unread pages stay zero
    dump, unread = bytearray(pages * 4), []
    page = 0
    while page < pages:
        answer = None
        for _ in range(4): # marginal coupling drops frames, so retry a READ before giving up on the pages
            answer = frame(bytes((0x30, page & 0xFF)))
            if answer and len(answer) == 16:
                break
            answer = None
            if not select_card(): # a NAK halts the card, so select again before the next try
                break
        if answer:
            n = min(16, pages * 4 - page * 4) # READ returns four pages, the last chunk needs fewer
            dump[page * 4:page * 4 + n] = answer[:n]
        else: # a protected page NAKs even after retries: note the gap and check the card still answers
            unread += [p for p in range(page, min(page + 4, pages))]
            if not select_card():
                unread += [p for p in range(page + 4, pages)]
                break
        page += 4
    return bytes(dump), unread

def handle_ntag(uid, say, every, reader, s=None): # full NTAG215 dump into an emulation slot
    try:
        if not any(select_card() for _ in range(30)):
            say('  The card could not be selected.')
            return
        version = None
        for _ in range(5): # a dropped or garbled GET_VERSION must not be mistaken for a non-NTAG215 card
            version = frame(b'\x60') # GET_VERSION
            if version and len(version) >= 7 and version[2] == 0x04:
                break
            select_card()
        pages = NTAG_PAGES.get(version[6]) if version and len(version) >= 7 and version[2] == 0x04 else None
        if not pages:
            chameleon_slots.capture(os.path.join(OUT, 'auto'), 'ultralight', {'uid': uid, 'version': version}, session=s)
            say('  Ultralight-family metadata saved; this type has no supported archive slot.')
            if s:
                s.observe('card.type', None, scope='card', coverage='unsupported', reason='not_ntag215', source='chameleon')
            return
        select_card() # start the read from a clean select
        dump, unread = read_ntag(pages)
        command('FIELD=0')
        total = len(dump) // 4
        kinds = ['unread' if i // 4 in unread else 'read' for i in range(len(dump))]
        name = captures.native(os.path.join(OUT, 'auto'), 'ntag215', {'uid': uid}, dump, s,
                               coverage='partial' if unread else 'complete', data=dump, kinds=kinds)
        save_origins(name, dump, kinds, 'chameleon_auto')
        if 'NTAG215' in command('CONFIG=?').split(','):
            slot = store_slot(every, reader, 'NTAG215', dump, say, s)
            where = 'slot %d as NTAG215' % slot if slot is not None else 'slot storage pending'
        else:
            where = 'no slot: this firmware has no NTAG215'
        if s:
            more = {'coverage': 'partial', 'reason': 'pages_not_readable'} if unread else {}
            s.observe('card.type', 'ntag215', scope='card', source='chameleon')
            s.observe('ntag.pages_read', total - len(unread), 'pages', scope='card', requested=total, source='chameleon', **more)
        gaps = ', %d pages unread' % len(unread) if unread else ''
        text = '  NTAG215, %d of %d pages%s. %s' % (total - len(unread), total, gaps, where)
        say(Line('%s and %s.' % (text, name), text + ' and saved at %s.' % name[-19:-4]))
    finally:
        command('FIELD=0')

def handle_iso(uid, every, reader, say, keys=(), s=None, full=False): # keys: the known ones; diagnostics are separate from capture
    with apdu.Run(s, 'chameleon', os.path.join(OUT, 'auto')) if s and full else contextlib.nullcontext():
        read_iso(uid, every, reader, say, keys, s)

def read_iso(uid, every, reader, say, keys, s):
    try:
        card = IsoCard()
        say(Line('  ISO 14443-4, ATS ' + card.ats.hex().upper(), '  ISO 14443-4'))
        # two kinds of card, and a wrong command may close the connection, so start again between them
        if not show_desfire(card, uid, keys, every, reader, say, s) and not bank_card(IsoCard(), uid, every, reader, say, s):
            chameleon_slots.capture(os.path.join(OUT, 'auto'), 'iso14443_4', {'uid': uid, 'ats': card.ats}, session=s)
            say('  Not a DESFire and not a bank card.')
            if s:
                s.observe('card.type', 'iso14443_4_a', scope='card', coverage='unsupported', reason='not_recognized', source='chameleon')
    finally:
        command('SETTING=%s' % reader) # cloning changed the active slot; put the reader back
        command('CONFIG=ISO14443A_READER')
        command('FIELD=0')

def handle_card(uid, sak, keys, every, reader, say, desfire_keys=(), s=None, full=False):
    now = time.strftime('%H:%M:%S')
    say(Line('%s  card UID %s SAK %s' % (now, uid, sak), '%s  card, UID with %d bytes, SAK %s' % (now, len(uid) // 2, sak)))
    sectors = SECTORS.get(sak)
    if not sectors:
        if int(sak, 16) & 0x20:
            handle_iso(uid, every, reader, say, desfire_keys, s, full=full)
        elif int(sak, 16) == 0:
            handle_ntag(uid, say, every, reader, s)
        else:
            chameleon_slots.capture(os.path.join(OUT, 'auto'), 'unknown', {'uid': uid, 'sak': sak}, session=s)
            say('  Available card metadata saved; slot storage is pending because no archive configuration is available.')
            if s:
                s.observe('card.type', None, scope='card', coverage='unsupported', reason='not_recognized', source='chameleon')
        return
    config = clone_config(sak, uid)
    dump, kinds, found, unread = read_classic(uid, sectors, keys, say)
    name = captures.native(os.path.join(OUT, 'auto'), 'mifare_classic', {'uid': uid, 'sak': sak}, dump, s,
                           coverage='partial' if unread else 'complete', data=dump, kinds=kinds)
    known = save_origins(name, dump, kinds, 'chameleon_auto')
    if s:
        blocks, more = len(dump) // 16, {'coverage': 'partial', 'reason': 'blocks_not_readable'} if unread else {}
        s.observe('card.type', 'mifare_classic', scope='card', source='chameleon')
        s.observe('classic.blocks_read', blocks - len(unread), 'blocks', scope='card', requested=blocks, source='chameleon', **more)
        s.observe('classic.keys_known', len(found), 'keys', scope='sector_keys', requested=sectors * 2, source='key_check')
        if not known:
            s.warn('origins_not_saved')
    if config in command('CONFIG=?').split(','):
        slot = store_slot(every, reader, config, dump, say, s)
        where = 'slot %d as %s' % (slot, config) if slot is not None else 'slot storage pending'
    else:
        where = 'no slot: this firmware has no %s' % config
    command('SETTING=%s' % reader)
    command('CONFIG=ISO14443A_READER')
    gaps = ', %d blocks unread (%s)' % (len(unread), ' '.join(map(str, unread))) if unread else ''
    text = '  %d of %d keys%s. %s' % (len(found), sectors * 2, gaps, where)
    say(Line('%s and %s.' % (text, name), text + ' and saved at %s.' % name[-19:-4]))

def auto(full=False):
    done, manager = [], slot_manager()
    if full:
        print('Full private APDU diagnostics enabled; commands and replies may contain personal data and secrets.')
    try:
        with manager.reader():
            auto_read(done, full)
    finally:
        primary, failed = sys.exc_info()[0], False
        for s in done:
            try:
                s.settle('restored' if manager.last_cleanup else 'failed')
            except (OSError, ValueError):
                failed = True
        if failed and primary is None:
            raise Failed('the required cleanup record could not be saved')

def auto_read(done, full=False):
    if 'ISO14443A_READER' not in command('CONFIG=?').split(','):
        raise Failed('the firmware on this device cannot read cards')
    keys = [k for k in known_keys('mfc') if len(k) == 6]
    if not keys:
        print('No Classic key lists; available open card data will still be read.')
    every = slots()
    reader = command('SETTING?')
    before = command('CONFIG?')
    desfire_keys = known_keys('mfdes')
    version = command('VERSION?')
    log, _ = store.stream('%s/auto/log-%s.txt' % (OUT, time.strftime('%Y%m%d-%H%M%S')))

    def say(message):
        print(message, flush=True)
        text = getattr(message, 'log', message)
        if text:
            log.write(text.encode() + b'\n')
            log.flush()

    green = None
    try:
        try:
            green = command('LEDGREEN?')
        except Failed:
            pass
        if green:
            command('LEDGREEN=CODEC_RX')
        command('CONFIG=ISO14443A_READER')
        say('Auto mode. Hold a card to the device; it reads, clones and saves private captures. Ctrl+C ends it.')
        say('Raw APDU journal: ' + ('enabled, private' if full else 'disabled; captures are still preserved'))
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
                with Session('rfid', 'chameleon', OUT, required=True) as s:
                    s.know('adapter_model', 'Chameleon', 'usb_id')
                    s.know('firmware_version', version, 'device_answer')
                    s.cleanup = 'pending'
                    done.append(s)
                    handle_card(here[0], here[1], keys, every, reader, say, desfire_keys, s, full=full)
            except Failed as e:
                say('  not done: %s.' % e)
            command('SETTING=%s' % reader)
            command('CONFIG=ISO14443A_READER')
    finally:
        back = put_back(None, *(['LEDGREEN=' + green] if green else []), 'SETTING=%s' % reader, 'CONFIG=' + before)
        log.close()
        if not back:
            raise Failed('reader settings could not be restored')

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
            reader_io = word in ('READ_MF', 'WRITE_MF') and command('CONFIG?') == 'ISO14443A_READER'
            if not (reader_io or text.upper().endswith('?') or word in ('HELP', 'SETTING', 'LOGMODE', 'LOGSTORE', 'LOGCLEAR', 'FIELD')):
                slot_manager().writable()
            print(command(text) or 'OK')
        except Failed as e:
            print(e)

def build_menu(configs): # only the items that the firmware on this device can do
    reader = 'ISO14443A_READER' in configs
    items = []
    if reader:
        items.append(('auto: read, clone and log cards', auto))
        items.append(('auto with full private APDU diagnostics', lambda: auto(True)))
    items += [('another slot', choose_slot), ('card type of this slot', choose_type),
              ('save the card to a file', save_card), ('load a card from a file', load_card),
              ('recover an interrupted slot update', recover_slot)]
    if 'MF_DETECTION_1K' in configs:
        items += [('record the logins of a reader', record_logins),
                  ('show the recorded logins', show_logins)]
    if reader:
        items.append(('check a MIFARE Classic card for known keys', check_keys))
    if 'ISO14443A_SNIFF' in configs:
        items.append(('live sniff to the phone', live_sniff))
    items.append(('download and accumulate the device log', device_log))
    items.append(('type commands', type_commands))
    return items

def main():
    print(command('VERSION?'))
    menu = build_menu(command('CONFIG=?').split(','))
    while True:
        print('\nSlot %s, %s' % (command('SETTING?'), command('CONFIG?')), end='')
        try:
            uid = command('UID?')
        except Failed:
            uid = ''
        print(', UID ' + uid if uid.isalnum() else '') # without a card some versions answer "NO UID."
        for i, (text, _) in enumerate(menu, 1):
            print('  %d  %s' % (i, text))
        n = ask('Enter = end: ')
        if not n:
            return
        try:
            if not n.isdigit() or not 1 <= int(n) <= len(menu):
                raise Failed('there is no ' + n)
            action = menu[int(n) - 1][1]
            if action in (save_card, show_logins, check_keys, live_sniff, device_log):
                with Session('rfid', 'chameleon', OUT, required=True) as s:
                    s.know('adapter_model', 'Chameleon', 'usb_id')
                    s.know('firmware_version', command('VERSION?'), 'device_answer')
                    action(s)
            else:
                action()
        except (Failed, ValueError) as e:
            print('Not done: %s.' % e)
        except OSError as e:
            if isinstance(e, serial.SerialException):
                raise
            print('Not done: %s.' % e)

def cli():
    global port
    if len(sys.argv) > 1:
        name = sys.argv[1]
    else:
        found = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x16D0, 0x04B2)]
        if not found:
            sys.exit('No ChameleonMini or ChameleonTiny was found. Connect it, the Mini switched on.\n'
                     'If it is in its bootloader, see /opt/chameleon-mini/README.md.')
        name = found[0]
    for number in (signal.SIGHUP, signal.SIGTERM): # so that the settings come back if the window is closed
        signal.signal(number, closed)
    try:
        with slot_manager().lease(), serial.Serial(name, 115200, timeout=6) as port:
            port.write(ESC) # clears idle terminal input; pending commands finish through their own timeout
            main()
    except (KeyboardInterrupt, EOFError):
        print()
    except (Failed, serial.SerialException) as e:
        sys.exit('The connection to the device ended: %s.' % e)

if __name__ == '__main__':
    cli()
