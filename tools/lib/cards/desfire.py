# MIFARE DESFire: which keys of a card are in the lists of known keys? Used by NFC and Chameleon
# with a function that sends one command and returns its answer and the status byte.
import os
from lib.cards.cipher import block, cbc, xor
from lib.cards import desfire_channel as channel

NAMES = {0x0A: 'DES', 0x1A: '3K3DES', 0xAA: 'AES'}
DELAY = 0xAD # EV2 and EV3 can answer slower and slower after wrong logins

SLOW = 'the card slows down after too many wrong keys'
RISK = 'An EV2 or EV3 can be set to lock a key for good after some wrong logins. The keys are\ntried anyway only if you say yes. Try %d known keys?'

class Stopped(ValueError):
    pass

class Card:
    def __init__(self, send):
        self.send = send

    def command(self, ins, data=b''):
        for _ in range(2):
            answer = self.send(ins, data)
            if answer[1] != 0xCA: # it dropped a login that was not finished and wants the command again
                break
        return answer

    def version(self): # what the card says about itself, or None
        data, status = self.command(0x60)
        while status == 0xAF and len(data) < 64:
            more, status = self.command(0xAF)
            data += more
        return None if status or len(data) < 28 else data

    def handshake(self, ins, no, key): # (RndA, RndB) if the key authenticates, else None
        challenge, status = self.command(ins, bytes([no]))
        if status == DELAY:
            raise Stopped(SLOW)
        if status != 0xAF:
            raise Stopped('the card answers the login with %02X' % (status & 255))
        size = 16 if ins == 0xAA else 8
        rnd_b = cbc(key, challenge, False, bytes(size))
        rnd_a = os.urandom(len(challenge))
        # the oldest login decrypts what it sends, the others encrypt
        last, answer = bytes(size) if ins == 0x0A else challenge[-size:], b''
        ours = rnd_a + rnd_b[1:] + rnd_b[:1]
        for i in range(0, len(ours), size):
            last = block(key, xor(ours[i:i + size], last), ins != 0x0A)
            answer += last
        return (rnd_a, rnd_b) if self.command(0xAF, answer)[1] == 0 else None

    def login(self, ins, no, key): # True if the key is right
        return self.handshake(ins, no, key) is not None

    def open_session(self, ins, no, key): # a secure channel after a successful login, or None
        got = self.handshake(ins, no, key)
        if got is None:
            return None
        rnd_a, rnd_b = got
        keytype = {0x0A: channel.KEY_TYPE_DES, 0x1A: channel.KEY_TYPE_3K3DES, 0xAA: channel.KEY_TYPE_AES}[ins]
        single = keytype == channel.KEY_TYPE_DES and (len(key) == 8 or key[:8] == key[8:16])
        kind = 'D40' if ins == 0x0A else 'EV1'
        return channel.Session(kind, keytype, channel.session_key_ev1(rnd_a, rnd_b, keytype, single))

    def read_keyed(self, ins, no, key, fid, size, mode): # read a file through a fresh session, bytes or None
        session = self.open_session(ins, no, key)
        if session is None:
            return None
        params = bytes([fid]) + bytes(3) + int(size).to_bytes(3, 'little')
        session.advance(0xBD, params)
        answer = self.chained(0xBD, params)
        return None if answer is None else session.decode_read(answer, size, mode)

    def kind(self, no): # the login that the card accepts for this key, 0: none of them, None: no such key
        for ins in NAMES:
            status = self.command(ins, bytes([no]))[1]
            if status == 0xAF:
                return ins
            if status == 0x40:
                return None
            if status == DELAY:
                raise Stopped(SLOW)
        return 0

    def applications(self): # their numbers, or None if the list needs a login
        if not self.select(bytes(3)):
            return None
        apps, status = self.command(0x6A)
        while status == 0xAF:
            more, status = self.command(0xAF)
            apps += more
        return None if status else [apps[i:i + 3] for i in range(0, len(apps), 3)]

    def check(self, apps, keys, refused): # yields (application, number of the key, kind of login, the key or None)
        plain = lambda k: bytes(b & 0xFE for b in k) # the lowest bits of a DES key do not count
        lists = {0x0A: {plain(k * 2 if len(k) == 8 else k): k for k in keys if len(k) in (8, 16)},
                 0x1A: {plain(k): k for k in keys if len(k) == 24}, 0xAA: {k: k for k in keys if len(k) == 16}}
        found = {}
        for aid in [bytes(3), *apps]:
            if self.command(0x5A, aid)[1]:
                refused(aid)
                continue
            for no in range(14 if any(aid) else 1):
                ins = self.kind(no)
                if ins is None:
                    break
                known = lists.get(ins, {})
                tries = dict.fromkeys([k for k in found if k in known] + list(known)) # keys found before come first
                right = next((k for k in tries if self.login(ins, no, k)), None)
                yield aid, no, ins, known.get(right)
                if right:
                    found[right] = 0
                    self.command(0x5A, aid) # ends the login

    def select(self, aid): # choose an application (000000 is the card itself), True if it answered OK
        return self.command(0x5A, bytes(aid))[1] == 0

    def chained(self, ins, data=b''): # a command whose answer may come in several frames, or None on an error
        out, status = self.command(ins, data)
        while status == 0xAF:
            more, status = self.command(0xAF)
            out += more
        return out if status == 0 else None

    def key_settings(self): # (settings, number-of-keys byte with the type bits) without a login, or None
        out, status = self.command(0x45)
        return tuple(out) if status == 0 and len(out) >= 2 else None

    def key_version(self, no): # the version byte of a key, or None
        out, status = self.command(0x64, bytes([no]))
        return out[0] if status == 0 and out else None

    def file_ids(self): # the file numbers of the selected application, or None if it needs a login
        out = self.chained(0x6F)
        return list(out) if out is not None else None

    def file_settings(self, fid): # a dict describing one file, or None
        out, status = self.command(0xF5, bytes([fid]))
        if status != 0 or len(out) < 4:
            return None
        info = {'no': fid, 'type': out[0], 'mode': out[1], 'access': (out[2], out[3])}
        expected = {0: 7, 1: 7, 2: 17, 3: 13, 4: 13}.get(out[0])
        info.update(settings_raw=bytes(out), settings_complete=expected is not None and len(out) == expected,
                    settings_fields_complete=expected is not None and len(out) >= expected)
        if out[0] in (0, 1) and len(out) >= 7: # standard, backup: a three-byte size
            info['size'] = out[4] | out[5] << 8 | out[6] << 16
        elif out[0] == 2 and len(out) >= 17: # value
            info['lower'] = int.from_bytes(out[4:8], 'little', signed=True)
            info['upper'] = int.from_bytes(out[8:12], 'little', signed=True)
            info['credit_limit'] = int.from_bytes(out[12:16], 'little', signed=True)
            info['limited'] = out[16]
        elif out[0] in (3, 4) and len(out) >= 13: # linear, cyclic records
            info['recsize'] = out[4] | out[5] << 8 | out[6] << 16
            info['maxrec'] = out[7] | out[8] << 8 | out[9] << 16
            info['currec'] = out[10] | out[11] << 8 | out[12] << 16
        return info

    def read_data(self, fid, size): # ReadData of a plain file, or None if it needs a login
        return self.chained(0xBD, bytes([fid]) + (0).to_bytes(3, 'little') + size.to_bytes(3, 'little'))

    def read_value(self, fid): # the value of a plain value file, or None
        out = self.chained(0x6C, bytes([fid]))
        return int.from_bytes(out, 'little', signed=True) if out is not None and len(out) == 4 else None

    def read_records(self, fid, size, count): # the records of a plain record file, or None
        return self.chained(0xBB, bytes([fid]) + (0).to_bytes(3, 'little') + count.to_bytes(3, 'little'))

