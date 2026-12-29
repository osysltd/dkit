"""One harmless and meaningful action for each profile of classic Bluetooth, with this phone as the client.

A connection alone proves little, so each action goes on until the service has done something: an echo,
a number of entries, an answer of the protocol. No call is made, no message sent, and nothing of the
contents is kept. kind(Profile) gives (what this phone is, what counts as used)."""
import contextlib
import glob
import math
import os
import re
import select
import struct
import subprocess
import time

from lib.bluetooth import classic, gatt, obex
from lib.bluetooth.bluez_backend import BLUEZ, DEVICE, PROPERTIES, Bus, BusError
from lib.bluetooth.capabilities import network_support
from lib.bluetooth.gatt import Outcome

ABOUT = {
    'spp': ('client', 'the fixture sends a marker back'), 'opp': ('client', 'the fixture takes a small text file'),
    'pbap': ('client', 'the phone tells how many contacts it has'), 'map': ('client', 'the phone lists its newest messages'),
    'hid': ('host', 'one key or button event arrives'), 'hfp': ('hands-free or gateway', 'both sides exchange their features'),
    'a2dp': ('source', 'a test tone is taken'), 'pan': ('client', 'a network interface appears')}
UUIDS = {'spp': (0x1101,), 'opp': (0x1105,), 'pbap': (0x112F,), 'map': (0x1132,), 'hid': (0x1124,), 'hfp': (0x111F, 0x111E), 'a2dp': (0x110B,), 'pan': (0x1116, 0x1117)}


class Client:
    """Uses the services of one device. session: the D-Bus of the user, for obexd"""
    def __init__(self, bus, adapter, address, folder, seconds=15, session=None, say=print, journal=None):
        self.bus, self.adapter, self.address, self.folder, self.seconds, self._session, self.say, self.journal = bus, adapter, address, folder, seconds, session, say, journal
        self.path = adapter.path + '/dev_' + address.replace(':', '_')

    @property
    def session(self):
        self._session = self._session or Bus(session=True)
        return self.journal.files(self._session) if self.journal else self._session

    def use(self, profile, records, marker):
        """An Outcome. verified is True only if the device has shown the effect itself"""
        start = time.monotonic()
        out = Outcome('acknowledged')
        try:
            found = [e for e in classic.endpoints(records) if classic.short(e.uuid) in UUIDS[profile]]
            if not found and profile not in ('hid', 'pan'): # these have records in other forms
                raise gatt.NotPossible('not_announced')
            value, out.verified = getattr(self, profile)(records, marker)
            out.value = value
        except gatt.Denied as e:
            out = Outcome('refused', error=e.name, access=e.access or e.name == 'connection_refused')
        except gatt.NoAnswer:
            out = Outcome('timeout', error='no_answer')
        except gatt.Lost:
            out = Outcome('lost', error='connection_lost')
        except gatt.NotPossible as e:
            out = Outcome('local_error', error=e.reason)
        except obex.Failed as e:
            out = Outcome('timeout' if e.reason == 'timeout' else 'lost', error='transfer_' + e.reason.removeprefix('transfer_'))
        out.seconds = round(time.monotonic() - start, 3)
        return out

    # --- each gives (a number, or nothing, and whether the effect was seen)

    def spp(self, records, marker):
        channel = classic.channel_of(records, *UUIDS['spp'])
        if not channel:
            raise gatt.NotPossible('no_valid_channel')
        with classic.Serial(self.address, channel, self.adapter.address, self.seconds) as s:
            s.send(marker.encode() + b'\n')
            s.until(marker.encode())
        return None, True

    def opp(self, _records, marker):
        file = os.path.join(self.folder, 'dkit-test.txt')
        with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), 'wb') as f:
            f.write(marker.encode() + b'\n')
        try:
            with obex.Connection(self.session, self.address, 'opp', self.adapter.address) as c:
                return obex.send(c, file, self.seconds * 4), None # it has taken it. If it has kept it only its screen shows
        finally:
            obex.remove(file)

    def pbap(self, _records, marker):
        with obex.Connection(self.session, self.address, 'pbap', self.adapter.address) as c:
            number = obex.book_size(c, 'pb')
            return number, True if number and obex.book_has(c, 'pb', marker) else None

    def map(self, _records, marker):
        with obex.Connection(self.session, self.address, 'map', self.adapter.address) as c:
            found = obex.inbox(c, 20)
            return len(found), True if any(marker in str(m.get('Subject', '')) for m in found.values()) else None

    def connect(self, uuid):
        call = self.bus.start(BLUEZ, self.path, DEVICE, 'ConnectProfile', '(s)', gatt.full('%04x' % uuid), seconds=self.seconds + 5)
        self.bus.wait(self.seconds + 5, lambda: call.done)
        try:
            if not call.done:
                raise gatt.NoAnswer
            call.result()
        except BusError as e:
            if e.name in ('NotAvailable', 'NotSupported', 'DoesNotExist', 'UnknownObject'):
                raise gatt.NotPossible('profile_' + e.kind) from e
            if e.name in ('NotAuthorized', 'NotPermitted', 'AuthenticationFailed', 'AuthenticationRejected'):
                raise gatt.Denied(None, 'insufficient_authorization') from e
            if e.name not in ('AlreadyConnected', 'InProgress'):
                raise gatt.Lost from e

    def leave(self, uuid):
        with contextlib.suppress(BusError):
            self.bus.call(BLUEZ, self.path, DEVICE, 'DisconnectProfile', '(s)', gatt.full('%04x' % uuid))

    def hid(self, _records, _marker):
        """Counts one event. Which key it was is not looked at"""
        self.connect(0x1124)
        try:
            files, end = [], time.monotonic() + self.seconds
            while not files and time.monotonic() < end:
                files = events_of(self.address)
                self.bus.wait(0.2)
            if not files:
                raise gatt.NotPossible('no_input_device')
            self.say('  Press one key on the device.')
            return 1, True if one_event(files, self.seconds) else None
        finally:
            self.leave(0x1124)

    def hfp(self, records, _marker):
        """The first step of both sides, over a connection of its own. Nothing is dialled"""
        gateway = classic.channel_of(records, 0x111F)
        channel = gateway or classic.channel_of(records, 0x111E)
        if not channel:
            raise gatt.NotPossible('no_valid_channel')
        with classic.Serial(self.address, channel, self.adapter.address, self.seconds) as s:
            if gateway:
                s.send(b'AT+BRSF=0\r')
                answer = s.until(b'OK')
                return None, True if re.search(rb'\+BRSF: ?\d+', answer) else None
            answer = s.until(b'\r')
            s.send(b'\r\n+BRSF: 0\r\n\r\nOK\r\n')
            return None, True if re.search(rb'AT\+BRSF=\d+', answer) else None

    def a2dp(self, _records, _marker):
        self.connect(0x110B)
        try:
            sink = None
            end = time.monotonic() + self.seconds
            while not sink and time.monotonic() < end:
                sink = sink_of(self.address)
                self.bus.wait(0.2)
            if not sink:
                raise gatt.NotPossible('no_audio_output')
            states = []
            stop = self.bus.listen(BLUEZ, PROPERTIES, 'PropertiesChanged',
                                   lambda path, v: states.append(v[1].get('State')) if path.startswith(self.path) and v[0] == 'org.bluez.MediaTransport1' else None)
            try:
                play(sink, tone())
                self.bus.wait(0.5)
            finally:
                stop()
            if 'active' not in states:
                raise gatt.NotPossible('no_audio_stream')
            return None, None # the stream was taken. If it was heard only the fixture or the operator can say
        finally:
            self.leave(0x110B)

    def pan(self, _records, _marker):
        raise gatt.NotPossible(network_support() or 'not_qualified')


