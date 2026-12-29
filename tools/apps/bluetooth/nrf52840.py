#!/usr/bin/env python3
"""Table of the Bluetooth LE devices that announce themselves, for the tool nrf52840.

Runs with the Python of WHAD: /opt/whad/bin/python nrf52840.py uart0 [folder]. The table
only listens. After it a device can be chosen: the dongle connects to it, shows its services
and reads every value it gives away, also into a file in the folder (~/dkit-data), or it is
searched by its signal. It never pairs, and it writes to a device only if you ask for
notifications: that is a subscription, which is taken back at the end. The table also shows
which client connected to which host, caught from the CONNECT_IND packets on the advertising
channels it already listens on; --links shows the same grouped by host, --trackers only tags
made to be found. What does not depend on the dongle is in lib/bluetooth/ble.py.
"""
import json
import os
import pathlib
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])) # the folder above apps and lib
from lib.bluetooth import ble # pylint: disable=wrong-import-position
from lib.bluetooth import ble_record # pylint: disable=wrong-import-position
from lib.bluetooth.ble import clean # pylint: disable=wrong-import-position
from lib.bluetooth.ble_record import address # pylint: disable=wrong-import-position
from lib.session import Session # pylint: disable=wrong-import-position

ADV_IND, DIRECT, NONCONN, SCAN_RSP, SCAN_IND, CONNECT = 0, 1, 2, 4, 6, 5


def parse(pdu):
    """Address, random address or not, takes connections, what it announces as in ble.advertised().
    None: not from a device that announces itself."""
    if len(pdu) < 8 or pdu[1] < 6 or len(pdu) < 2 + pdu[1]:
        return None
    kind = pdu[0] & 15
    if kind not in (ADV_IND, DIRECT, NONCONN, SCAN_RSP, SCAN_IND):
        return None
    data = b'' if kind == DIRECT else pdu[8:2 + pdu[1]]
    return address(pdu[2:8]), bool(pdu[0] & 64), kind in (ADV_IND, DIRECT), ble.advertised(data)


def connect_parse(pdu):
    """A CONNECT_IND packet: (client address, client random, host address, host random).
    The client connects (central), the host is the advertiser (peripheral)."""
    if len(pdu) < 2 + 6 + 6 + 4 or (pdu[0] & 15) != CONNECT:
        return None
    return address(pdu[2:8]), bool(pdu[0] & 0x40), address(pdu[8:14]), bool(pdu[0] & 0x80)