def can_lock(version): # only the first DESFire and the EV1 surely do not count wrong logins
    return version is None or version[1] & 15 != 1 or version[3] not in (0, 1)

def title(aid):
    return 'Application ' + aid.hex().upper() if any(aid) else 'Card'

def line(aid, no, ins, key): # one result for the screen
    return '%s, key %d, %s: %s' % (title(aid), no, NAMES.get(ins, 'no usual login'), key.hex().upper() if key else 'not in the lists')

GEN = {0x00: 0, 0x01: 1, 0x12: 2, 0x33: 2} # GetVersion hardware type -> the firmware's generation

def reported_identity(version):
    code = version[3] if len(version) > 3 else None
    capacity = version[5] if len(version) > 5 else None
    generation = {0: 'd40', 1: 'ev1', 0x12: 'ev2', 0x33: 'ev3'}.get(code)
    estimate = 1 << (capacity >> 1) if capacity is not None and 0x10 <= capacity <= 0x40 else None
    return {'reported_generation': generation, 'generation_code': code,
            'generation_source': 'get_version' if code is not None else 'unavailable',
            'generation_confidence': 'reported' if generation else 'unknown',
            'capacity_code': capacity,
            'capacity_estimate_bytes': estimate,
            'capacity_source': 'get_version_size_encoding' if capacity is not None else 'unavailable',
            'capacity_confidence': 'encoded_estimate' if estimate is not None else 'unknown',
            'emulator_subset': {'d40': 'desfire_d40', 'ev1': 'desfire_ev1', 'ev2': 'desfire_ev2_subset',
                                'ev3': 'desfire_ev2_subset'}.get(generation),
            'emulator_support_source': 'firmware_source', 'emulator_hardware_qualified': False,
            'emulator_file_types': ['standard', 'backup', 'value', 'linear_record', 'cyclic_record'],
            'emulator_transactions': ['commit', 'abort'],
            'emulator_session_variants': ['d40', 'ev1', 'ev2_first', 'ev2_non_first'],
            'emulator_unsupported': ['transaction_mac', 'proximity_check', 'delegated_applications', 'multiple_key_sets'],
            'transaction_state': None, 'transaction_state_reason': 'not_queried'}

