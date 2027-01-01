"""Reads a MIFARE Classic card with known keys through two functions of the device.

check(kind, block, keys) returns UID, SAK and the number of the right key or NONE.
read_blocks(first, count, kind, key) returns a list of blocks or None.
"""
from lib.cards import carddump
from lib.cards.lines import Line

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

def read_sector(read_blocks, first, count, keyA, keyB): # a list of count blocks, each the bytes or None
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

def sector_keys(check, sector, keys, found, uid, failed): # key A and B of one sector from the lists
    first, _ = sector_block(sector)
    out = {}
    for name, kind in (('A', 0x60), ('B', 0x61)):
        tries = list(dict.fromkeys([*found.values(), *keys])) # keys found before come first
        for i in range(0, len(tries), 40):
            now, _, number = check(kind, first, tries[i:i + 40])
            if now != uid:
                raise failed('this is another card')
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

def read(check, read_blocks, uid, sectors, keys, say, failed): # the dump, where each byte is from, the found keys and the unread block numbers
    say('MIFARE Classic, %d sectors. Looking for keys and reading.' % sectors)
    found = {}

    def supplied(sector):
        return sector_keys(check, sector, keys, found, uid, failed)

    return read_with_keys(read_blocks, sectors, supplied, found, say, show_keys=True)


def read_authorized(check, read_blocks, uid, sak, credentials, say, failed):
    found = {}

    def on_card(answer):
        if len(answer) != 3 or answer[0] != uid or answer[1] != sak:
            raise failed('the card no longer matches the credential file')
        return answer[2]

    def verify_card():
        on_card(check(0x60, 0, ()))

    def supplied(sector):
        keys = credentials.get(sector, {})
        first, _ = sector_block(sector)
        for label, kind in (('A', 0x60), ('B', 0x61)):
            if label in keys:
                verify_card()
                key = keys[label]
                result = on_card(check(kind, first, (key,)))
                if result == '0':
                    found[sector, label] = key
                elif result != 'NONE':
                    raise failed('invalid credential authentication response')
        return found.get((sector, 'A')), found.get((sector, 'B'))

    def guarded_read(first, count, kind, key):
        verify_card()
        blocks = read_blocks(first, count, kind, key)
        verify_card()
        return blocks

    verify_card()
    return read_with_keys(guarded_read, SECTORS[sak], supplied, found, say, show_keys=False)


def read_with_keys(read_blocks, sectors, supplied, found, say, *, show_keys):
    dump, kinds = bytearray(dump_size(sectors)), []
    unread = []
    for sector in range(sectors):
        first, count = sector_block(sector)
        keyA, keyB = supplied(sector)
        blocks = read_sector(read_blocks, first, count, keyA, keyB) if (keyA or keyB) else [None] * count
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
        summary = '  sector %2d: key A %s, key B %s%s' % (sector, 'known' if keyA else '-', 'known' if keyB else '-', gaps)
        if show_keys:
            say(Line('  sector %2d: key A %s, key B %s%s' % (sector,
                keyA.hex().upper() if keyA else '-', keyB.hex().upper() if keyB else '-', gaps), summary))
        else:
            say(summary)
    return bytes(dump), kinds, found, unread
