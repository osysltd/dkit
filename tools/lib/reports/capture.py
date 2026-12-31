# How good is a recording of packets? Reads PCAP and PCAPNG once from start to end, shows no
# contents. What a file does not say stays unknown: a pause is no proof of lost packets.
#
# Supported: PCAP in both byte orders, with micro- and nanoseconds; PCAPNG with the blocks for
# sections, interfaces, packets (enhanced and simple) and statistics. The signal comes from
# Radiotap headers (link type 127) and from Bluetooth LE with the PHDR header (256).
import struct

PCAP = {b'\xd4\xc3\xb2\xa1': ('<', 10**6), b'\xa1\xb2\xc3\xd4': ('>', 10**6), b'\x4d\x3c\xb2\xa1': ('<', 10**9), b'\xa1\xb2\x3c\x4d': ('>', 10**9)}
PCAPNG = b'\x0a\x0d\x0d\x0a'
LINKS = {1: 'Ethernet', 105: 'Wi-Fi', 119: 'Wi-Fi with Prism header', 127: 'Wi-Fi with Radiotap header', 163: 'Wi-Fi with AVS header',
         192: 'PPI', 251: 'Bluetooth LE', 256: 'Bluetooth LE with PHDR header', 187: 'Bluetooth HCI', 201: 'Bluetooth HCI with direction',
         254: 'Bluetooth HCI of this phone'}
MOST = 16 << 20 # bytes of one packet or block, more is damage
BLOCK_HEADERS = {3: 4, 5: 12, 6: 20} # simple packet, interface statistics, enhanced packet
PAUSE = 10 # seconds without a packet that are worth a line
RADIOTAP = ((8, 8), (1, 1), (1, 1), (4, 2), (2, 2), (1, 1), (1, 1), (2, 2), (2, 2), (2, 2), (1, 1), (1, 1), (1, 1)) # size, alignment of fields 0 to 12

class Damaged(ValueError):
    pass

def signals(link, raw): # [(unit, value)] of one packet
    if link == 256 and len(raw) >= 10:
        return [('dBm', struct.unpack_from('b', raw, 1)[0])] if struct.unpack_from('<H', raw, 8)[0] & 2 else []
    if link != 127 or len(raw) < 8 or raw[0]:
        return []
    size, first = struct.unpack_from('<HI', raw, 2)
    at, word = 8, first
    while word >> 31: # more words of flags, for example one for each antenna
        if at + 4 > len(raw):
            return []
        word = struct.unpack_from('<I', raw, at)[0]
        at += 4
    out = []
    for bit, (length, align) in enumerate(RADIOTAP):
        if not first >> bit & 1:
            continue
        at = (at + align - 1) // align * align
        if at + length > min(size, len(raw)):
            break
        if bit == 5:
            out.append(('dBm', struct.unpack_from('b', raw, at)[0]))
        elif bit == 12:
            out.append(('dB', raw[at])) # above a level that nobody knows, so it cannot be compared with dBm
        at += length
    return out

class Interface:
    def __init__(self, link, unit=10**6):
        self.link, self.unit = link, unit # unit: ticks in a second
        self.packets = self.shortened = self.backwards = self.pauses = 0
        self.first = self.last = self.longest = None
        self.dropped = None # by the interface and the system, None: the file does not say
        self.signal = {} # unit: [lowest, highest, sum, count]

    def add(self, when, size, original, raw):
        self.packets += 1
        self.shortened += size < original
        if when is not None:
            if self.last is not None:
                step = when - self.last
                self.backwards += step < 0
                if step > PAUSE * self.unit:
                    self.pauses += 1
                    self.longest = max(self.longest or 0, step / self.unit)
            self.last = when
            self.first = when if self.first is None else min(self.first, when)
            self.end = max(getattr(self, 'end', when), when)
        for unit, value in signals(self.link, raw):
            s = self.signal.setdefault(unit, [value, value, 0, 0])
            s[:] = min(s[0], value), max(s[1], value), s[2] + value, s[3] + 1

    def drop(self, count):
        self.dropped = (self.dropped or 0) + count

class Quality:
    def __init__(self, form):
        self.format, self.interfaces, self.tail, self.untimed = form, [], '', 0 # tail: '', truncated or damaged

    packets = property(lambda s: sum(i.packets for i in s.interfaces))
    shortened = property(lambda s: sum(i.shortened for i in s.interfaces))

    @property
    def seconds(self): # from the first to the last packet, or None
        timed = [i for i in self.interfaces if i.first is not None]
        return max(i.end / i.unit for i in timed) - min(i.first / i.unit for i in timed) if timed else None

    @property
    def dropped(self): # (number or None, known for all interfaces?)
        known = [i.dropped for i in self.interfaces if i.dropped is not None]
        return sum(known) if known else None, bool(known) and len(known) == len(self.interfaces)

