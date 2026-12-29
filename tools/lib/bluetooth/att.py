"""Questions to a device over L2CAP without BlueZ, which would pair on its own when a value needs that.
Used for looking at a device, and for every active test that has to be without a pairing.

LowEnergy only reads, for the reports. RawClient is the client of gatt.py: it also writes."""
import socket
import struct
import time

from lib.bluetooth import gatt
from lib.bluetooth.ble import SERVICES, title, uuid_text

PATIENCE = 15 # seconds for one answer
VALUES = {
    0x2A00: 'Device Name', 0x2A01: 'Appearance', 0x2A04: 'Preferred Connection Parameters', 0x2A05: 'Service Changed',
    0x2A06: 'Alert Level', 0x2A07: 'Tx Power Level', 0x2A19: 'Battery Level', 0x2A1C: 'Temperature Measurement',
    0x2A23: 'System ID', 0x2A24: 'Model Number', 0x2A25: 'Serial Number', 0x2A26: 'Firmware Revision',
    0x2A27: 'Hardware Revision', 0x2A28: 'Software Revision', 0x2A29: 'Manufacturer Name',
    0x2A2A: 'Regulatory Certification', 0x2A2B: 'Current Time', 0x2A35: 'Blood Pressure Measurement',
    0x2A37: 'Heart Rate Measurement', 0x2A38: 'Body Sensor Location', 0x2A39: 'Heart Rate Control Point',
    0x2A4A: 'HID Information', 0x2A4B: 'Report Map', 0x2A4C: 'HID Control Point', 0x2A4D: 'Report',
    0x2A4E: 'Protocol Mode', 0x2A50: 'PnP ID', 0x2A6D: 'Pressure', 0x2A6E: 'Temperature', 0x2A6F: 'Humidity',
    0x2A9D: 'Weight Measurement', 0x2AA6: 'Central Address Resolution', 0x2AC9: 'Resolvable Private Address Only',
    0x2B29: 'Client Supported Features', 0x2B2A: 'Database Hash', 0x2B3A: 'Server Supported Features'}
REFUSED = {1: 'the device does not know it', 2: 'not readable', 5: 'only after pairing', 6: 'not supported',
           8: 'only with permission', 0x0A: 'not found', 0x0C: 'only after pairing', 0x0F: 'only after pairing'}


class Refused(Exception):
    def __init__(self, code):
        super().__init__('error 0x%02x' % code)
        self.code = code
        self.reason = REFUSED.get(code, 'error 0x%02x' % code)


class ConnectionLost(Exception):
    pass


class AnswerLost(Exception):
    """No answer in time. A late one could be taken for the next answer, so this ends the reading."""


class Link:
    """A connection that never asks for encryption, so it cannot start a pairing."""
    def __init__(self, address, port=0, channel=0, kind=0, adapter=None):
        """kind: the type of the address, 0 classic, 1 LE public, 2 LE random. adapter: the address of the adapter to
        use, without one the kernel takes any"""
        self.socket = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
        self.socket.settimeout(15)
        try:
            if channel: # the kernel needs to know that it is LE
                self.socket.bind((adapter or socket.BDADDR_ANY, 0, channel, 1))
            elif adapter:
                self.socket.bind((adapter, 0))
            self.socket.connect((address, port, channel, kind))
        except BaseException:
            self.socket.close()
            raise

    def close(self):
        self.socket.close()

    def send(self, data):
        try:
            self.socket.send(data)
        except OSError as e:
            raise ConnectionLost from e

    def receive(self, end):
        """The next packet, until this time"""
        left = end - time.monotonic()
        if left <= 0:
            raise AnswerLost
        self.socket.settimeout(left)
        try:
            data = self.socket.recv(65535)
        except TimeoutError as e: # with a number it comes from the kernel: the device is gone
            raise (ConnectionLost if e.errno else AnswerLost) from e
        except OSError as e:
            raise ConnectionLost from e
        if not data:
            raise ConnectionLost
        return data


class Item:
    """A service, a characteristic or a description, with the names the report uses"""
    def __init__(self, **values):
        self.__dict__.update(values)


