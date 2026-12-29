"""How safe was a recorded Bluetooth LE connection? For the recordings of the tool nrf52840.

python3 ble_record.py file.pcap, or a folder to choose from. It shows who connected, with
which settings, whether encryption started and how the devices were paired. It does not look
for keys and does not show the values that went over the air.
"""
import os
import pathlib
import struct
import sys
import time

if __name__ == '__main__': # started as a program, not imported
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib.bluetooth import ble # pylint: disable=wrong-import-position

ANNOUNCING = 0x8E89BED6 # the access address of all advertisements
CONNECT = 5
VERSIONS = {6: '4.0', 7: '4.1', 8: '4.2', 9: '5.0', 10: '5.1', 11: '5.2', 12: '5.3', 13: '5.4', 14: '6.0'}
ENDS = {0x08: 'the devices lost each other', 0x13: 'ended by a user', 0x15: 'device switched off', 0x16: 'ended by the host',
        0x3B: 'settings not accepted', 0x3D: 'wrong key', 0x3E: 'never came to life'}
REFUSALS = {0x05: 'the keys do not match', 0x06: 'the other device has no key for it any more', 0x1A: 'the other device cannot do that',
            0x3D: 'wrong key'}
FAILURES = {1: 'the number was not typed', 2: 'the other way has no data', 3: 'one side wants more safety than the other can give',
            4: 'the check of the number was wrong', 5: 'the other device does not pair', 6: 'the key would be too short', 7: 'command not known',
            8: 'without a reason', 9: 'too many tries', 10: 'wrong settings', 11: 'the check of the keys was wrong',
            12: 'the numbers were not the same', 14: 'the key of classic Bluetooth was not allowed', 15: 'the key was not accepted'}
# the control packets and their size without encryption
CONTROL = {0x00: 12, 0x01: 8, 0x02: 2, 0x03: 23, 0x04: 13, 0x05: 1, 0x06: 1, 0x07: 2, 0x08: 9, 0x09: 9, 0x0A: 1, 0x0B: 1, 0x0C: 6, 0x0D: 2,
           0x0E: 9, 0x0F: 24, 0x10: 24, 0x11: 3, 0x12: 1, 0x13: 1, 0x14: 9, 0x15: 9, 0x16: 3, 0x17: 3, 0x18: 5, 0x19: 3}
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


class Attempt:
    """One pairing or one start of the encryption. It has one outcome: completed, failed, refused
    or unknown, and the evidence for it is observed or inferred."""
    def __init__(self, request=None, answer=None, old_key=None):
        self.request, self.answer = request, answer # pairing: (keyboard and display, other way, wishes, size of the key)
        self.old_key = old_key # encryption: the key has a number, so it comes from the old way of pairing
        self.replied = False
        self.outcome, self.evidence, self.why = 'unknown', 'unknown', ''

    def ends(self, outcome, evidence, why=''):
        """A failure that was seen counts more than anything that came before"""
        if self.outcome == 'unknown' or outcome in ('failed', 'refused') and not (
                self.outcome in ('failed', 'refused') and (self.evidence == 'observed' or evidence != 'observed')):
            self.outcome, self.evidence, self.why = outcome, evidence, why

    def negotiated(self):
        """What both agreed on, as (way, [lines about its safety])"""
        if not self.request or not self.answer:
            return '', []
        both, out = (self.request, self.answer), []
        modern = all(p[2] & 8 for p in both)
        if not any(p[1] for p in both) and (not any(p[2] & 4 for p in both) or any(p[0] == 3 for p in both)):
            out.append('Nobody had to compare or type a number, so neither device knew who the other one was.')
        if min(p[3] for p in both) < 16:
            out.append('The key is short: %d of 16 bytes.' % min(p[3] for p in both))
        if not modern:
            out.append('WEAK: whoever recorded such a pairing can work out the key.')
        return 'LE Secure Connections' if modern else 'the old way (LE legacy pairing)', out

    def paired(self):
        """The lines about a pairing"""
        way, safety = self.negotiated()
        if self.outcome == 'completed':
            inferred = ' (inferred: the encryption after it started without being received)' if self.evidence == 'inferred' else ''
            return ['Paired in this recording%s%s' % (': ' + way if way else '', inferred)] + safety
        way = ' with ' + way if way == 'LE Secure Connections' else ', ' + way if way else ''
        if self.outcome == 'failed':
            return ['A pairing%s failed%s: %s.' % (way, ' (inferred)' if self.evidence == 'inferred' else '', self.why)]
        return ['A pairing%s began. Its result is not in the recording.' % way] + ['If it was completed: ' + text for text in safety]

    def encryption(self, new_key):
        """The lines about the encryption"""
        if self.outcome == 'completed':
            out = ['Encryption started%s.' % (' (inferred: %s)' % self.why if self.evidence == 'inferred' else '')]
            if not new_key and self.old_key is not None:
                out.append('The key is from an earlier pairing, ' + (
                    'the old way. It is as safe as that moment was.' if self.old_key else 'with LE Secure Connections.'))
            return out
        if self.outcome == 'unknown':
            return ['Encryption was asked for. Whether it started is not in the recording.']
        return ['Encryption %s: %s.' % ('was refused' if self.outcome == 'refused' else 'failed', self.why)]


