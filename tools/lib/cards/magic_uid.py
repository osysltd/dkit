"""A new UID for MIFARE Classic cards whose manufacturer block can be written.

Gen1a opens with two wake-up frames and needs no key. Gen2 (CUID) takes block 0 after a normal
login. Only the 4 byte UID: a 7 byte UID has another layout of block 0 and is not implemented.
The functions get what they need to talk to the device, as iso_dep.Card does.
"""
import re

KEYS = ('A', 0x60), ('B', 0x61)


def odd_parity(byte):
    return bin(byte).count('1') + 1 & 1


def raw_command(data, bits): # the terminal command that sends exactly these bits, without checksum
    data = bytes(data)
    if bits == 7 and len(data) == 1: # a short frame has no parity
        return 'SEND_RAW %02X' % data[0]
    if bits == 9 and len(data) == 1: # a standard byte: the parity bit follows it. Two bytes are sent as nine bits
        return 'SEND_RAW %02X%02X' % (data[0], odd_parity(data[0]))
    if bits and bits % 8 == 0 and len(data) == bits // 8:
        return 'SEND_RAW %04X %s' % (bits, data.hex().upper())
    raise ValueError('%d bits do not fit %d bytes' % (bits, len(data)))


def write_command(kind, block, key, data):
    if kind not in (0x60, 0x61) or not 0 <= block <= 255 or len(key) != 6 or len(data) != 16:
        raise ValueError('a write needs key A or B, one block and 16 bytes')
    return 'WRITE_MF %02X%02X%s%s' % (kind, block, bytes(key).hex().upper(), bytes(data).hex().upper())


def checksum(uid): # BCC: a card with a wrong one no longer answers to anticollision
    return uid[0] ^ uid[1] ^ uid[2] ^ uid[3]


def usable(block): # why a card with this block 0 could not be selected any more, or None
    if len(block) != 16:
        return 'block 0 has 16 bytes'
    if block[0] == 0x88: # the mark of a longer UID
        return 'a 4 byte UID cannot begin with 88'
    if checksum(block) != block[4]:
        return 'the check byte of the UID is wrong, it must be %02X' % checksum(block)
    return None


def new_block(old, text): # 8 hex digits: a UID, the rest stays as it is. 32: the whole block 0
    text = re.sub('[ :-]', '', text)
    if not re.fullmatch('[0-9A-Fa-f]{8}|[0-9A-Fa-f]{32}', text):
        raise ValueError('a new UID has 8 hex digits (7 byte UIDs are not implemented), a whole block 0 has 32')
    data = bytes.fromhex(text)
    block = data if len(data) == 16 else data + bytes((checksum(data),)) + bytes(old[5:])
    why = usable(block)
    if why:
        raise ValueError(why)
    return block


class Gen1a:
    name, how = 'Gen1a', 'the backdoor, without a key'

    def __init__(self, send_raw, frame, select):
        self.send_raw, self.frame, self.select = send_raw, frame, select

    def read(self): # opens the backdoor each time, so it does not matter what the card heard before
        for _ in range(3):
            for bits in (9, 8): # the second frame as a standard byte, then without its parity bit
                if not self.select():
                    continue
                self.frame(b'\x50\x00') # the backdoor opens from the halted state
                self.send_raw(b'\x40', 7)
                self.send_raw(b'\x43', bits)
                block = self.frame(b'\x30\x00')
                if block and len(block) == 16:
                    return block
        return None

    def write(self, block): # the answers to a write have 4 bits, only reading the block again counts
        if self.read() is None:
            return
        self.frame(b'\xA0\x00')
        self.frame(block)


class Gen2:
    name, how = 'Gen2', 'a login with a known key'

    def __init__(self, command, read_blocks, keys): # keys: ((0x60 or 0x61, key), ...) that open sector 0
        self.command, self.read_blocks, self.keys = command, read_blocks, tuple(keys)

    def read(self):
        for kind, key in self.keys:
            found = self.read_blocks(0, 1, kind, key)
            if found and len(found[0]) == 16:
                return found[0]
        return None

    def write(self, block): # with the second key only if the block is still the old one
        old = self.read()
        for kind, key in self.keys:
            self.command(write_command(kind, 0, key, block))
            if self.read() != old:
                return


def change(card, identify, text, agreed, failed):
    """Write and read back. identify: the UID that the card shows now. Returns (old block, new block)."""
    uid, old = identify(), card.read()
    if old is None:
        raise failed('block 0 could not be read by %s' % card.how)
    if len(uid) != 4:
        raise failed('only cards with a 4 byte UID can be changed, a 7 byte UID is not implemented')
    if old[:4] != uid:
        raise failed('block 0 does not hold the UID that the card shows, nothing was written')
    try:
        block = new_block(old, text(old))
    except ValueError as e:
        raise failed(str(e)) from None
    if block == old:
        raise failed('the card already has this block 0')
    if not agreed(old, block):
        return None
    if identify() != uid or card.read() != old: # the question took time: is it still the same card
        raise failed('this is another card, or it was moved. Nothing was written')
    card.write(block)
    found = card.read()
    if found == old:
        raise failed('the card kept its old block 0: it is not a writable %s card' % card.name)
    if found != block:
        raise failed('block 0 does not read back as written: %s' % ('no answer' if found is None else 'it differs'))
    if identify() != block[:4]:
        raise failed('block 0 is written, but the card does not show the new UID')
    return old, block


def run(cards, ask, agreed, check, save, failed, session=None): # cards: '1' and '2', each makes a card from its UID
    kind = ask('Card that accepts a new UID: 1 = Gen1a (backdoor), 2 = Gen2 (CUID), Enter = back: ')
    if kind not in cards:
        return
    ask('Hold your card to the device, keep it there and press Enter. ')
    uid, sak, _ = check()
    print('Card UID %s SAK %s' % (uid, sak))
    card = cards[kind](uid)
    if isinstance(card, Gen2) and not card.keys:
        raise failed('no key of sector 0 is in the lists, without it a Gen2 card cannot be written')

    def text(old):
        print('Block 0 now: ' + old.hex().upper())
        return ask('New UID, 8 hex digits, or a whole block 0 with 32: ')

    def sure(old, new):
        print('UID  %s -> %s\nBlock 0 becomes %s' % (old[:4].hex().upper(), new[:4].hex().upper(), new.hex().upper()))
        if not agreed('This changes the card itself. Write it?'):
            return False
        print('The old block 0 is saved: ' + save('old %s\nnew %s\n' % (old.hex(), new.hex())))
        return True

    done = change(card, lambda: bytes.fromhex(check()[0]), text, sure, failed)
    print('Written and read back: the card now shows UID %s.' % done[1][:4].hex().upper() if done else 'Nothing was written.')
    if session:
        session.observe('classic.uid_changed', bool(done), scope='card', source=card.name.lower())
