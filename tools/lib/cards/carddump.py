# Shows a saved MIFARE Classic, Ultralight or NTAG: data, keys and rights. Used by Card dumps
# and by the reports. Bytes that the card did not give are marked, see origins.py.
#
# Made from mfdread by Pavel Zhovner, https://github.com/zhovner/mfdread (public domain)
import re, textwrap

RED, GREEN, YELLOW, BLUE = 91, 32, 93, 94
colors = False

class Failed(Exception):
    pass

def paint(color, text):
    return '\x1b[%dm%s\x1b[0m' % (color, text) if colors and color else text

def text_of(data): # only printable characters, so that a card cannot send commands to the terminal
    text = ''.join(chr(b) if 32 <= b < 127 else '.' for b in data)
    return text if re.search('[0-9A-Za-z]', text) else ''

def xor(data):
    n = 0
    for b in data:
        n ^= b
    return n

def hexa(data):
    return data.hex().upper()

def check_byte(right):
    return 'right' if right else paint(RED, 'WRONG')

# --- MIFARE Classic

CLASSIC = {320: ('MIFARE Classic Mini', 0x09), 1024: ('MIFARE Classic 1K', 0x08), # bytes: name, SAK
           2048: ('MIFARE Classic 2K', 0x19), 4096: ('MIFARE Classic 4K', 0x18)}
DATA_RIGHTS = {
    '000': 'A or B: read, write, count up and down',
    '010': 'A or B: read',
    '100': 'A or B: read. B: write',
    '110': 'A or B: read, count down. B: write, count up',
    '001': 'A or B: read, count down',
    '011': 'B: read, write',
    '101': 'B: read',
    '111': 'nothing is allowed'}
KEY_RIGHTS = {
    '000': 'A: change both keys, read the access bits and key B',
    '010': 'A: read the access bits and key B. Nothing can be changed',
    '100': 'A or B: read the access bits. B: change both keys',
    '110': 'A or B: read the access bits. Nothing can be changed',
    '001': 'A: change the keys and the access bits, read the access bits and key B',
    '011': 'A or B: read the access bits. B: change the keys and the access bits',
    '101': 'A or B: read the access bits. B: change the access bits',
    '111': 'A or B: read the access bits. Nothing can be changed'}
GUESSED = {'unread', 'reconstructed'} # these bytes are not from the card
MARKS = (('reconstructed', '~'), ('unread', '-'), ('unknown', '?'))
KEY_B_IS_DATA = ('000', '010', '001')

def access(trailer): # C1 C2 C3 for each of the 4 groups of a sector, None if the inverted copy differs
    c1, c2, c3 = trailer[7] >> 4, trailer[8] & 15, trailer[8] >> 4
    copy = trailer[6] & 15, trailer[6] >> 4, trailer[7] & 15
    groups = []
    for i in range(4):
        bits = [c >> i & 1 for c in (c1, c2, c3)]
        groups.append(None if any(b == c >> i & 1 for b, c in zip(bits, copy)) else '%d%d%d' % tuple(bits))
    return groups

def sectors(data): # (first block, blocks of 16 bytes) for each sector
    first = 0
    while first * 16 < len(data):
        count = 4 if first < 128 else 16
        yield first, [data[b * 16:b * 16 + 16] for b in range(first, first + count)]
        first += count

def value(block): # the number in a value block, or None
    number, inverted, again, a = block[:4], block[4:8], block[8:12], block[12:]
    if number != again or a[0] != a[2] or a[1] != a[3] or a[0] ^ a[1] != 255 or any(x ^ y != 255 for x, y in zip(number, inverted)):
        return None
    return int.from_bytes(number, 'little', signed=True)