class Talk:
    """One connection"""
    def __init__(self, start, client='', host='', how=None):
        self.start, self.end, self.client, self.host, self.how = start, start, client, host, how
        self.packets = self.clear = self.plain = 0 # plain: everything that was surely not encrypted
        self.pairings, self.starts = [], []
        self.versions = []
        self.closed = ''

    @property
    def encrypted(self):
        return bool(self.starts) and self.starts[-1].outcome == 'completed'

    def add(self, when, pdu):
        self.end = when
        self.packets += 1
        if len(pdu) < 3:
            return
        kind, body = pdu[0] & 3, pdu[2:]
        open_start = self.starts[-1] if self.starts and self.starts[-1].outcome == 'unknown' and self.starts[-1].replied else None
        if kind == 3:
            if CONTROL.get(body[0]) == len(body): # with encryption it would be 4 bytes longer
                self.control(body)
                return
        elif kind != 2 or self.encrypted: # the rest of a message does not show if it is encrypted
            return
        elif len(body) > 4 and struct.unpack_from('<H', body, 2)[0] in (4, 5, 6):
            channel = struct.unpack_from('<H', body, 2)[0]
            self.plain += 1
            if channel == 6:
                self.pairing(body[4:])
            elif channel == 4 and body[4] in VALUES:
                self.clear += 1
            return
        if open_start:
            self.started(open_start, 'inferred', 'its start was not received, but what follows cannot be read')

    def started(self, attempt, evidence, why=''):
        attempt.ends('completed', evidence, why)
        if self.pairings and not attempt.old_key: # a key without a number is the one that was just made
            self.pairings[-1].ends('completed', evidence)

    def broken(self, outcome, why):
        """The encryption that was asked for did not come"""
        attempt = self.starts[-1]
        attempt.ends(outcome, 'observed', why)
        if self.pairings and not attempt.old_key:
            self.pairings[-1].ends('failed', 'inferred', 'the encryption with its key did not start')

    def control(self, body):
        code, now = body[0], self.starts[-1] if self.starts else None
        pending = now and now.outcome in ('unknown', 'completed')
        if code == 0x03:
            self.starts.append(Attempt(old_key=any(body[1:11])))
        elif code == 0x04:
            if not now or now.outcome != 'unknown':
                now = Attempt() # the question before it was not received
                self.starts.append(now)
            now.replied = True
        elif code == 0x05:
            if not now or now.outcome != 'unknown':
                now = Attempt()
                self.starts.append(now)
            self.started(now, 'observed')
        elif pending and (code == 0x0D or code == 0x11 and body[1] == 0x03):
            reason = body[-1]
            self.broken('failed' if now.outcome == 'completed' else 'refused', REFUSALS.get(reason, 'reason 0x%02x' % reason))
        elif code == 0x0C:
            version, maker = struct.unpack_from('<BH', body, 1)
            text = 'Bluetooth %s, chip from %s' % (VERSIONS.get(version, 'version %d' % version),
                                                   ble.MAKERS.get(maker, 'maker 0x%04x' % maker))
            if text not in self.versions:
                self.versions.append(text)
        elif code == 0x02:
            self.closed = ENDS.get(body[1], 'reason 0x%02x' % body[1])
            if pending: # an end that can be read was sent without encryption
                self.broken('failed', 'the connection ended without it, ' + self.closed)
        self.plain += 1

    def pairing(self, body):
        last = self.pairings[-1] if self.pairings else None
        if body[0] in (1, 2) and len(body) >= 7:
            found = body[1], body[2], body[3], body[4]
            if body[0] == 1:
                self.pairings.append(Attempt(request=found))
            elif last and last.outcome == 'unknown' and not last.answer:
                last.answer = found
            else: # the question before it was not received
                self.pairings.append(Attempt(answer=found))
        elif body[0] == 5 and len(body) > 1:
            if not last or last.outcome == 'completed':
                last = Attempt()
                self.pairings.append(last)
            last.ends('failed', 'observed', FAILURES.get(body[1], 'reason 0x%02x' % body[1]))

    def verdict(self):
        out = []
        for name, attempts in (('Pairing', self.pairings), ('Encryption', self.starts)):
            for i, attempt in enumerate(attempts, 1):
                if len(attempts) > 1:
                    out.append('%s, attempt %d of %d:' % (name, i, len(attempts)))
                out += attempt.paired() if attempts is self.pairings else attempt.encryption(
                    any(p.outcome == 'completed' for p in self.pairings))
        if not any(a.outcome == 'completed' for a in self.starts):
            if self.plain or self.how:
                out.append('NOT ENCRYPTED as far as this recording goes.')
            else:
                out.append('It is not known if it was encrypted: the start is missing and nothing could be read.')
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