class LowEnergy(Link):
    """Reads the services and values of an LE device. It only sends questions."""
    offer = mtu = 23 # bytes of a packet: the smallest, which every device can take
    patience = PATIENCE

    def __init__(self, address, random, adapter=None):
        self.news = [] # notifications: number of the value, contents
        super().__init__(address, 0, 4, 2 if random else 1, adapter)

    def ask(self, question):
        self.send(question)
        end = time.monotonic() + self.patience
        while True:
            data = self.receive(end)
            if data[0] == question[0] + 1:
                return data[1:]
            if data[0] == 1 and len(data) >= 5 and data[1] == question[0]:
                raise Refused(data[4])
            self.other(data)

    def other(self, data):
        """What the device sends without a question"""
        if data[0] in (0x1B, 0x1D) and len(data) > 2:
            self.news.append((struct.unpack_from('<H', data, 1)[0], data[3:]))
        if data[0] == 0x1D:
            self.send(b'\x1e') # received
        elif data[0] == 2:
            self.send(b'\x03' + struct.pack('<H', self.offer))
        elif not data[0] & 0x41 and data[0] != 0x1E: # the device asks for values of this phone
            handle = data[1:3] if len(data) > 2 else b'\0\0'
            self.send(b'\x01' + data[:1] + handle + (b'\x0a' if data[0] in (4, 6, 8, 16) else b'\x06'))

    def subscribe(self, _characteristic, handle, value):
        """The only thing this program ever writes: 1 notify, 2 indicate, 0 nothing any more"""
        self.ask(struct.pack('<BHH', 0x12, handle, value))

    def listen(self, end):
        """The notifications until this time, each as soon as it is there"""
        while True:
            while self.news:
                yield self.news.pop(0)
            try:
                self.other(self.receive(end))
            except AnswerLost:
                return

    def entries(self, code, first, last, kind):
        """All answers to a question about a range of handles: (first bytes, rest) of each entry"""
        while first <= last:
            try:
                data = self.ask(struct.pack('<BHH', code, first, last) + kind)
            except Refused as e:
                if e.code == 0x0A:
                    return # there are no more
                raise
            if code == 4: # format instead of a length
                size = {1: 4, 2: 18}.get(data[0] if data else 0, 0)
            else:
                size = data[0] if data else 0
            data = data[1:]
            if size < 4 or len(data) < size:
                return
            top = 0
            for i in range(0, len(data) - size + 1, size):
                entry = data[i:i + size]
                handle = struct.unpack_from('<H', entry, 2 if code == 16 else 0)[0]
                top = max(top, handle)
                yield entry
            if top < first:
                return # it goes round in circles
            first = top + 1

    def services(self):
        for entry in list(self.entries(16, 1, 0xFFFF, b'\x00\x28')):
            first, last = struct.unpack_from('<HH', entry)
            uuid = uuid_text(entry[4:]) if len(entry) in (6, 20) else '?'
            yield Item(name=title(uuid, SERVICES), characteristics=lambda a=first, b=last: self.values(a, b))

    def values(self, first, last):
        found = [e for e in self.entries(8, first, last, b'\x03\x28') if len(e) in (7, 21)]
        for i, entry in enumerate(found):
            _, rights, handle = struct.unpack_from('<HBH', entry)
            uuid = uuid_text(entry[5:])
            end = struct.unpack_from('<H', found[i + 1])[0] - 1 if i + 1 < len(found) else last
            yield Item(uuid=uuid, name=title(uuid, VALUES), properties=rights, value_handle=handle,
                       descriptors=lambda a=handle + 1, b=end: self.descriptions(a, b))

    def descriptions(self, first, last):
        try:
            for entry in list(self.entries(4, first, last, b'')):
                yield Item(type_uuid=uuid_text(entry[2:]), handle=struct.unpack_from('<H', entry)[0])
        except Refused:
            return

    def read(self, handle, long=False):
        value = self.ask(struct.pack('<BH', 10, handle))
        while long and len(value) and len(value) % 22 == 0 and len(value) < 512:
            try:
                more = self.ask(struct.pack('<BHH', 12, handle, len(value)))
            except Refused:
                break # it was complete
            if not more:
                break
            value += more
        return value

    def encrypted(self):
        """The device can switch encryption on if it was paired with this phone before."""
        try:
            return self.socket.getsockopt(274, 4, 2)[0] > 1 # SOL_BLUETOOTH, BT_SECURITY
        except OSError:
            return False


