# The part of chameleon.sh that talks to the device. Another port: chameleon.py /dev/ttyACM1
import contextlib, glob, json, os, pathlib, signal, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])) # the folder above apps and lib
import serial
from serial.tools import list_ports
from lib import store
from lib.cards import apdu, chlog, chameleon_device, chameleon_import, chameleon_logins, chameleon_sniff, classic_read, chameleon_slots, chameleon_capture as captures, desfire, desfire_image, emv, emv_image, emv_keys, iso_dep, key_lists, magic_uid, origins, profile_eligibility, ultralight
from lib.cards.classic_read import SECTORS, clone_config
from lib.cards import classic_credentials
from lib.cards.lines import Line
from lib.session import Session, closed

OUT = os.environ.get('OUT') or os.path.expanduser('~/dkit-data')
from lib.cards.chameleon_device import Device, Failed, ESC

device = None  # the Device for this process, built by cli(); the simulated-card tests inject command/send

def slot_manager():
    return device.slot_manager()

def reader_operation(function):
    def run(s=None):
        with slot_manager().reader(s):
            return function(s)
    return run

# These five delegate to the active Device so the protocol lives in one place; the simulated-card
# tests still replace command/send in this module to drive the reading logic without a device.
def command(text):
    return device.command(text)

def receive(text):
    return device.receive(text)

def send(text, data):
    return device.send(text, data)

def ask(text):
    return input(text).strip()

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
    if config.startswith('MF_CLASSIC') and len(data) in classic_read.carddump.CLASSIC: # what is in a slot can have gaps, too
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
    count, lines = chameleon_logins.recorded(receive('DETECTION?'))
    if s:
        s.observe('reader.logins', count, 'logins', scope='device_log', source='chameleon')
    if not lines:
        print('No logins were recorded.')
        return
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
    result = chameleon_sniff.live_sniff(device.port, command, ask, OUT, restore, serial.SerialException, s)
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
    if s:
        s.keep(binp)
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

def known_keys(kind): # every dkit key list for this card type (all Proxmark dicts) and your own, without repeats
    return key_lists.known_keys(OUT, kind)

def reader_slot():
    first = command('SETTING?')
    try:
        command('SETTING=1')
        if command('CONFIG?') not in ('NONE', chameleon_slots.READER):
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
    if chameleon_slots.READER not in command('CONFIG=?').split(','):
        raise Failed('the firmware on this device cannot read cards')
    keys = known_keys('mfc')
    keys = [k for k in keys if len(k) == 6]
    if not keys:
        raise Failed('there are no key lists yet, get them with the icon Key lists or: dkit keys')
    first = reader_slot()
    before = command('CONFIG?')
    try:
        command('CONFIG=' + chameleon_slots.READER)
        ask('Hold your MIFARE Classic card to the device and press Enter. ')
        check_card(keys, s)
    finally:
        put_back(s, 'CONFIG=' + before, 'SETTING=' + first)

@reader_operation
def change_uid(s=None):
    def gen2(uid):
        found = classic_read.sector_keys(check, 0, [k for k in known_keys('mfc') if len(k) == 6], {}, uid, Failed)
        return magic_uid.Gen2(command, read_blocks, [(code, key) for (_, code), key in zip(magic_uid.KEYS, found) if key])
    magic_uid.run({'1': lambda uid: magic_uid.Gen1a(send_raw, frame, select_card), '2': gen2}, ask, agreed,
                  lambda: check(0x60, 0, []), lambda text: store.save(path('block0', 'txt'), text), Failed, s)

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

def read_blocks(first, count, kind, key): # one READ_MF, a list of blocks or None
    answer = command('READ_MF %02X%02X%02X%s' % (kind, first, count, key.hex().upper()))
    if answer and answer != 'NO DATA' and len(answer) == count * 32:
        return [bytes.fromhex(answer[i * 32:i * 32 + 32]) for i in range(count)]
    return None