class HostTable:
    """Who connects to whom, grouped by host (the advertiser). Fed every packet: it keeps the
    names it sees in the advertisements and the pairs it sees in the CONNECT_IND packets."""
    def __init__(self):
        self.hosts = {}  # host -> dict(seen, random, clients={client: dict(count, seen, random)})
        self.names = {}  # address -> a name or a hint to show
        self.packets = 0
        self.start = time.monotonic()
        self.lock = threading.Lock()

    def add(self, pdu, rssi, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            self.packets += 1
            pair = connect_parse(pdu)
            if not pair:
                found = parse(pdu)
                if found:
                    info = found[3]
                    name, hint = info.get('name') or info.get('short'), ble.recognize(info)
                    if name or hint and self.names.get(found[0], '(').startswith('('):
                        self.names[found[0]] = name or '(%s)' % hint
                return
            client, client_random, host, host_random = pair
            h = self.hosts.setdefault(host, {'seen': now, 'random': host_random, 'clients': {}})
            h['seen'] = now
            c = h['clients'].setdefault(client, {'count': 0, 'seen': now, 'random': client_random})
            c['count'] += 1
            c['seen'] = now
            c['how'] = ble_record.connection(pdu) or c.get('how')

    def lines(self, columns, rows=None, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            hosts = [(k, dict(v, clients=dict(v['clients']))) for k, v in self.hosts.items()]
            names, packets = dict(self.names), self.packets
        seconds = int(now - self.start)
        total = sum(len(h['clients']) for _, h in hosts)
        out = ['%d hosts, %d links, %d packets, %d:%02d' % (len(hosts), total, packets, seconds // 60, seconds % 60)]
        out.append('each host, then the clients that connected to it:')

        def line(addr, random, extra=''):
            return (extra + '%s %-6s %s' % (addr, 'random' if random else 'public', names.get(addr, ''))).rstrip()

        room = max(3, (rows or 999) - 1)
        for host, h in sorted(hosts, key=lambda x: -x[1]['seen']):
            if len(out) >= room:
                out.append('... and more'); break
            out.append(line(host, h['random']))
            for client, c in sorted(h['clients'].items(), key=lambda x: -x[1]['seen']):
                if len(out) >= room:
                    break
                out.append(line(client, c['random'], '  <- ') + '  x%d %ds' % (c['count'], int(now - c['seen'])))
                if c.get('how') and not rows: # too much for the running table
                    out.append('       ' + ble_record.settings(c['how']))
        if not hosts:
            out.append('(none yet: seen only when two devices connect)')
        return [l[:columns] if l.isascii() else l for l in out]


class Packets:
    """Lets a table of ble.py take the packets of the dongle"""
    def add(self, pdu, rssi, now=None):
        found = parse(pdu)
        if found:
            host, random, opens, info = found
            self.update((host, random), rssi, opens=opens, info=info, now=now)


def client_lines(clients):
    """Under a host, the clients that connected to it, the newest first."""
    out = []
    for client, c in sorted(clients.items(), key=lambda x: -x[1]['seen']):
        out.append('      <- %s %-6s x%d' % (client, 'random' if c['random'] else 'public', c['count']))
    return out


class Table(Packets, ble.Table):
    """The advertiser table and, in the same table, who connected to whom: the CONNECT_IND
    packets fly on the advertising channels the scan already listens on, so they cost no extra
    radio. The client (the central, often a phone) usually never advertises, so it shows up
    only here, by its address, under the host it joined. Below the caught connections it adds a
    weak guess: advertisers whose signal moved the same way at the same distance may be
    travelling together. That is only a hint, not a connection, because RSSI is noisy."""
    WINDOW = 8   # seconds of signal kept for the proximity guess
    MOVE = 6     # dB a device must move over the window to count as moving
    BAND = 6     # dB two devices may differ by and still be taken for the same distance

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.links = {}     # host address -> {client address: {'count', 'seen', 'random'}}
        self.history = {}   # key -> [(time, rssi)], the recent signal for the proximity guess

    def add(self, pdu, rssi, now=None):
        pair = connect_parse(pdu)
        if not pair:
            return super().add(pdu, rssi, now)
        now = time.monotonic() if now is None else now
        client, client_random, host, _host_random = pair
        with self.lock:
            self.packets += 1
            c = self.links.setdefault(host, {}).setdefault(client, {'count': 0, 'seen': now, 'random': client_random})
            c['count'] += 1
            c['seen'] = now

    def update(self, key, rssi, *args, now=None, **kw):
        now = time.monotonic() if now is None else now
        super().update(key, rssi, *args, now=now, **kw)
        if rssi is not None:
            with self.lock:
                h = self.history.setdefault(key, [])
                h.append((now, rssi))
                del h[:-40]

    def proximity(self, now):
        """Groups of advertisers whose signal moved the same way, at about the same distance,
        over the last few seconds. A guess that they are near each other, not a connection."""
        with self.lock:
            for gone_key in [k for k in self.history if k not in self.devices]:
                del self.history[gone_key]
            moved = []
            for key, d in self.devices.items():
                h = [r for t, r in self.history.get(key, []) if now - t <= self.WINDOW]
                if len(h) >= 3 and now - d['seen'] <= self.gone and abs(h[-1] - h[0]) >= self.MOVE:
                    moved.append((key, sum(h) / len(h), h[-1] - h[0]))
        parent = {key: key for key, _, _ in moved}

        def root(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i, (ki, mi, di) in enumerate(moved):
            for kj, mj, dj in moved[i + 1:]:
                if abs(mi - mj) <= self.BAND and (di > 0) == (dj > 0) and abs(di - dj) <= self.MOVE:
                    parent[root(ki)] = root(kj)
        groups = {}
        for key, _, _ in moved:
            groups.setdefault(root(key), []).append(key)
        return [g for g in groups.values() if len(g) >= 2]

    def group_text(self, group):
        with self.lock:
            devs = {k: dict(self.devices[k]) for k in group if k in self.devices}
        return ', '.join('%s %s' % (ble.label(devs[k]), k[0]) for k in group if k in devs)

    def lines(self, columns, rows=None, now=None):
        now = time.monotonic() if now is None else now
        out = super().lines(columns, rows, now)
        with self.lock:
            links = {h: dict(cs) for h, cs in self.links.items()}
        shown, result = set(), []
        for line in out: # a client, indented, under the host row it joined
            result.append(line)
            host = next((h for h in links if h in line), None)
            if host:
                shown.add(host)
                result += client_lines(links[host])
        rest = {h: c for h, c in links.items() if h not in shown}
        if rest: # a host caught only in a CONNECT_IND, never in an advertisement
            result.append('connected to, but not caught advertising:')
            for host, clients in rest.items():
                result.append('  ' + host)
                result += client_lines(clients)
        if links:
            total = sum(len(cs) for cs in links.values())
            result.append('%d connection%s caught (who connected to whom)' % (total, '' if total == 1 else 's'))
        groups = self.proximity(now)
        if groups:
            result.append('maybe together (signal moved the same way, a guess, not a connection):')
            for group in groups[:4]:
                result.append(('  ' + self.group_text(group))[:columns])
        return result


class Trackers(Packets, ble.Trackers):
    pass


class Finder(Packets, ble.Finder):
    pass


def watch(interface, table):
    """Shows the table until Ctrl+C. Returns the state and whether the dongle was lost."""
    state = {}
    worker = threading.Thread(target=listen, args=(interface, table, state), daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(1)
            if sys.stdout.isatty() and state.get('ready'):
                ble.draw(table)
    except KeyboardInterrupt:
        pass
    return state, not worker.is_alive()


def leave(state, lost):
    if lost:
        print('\nThe dongle does not answer any more. ' + clean(state.get('error', '').encode()))
    finish(state, 1 if lost else 0)


def links(interface, folder):
    """Shows the hosts and their clients, caught from CONNECT_IND, until Ctrl+C."""
    table = HostTable()
    state, lost = watch(interface, table)
    if state.get('ready'):
        if sys.stdout.isatty():
            sys.stdout.write('\x1b[H\x1b[J\x1b[?25h')
        report = ble.Report(folder, 'Bluetooth LE connections', 'ble-links')
        for text, full in zip(table.lines(shutil.get_terminal_size().columns), table.lines(1000)):
            report.add(text, full)
        if table.hosts:
            report.save()
    leave(state, lost)


def links_json(interface, seconds):
    """Listens for CONNECT_IND for a few seconds and prints the host<-client links as JSON, so
    another tool (bt-grab) can mark the devices that something connects to. It only listens."""
    table = Table()
    state = {}
    worker = threading.Thread(target=listen, args=(interface, table, state), daemon=True)
    worker.start()
    end = time.monotonic() + seconds
    while worker.is_alive() and time.monotonic() < end:
        worker.join(0.5)
    now = time.monotonic()
    with table.lock:
        links = {host: [{'client': c, 'random': v['random'], 'count': v['count']}
                        for c, v in clients.items()] for host, clients in table.links.items()}
    near = [[key[0] for key in group] for group in table.proximity(now)]
    json.dump({'links': links, 'near': near, 'error': state.get('error')}, sys.stdout)
    sys.stdout.flush()
    finish(state, 0)


def trackers(interface, folder):
    """Shows only tags made to be found, until Ctrl+C."""
    table = Trackers(ble.seen_trackers(folder))
    s = Session('bluetooth', 'nrf52840', folder)
    state, lost = watch(interface, table)
    if state.get('ready'):
        ble.result(table, sys.stdout.isatty(), 'Trackers of this run:')
        ble.note_scan(s, table, ble.keep(table, 'nrf52840-tags', folder, False))
    s.end('failed' if lost else 'completed')
    leave(state, lost)


def find(interface, host, random, name):
    """Shows the signal of one device in big, until Ctrl+C."""
    table = Finder((host, random), name)
    state, lost = watch(interface, table)
    if state.get('ready'):
        ble.result(table, sys.stdout.isatty(), 'Search ended:')
    leave(state, lost)


def listen(interface, table, state):
    try:
        from scapy.layers.bluetooth4LE import BTLE_ADV
        from whad.ble import Scanner
        from whad.device import WhadDevice
        state['device'] = WhadDevice.create(interface)
        state['scanner'] = Scanner(state['device'])
        state['scanner'].start()
        table.start = time.monotonic()
        state['ready'] = True
        for packet in state['scanner'].sniff():
            meta = packet.metadata
            if packet.haslayer(BTLE_ADV) and getattr(meta, 'is_crc_valid', True) is not False:
                table.add(bytes(packet[BTLE_ADV]), meta.rssi)
    except Exception as e: # pylint: disable=broad-except
        state['error'] = '%s %s' % (type(e).__name__, e)


def close(state):
    for name, what in (('scanner', 'stop'), ('device', 'close')):
        try:
            getattr(state[name], what)()
        except Exception: # pylint: disable=broad-except
            pass


def finish(state, code):
    """Leaves without waiting: WHAD can wait for its own threads for a long time."""
    sys.stdout.flush()
    end = threading.Thread(target=close, args=(state,), daemon=True)
    end.start()
    try:
        end.join(4)
    except KeyboardInterrupt:
        pass
    os._exit(code)


def scan(interface, result, folder):
    """Shows the table until Ctrl+C and writes the devices to the file number result."""
    table = Table()
    s = Session('bluetooth', 'nrf52840', folder)
    state, lost = watch(interface, table)
    if state.get('ready'):
        ble.result(table, sys.stdout.isatty())
        ble.note_scan(s, table, ble.keep(table, 'nrf52840', folder))
    s.end('failed' if lost else 'completed')
    with table.lock:
        devices = [{'address': key[0], 'random': key[1], 'name': ble.label(d), 'opens': d['open'], 'rssi': d['rssi'],
                    'info': ble.pack(d['info'])} for key, d in sorted(table.devices.items(), key=ble.order)]
    with os.fdopen(result, 'w') as f:
        json.dump(devices, f)
    leave(state, lost)


class Peer:
    """The device as WHAD shows it, with the same questions as LowEnergy in bluetooth.py"""
    def __init__(self, device, state):
        self.device, self.state, self.news = device, state, queue.Queue()
        self.services, self.read = device.services, device.read

    def subscribe(self, characteristic, handle, value):
        """The only thing this program ever writes: 1 notify, 2 indicate, 0 nothing any more"""
        self.state['beat'] = time.monotonic()
        number = characteristic.value_handle
        if value:
            characteristic.gatt.register_notification_callback(
                number, lambda _handle, data, indication=False: self.news.put((number, bytes(data))))
        self.device.write(handle, value.to_bytes(2, 'little'))

    def listen(self, end):
        while time.monotonic() < end:
            self.state['beat'] = time.monotonic()
            try:
                yield self.news.get(timeout=0.5)
            except queue.Empty:
                pass


def look(interface, device, seconds, folder):
    """Connects to one device, shows its services and reads their values."""
    host, random, info = device['address'], device['random'], ble.unpack(device['info'])
    state = {'text': 'the dongle did not start', 'beat': time.monotonic()}
    report = ble.Report(folder, 'Bluetooth LE device %s (%s)' % (host, 'random' if random else 'public'))
    ble.announced(report, info, device['rssi'], [('Address', ble.address_kind((host, random)))])

    def work():
        try:
            from whad.ble import Central
            from whad.ble.exceptions import PeripheralNotFound
            from whad.device import WhadDevice
            state['device'] = WhadDevice.create(interface)
            state['scanner'] = central = Central(state['device'])
            state['text'] = 'it did not answer. It may be too far away, asleep, or connected to its phone'
            central.start()
            for left in (2, 1, 0): # a connection does not always work at once
                try:
                    peer = central.connect(host, random=random, timeout=10)
                    break
                except PeripheralNotFound:
                    if not left:
                        raise
                    central.stop()
                    central.start()
            print('Connected, asking for the services ...', flush=True)
            state['text'] = 'the connection broke off'
            state['beat'] = time.monotonic()
            peer.discover()
            peer = Peer(peer, state)
            ble.read_all(peer, report, state)
            if state.get('found'):
                ble.check((host, random), info, state, report)
            if seconds and state.get('news'):
                ble.notifications(peer, state['news'], seconds, report)
            elif seconds:
                report.add('\nIt has no notifications.')
            state['done'] = True
        except Exception as e: # pylint: disable=broad-except
            state['error'] = type(e).__name__

    s, reason = Session('bluetooth', 'nrf52840', folder), None
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    try:
        while worker.is_alive() and time.monotonic() - state['beat'] < 75:
            worker.join(0.5)
        if not state.get('done'):
            reason = 'connection_lost' if state.get('found') else 'no_connection'
            report.add('\n%s: %s (%s).' % ('Not complete' if state.get('found') else 'No result',
                                           state['text'], state.get('error', 'no answer in time')))
    except KeyboardInterrupt:
        report.add('\nStopped.')
        reason = 'stopped'
    if state.get('found'):
        report.save()
    ble.note_report(s, report, state, reason)
    s.end({'stopped': 'interrupted', None: 'completed'}.get(reason, 'failed'))
    finish(state, 0 if state.get('done') else 1)


def child(*args, **more):
    """Each step runs in its own process, so that the next one gets the dongle in a clean state."""
    return subprocess.Popen([sys.executable, os.path.abspath(__file__), *args], **more)


def main():
    if sys.argv[1] == '--scan':
        scan(sys.argv[2], int(sys.argv[3]), sys.argv[4])
    if sys.argv[1] == '--links':
        links(sys.argv[2], sys.argv[3])
    if sys.argv[1] == '--links-json':
        links_json(sys.argv[2], int(sys.argv[3]))
    if sys.argv[1] == '--trackers':
        trackers(sys.argv[2], sys.argv[3])
    if sys.argv[1] in ('--look', '--find'):
        device = json.load(sys.stdin)
        if sys.argv[1] == '--find':
            find(sys.argv[2], device['address'], device['random'], device['name'])
        look(sys.argv[2], device, int(sys.argv[3]), sys.argv[4])
    interface = sys.argv[1]
    folder = sys.argv[2] if len(sys.argv) > 2 else os.path.expanduser('~/dkit-data')
    signal.signal(signal.SIGINT, lambda *_: None) # Ctrl+C is for the step that runs
    source, result = os.pipe()
    scanner = child('--scan', interface, str(result), folder, pass_fds=[result])
    os.close(result)
    with os.fdopen(source) as f:
        text = f.read()
    code = scanner.wait()
    devices = json.loads(text) if text else []
    if code or not devices or not sys.stdin.isatty():
        sys.exit(code)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    print('\nLook at one of your own devices: the dongle connects to it and reads all it gives away.')

    def step(device, *args):
        """The device goes over the input, so that it is not in the list of processes."""
        signal.signal(signal.SIGINT, lambda *_: None)
        process = child(*args, stdin=subprocess.PIPE, text=True)
        try:
            with process.stdin:
                json.dump(device, process.stdin)
        except BrokenPipeError:
            pass
        process.wait()
        signal.signal(signal.SIGINT, signal.default_int_handler)
        print()

    def connect(device):
        if not device['opens']:
            print('%s only announces itself, it takes no connections.' % device['name'])
            return
        try:
            seconds = ble.ask_seconds('dongle')
        except (EOFError, KeyboardInterrupt):
            print()
            return
        print('Connecting to %s, %s. Ctrl+C stops it.' % (device['name'], device['address']), flush=True)
        step(device, '--look', interface, str(seconds), folder)

    ble.choose(devices, connect, lambda device: step(device, '--find', interface))


if __name__ == '__main__':
    main()
