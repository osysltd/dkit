#!/usr/bin/env python3
"""Table of the Bluetooth LE devices that announce themselves, for the tool nrf52840.

Runs with the Python of WHAD: /opt/whad/bin/python nrf52840.py uart0 [folder]. The table
only listens. After it a device can be chosen: the dongle connects to it, shows its services
and reads every value it gives away, also into a file in the folder (~/x23-data). It never
writes to the device and never pairs. With --links it shows which client connected to
which host, caught from the CONNECT_IND packets in the air.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), '..', 'lib'))
import ble # pylint: disable=wrong-import-position
from ble import clean # pylint: disable=wrong-import-position

ADV_IND, DIRECT, NONCONN, SCAN_RSP, SCAN_IND, CONNECT = 0, 1, 2, 4, 6, 5


def parse(pdu):
    """Address, random address or not, name, hint about the maker, takes connections. None: not from a device that announces itself."""
    if len(pdu) < 8 or pdu[1] < 6 or len(pdu) < 2 + pdu[1]:
        return None
    kind = pdu[0] & 15
    if kind not in (ADV_IND, DIRECT, NONCONN, SCAN_RSP, SCAN_IND):
        return None
    address = ':'.join('%02x' % b for b in reversed(pdu[2:8]))
    data = b'' if kind == DIRECT else pdu[8:2 + pdu[1]]
    short = full = hint = ''
    while len(data) > 1 and 0 < data[0] < len(data):
        what, value = data[1], data[2:1 + data[0]]
        if what == 8:
            short = clean(value)
        elif what == 9:
            full = clean(value)
        elif what == 0xFF and len(value) > 1:
            number = value[0] | value[1] << 8
            hint = ble.MAKERS.get(number, 'maker 0x%04x' % number)
        elif what in (2, 3, 0x16) and len(value) > 1 and not hint:
            hint = ble.SERVICES.get(value[0] | value[1] << 8, '')
        data = data[1 + data[0]:]
    return address, bool(pdu[0] & 64), full or short, hint, kind in (ADV_IND, DIRECT)


def address(raw):
    return ':'.join('%02x' % b for b in reversed(raw))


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
                if found and (found[2] or found[3]):
                    self.names[found[0]] = found[2] or '(%s)' % found[3]
                return
            client, client_random, host, host_random = pair
            h = self.hosts.setdefault(host, {'seen': now, 'random': host_random, 'clients': {}})
            h['seen'] = now
            c = h['clients'].setdefault(client, {'count': 0, 'seen': now, 'random': client_random})
            c['count'] += 1
            c['seen'] = now

    def lines(self, columns, rows=None, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            hosts = [(k, dict(v, clients=dict(v['clients']))) for k, v in self.hosts.items()]
            names, packets = dict(self.names), self.packets
        seconds = int(now - self.start)
        total = sum(len(h['clients']) for _, h in hosts)
        out = ['%d hosts, %d links, %d packets, %d:%02d' % (len(hosts), total, packets, seconds // 60, seconds % 60)]
        out.append('each host (advertiser), then the clients that connected to it:')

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
        if not hosts:
            out.append('(no connection caught yet; it is seen only at the moment two devices connect)')
        return [l[:columns] if l.isascii() else l for l in out]


class Table(ble.Table):
    def add(self, pdu, rssi, now=None):
        found = parse(pdu)
        if found:
            address, random, name, hint, opens = found
            self.update((address, random), rssi, name, hint, opens, now=now)


def links(interface):
    """Shows the hosts and their clients, caught from CONNECT_IND, until Ctrl+C."""
    import shutil
    table, state = HostTable(), {}
    screen = sys.stdout.isatty()
    worker = threading.Thread(target=listen, args=(interface, table, state), daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(1)
            if screen and state.get('ready'):
                ble.draw(table)
    except KeyboardInterrupt:
        pass
    lost = not worker.is_alive()
    if screen and state.get('ready'):
        sys.stdout.write('\x1b[H\x1b[J\x1b[?25h')
    if state.get('ready'):
        print('Connections seen:\n' + '\n'.join(table.lines(shutil.get_terminal_size().columns)))
    if lost:
        print('\nThe dongle does not answer any more. ' + clean(state.get('error', '').encode()))
    finish(state, 1 if lost else 0)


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
                table.add(bytes(packet[BTLE_ADV]), meta.rssi or 0)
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


def scan(interface, result):
    """Shows the table until Ctrl+C and writes the devices to the file number result."""
    table, state = Table(), {}
    screen = sys.stdout.isatty()
    worker = threading.Thread(target=listen, args=(interface, table, state), daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(1)
            if screen and state.get('ready'):
                ble.draw(table)
    except KeyboardInterrupt:
        pass
    lost = not worker.is_alive()
    if state.get('ready'):
        ble.result(table, screen)
    if lost:
        print('\nThe dongle does not answer any more. ' + clean(state.get('error', '').encode()))
    with table.lock:
        devices = [(key[0], key[1], ble.label(d), d['open']) for key, d in sorted(table.devices.items(), key=ble.order)]
    with os.fdopen(result, 'w') as f:
        json.dump(devices, f)
    finish(state, 1 if lost else 0)


def look(interface, address, random, folder):
    """Connects to one device, shows its services and reads their values."""
    state = {'text': 'the dongle did not start', 'beat': time.monotonic()}
    report = ble.Report(folder, 'Bluetooth LE device %s (%s)' % (address, 'random' if random else 'public'))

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
                    peer = central.connect(address, random=random, timeout=10)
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
            ble.read_all(peer, report, state)
            state['done'] = True
        except Exception as e: # pylint: disable=broad-except
            state['error'] = type(e).__name__

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    try:
        while worker.is_alive() and time.monotonic() - state['beat'] < 75:
            worker.join(0.5)
        if not state.get('done'):
            report.add('\n%s: %s (%s).' % ('Not complete' if state.get('found') else 'No result',
                                           state['text'], state.get('error', 'no answer in time')))
    except KeyboardInterrupt:
        report.add('\nStopped.')
    if state.get('found'):
        report.save()
    finish(state, 0 if state.get('done') else 1)


def child(*args, **more):
    """Each step runs in its own process, so that the next one gets the dongle in a clean state."""
    return subprocess.Popen([sys.executable, os.path.abspath(__file__), *args], **more)


def main():
    if sys.argv[1] == '--scan':
        scan(sys.argv[2], int(sys.argv[3]))
    if sys.argv[1] == '--links':
        links(sys.argv[2])
    if sys.argv[1] == '--look':
        look(sys.argv[2], sys.argv[3], sys.argv[4] == 'random', sys.argv[5])
    interface = sys.argv[1]
    folder = sys.argv[2] if len(sys.argv) > 2 else os.path.expanduser('~/x23-data')
    signal.signal(signal.SIGINT, lambda *_: None) # Ctrl+C is for the step that runs
    source, result = os.pipe()
    scanner = child('--scan', interface, str(result), pass_fds=[result])
    os.close(result)
    with os.fdopen(source) as f:
        text = f.read()
    code = scanner.wait()
    devices = json.loads(text) if text else []
    if code or not devices or not sys.stdin.isatty():
        sys.exit(code)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    print('\nLook at one of your own devices: the dongle connects to it and reads all it gives away.')

    def step(device):
        address, random, name, opens = device
        if not opens:
            print('%s only announces itself, it takes no connections.' % name)
            return
        print('Connecting to %s, %s. Ctrl+C stops it.' % (name, address), flush=True)
        signal.signal(signal.SIGINT, lambda *_: None)
        child('--look', interface, address, 'random' if random else 'public', folder).wait()
        signal.signal(signal.SIGINT, signal.default_int_handler)
        print()

    ble.choose(devices, step)


if __name__ == '__main__':
    main()
