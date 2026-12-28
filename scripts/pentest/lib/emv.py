# What a bank card shows to every payment terminal without a PIN: applications, number,
# expiry, records and, if the card keeps one, its list of payments. Used by the tools with
# a function that sends one APDU and returns the answer with its two status bytes.
import time

PPSE = b'2PAY.SYS.DDF01'
KNOWN = ('A0000000031010', 'A0000000041010', 'A0000000043060', 'A0000000032010', 'A00000002501', 'A0000001523010', 'A0000000651010', 'A000000333010101')
TERMINAL = {0x9F66: '36004000', 0x9F1A: '0616', 0x5F2A: '0985', 0x9F35: '22', 0x9F33: 'E0F8C8', 0x9F40: '6000F0A001', 0x9F37: '12345678'}
NAMES = {0x9A: 'date', 0x9F21: 'time', 0x9F02: 'amount', 0x9F03: 'cashback', 0x5F2A: 'currency', 0x9F1A: 'country', 0x9C: 'type', 0x9F36: 'counter', 0x9F4E: 'shop', 0x9F27: 'result'}

def lengths(data): # a list of tags with their lengths, as in PDOL and log format
    i = 0
    while i < len(data):
        tag, i = tag_at(data, i)
        if i < len(data):
            yield tag, data[i]
        i += 1

def tag_at(data, i):
    tag = data[i]
    i += 1
    if tag & 0x1F == 0x1F:
        while i < len(data):
            tag = tag << 8 | data[i]
            i += 1
            if not data[i - 1] & 0x80:
                break
    return tag, i

def tlv(data): # all tags, those inside of others too
    i = 0
    while i < len(data):
        if data[i] in (0, 0xFF): # padding
            i += 1
            continue
        start = data[i]
        tag, i = tag_at(data, i)
        if i >= len(data):
            return
        size = data[i]
        i += 1
        if size & 0x80:
            n = size & 0x7F
            size = int.from_bytes(data[i:i + n], 'big')
            i += n
        value = data[i:i + size]
        i += size
        yield tag, value
        if start & 0x20:
            yield from tlv(value)

def good(answer):
    return answer[:-2] if answer and answer[-2:] == b'\x90\x00' else None

def select(apdu, name):
    return good(apdu(b'\x00\xA4\x04\x00' + bytes((len(name),)) + name + b'\x00'))

def options(apdu, pdol): # GET PROCESSING OPTIONS with the values of a terminal, amount 0
    today, data = time.strftime('%y%m%d'), b''
    for tag, size in lengths(pdol):
        value = bytes.fromhex(today if tag == 0x9A else TERMINAL.get(tag, ''))
        data += value[:size].rjust(size, b'\0')
    data = b'\x83' + bytes((len(data),)) + data
    return good(apdu(b'\x80\xA8\x00\x00' + bytes((len(data),)) + data + b'\x00'))

def read_record(apdu, sfi, number):
    return good(apdu(bytes((0x00, 0xB2, number, sfi << 3 | 4, 0x00))))

def payments(apdu, entry): # the list of payments: a dictionary for each
    layout = good(apdu(bytes.fromhex('80CA9F4F00')))
    layout = dict(tlv(layout)).get(0x9F4F) if layout else None
    if not layout or len(entry) != 2:
        return None
    out = []
    for number in range(1, min(entry[1], 50) + 1):
        record, i, line = read_record(apdu, entry[0], number), 0, {}
        if not record:
            break
        for tag, size in lengths(layout):
            value, i = record[i:i + size], i + size
            if tag == 0x9F4E:
                line[NAMES[tag]] = value.decode('latin-1').strip(' \0')
            else:
                line[NAMES.get(tag, '%X' % tag)] = value.hex()
        out.append(line)
    return out

def read_application(apdu, name): # everything one application shows, or None
    answer = select(apdu, name)
    if answer is None:
        return None
    tags, records = dict(tlv(answer)), {}
    first = options(apdu, tags.get(0x9F38, b''))
    if first:
        found = dict(tlv(first))
        if 0x80 in found: # the short form: two bytes of profile, then the list of files
            found = {0x82: found[0x80][:2], 0x94: found[0x80][2:]}
        tags.update(found)
    files = tags.get(0x94, b'')
    for i in range(0, len(files) - 3, 4):
        for number in range(files[i + 1], min(files[i + 2], files[i + 1] + 31) + 1):
            record = read_record(apdu, files[i] >> 3, number)
            if record:
                records['%d.%d' % (files[i] >> 3, number)] = record.hex()
                for tag, value in tlv(record):
                    tags.setdefault(tag, value)
    for tag in (0x9F36, 0x9F13, 0x9F17):
        value = good(apdu(bytes((0x80, 0xCA, tag >> 8, tag & 255, 0))))
        if value:
            tags.update(tlv(value))
    track = tags.get(0x57, b'').hex().split('d')
    return {'aid': name.hex().upper(), 'label': tags.get(0x50, b'').decode('latin-1').strip(),
            'number': tags[0x5A].hex().rstrip('f') if 0x5A in tags else track[0],
            'expiry': tags[0x5F24].hex()[:4] if 0x5F24 in tags else (track[1][:4] if len(track) > 1 else ''),
            'answer': answer.hex(), 'options': (first or b'').hex(), 'records': records,
            'tags': {'%X' % t: v.hex() for t, v in tags.items() if not t & 0x20 << 8 * ((t.bit_length() - 1) // 8)},
            'payments': payments(apdu, tags.get(0x9F4D) or tags.get(0xDF60) or b'')}

def read_card(apdu): # all applications, an empty list if this is not a bank card
    answer = select(apdu, PPSE)
    names = [v for t, v in tlv(answer) if t == 0x4F] if answer else []
    apps = []
    for name in dict.fromkeys(names or map(bytes.fromhex, KNOWN)):
        app = read_application(apdu, name)
        if app:
            apps.append(app)
    return apps

def masked(number): # for the screen and the log
    return number[:6] + '*' * (len(number) - 10) + number[-4:] if len(number) > 10 else number or '-'
