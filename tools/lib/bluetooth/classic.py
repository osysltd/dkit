"""Classic Bluetooth: the list of services of a device (SDP) and how they are reached. This needs no pairing."""
import socket
import struct
import time

from lib.bluetooth import gatt
from lib.bluetooth.att import PATIENCE, AnswerLost, ConnectionLost, Link, Refused
from lib.bluetooth.ble import SERVICES, clean, short, title


def element(data, at=0, depth=0):
    """One value of an SDP answer and where the next one starts. ('uuid', text), numbers, bytes, lists"""
    if at >= len(data) or depth > 8:
        raise ValueError
    kind, size = data[at] >> 3, data[at] & 7
    at += 1
    if size < 5:
        length = 0 if kind == 0 else 1 << size
    else:
        width = 1 << (size - 5)
        length = int.from_bytes(data[at:at + width], 'big')
        at += width
    end = at + length
    if end > len(data):
        raise ValueError
    raw = data[at:end]
    if kind in (6, 7):
        items = []
        while at < end:
            item, at = element(data[:end], at, depth + 1)
            items.append(item)
        return items, end
    if kind == 3:
        text = raw.hex()
        if length == 4:
            text = '%s-0000-1000-8000-00805f9b34fb' % text
        elif length == 16:
            text = '-'.join((text[:8], text[8:12], text[12:16], text[16:20], text[20:]))
        return ('uuid', text), end
    if kind in (1, 5):
        return int.from_bytes(raw, 'big'), end
    if kind == 2:
        return int.from_bytes(raw, 'big', signed=True), end
    return raw, end


class Classic(Link):
    """Asks a classic device for its services, this needs no pairing."""
    def __init__(self, address, adapter=None):
        super().__init__(address, 1, adapter=adapter)

    def ask(self, group):
        """The records with this number in them, each as {attribute: value}"""
        answer, more, number = b'', b'\0', 0
        pattern = b'\x35\x03\x19' + struct.pack('>H', group)
        while len(answer) < 1 << 17 and number < 2000:
            number += 1
            question = pattern + b'\xff\xff' + b'\x35\x05\x0a\x00\x00\xff\xff' + more
            self.send(struct.pack('>BHH', 6, number, len(question)) + question)
            end = time.monotonic() + PATIENCE
            while True:
                data = self.receive(end)
                if len(data) >= 7 and struct.unpack_from('>H', data, 1)[0] == number:
                    break
            if data[0] != 7:
                raise Refused(data[6])
            size = struct.unpack_from('>H', data, 5)[0]
            answer += data[7:7 + size]
            more = data[7 + size:]
            if not size or len(more) < 2 or not more[0]:
                break
        try:
            records = element(answer)[0]
        except ValueError:
            return []
        return [dict(zip(r[::2], r[1::2])) for r in records if isinstance(r, list) and len(r) % 2 == 0
                and all(isinstance(key, int) for key in r[::2])] if isinstance(records, list) else []

    def records(self):
        found = {}
        for group in (0x1002, 0x0100, 0x1200): # public ones, all with L2CAP, identification
            for record in self.ask(group):
                key = record.get(0)
                found.setdefault(key if isinstance(key, int) else len(found) + (1 << 32), record)
        return list(found.values())


def uuids(value):
    """The UUIDs in a list, also in lists in it"""
    if isinstance(value, tuple):
        return [value[1]]
    return [u for item in value for u in uuids(item)] if isinstance(value, list) else []


def way(value):
    """How a service is reached, from its list of protocols"""
    out = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, list) and item and isinstance(item[0], tuple):
            protocol = short(item[0][1])
            number = item[1] if len(item) > 1 and isinstance(item[1], int) else None
            if protocol == 3 and number is not None:
                out.append('RFCOMM channel %d' % number)
            elif protocol == 0x0100 and number is not None:
                out.append('L2CAP port 0x%04x' % number)
    return ', '.join(out)


