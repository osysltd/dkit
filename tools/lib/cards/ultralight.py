"""Reads MIFARE Ultralight and NTAG cards page by page through a function that sends one frame.

frame(data) returns the checked answer without its checksum or None, select() is True when the
card is selected again. A page that the card does not give stays zero and is reported.
"""
import os
from lib.cards import carddump
from lib.cards.cipher import cbc

PLAIN = 16 # pages of the first MIFARE Ultralight, which has no GET_VERSION
KEY_PAGE = 44 # MIFARE Ultralight C: its key can be written but not read
# only the cards whose own GET_VERSION answer the firmware gives. NTAG210 and 212 have the sizes of EV1, but another answer
CONFIGS = {(3, 0x0B): 'MF_ULTRALIGHT_EV1_80B', (3, 0x0E): 'MF_ULTRALIGHT_EV1_164B',
           (4, 0x0F): 'NTAG213', (4, 0x11): 'NTAG215', (4, 0x13): 'NTAG216'}


def version(frame, select): # GET_VERSION or None. A lost frame must not be mistaken for a card without it
    for _ in range(5):
        answer = frame(b'\x60')
        if answer and len(answer) >= 7 and answer[1] == 4 and answer[2] in (3, 4):
            return answer
        select()
    return None


def identify(frame, select): # (name, pages, slot configuration or None, the version answer), pages None: not known
    answer = version(frame, select)
    if answer:
        kind = answer[2], answer[6]
        name, pages = carddump.VERSIONS.get(kind, ('Ultralight or NTAG of another size', None))
        return name, pages, CONFIGS.get(kind), answer
    if challenge(frame, select):
        return carddump.ULC, 48, 'MF_ULTRALIGHT_C', None
    # the first Ultralight gives page 0 and refuses page 16. Anything else is not guessed
    if read_page(frame, select, 0) and not read_page(frame, select, PLAIN):
        return carddump.UL, PLAIN, 'MF_ULTRALIGHT', None
    return 'Ultralight or NTAG, type not known', None, None, None


def read_page(frame, select, page): # four pages from this one, or None
    for _ in range(4): # marginal coupling drops frames, so retry before giving up on the pages
        answer = frame(bytes((0x30, page)))
        if answer and len(answer) == 16:
            return answer
        if not select(): # a refusal halts the card, so select again before the next try
            return None
    return None


def read(frame, select, pages): # (dump, the numbers of the unread pages)
    dump, unread = bytearray(pages * 4), []
    for page in range(0, pages, 4):
        answer = read_page(frame, select, page)
        if answer:
            part = answer[:min(16, (pages - page) * 4)] # the card goes on with page 0 after its last one
            dump[page * 4:page * 4 + len(part)] = part
        else: # a protected page is refused after all tries: note the gap and check that the card still answers
            unread += range(page, min(page + 4, pages))
            if not select():
                unread += range(page + 4, pages)
                break
    return bytes(dump), unread


def challenge(frame, select): # the first step of the login of a MIFARE Ultralight C, its 8 bytes or None
    for _ in range(3):
        answer = frame(b'\x1A\x00')
        if answer and len(answer) == 9 and answer[0] == 0xAF:
            return answer[1:]
        select()
    return None


def login(frame, select, key, random=os.urandom): # True if this 16 byte key opens a MIFARE Ultralight C
    if not select():
        return False
    theirs = challenge(frame, select)
    if theirs is None:
        return False
    plain, ours = cbc(key, theirs, False, bytes(8)), random(8)
    sent = cbc(key, ours + plain[1:] + plain[:1], True, theirs)
    answer = frame(b'\xAF' + sent)
    return bool(answer) and len(answer) == 9 and answer[0] == 0 and \
        cbc(key, answer[1:], False, sent[-8:]) == ours[1:] + ours[:1]


def known_key(frame, select, keys): # this card does not count wrong logins
    return next((key for key in keys if login(frame, select, key)), None)


def with_key(dump, kinds, key): # the card keeps the bytes of both halves in reverse order
    at = KEY_PAGE * 4
    return dump[:at] + key[7::-1] + key[:7:-1], kinds[:at] + ['reconstructed'] * 16