INS_TYPE = {0x0A: 0x00, 0x1A: 0x40, 0xAA: 0x80} # login kind -> the key-type bits of the firmware

def app_description(chip, aid, *, read_data=True, observed=None):
    desc = observed if observed is not None else {}
    desc.update(aid=tuple(aid), settings=0x0F, keys=1, keytype=0, keyvalues=[], keys_known=False)
    ks = chip.key_settings()
    if ks:
        desc['settings'], desc['keys'], desc['keytype'], desc['keys_known'] = ks[0], max(1, ks[1] & 0x0F), ks[1] & 0xC0, True
        desc.update(key_settings_raw=bytes(ks), settings_complete=len(ks) == 2, iso_ids=bool(ks[1] & 0x20))
    if not any(aid): # the card itself has no files
        return desc, 0, 0
    files, read = [], 0
    desc['files'] = files
    identifiers = chip.file_ids()
    desc['files_read'] = identifiers is not None
    desc['requested_files'] = list(identifiers) if identifiers is not None else None
    desc['unavailable_files'] = []
    for fid in identifiers or []:
        fs = chip.file_settings(fid)
        if not fs:
            desc['files_read'] = False
            desc['unavailable_files'].append({'no': fid, 'reason': 'file_settings_unavailable'})
            continue
        f = {'no': fid, 'type': fs['type'], 'mode': fs['mode'], 'access': fs['access']}
        files.append(f)
        f.update(settings_raw=fs.get('settings_raw'), settings_complete=fs.get('settings_complete'))
        if fs.get('settings_complete') is False and fs.get('settings_fields_complete') is not True:
            f.update(data_read=False, unavailable_reason='incomplete_or_extended_file_settings')
            continue
        free = (fs['access'][1] >> 4) == 0x0E # the key number that may read, 0xE means anyone
        f['read_key'] = fs['access'][1] >> 4
        if fs['type'] in (0, 1): # standard, backup: read the bytes if no key is needed
            f['size'] = fs.get('size', 0)
            f['data_read'] = False
            data = (chip.read_data(fid, f['size']) if free and f['size'] else b'' if f['size'] == 0 else None) if read_data else None
            f['data_read'] = data is not None and len(data) == f['size']
            if data is not None:
                f['data'] = data
                if f['data_read']:
                    read += 1
                else:
                    f['unavailable_reason'] = 'read_length_mismatch'
        elif fs['type'] == 2: # value
            f['value_read'] = False
            f['value'] = {'current': None, 'lower': fs.get('lower'), 'upper': fs.get('upper'),
                          'credit': fs.get('credit_limit'), 'limited': fs.get('limited')}
            v = chip.read_value(fid) if read_data and fs['mode'] == 0 else None
            f['value']['current'] = v
            f['value_read'] = v is not None
            read += v is not None
        else: # linear, cyclic records
            r = {'size': fs.get('recsize', 1), 'max': fs.get('maxrec', 1), 'count': fs.get('currec', 0)}
            f['record'] = r
            r.update(first=0, layout='linearized_read')
            f['data_read'] = False
            recs = (chip.read_records(fid, r['size'], r['count']) if fs['mode'] == 0 and r['count'] else b'' if r['count'] == 0 else None) if read_data else None
            f['data_read'] = recs is not None and len(recs) == r['size'] * r['count']
            if recs is not None:
                f['data'] = recs
                if f['data_read']:
                    read += 1
                else:
                    f['unavailable_reason'] = 'read_length_mismatch'
    desc['files'] = files
    return desc, len(files), read