def events_of(address, root='/sys/class/input'):
    out = []
    for path in sorted(glob.glob(root + '/event*')):
        try:
            with open(path + '/device/uniq', encoding='ascii', errors='replace') as f:
                if f.read().strip().upper() == address:
                    out.append('/dev/input/' + os.path.basename(path))
        except OSError:
            continue
    return out


def one_event(files, seconds):
    handles = []
    try:
        for file in files:
            handles.append(os.open(file, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC))
        end, size = time.monotonic() + seconds, struct.calcsize('llHHi')
        while (left := end - time.monotonic()) > 0:
            for handle in select.select(handles, [], [], left)[0]:
                data = os.read(handle, size * 64)
                if any(struct.unpack_from('llHHi', data, i)[2] in (1, 2) for i in range(0, len(data) - size + 1, size)): # key, movement
                    return True
        return False
    except OSError as e:
        raise gatt.NotPossible('input_not_readable') from e
    finally:
        for handle in handles:
            os.close(handle)


def sink_of(address):
    """The output of PulseAudio that belongs to this device. The normal output of the phone is not touched"""
    try:
        out = subprocess.run(['pactl', 'list', 'short', 'sinks'], capture_output=True, text=True, timeout=10, check=False).stdout
    except (OSError, subprocess.SubprocessError) as e:
        raise gatt.NotPossible('no_pulseaudio') from e
    return next((parts[1] for parts in (line.split('\t') for line in out.splitlines()) if len(parts) > 1 and address.replace(':', '_') in parts[1].upper()), None)


def tone(seconds=1, rate=44100):
    """A quiet sine of 880 Hz, stereo, that swells and fades"""
    n = rate * seconds
    return b''.join(struct.pack('<hh', *[int(3000 * math.sin(math.pi * i / n) * math.sin(2 * math.pi * 880 * i / rate))] * 2) for i in range(n))


def play(sink, data):
    try:
        subprocess.run(['pacat', '--playback', '--device=' + sink, '--format=s16le', '--rate=44100', '--channels=2'], input=data, timeout=20,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    except (OSError, subprocess.SubprocessError) as e:
        raise gatt.NotPossible('tone_not_played') from e