def read_classic(uid, sectors, keys, say):
    return classic_read.read(check, read_blocks, uid, sectors, keys, say, Failed)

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

def read_classic_credentials(s=None):
    filename = ask('Private Classic credential JSON file: ')
    if not filename:
        return
    uid, sak, credentials = classic_credentials.load(filename)
    ask('Hold the authorized MIFARE Classic card to the device and press Enter. ')
    manager = slot_manager()
    with manager.reader(s):
        data, kinds, found, unread = classic_read.read_authorized(
            check, read_blocks, uid, sak, credentials, print, Failed)
        config = clone_config(sak, uid)
        complete = (not unread and all(kind in ('read', 'reconstructed') for kind in kinds) and
                    data.startswith(bytes.fromhex(uid)))
        if complete:
            try:
                chameleon_import.validate(data, config)
            except ValueError:
                complete = False

        folder = os.path.join(OUT, 'auto')
        fields = {'uid': uid, 'sak': sak}
        if not complete:
            name, _ = captures.preserve(folder, 'mifare_classic', fields, session=s, data=data,
                                        kinds=kinds, pending=False)
            print('Partial capture saved on the phone: ' + name)
            if s:
                s.observe('slot.storage', None, scope='capture', source='chameleon',
                          coverage='unavailable', reason='image_incomplete')
        else:
            name = captures.native(folder, 'mifare_classic', fields, data, s, data=data, kinds=kinds)
            if not save_origins(name, data, kinds, 'chameleon_authorized') and s:
                s.warn('origins_not_saved')
            print('Verified image saved on the phone: ' + name)
            configs = command('CONFIG=?').split(',')
            free = [slot for slot, info in manager.inventory().items()
                    if slot != 1 and info['config'] == 'NONE'] if config in configs else []
            if free:
                slot = min(free)
                try:
                    manager.write(slot, config, data)
                except (Failed, OSError):
                    print('Phone image preserved; the slot write did not complete.')
                    if s:
                        s.observe('slot.storage', None, scope='capture', source='chameleon',
                                  coverage='unavailable', reason='storage_pending')
                else:
                    print('Saved and verified in slot %d.' % slot)
                    if s:
                        s.observe('slot.storage', True, scope='capture', source='chameleon')
            else:
                print('Slot storage is pending. A compatible empty slot is required.')
                if s:
                    s.observe('slot.storage', None, scope='capture', source='chameleon',
                              coverage='unavailable', reason='storage_pending')
        if s:
            s.observe('classic.blocks_read', len(data) // 16 - len(unread), 'blocks',
                      scope='card', requested=len(data) // 16, source='chameleon')
            s.observe('classic.keys_known', len(found), 'keys', scope='sector_keys', source='key_check')
    if not put_back(s, 'SETTING=1'):
        raise Failed('could not return to reader slot 1')


# ISO 14443-4, needs a firmware that waits long enough: 2026-12-28+Classic6 or newer. The
# field stays on between two SEND, so the phone can send the blocks one by one.

def frame(data, crc=True): # the answer of the card or None
    return device.frame(data, crc)

def select_card(): # True if a card is selected
    return device.select_card()

def send_raw(data, bits): # exactly these bits. What comes back is only shown: many short answers are lost
    answer = command(magic_uid.raw_command(data, bits))
    if answer and answer != 'NO DATA':
        device.port.readline() # number of bits
    return answer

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
    discovery = emv.discover(card)  # one directory selection; its evidence also feeds the clone image
    directory = next((r for r in discovery['responses'] if r['scope'] == 'directory'), None)
    ppse = bytes.fromhex(directory['data']) if directory else b''
    directory_status = directory['status'] if directory else None
    say('  Reading public payment data can change card counters; no payment is requested.')
    apps = []
    for name in discovery['names']:
        app = emv.read_application(card, name)
        if app is not None:
            app['discovery'] = {key: value for key, value in discovery.items() if key != 'names'}
            apps.append(app)
    emv_keys.inspect(apps, OUT, s)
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
        for line in emv_keys.lines(app['rsa_keys']):
            say('  ' + line)
    if apps:
        if s:
            s.observe('card.type', 'payment_card', scope='card', source='chameleon')
            s.observe('payment.applications', len(apps), 'applications', scope='card', source='card_reader')
        clone_emv(apps, uid, ppse, getattr(card, 'ats', b''), every, reader, say, s, directory_status=directory_status)
    return bool(apps)

def keep_dump(kind, name, fields, config, dump, kinds, unit, size, every, reader, say, s=None, **more): # a read card: on the phone, then in a slot
    total, missing = len(dump) // size, sum('unread' in kinds[i:i + size] for i in range(0, len(dump), size))
    folder = os.path.join(OUT, 'auto')
    if missing:
        path, _ = captures.preserve(folder, kind, fields, session=s, data=dump, kinds=kinds, pending=False, **more)
        where = 'phone capture only because some pages could not be read'
        if s:
            s.observe('slot.storage', None, scope='capture', source='chameleon',
                      coverage='unavailable', reason='image_incomplete')
    else:
        path = captures.native(folder, kind, fields, dump, s, data=dump, kinds=kinds, **more)
        if not save_origins(path, dump, kinds, 'chameleon_auto') and s:
            s.warn('origins_not_saved')
    if not missing and config in command('CONFIG=?').split(','):
        slot = store_slot(every, reader, config, dump, say, s)
        where = 'slot %d as %s' % (slot, config) if slot is not None else 'slot storage pending'
    elif not missing:
        where = 'no slot: this firmware has no %s' % (config or 'emulation of this type')
        if s:
            s.observe('slot.storage', None, scope='capture', source='chameleon', coverage='unavailable', reason='no_config')
    if s:
        s.observe('card.type', kind, scope='card', source='chameleon')
        s.observe('card.%s_read' % unit, total - missing, unit, scope='card', requested=total, source='chameleon',
                  **({'coverage': 'partial', 'reason': 'not_readable'} if missing else {}))
    text = '  %s, %d of %d %s%s. %s' % (name, total - missing, total, unit, ', %d %s unread' % (missing, unit) if missing else '', where)
    say(Line('%s and %s.' % (text, path), text + ' and saved at %s.' % path[-19:-4]))

def handle_ultralight(uid, say, every, reader, s=None): # MIFARE Ultralight and NTAG: all readable pages into a slot
    try:
        if not any(select_card() for _ in range(30)):
            say('  The card could not be selected.')
            return
        name, pages, config, version = ultralight.identify(frame, select_card)
        if not pages:
            chameleon_slots.capture(os.path.join(OUT, 'auto'), 'type2', {'uid': uid, 'version': version}, session=s)
            say('  %s. Its metadata is saved, there is no slot for it.' % name)
            if s:
                s.observe('card.type', None, scope='card', coverage='unsupported', reason='unknown_size', source='chameleon')
            return
        key, select = None, select_card
        if pages == 48:
            keys = [k for k in known_keys('mfulc') if len(k) == 16]
            say('  %s. Checking %d known keys.' % (name, len(keys)))
            key = ultralight.known_key(frame, select_card, keys)
            if key: # the login ends with each new selection
                select = lambda: ultralight.login(frame, select_card, key)
        select() # start the read from a clean selection
        dump, unread = ultralight.read(frame, select, pages)
        kinds = ['unread' if i // 4 in unread else 'read' for i in range(len(dump))]
        if key:
            dump, kinds = ultralight.with_key(dump, kinds, key)
        command('FIELD=0')
        keep_dump('ntag215' if config == 'NTAG215' else 'type2', name, {'uid': uid}, config, dump, kinds, 'pages', 4, every, reader, say, s)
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
        command('CONFIG=' + chameleon_slots.READER)
        command('FIELD=0')

def handle_card(uid, sak, keys, every, reader, say, desfire_keys=(), s=None, full=False):
    now = time.strftime('%H:%M:%S')
    say(Line('%s  card UID %s SAK %s' % (now, uid, sak), '%s  card, UID with %d bytes, SAK %s' % (now, len(uid) // 2, sak)))
    sectors = SECTORS.get(sak)
    if not sectors:
        if int(sak, 16) & 0x20:
            handle_iso(uid, every, reader, say, desfire_keys, s, full=full)
        elif int(sak, 16) == 0:
            handle_ultralight(uid, say, every, reader, s)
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
    command('CONFIG=' + chameleon_slots.READER)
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
    if chameleon_slots.READER not in command('CONFIG=?').split(','):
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
        command('CONFIG=' + chameleon_slots.READER)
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
            command('CONFIG=' + chameleon_slots.READER)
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
            device.port.write(word.encode() + b'\r')
            device.port.flush()
            raise SystemExit('The device disconnects.' + (
                ' To write the firmware see /opt/chameleon-mini/README.md.' if word == 'UPGRADE' else ''))
        try:
            reader_io = word in ('READ_MF', 'WRITE_MF') and command('CONFIG?') == chameleon_slots.READER
            if not (reader_io or text.upper().endswith('?') or word in ('HELP', 'SETTING', 'LOGMODE', 'LOGSTORE', 'LOGCLEAR', 'FIELD')):
                slot_manager().writable()
            print(command(text) or 'OK')
        except Failed as e:
            print(e)

def build_menu(configs): # only the items that the firmware on this device can do
    reader = chameleon_slots.READER in configs
    items = []
    if reader:
        items.append(('auto: read, clone and log cards', auto))
        items.append(('auto with full private APDU diagnostics', lambda: auto(True)))
        items.append(('read MIFARE Classic with supplied keys; save blocks', read_classic_credentials))
    items += [('select the active slot', choose_slot), ('set the slot card configuration', choose_type),
              ('export slot memory to binary', save_card), ('import a native card image into the slot', load_card),
              ('restore an interrupted slot update', recover_slot)]
    if 'MF_DETECTION_1K' in configs:
        items += [('record the logins of a reader', record_logins),
                  ('show the recorded logins', show_logins)]
    if reader:
        items += [('check a MIFARE Classic card for known keys', check_keys),
                  ('change the UID of a magic MIFARE Classic card', change_uid)]
    if 'ISO14443A_SNIFF' in configs:
        items.append(('live sniff ISO 14443-A to phone captures', live_sniff))
    items.append(('save device log on phone, then clear device log', device_log))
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
            if action in (save_card, show_logins, check_keys, change_uid, live_sniff, device_log,
                          read_classic_credentials):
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

def device_port(): # the explicit port, or the sole connected Chameleon; never a guess among several
    if len(sys.argv) > 1:
        return sys.argv[1]
    found = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x16D0, 0x04B2)]
    if not found:
        sys.exit('No ChameleonMini or ChameleonTiny was found. Connect it, the Mini switched on.\n'
                 'If it is in its bootloader, see /opt/chameleon-mini/README.md.')
    if len(found) > 1:
        sys.exit('More than one ChameleonMini or ChameleonTiny is connected (%s). Give the exact '
                 'port, for example: chameleon.py %s' % (', '.join(found), found[0]))
    return found[0]

def cli():
    global device
    name = device_port()
    device = Device(OUT)
    for number in (signal.SIGHUP, signal.SIGTERM): # so that the settings come back if the window is closed
        signal.signal(number, closed)
    try:
        with device.slot_manager().lease(), serial.Serial(name, 115200, timeout=6) as device.port:
            device.port.write(ESC) # clears idle terminal input; pending commands finish through their own timeout
            main()
    except (KeyboardInterrupt, EOFError):
        print()
    except (Failed, serial.SerialException) as e:
        sys.exit('The connection to the device ended: %s.' % e)

if __name__ == '__main__':
    cli()