def reveal(chip, version, atqa, ats, apps, say=None, *, read_data=True, observed=None):
    card = observed if observed is not None else {}
    card.update(version=bytes(version[:28]), atqa=bytes(atqa or b'\x03\x44'), ats=bytes(ats or b''),
                generation=GEN.get(version[3] if len(version) > 3 else 1, 1), apps=[], applications_read=apps is not None)
    card.update(reported_identity(version))
    card['requested_apps'] = [tuple(aid) for aid in apps] if apps is not None else None
    card['unavailable_apps'] = []
    card['picc_selected'] = chip.select(bytes(3))
    card['picc'] = {'keys_known': False, 'unavailable_reason': 'master_selection_refused'}
    if card['picc_selected']:
        app_description(chip, bytes(3), read_data=read_data, observed=card['picc'])
    files = got = 0
    for aid in apps or []:
        if not chip.select(aid):
            card['unavailable_apps'].append({'aid': tuple(aid), 'reason': 'application_not_selected'})
            continue
        current = {}
        card['apps'].append(current)
        desc, nf, nr = app_description(chip, aid, read_data=read_data, observed=current)
        files, got = files + nf, got + nr
    counts = {'apps': len(card['apps']), 'files': files, 'read': got}
    if say:
        say('  revealed %d application(s), %d file(s), data of %d read without a key' % (counts['apps'], files, got))
    return card, counts

def with_keys(card, recovered): # fill the revealed card with the keys that the known-key check found
    def fill(app, aidb):
        got = recovered.get(aidb)
        if got:
            if not app['keys_known']: # the key check reached further than the free key settings did
                app['keys'], app['keytype'] = max(app['keys'], got['count']), got['type']
            app['keyvalues'] = [got['keys'].get(no) for no in range(app['keys'])]
    fill(card['picc'], bytes(3))
    for app in card['apps']:
        fill(app, bytes(app['aid']))
    return card

def read_protected(chip, card, recovered, say=None): # read file content that needed a key, using the found keys
    got = 0
    for app in card['apps']:
        entry = recovered.get(bytes(app['aid']))
        if not entry or not entry.get('keys') or not chip.select(bytes(app['aid'])):
            continue
        for f in app.get('files', []):
            key_no = f.get('read_key', 0xFF)
            if 'data' in f or f['type'] not in (0, 1) or key_no > 13 or key_no not in entry['keys']:
                continue # already read, not a data file, never readable, or the key is unknown
            size = f.get('size', 0)
            if not size:
                continue
            data = chip.read_keyed(entry['ins'], key_no, entry['keys'][key_no], f['no'], size, f.get('mode', 0))
            if data is not None:
                f['data'], f['data_read'], got = data, True, got + 1
    if say and got:
        say('  read %d more file(s) with known keys' % got)
    return got
