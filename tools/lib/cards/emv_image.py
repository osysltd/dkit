# Build the flat 8192-byte EMV-replay slot image that the ChameleonMini firmware loads for the
# EMV_REPLAY configuration (magic 0xDF06 at offset 0). The slot replays the read phase of a
# contactless bank card: it answers SELECT PPSE, SELECT AID, GET PROCESSING OPTIONS (GPO) and
# READ RECORD with the bytes captured from the real card (lib/cards/emv.py read_card), for every
# application. It carries no secret keys and cannot answer GENERATE AC or a DDA/CDA challenge.
# It does not implement payment authorization. parse() mirrors the firmware's load so a built
# image can be checked offline. This serializer does not establish application eligibility;
# new auto images must first pass profile_eligibility.emv_read_phase().
#
# Layout (all multi-byte values little-endian, no padding; the firmware reads it straight from slot
# memory). A record key is one byte SFI (1..30) and one byte record number (1..255).
#
#   0x0000  u16  magic 0xDF06
#   0x0002  7    UID (the emulated anticollision UID, from the card)
#   0x0009  2    ATQA
#   0x000B  1    ATS length (1..20)
#   0x000C  20   ATS (padded with zero)
#   0x0020  u16  PPSE FCI length            } SELECT 2PAY.SYS.DDF01 answer, status word stripped
#   0x0022  ...  PPSE FCI bytes             }
#           1    application count (0..APP_COUNT)
#   per application, in order:
#           1    AID length (1..16)
#           ...  AID bytes
#           u16  FCI length                 } SELECT AID answer (status word stripped)
#           ...  FCI bytes                  }
#           u16  GPO length                 } GET PROCESSING OPTIONS answer (status word stripped)
#           ...  GPO bytes                  }
#           1    record count (0..RECORD_COUNT)
#           per record: 1 SFI, 1 number, u16 length, length bytes (status word stripped)
#
# emv.read_card keeps only successful read-phase answers, all of which ended in 90 00, and strips
# that trailing status word (lib/cards/emv.py good()). The firmware therefore appends 90 00 to every
# replayed field. Refused, incomplete or dynamic captures are evidence, not eligible inputs;
# the eligibility gate must establish successful status provenance before this serializer.
import struct

MEMORY_SIZE = 0x2000
MAGIC = 0xDF06
APP_COUNT, RECORD_COUNT = 8, 32
AID_MAX, FIELD_MAX = 16, 512
PPSE_OFFSET = 0x20

# ATQA for a double-size (7-byte) UID: the firmware replays over the ISO 14443-4 transport, which
# emulates the 7-byte UID anticollision. These two bytes load into Picc.ATQA[0], Picc.ATQA[1] and
# mirror the firmware's DESFIRE_ATQA_DEFAULT (0x0344).
DEFAULT_ATQA = b'\x44\x03'
# A short ISO 14443-4 ATS: TL, T0 (TA/TB/TC present, FSCI=8 -> 256 bytes), TA=0x80, TB=0x81, TC=0x02.
DEFAULT_ATS = bytes((0x05, 0x78, 0x80, 0x81, 0x02))


def _bytes(value): # accept hex text or raw bytes, tolerate None/empty
    if value is None:
        return b''
    if isinstance(value, str):
        return bytes.fromhex(value)
    return bytes(value)


def _records(app): # [(sfi, number, bytes)] sorted, from the 'records' dict keyed 'sfi.number'
    out = []
    for key, value in app.get('records', {}).items():
        sfi, _, number = key.partition('.')
        out.append((int(sfi), int(number), _bytes(value)))
    out.sort()
    return out


