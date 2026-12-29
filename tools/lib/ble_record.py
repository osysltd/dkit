"""How safe was a recorded Bluetooth LE connection? For the recordings of the tool nrf52840.

python3 ble_record.py file.pcap, or a folder to choose from. It shows who connected, with
which settings, whether encryption started and how the devices were paired. It does not look
for keys and does not show the values that went over the air.
"""
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import ble # pylint: disable=wrong-import-position

ANNOUNCING = 0x8E89BED6 # the access address of all advertisements
CONNECT = 5
VERSIONS = {6: '4.0', 7: '4.1', 8: '4.2', 9: '5.0', 10: '5.1', 11: '5.2', 12: '5.3', 13: '5.4', 14: '6.0'}
ENDS = {0x08: 'the devices lost each other', 0x13: 'ended by a user', 0x15: 'device switched off', 0x16: 'ended by the host',
        0x3B: 'settings not accepted', 0x3D: 'wrong key', 0x3E: 'never came to life'}
VALUES = (0x09, 0x0B, 0x0D, 0x12, 0x16, 0x1B, 0x1D, 0x52) # ATT messages that carry a value


def address(raw):
    return ':'.join('%02x' % b for b in reversed(raw))


def connection(pdu):
    """The settings in a CONNECT_IND packet, or None if they are missing or impossible"""
    if len(pdu) < 36 or pdu[0] & 15 != CONNECT:
        return None
    access, interval, latency, timeout = struct.unpack_from('<I6xHHH', pdu, 14)
    channels = sum(bin(b).count('1') for b in pdu[30:34]) + bin(pdu[34] & 31).count('1')
    if not 6 <= interval <= 3200 or not 10 <= timeout <= 3200 or latency > 499 or channels < 2:
        return None
    return {'access': access, 'interval': interval * 1.25, 'latency': latency, 'timeout': timeout / 100,
            'channels': channels, 'hop': pdu[35] & 31}


def settings(c):
    return 'every %g ms%s, given up after %g s, %d of 37 channels, hop %d' % (
        c['interval'], ', may skip %d' % c['latency'] if c['latency'] else '', c['timeout'], c['channels'], c['hop'])


def packets(data):
    """(time, access address, packet) of a recording with the header LE_LL_WITH_PHDR"""
    order = {b'\xd4\xc3\xb2\xa1': '<', b'\xa1\xb2\xc3\xd4': '>', b'\x4d\x3c\xb2\xa1': '<', b'\xa1\xb2\x3c\x4d': '>'}.get(data[:4])
    if not order or len(data) < 24:
        raise ValueError('this is no recording')
    if len(data) == 24: # WHAD writes the kind of recording with the first packet
        return
    if struct.unpack_from(order + 'I', data, 20)[0] & 0xFFFF != 256:
        raise ValueError('this is no recording of Bluetooth LE')
    fine = 1e9 if data[:4] in (b'\x4d\x3c\xb2\xa1', b'\xa1\xb2\x3c\x4d') else 1e6
    at = 24
    while at + 16 <= len(data):
        seconds, part, size, _ = struct.unpack_from(order + 'IIII', data, at)
        raw = data[at + 16:at + 16 + size]
        at += 16 + size
        if len(raw) < size or size < 16:
            continue
        flags = struct.unpack_from('<H', raw, 8)[0]
        if flags & 0xC00 == 0x400: # the checksum was looked at and is wrong
            continue
        pdu = raw[14:16 + raw[15]]
        if len(pdu) == 2 + raw[15]:
            yield seconds + part / fine, struct.unpack_from('<I', raw, 10)[0], pdu