def list_records(records, report):
    for record in records:
        kinds = uuids(record.get(1, []))
        report.add('\n' + (', '.join(title(u, SERVICES) for u in kinds[:3]) or 'Service without a kind'))
        for key, name in ((0x0100, 'name'), (0x0101, 'about'), (0x0102, 'provider')):
            if isinstance(record.get(key), bytes) and clean(record[key].rstrip(b'\0')):
                report.add('  %s: %s' % (name, clean(record[key].rstrip(b'\0'))))
        path = way(record.get(4))
        if path:
            report.add('  over: ' + path)
        for profile in record.get(9) if isinstance(record.get(9), list) else []:
            if isinstance(profile, list) and len(profile) > 1 and isinstance(profile[0], tuple) and isinstance(profile[1], int):
                report.add('  profile: %s, version %d.%d' % (title(profile[0][1], SERVICES), profile[1] >> 8, profile[1] & 255))
        numbers = [record.get(k) for k in (0x0201, 0x0202, 0x0203)]
        if 0x1200 in [short(u) for u in kinds] and all(isinstance(n, int) for n in numbers):
            source = record.get(0x0205)
            source = {1: 'Bluetooth', 2: 'USB'}.get(source if isinstance(source, int) else 0, 'unknown')
            report.add('  %s maker 0x%04x, product 0x%04x, version 0x%04x' % (source, *numbers))
    report.add('\nServices: %d' % len(records))


# --- reaching a service

class Endpoint:
    """Where a service says it is. valid is False if that cannot be right"""
    def __init__(self, uuid, protocol, number):
        self.uuid, self.protocol, self.number = uuid, protocol, number
        self.valid = 1 <= number <= 30 if protocol == 'rfcomm' else 0 < number < 0x10000 and number & 1 and not number & 0x100

    @property
    def label(self):
        return '%s %s %s' % (title(self.uuid, SERVICES), self.protocol, self.number if self.protocol == 'rfcomm' else '0x%04x' % self.number)


def endpoints(records):
    """One for each service. A service over RFCOMM also names L2CAP, but without a port of its own"""
    out = []
    for record in records:
        kinds = [u for u in uuids(record.get(1, [])) if short(u) not in (0x1000, 0x1001, 0x1002)]
        for uuid in kinds[:1]:
            found = {}
            for item in record.get(4) if isinstance(record.get(4), list) else []:
                if isinstance(item, list) and len(item) > 1 and isinstance(item[0], tuple) and isinstance(item[1], int):
                    found[short(item[0][1])] = item[1]
            if 3 in found:
                out.append(Endpoint(uuid, 'rfcomm', found[3]))
            elif 0x0100 in found:
                out.append(Endpoint(uuid, 'l2cap', found[0x0100]))
    return out


def channel_of(records, *numbers):
    """The RFCOMM channel of the first of these services, or None"""
    for number in numbers:
        for e in endpoints(records):
            if short(e.uuid) == number and e.protocol == 'rfcomm' and e.valid:
                return e.number
    return None


def inventory(address, adapter=None):
    """All service records. Fails with gatt.Lost, gatt.NoAnswer or gatt.Denied"""
    link = None
    try:
        link = Classic(address, adapter)
        return link.records()
    except AnswerLost as e:
        raise gatt.NoAnswer from e
    except Refused as e:
        raise gatt.Denied(None, 'sdp_error') from e
    except (OSError, ConnectionLost) as e:
        raise gatt.Lost from e
    finally:
        if link:
            link.close()


class Serial:
    """An RFCOMM connection. The kernel can authenticate the link for it, which may also ask for a pairing"""
    def __init__(self, address, channel, adapter=None, seconds=PATIENCE):
        self.seconds, self.socket = seconds, socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        self.socket.settimeout(seconds)
        try:
            if adapter:
                self.socket.bind((adapter, 0))
            self.socket.connect((address, channel))
        except TimeoutError as e:
            self.socket.close()
            raise gatt.NoAnswer from e
        except OSError as e:
            self.socket.close()
            if e.errno in (13, 111, 52): # EACCES, ECONNREFUSED, EBADE: an answer
                raise gatt.Denied(None, 'insufficient_authentication' if e.errno != 111 else 'connection_refused') from e
            raise gatt.Lost from e

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.socket.close()

    def send(self, data):
        try:
            self.socket.sendall(data)
        except OSError as e:
            raise gatt.Lost from e

    def until(self, wanted, most=4096):
        """What comes until this is in it, or gatt.NoAnswer"""
        got, end = b'', time.monotonic() + self.seconds
        while wanted not in got and len(got) < most:
            left = end - time.monotonic()
            if left <= 0:
                raise gatt.NoAnswer
            self.socket.settimeout(left)
            try:
                part = self.socket.recv(1024)
            except TimeoutError as e:
                raise gatt.NoAnswer from e
            except OSError as e:
                raise gatt.Lost from e
            if not part:
                raise gatt.Lost
            got += part
        return got