def pcap(f, start, metadata_only):
    order, unit = PCAP[start[:4]]
    if len(start) < 24:
        raise Damaged('its header is not complete')
    q = Quality('pcap')
    one = Interface(struct.unpack_from(order + 'I', start, 20)[0] & 0xFFFF, unit)
    q.interfaces.append(one)
    if metadata_only:
        return q
    while head := f.read(16):
        if len(head) < 16:
            q.tail = 'truncated'
            break
        seconds, part, size, original = struct.unpack(order + 'IIII', head)
        if size > MOST or part >= unit:
            q.tail = 'damaged'
            break
        raw = f.read(size)
        if len(raw) < size:
            q.tail = 'truncated'
            break
        one.add(seconds * unit + part, size, original, raw)
    return q

def options(order, data): # (number, value) of a PCAPNG block
    at = 0
    while at + 4 <= len(data):
        number, size = struct.unpack_from(order + 'HH', data, at)
        if not number or at + 4 + size > len(data):
            return
        yield number, data[at + 4:at + 4 + size]
        at += 4 + (size + 3) // 4 * 4

def counter(order, value):
    return struct.unpack(order + 'Q', value)[0] if len(value) == 8 else 0

def pcapng(f, metadata_only=False):
    q, order, here = Quality('pcapng'), None, []
    f.seek(0)
    while head := f.read(8):
        if len(head) < 8:
            q.tail = 'truncated'
            break
        if head[:4] == PCAPNG:
            magic = f.read(4)
            if len(magic) < 4:
                q.tail = 'truncated'
                break
            order = {b'\x4d\x3c\x2b\x1a': '<', b'\x1a\x2b\x3c\x4d': '>'}.get(magic)
            here = [] # the numbers of the interfaces start again in each section
            f.seek(-4, 1)
        if not order:
            raise Damaged('its first block is damaged')
        kind, size = struct.unpack(order + 'II', head)
        if size < 12 or size % 4 or size > MOST:
            q.tail = 'damaged'
            break
        # Stop catalog and full reads at the same damaged block. Only the
        # fixed header is needed to validate a packet without its payload.
        length = size - 12
        if metadata_only and kind != 1:
            prefix = min(length, BLOCK_HEADERS.get(kind, 0))
            body = f.read(prefix)
            f.seek(length - prefix, 1)
            footer = f.read(4)
        else:
            body = f.read(length + 4)
            body, footer = body[:length], body[length:]
        if len(footer) < 4:
            q.tail = 'truncated'
            break
        if struct.unpack(order + 'I', footer)[0] != size:
            q.tail = 'damaged'
            break
        if kind == 1 and len(body) >= 8:
            unit = 10**6
            for number, value in options(order, body[8:]):
                if number == 9 and value:
                    unit = 2 ** (value[0] & 127) if value[0] & 128 else 10 ** min(value[0], 30)
            here.append(Interface(struct.unpack_from(order + 'H', body)[0], unit))
            q.interfaces.append(here[-1])
        elif kind in BLOCK_HEADERS:
            number = struct.unpack_from(order + 'I', body)[0] if kind != 3 and len(body) >= 4 else 0
            if len(body) < BLOCK_HEADERS[kind] or number >= len(here):
                q.tail = 'damaged'
                break
            if kind == 6:
                high, low, captured, original = struct.unpack_from(order + 'IIII', body, 4)
                if captured > length - 20:
                    q.tail = 'damaged'
                    break
            if metadata_only:
                continue
            one = here[number]
            if kind == 6:
                one.add(high << 32 | low, captured, original, body[20:20 + captured])
                for option, value in options(order, body[20 + (captured + 3) // 4 * 4:]):
                    if option == 4:
                        one.lost = getattr(one, 'lost', 0) + counter(order, value)
            elif kind == 3: # has no time
                original = struct.unpack_from(order + 'I', body)[0]
                size = min(original, len(body) - 4)
                one.add(None, size, original, body[4:4 + size])
                q.untimed += 1
            else: # the last statistics count from the start
                found = {o: counter(order, v) for o, v in options(order, body[12:]) if o in (5, 7)}
                if found:
                    one.dropped = sum(found.values())
    for one in q.interfaces: # without statistics the counters in the packets are all there is
        if one.dropped is None and hasattr(one, 'lost'):
            one.drop(one.lost)
    return q

def quality(f, metadata_only=False):
    """Read an open file from the start. Leave other formats ready to read."""
    start = f.read(24)
    if start[:4] in PCAP:
        return pcap(f, start, metadata_only)
    if start[:4] == PCAPNG:
        return pcapng(f, metadata_only)
    f.seek(0)
    return None