def classic_head(data, name='', origins=None): # the file name can tell that the UID has 7 bytes
    card, sak = CLASSIC[len(data)]
    lines = ['Card  %s, %d sectors' % (card, len(list(sectors(data))))]
    b = data[:16]
    if origins and GUESSED & set(origins[:16]):
        return lines + ['UID   not known, block 0 was not read']
    if not any(b):
        return lines + ['UID   not known, block 0 is empty']
    known = {s for _, s in CLASSIC.values()} | {0x28, 0x38}
    four = xor(b[:5]) == 0
    # a 7 byte UID has no check byte here, and the ATQA behind it says "7 bytes"
    seven = b[8] & 0xC0 == 0x40 and b[9] == 0 and not (four and b[5] & 0x7F in known)
    if seven or '_7b-' in name.lower() or hexa(b[:7]) in name.upper():
        lines.append('UID   ' + hexa(b[:7]))
        saved, atqa = b[7], b[8:10]
    else:
        lines.append('UID   %s, check byte %02X is %s' % (hexa(b[:4]), b[4], check_byte(four)))
        saved, atqa = b[5], b[6:8]
    # many cards keep SAK + 80 in block 0 and still answer a reader without the 80
    if saved in (sak, sak | 0x80):
        lines.append('SAK   %02X%s' % (sak, ', saved as %02X in block 0' % saved if saved != sak else ''))
    else:
        lines.append('SAK   %02X in block 0, unusual: this type answers %02X' % (saved, sak))
    return lines + ['ATQA  ' + hexa(atqa[::-1])]