def build(apps, uid=b'', atqa=b'', ats=b'', ppse=b''):
    """Return the 8192-byte EMV-replay slot image for the captured applications.

    apps: the list from emv.read_card: each item has 'aid' (hex), 'answer' (SELECT FCI, hex),
          'options' (GPO answer, hex) and 'records' ({'sfi.number': hex}). Extra keys are ignored.
    uid, atqa, ats, ppse: optional raw bytes or hex; ppse is the captured SELECT PPSE answer.
    Raises ValueError when the data does not fit a slot or a field is out of range.
    """
    uid = (_bytes(uid) + bytes(7))[:7]
    atqa = (_bytes(atqa) or DEFAULT_ATQA)[:2]
    ats = _bytes(ats) or DEFAULT_ATS
    if not 1 <= ats[0] <= 20 or ats[0] != len(ats):
        raise ValueError('bad ATS')
    ppse = _bytes(ppse)
    if len(ppse) > FIELD_MAX:
        raise ValueError('PPSE answer too long')
    if len(apps) > APP_COUNT:
        raise ValueError('more than %d applications' % APP_COUNT)

    mem = bytearray(MEMORY_SIZE)
    struct.pack_into('<H', mem, 0, MAGIC)
    mem[2:9] = uid
    mem[9:11] = (atqa + bytes(2))[:2]
    mem[11] = len(ats)
    mem[12:12 + len(ats)] = ats

    out = bytearray()
    out += struct.pack('<H', len(ppse)) + ppse
    out += struct.pack('<B', len(apps))
    for app in apps:
        aid, fci, gpo = _bytes(app.get('aid')), _bytes(app.get('answer')), _bytes(app.get('options'))
        if not 1 <= len(aid) <= AID_MAX:
            raise ValueError('bad AID length')
        if len(fci) > FIELD_MAX or len(gpo) > FIELD_MAX:
            raise ValueError('a field is too long')
        records = _records(app)
        if len(records) > RECORD_COUNT:
            raise ValueError('more than %d records' % RECORD_COUNT)
        out += struct.pack('<B', len(aid)) + aid
        out += struct.pack('<H', len(fci)) + fci
        out += struct.pack('<H', len(gpo)) + gpo
        out += struct.pack('<B', len(records))
        for sfi, number, data in records:
            if not 1 <= sfi <= 30 or not 1 <= number <= 255 or len(data) > FIELD_MAX:
                raise ValueError('bad record %d.%d' % (sfi, number))
            out += struct.pack('<BBH', sfi, number, len(data)) + data

    if PPSE_OFFSET + len(out) > MEMORY_SIZE:
        raise ValueError('the applications do not fit a slot (%d bytes)' % len(out))
    mem[PPSE_OFFSET:PPSE_OFFSET + len(out)] = out
    return bytes(mem)


def parse(image): # replay the firmware's load for round-trip verification; None if it is not valid
    if len(image) < MEMORY_SIZE or struct.unpack_from('<H', image, 0)[0] != MAGIC:
        return None
    ats_len = image[11]
    card = {'uid': bytes(image[2:9]), 'atqa': bytes(image[9:11]),
            'ats': bytes(image[12:12 + (ats_len if 1 <= ats_len <= 20 else 0)]), 'apps': []}
    pos = PPSE_OFFSET

    def take(n):
        nonlocal pos
        if pos + n > MEMORY_SIZE:
            raise ValueError('truncated image')
        chunk = image[pos:pos + n]
        pos += n
        return chunk

    def u16():
        return struct.unpack('<H', take(2))[0]

    ppse_len = u16()
    card['ppse'] = bytes(take(ppse_len))
    app_count = take(1)[0]
    for _ in range(app_count):
        aid = bytes(take(take(1)[0]))
        fci = bytes(take(u16()))
        gpo = bytes(take(u16()))
        records = {}
        for _ in range(take(1)[0]):
            sfi, number, length = struct.unpack('<BBH', take(4))
            records['%d.%d' % (sfi, number)] = bytes(take(length)).hex()
        card['apps'].append({'aid': aid.hex().upper(), 'answer': fci.hex(),
                             'options': gpo.hex(), 'records': records})
    return card