class RawClient(LowEnergy):
    """Every operation on a value, each sent exactly once. A pairing is never asked for."""
    offer = 517
    supports = {'read', 'read_long', 'write', 'write_long', 'write_command', 'subscribe'}
    name = 'att'

    def __init__(self, address, random, adapter=None, patience=PATIENCE):
        self.to, self.patience = (address, random, adapter), patience
        self.generation, self.changed, self.broken = 0, None, True
        self.open()

    def open(self):
        self.mtu, self.changed = 23, None
        try:
            super().__init__(*self.to)
            self.broken = False
            self.exchange()
        except (OSError, ConnectionLost, AnswerLost) as e:
            self.close()
            raise gatt.Lost from e

    def exchange(self):
        try:
            answer = self.ask(b'\x02' + struct.pack('<H', self.offer))
        except Refused:
            return # it stays with 23
        if len(answer) >= 2:
            self.mtu = max(23, min(self.offer, struct.unpack_from('<H', answer)[0]))

    def close(self):
        self.broken = True
        if getattr(self, 'socket', None):
            super().close()

    def reconnect(self):
        """Handles of the former connection do not count any more"""
        self.close()
        self.generation += 1
        self.open()

    def question(self, data):
        """One question. Without an answer the connection cannot be used any more, a late one would be mistaken"""
        if self.broken:
            raise gatt.Lost
        try:
            return self.ask(data)
        except Refused as e:
            raise gatt.Denied(e.code) from e
        except AnswerLost as e:
            self.close()
            raise gatt.NoAnswer from e
        except ConnectionLost as e:
            self.close()
            raise gatt.Lost from e

    def other(self, data):
        super().other(data)
        if data[0] in (0x1B, 0x1D) and len(data) > 2 and struct.unpack_from('<H', data, 1)[0] == self.changed:
            self.generation += 1 # Service Changed: the handles have to be asked for again

    def attributes(self):
        found, seen = [], set()
        try:
            for service in list(self.entries(16, 1, 0xFFFF, b'\x00\x28')):
                first, last = struct.unpack_from('<HH', service)
                if len(service) not in (6, 20) or last < first:
                    continue
                found.append((uuid_text(service[4:]), self.inside(first, last, seen)))
        except Refused as e:
            raise gatt.Denied(e.code) from e
        except (AnswerLost, ConnectionLost) as e:
            self.close()
            raise gatt.Lost from e
        out = gatt.numbered(found)
        self.changed = next((a.handle for a in out if a.uuid == gatt.SERVICE_CHANGED), None)
        return out

    def inside(self, first, last, seen):
        """The characteristics of a service: (uuid, handle, properties, [(uuid, handle)], None)"""
        entries = [e for e in self.entries(8, first, last, b'\x03\x28') if len(e) in (7, 21)]
        out = []
        for i, entry in enumerate(entries):
            _, rights, handle = struct.unpack_from('<HBH', entry)
            end = struct.unpack_from('<H', entries[i + 1])[0] - 1 if i + 1 < len(entries) else last
            if handle in seen:
                continue # a damaged answer
            seen.add(handle)
            more = [(gatt.full(d.type_uuid), d.handle) for d in self.descriptions(handle + 1, end)] if handle < end else []
            out.append((uuid_text(entry[5:]), handle, rights, more, None))
        return out

    def read(self, attribute, offset=0, long=False): # pylint: disable=arguments-renamed
        value = b'' if offset else self.question(struct.pack('<BH', 10, attribute.handle))
        if offset:
            return self.question(struct.pack('<BHH', 12, attribute.handle, offset))
        while long and value and len(value) % (self.mtu - 1) == 0 and len(value) < gatt.MOST:
            try:
                more = self.question(struct.pack('<BHH', 12, attribute.handle, len(value)))
            except gatt.Denied as e:
                if e.number in (0x07, 0x0B):
                    break # it was complete
                raise
            if not more:
                break
            value += more
        return value

    def write(self, attribute, value):
        self.question(struct.pack('<BH', 0x12, attribute.handle) + value)

    def command(self, attribute, value):
        """There is no answer to it: the kernel has taken it, more is not known"""
        self.raw(struct.pack('<BH', 0x52, attribute.handle) + value)

    def raw(self, data):
        """Sends any packet. What the kernel does not take is a local error and never reached the device"""
        if self.broken:
            raise gatt.Lost
        try:
            self.socket.send(data)
        except OSError as e:
            if e.errno in (90, 22): # EMSGSIZE, EINVAL
                raise gatt.NotPossible('refused_by_kernel') from e
            self.close()
            raise gatt.Lost from e

    def write_long(self, attribute, value):
        """In parts, and only applied if the device has repeated each of them correctly"""
        size = self.mtu - 5
        for at in range(0, max(1, len(value)), size):
            part = struct.pack('<HH', attribute.handle, at) + value[at:at + size]
            if self.question(b'\x16' + part) != part:
                self.question(b'\x18\0') # it forgets them
                raise gatt.NotPossible('parts_came_back_wrong')
        self.question(b'\x18\1')

    def subscribe(self, attribute, seconds): # pylint: disable=arguments-differ
        """What comes in this time. The setting of the device is afterwards what it was before"""
        setting = next((h for u, h in attribute.descriptors if u == gatt.full('2902')), None)
        if setting is None:
            raise gatt.NotPossible('no_subscription_setting')
        before = (self.question(struct.pack('<BH', 10, setting)) + b'\0\0')[:2]
        self.news = []
        self.question(struct.pack('<BH', 0x12, setting) + (b'\1\0' if attribute.properties & 16 else b'\2\0'))
        out = []
        try:
            for handle, value in self.listen(time.monotonic() + seconds):
                if handle == attribute.handle and len(out) < 1000:
                    out.append(('notify' if attribute.properties & 16 else 'indicate', value))
        except ConnectionLost as e:
            self.close()
            raise gatt.Lost from e
        finally:
            if not self.broken:
                self.question(struct.pack('<BH', 0x12, setting) + before)
        return out

    def security(self):
        try:
            return 'encrypted' if self.socket.getsockopt(274, 4, 2)[0] > 1 else 'none'
        except OSError:
            return 'unknown'
