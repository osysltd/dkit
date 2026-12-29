# MIFARE DESFire: which keys of a card are in the lists of known keys? Used by NFC and Chameleon
# with a function that sends one command and returns its answer and the status byte.
import os
from lib.cards.cipher import block, cbc, xor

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

    def login(self, ins, no, key): # True if the key is right
        challenge, status = self.command(ins, bytes([no]))
        if status == DELAY:
            raise Stopped(SLOW)
        if status != 0xAF:
            raise Stopped('the card answers the login with %02X' % (status & 255))
        size = 16 if ins == 0xAA else 8
        plain = cbc(key, challenge, False, bytes(size))
        # the oldest login decrypts what it sends, the others encrypt
        last, answer = bytes(size) if ins == 0x0A else challenge[-size:], b''
        ours = os.urandom(len(challenge)) + plain[1:] + plain[:1]
        for i in range(0, len(ours), size):
            last = block(key, xor(ours[i:i + size], last), ins != 0x0A)
            answer += last
        return self.command(0xAF, answer)[1] == 0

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
        self.command(0x5A, bytes(3))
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

def can_lock(version): # only the first DESFire and the EV1 surely do not count wrong logins
    return version is None or version[1] & 15 != 1 or version[3] not in (0, 1)

def title(aid):
    return 'Application ' + aid.hex().upper() if any(aid) else 'Card'

def line(aid, no, ins, key): # one result for the screen
    return '%s, key %d, %s: %s' % (title(aid), no, NAMES.get(ins, 'no usual login'), key.hex().upper() if key else 'not in the lists')