def classic(data, width, origins=None): # origins: one kind for each byte, None if nothing is known
    wide = width >= 57
    out, texts, values, used, key_used, broken, hidden, marks, gaps = [], [], [], set(), set(), False, False, set(), []
    for number, (first, blocks) in enumerate(sectors(data)):
        out.append('Sector %d' % number)
        kinds = [set(origins[(first + i) * 16:(first + i) * 16 + 16]) if origins else set() for i in range(len(blocks))]
        end = (first + len(blocks)) * 16
        unverified = bool(origins and GUESSED & set(origins[end - 10:end - 6]))
        hidden = hidden or unverified
        rights = access(blocks[-1])
        for i, block in enumerate(blocks):
            last = i == len(blocks) - 1
            # the 15 data blocks of a big sector share three groups, 5 blocks each
            code = rights[3 if last else i if len(blocks) == 4 else i // 5]
            shown, text, at = hexa(block), '', (first + i) * 16
            if 'unread' in kinds[i]: # zeros that only fill the gap must not look like data
                shown = ''.join('--' if origins[at + j] == 'unread' else shown[j * 2:j * 2 + 2] for j in range(16))
                gaps.append(first + i)
            if last:
                shown = paint(RED, shown[:12]) + paint(GREEN, shown[12:20]) + paint(BLUE, shown[20:])
            elif not GUESSED & kinds[i]:
                text = text_of(block)
                if value(block) is not None:
                    values.append('%3d  %d, address %d' % (first + i, value(block), block[12]))
                    shown = paint(YELLOW, shown)
                if re.search(rb'[ -~]{4}', block) and text:
                    texts.append('%3d  %s' % (first + i, text))
            if not unverified:
                broken = broken or code is None
                if code:
                    (key_used if last else used).add(code)
            mark = next((m for kind, m in MARKS if kind in kinds[i]), ' ')
            marks.add(mark)
            row = '%3d%s%s %s' % (first + i, mark, shown, paint(RED, '???') if unverified else paint(GREEN, code) if code else paint(RED, 'ERR'))
            out.append((row + ' ' + text).rstrip() if wide else row)
    if values:
        out += ['', 'Value blocks'] + values
    if texts and not wide:
        out += ['', 'Text'] + texts
    doubt = '' if origins and 'unknown' not in origins else ' (not verified)'
    notes = [('Rights in the data blocks', DATA_RIGHTS, used), ('Rights in the last block of a sector', KEY_RIGHTS, key_used)]
    for title, words, codes in notes:
        if codes:
            out += [''] + textwrap.wrap(title + doubt, width)
            for code in sorted(codes):
                out += textwrap.wrap(words[code], width, initial_indent=code + '  ', subsequent_indent='     ')
    out.append('')
    last_lines = ['The last block has ' + paint(RED, 'key A') + ', ' + paint(GREEN, 'access bits') + ', ' + paint(BLUE, 'key B') + '.']
    if key_used & set(KEY_B_IS_DATA):
        last_lines.append('With %s there, key B can be read. It is only data then and opens nothing.' % ', '.join(sorted(key_used & set(KEY_B_IS_DATA))))
    if broken:
        last_lines.append('ERR: the access bits and their copy do not match. The sector was not read, or the card has closed it for good.')
    if gaps:
        last_lines.append('-- was not read. Blocks with such gaps: %s.' % ranges(gaps))
    if '~' in marks:
        last_lines.append('~ has bytes that were put together, for example a found key or usual access bits. The card did not give them.')
    if '?' in marks:
        last_lines.append('? has bytes whose origin is not known.')
    if hidden:
        last_lines.append('???: the access bits were not read, so the rights are not known.')
    for line in last_lines:
        out += [line] if '\x1b' in line else textwrap.wrap(line, width)
    return out

# --- MIFARE Ultralight and NTAG

HEADER = 56 # Proxmark3 puts the version, signature and counters before the pages
UL, ULC, EV1_11, EV1_21 = 'MIFARE Ultralight', 'MIFARE Ultralight C', 'MIFARE Ultralight EV1 (MF0UL11)', 'MIFARE Ultralight EV1 (MF0UL21)'
SIZES = {16: (UL, 16), 20: (EV1_11 + ' or NTAG210', 20), 41: (EV1_21 + ' or NTAG212', 41), 44: (ULC, 48), 48: (ULC, 48),
         45: ('NTAG213', 45), 135: ('NTAG215', 135), 231: ('NTAG216', 231)} # pages in the file: name, pages of the card
VERSIONS = {(3, 0x0B): (EV1_11, 20), (3, 0x0E): (EV1_21, 41), (4, 0x0B): ('NTAG210', 20), (4, 0x0E): ('NTAG212', 41),
            (4, 0x0F): ('NTAG213', 45), (4, 0x11): ('NTAG215', 135), (4, 0x13): ('NTAG216', 231)}
MORE_LOCKS = {41: (36, 2, 10), 45: (40, 2, 12), 135: (130, 16, 8), 231: (226, 16, 14)} # page, pages for each bit, bits
ULC_LOCKS = {1: (16, 19), 2: (20, 23), 3: (24, 27), 5: (28, 31), 6: (32, 35), 7: (36, 39), 12: (41, 41), 13: (42, 42), 14: (43, 43), 15: (44, 47)}

def split_ultralight(data): # (header, pages) or None
    if len(data) % 4 or len(data) < 16:
        return None
    def right(d):
        return len(d) >= 16 and xor(d[:4]) == 0x88 and xor(d[4:9]) == 0
    start = next((s for s in (0, HEADER) if right(data[s:])), None)
    if start is None: # a damaged UID, but a size that only these cards have
        start = next((s for s in (0, HEADER) if (len(data) - s) // 4 in SIZES), None)
    if start is None:
        return None
    return data[:start], [data[i:i + 4] for i in range(start, len(data), 4)]

def ultralight_type(header, pages): # name, pages of the card or None
    if header[:2] == b'\0\x04' and header[4] == 1 and (header[2], header[6]) in VERSIONS:
        return VERSIONS[header[2], header[6]]
    return SIZES.get(len(pages), ('MIFARE Ultralight or NTAG, type not known', None))

def locked_pages(pages, total):
    bits = pages[2][2] | pages[2][3] << 8
    locked = {p for p in range(3, 16) if bits >> p & 1}
    if total == 48 and len(pages) > 40:
        bits = pages[40][0] | pages[40][1] << 8
        for bit, (a, b) in ULC_LOCKS.items():
            if bits >> bit & 1:
                locked.update(range(a, b + 1))
    elif total in MORE_LOCKS and len(pages) > MORE_LOCKS[total][0]:
        page, step, count = MORE_LOCKS[total]
        bits = int.from_bytes(pages[page][:2], 'little')
        for bit in range(count):
            if bits >> bit & 1:
                locked.update(range(16 + bit * step, min(16 + bit * step + step, page)))
    return locked

def ranges(numbers):
    out = []
    for n in sorted(numbers):
        if out and out[-1][1] == n - 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ', '.join('%d' % a if a == b else '%d-%d' % (a, b) for a, b in out)

def protection(pages, total): # what the password or key of the card is needed for
    if total == 48:
        if len(pages) < 44:
            return ['Key   its settings are not in the file']
        first, read_too, what = pages[42][0], not pages[43][0] & 1, 'Key   '
    elif total and total > 16:
        if len(pages) < total - 2:
            return ['Password: its settings are not in the file']
        first, read_too, what = pages[total - 4][3], pages[total - 3][0] & 0x80, 'Password: '
    else:
        return []
    if first >= total:
        lines = [what + 'not used']
    else:
        lines = [what + 'to %s from page %d on' % ('read and write' if read_too else 'write', first)]
        tries = pages[total - 3][0] & 7 if total != 48 else 0
        if tries:
            lines.append('The card closes for good after %d wrong passwords.' % tries)
    if total != 48 and pages[total - 3][0] & 0x40:
        lines.append('These settings are locked for good.')
    return lines

def labels(pages, total):
    names = {0: 'UID', 1: 'UID', 2: 'lock bits', 3: 'NFC header' if pages[3][0] == 0xE1 else 'OTP'}
    if total == 48:
        names.update({40: 'lock bits', 41: 'counter', 42: 'settings', 43: 'settings', 44: 'key', 45: 'key', 46: 'key', 47: 'key'})
    elif total and total > 16:
        names.update({total - 4: 'settings', total - 3: 'settings', total - 2: 'password', total - 1: 'its answer'})
        if total in MORE_LOCKS:
            names[MORE_LOCKS[total][0]] = 'lock bits'
    return names

def wrapped(lines, width): # long lines of the head, colored ones stay as they are
    return [line for long in lines for line in ([long] if '\x1b' in long else textwrap.wrap(long, width, subsequent_indent='      '))]

def ultralight(header, pages, width):
    name, total = ultralight_type(header, pages)
    out = ['Card  %s, %s pages' % (name, total or len(pages))]
    if total and len(pages) < total:
        out.append('Only %d pages are in the file%s.' % (len(pages), ', the key cannot be read' if (len(pages), total) == (44, 48) else ''))
    uid = pages[0][:3] + pages[1]
    out.append('UID   %s, check bytes %02X %02X are %s' % (hexa(uid), pages[0][3], pages[2][0],
        check_byte(xor(pages[0]) == 0x88 and xor(pages[1] + pages[2][:1]) == 0)))
    if pages[3][0] == 0xE1:
        out.append('NFC   %d bytes for data' % (pages[3][2] * 8))
    counters = [int.from_bytes(header[44 + i * 4:47 + i * 4], 'little') for i in range(3)] if header else []
    if any(counters):
        out.append('Counters: ' + ', '.join(map(str, counters)))
    locked = locked_pages(pages, total)
    out.append('Pages locked for good: ' + (ranges(locked) or 'none'))
    out += protection(pages, total)
    out = wrapped(out, width)
    names = labels(pages, total)
    out += ['', 'Page Data     Text']
    for i, page in enumerate(pages):
        what = names.get(i, '')
        shown = paint(GREEN if what in ('lock bits', 'settings') else RED if what in ('password', 'its answer', 'key') else BLUE if what == 'UID' else 0, hexa(page))
        note = ', '.join(x for x in (what, 'locked' if i in locked else '') if x)
        out.append(('%4d %s %-4s %s' % (i, shown, text_of(page) if not what or what == 'OTP' else '', note)).rstrip())
    if total and total > 16 and total != 48 and len(pages) >= total - 1 and not any(pages[total - 2]):
        out += [''] + textwrap.wrap('A card never shows its password. 00000000 mostly means that it is not known.', width)
    return out

# --- both

def show(data, width, only_1k=False, name='', origins=None, doubt=None): # origins, doubt: what origins.load() returns
    if len(data) in CLASSIC:
        if only_1k:
            if len(data) < 1024:
                raise Failed('the card has less than 1024 bytes')
            data, origins = data[:1024], origins and origins[:1024]
        note = 'It is not recorded which bytes the card gave%s, so rights and gaps are not verified.' % (
            '' if doubt is None else ' (the file .meta.json is not used: %s)' % doubt)
        return wrapped(classic_head(data, name, origins), width) + ([] if origins else textwrap.wrap(note, width)) + [''] + classic(data, width, origins)
    parts = split_ultralight(data)
    if not parts or only_1k:
        raise Failed('%d bytes are not a MIFARE Classic (%s)%s' % (len(data), ', '.join(map(str, CLASSIC)),
            '' if only_1k else ', Ultralight or NTAG'))
    return ultralight(*parts, width)