class Talk:
    """One connection"""
    def __init__(self, start, client='', host='', how=None):
        self.start, self.end, self.client, self.host, self.how = start, start, client, host, how
        self.packets = self.clear = 0
        self.request = self.answer = None # pairing: (keyboard and display, other way, wishes, size of the key)
        self.asked = self.replied = self.encrypted = self.refused = False
        self.old_key = None # the key has a number, so it comes from the old way of pairing
        self.failed = None
        self.versions = []
        self.closed = ''

    def add(self, when, pdu):
        self.end = when
        self.packets += 1
        if self.encrypted or len(pdu) < 3:
            return
        kind, body = pdu[0] & 3, pdu[2:]
        if kind == 3:
            self.control(body)
        elif self.replied:
            self.encrypted = True # the start itself was not received, nothing is sent in the clear now
        elif kind == 2 and len(body) > 4:
            channel = struct.unpack_from('<H', body, 2)[0]
            if channel == 6:
                self.pairing(body[4:])
            elif channel == 4 and body[4] in VALUES:
                self.clear += 1

    def control(self, body):
        code, size = body[0], len(body)
        if code == 0x03 and size == 23:
            self.asked, self.replied, self.refused, self.old_key = True, False, False, any(body[1:11])
        elif code == 0x04 and size == 13:
            self.replied = True
        elif code == 0x05 and size == 1:
            self.encrypted = True
        elif self.asked and (code == 0x0D and size == 2 or code == 0x11 and size == 3):
            self.asked = self.replied = False
            self.refused = True
        elif self.replied:
            self.encrypted = True
        elif code == 0x0C and size == 6:
            version, maker = struct.unpack_from('<BH', body, 1)
            text = 'Bluetooth %s, chip from %s' % (VERSIONS.get(version, 'version %d' % version),
                                                   ble.MAKERS.get(maker, 'maker 0x%04x' % maker))
            if text not in self.versions:
                self.versions.append(text)
        elif code == 0x02 and size == 2:
            self.closed = ENDS.get(body[1], 'reason 0x%02x' % body[1])

    def pairing(self, body):
        if body[0] in (1, 2) and len(body) >= 7:
            found = body[1], body[2], body[3], body[4]
            if body[0] == 1:
                self.request, self.answer, self.failed = found, None, None
            else:
                self.answer = found
        elif body[0] == 5 and len(body) > 1:
            self.failed = body[1]

    def verdict(self):
        out = []
        if self.request and self.answer:
            both = self.request, self.answer
            modern = all(p[2] & 8 for p in both)
            out.append('Paired in this recording: ' + ('LE Secure Connections' if modern else 'the old way (LE legacy pairing)'))
            if not any(p[1] for p in both) and (not any(p[2] & 4 for p in both) or any(p[0] == 3 for p in both)):
                out.append('Nobody had to compare or type a number, so neither device knew who the other one was.')
            if min(p[3] for p in both) < 16:
                out.append('The key is short: %d of 16 bytes.' % min(p[3] for p in both))
            if self.failed is not None:
                out.append('The pairing failed (reason 0x%02x).' % self.failed)
            if not modern:
                out.append('WEAK: whoever recorded such a pairing can work out the key.')
        if self.encrypted:
            out.append('Encryption started.')
            if not self.answer and self.old_key is not None:
                out.append('The key is from an earlier pairing, ' + (
                    'the old way. It is as safe as that moment was.' if self.old_key else 'with LE Secure Connections.'))
        elif self.refused:
            out.append('Encryption was refused: the other device has no key for it any more.')
        else:
            out.append('NOT ENCRYPTED as far as this recording goes.')
        if self.clear:
            out.append('Messages with a value that anybody near could read: %d' % self.clear)
        return out


def evaluate(data):
    """(number of packets, [Talk]) of a recording"""
    talks, now, count = [], {}, 0
    waiting = None
    for when, access, pdu in packets(data):
        count += 1
        if access == ANNOUNCING:
            how = connection(pdu)
            if how:
                waiting = Talk(when, address(pdu[2:8]), address(pdu[8:14]), how)
                now[how['access']] = waiting
                talks.append(waiting)
            continue
        talk = now.get(access)
        if not talk: # WHAD does not always write the real access address
            if waiting and not waiting.packets:
                talk = waiting
            else:
                talk = Talk(when)
                talks.append(talk)
            now[access] = talk
        talk.add(when, pdu)
    return count, talks


def tell(path):
    try:
        with open(path, 'rb') as f:
            count, talks = evaluate(f.read())
    except (OSError, ValueError) as e:
        print('%s: %s' % (os.path.basename(path), e))
        return
    print('\n%s: %d packets, %d connections' % (os.path.basename(path), count, len(talks)))
    for i, t in enumerate(talks, 1):
        print('\nConnection %d at %s' % (i, time.strftime('%H:%M:%S', time.localtime(t.start))))
        if t.client:
            print('  %s connected to %s\n  %s' % (t.client, t.host, settings(t.how)))
        else:
            print('  Its start is not in the recording.')
        if not t.packets:
            print('  No packet after that: the dongle did not follow it.')
            continue
        print('  %d packets in %.1f s%s' % (t.packets, t.end - t.start, ', ' + t.closed if t.closed else ''))
        for text in [*t.versions, *t.verdict()]:
            print('  ' + text)
    if not talks:
        print('There is no connection in it. One is only recorded if it starts while the dongle listens.')


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser('~/dkit-data')
    if not os.path.isdir(path):
        tell(path)
        return
    files = sorted((f for f in os.listdir(path) if f.startswith('ble-') and f.endswith('.pcap')), reverse=True)[:30]
    if not files:
        print('There are no recordings yet.')
        return
    for i, name in enumerate(files, 1):
        print('%2d  %s  %d KB' % (i, name, (os.path.getsize(os.path.join(path, name)) + 1023) // 1024))
    ble.choose([os.path.join(path, f) for f in files], tell)


if __name__ == '__main__':
    main()
