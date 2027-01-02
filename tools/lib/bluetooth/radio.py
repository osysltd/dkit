"""What the dongle hears: the tables of the devices and of who connects to whom, filled with its packets.

Another tool can ask for the links, too, without WHAD in its own Python: start_links() starts this file with the
Python of WHAD, and read_links() gives the result."""
import contextlib
import json
import os
import pathlib
import signal
import subprocess
import sys
import threading
import time

if __name__ == '__main__': # started as a program, not imported
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib.bluetooth import ble, ble_record, lifecycle, port # pylint: disable=wrong-import-position
from lib.bluetooth.ble_record import address # pylint: disable=wrong-import-position
from lib.bluetooth.whad_lifetime import Owner, initialize # pylint: disable=wrong-import-position
from lib.bluetooth.problems import Busy, Problem, Unavailable # pylint: disable=wrong-import-position

INTERFACE, PYTHON, FINDER = 'uart0', '/opt/whad/bin/python', '/opt/whad/bin/whadup'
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


def listen(interface, table, state):
    try:
        from scapy.layers.bluetooth4LE import BTLE_ADV
        from whad.ble import Scanner
        from whad.device import WhadDevice
        state['stop'] = threading.Event()
        owner = state['owner']
        state['device'] = initialize(lambda: owner.create(lambda: WhadDevice.create(interface), 40), 'device_create')
        def create():
            state['scanner'] = Scanner(state['device'])
        initialize(lambda: owner.call(create, 20), 'scanner_init')
        started = initialize(lambda: owner.call(state['scanner'].start, 10), 'scanner_init')
        if started is False:
            refused = Unavailable('WHAD initialization failed at scanner_init (refused).', 'whad_scanner_init_refused')
            refused.stage, refused.failure = 'scanner_init', 'refused'
            raise refused
        table.start = time.monotonic()
        state['ready'] = True
        for packet in scanner_packets(state['scanner'], state['stop']):
            meta = packet.metadata
            if packet.haslayer(BTLE_ADV) and getattr(meta, 'is_crc_valid', True) is not False:
                table.add(bytes(packet[BTLE_ADV]), meta.rssi)
    except Exception as e: # pylint: disable=broad-except
        if getattr(e, 'stage', None) in ('device_create', 'scanner_init'):
            state['error_reason'], state['error_stage'] = e.reason, e.stage
            state['error'] = str(e)
        else:
            state['error'] = '%s %s' % (type(e).__name__, e)


def scanner_packets(scanner, stopped):
    """WHAD 1.2.18 Scanner.sniff never exits its outer loop, even after stop.

    Poll the public connector event API with a deadline, accepting both PDU
    representations: firmware may send advertising reports despite raw support.
    """
    from scapy.layers.bluetooth4LE import BTLE_ADV
    from whad.device.connector import Connector
    from whad.hub.ble.pdu import BleAdvPduReceived, BleRawPduReceived
    try:
        while not stopped.is_set():
            for message in Connector.sniff(scanner, messages=(BleAdvPduReceived, BleRawPduReceived), timeout=.25):
                if stopped.is_set():
                    break
                packet = message.to_packet()
                if packet is not None:
                    if isinstance(message, BleAdvPduReceived) and message.addr_type > 0:
                        packet.getlayer(BTLE_ADV).TxAdd = 1
                    yield packet
    finally:
        scanner.enable_synchronous(False)


def close(state):
    def stop():
        if 'stop' in state:
            state['stop'].set()
        if 'scanner' in state:
            return state['scanner'].stop()
        return None
    def join():
        if 'worker' in state:
            state['worker'].join()
    state['owner'].close(stop, join)


def cleanup_warning(error):
    """A closed terminal cannot receive a warning or replace the original error."""
    with contextlib.suppress(OSError, ValueError):
        print('Dongle cleanup incomplete: %s' % error, file=sys.stderr, flush=True)


@contextlib.contextmanager
def release_on_error(state):
    """Keep the original failure even when closing the dongle also fails."""
    try:
        yield
    except BaseException:
        try:
            with lifecycle.undisturbed():
                close(state)
        except BaseException as error:
            cleanup_warning(error)
        raise


def finish(state, code):
    """Bounded cleanup; an unresolved worker is never reported as success."""
    with release_on_error(state):
        sys.stdout.flush()
    try:
        with lifecycle.undisturbed():
            close(state)
    except (Problem, KeyboardInterrupt) as error:
        cleanup_warning(error)
        code = code or 1
    os._exit(code)


def tell_links(interface, seconds):
    """Listens for CONNECT_IND for a few seconds and prints the host<-client links as JSON, for start_links()"""
    runtime = lifecycle.Runtime()
    runtime.lock((INTERFACE, 'control'))
    try:
        return owned_links(interface, seconds)
    finally:
        runtime.unlock()


def owned_links(interface, seconds):
    """The caller holds the shared dongle lease until the scanner has stopped."""
    table = Table()
    state = {'owner': Owner()}
    with release_on_error(state):
        worker = threading.Thread(target=listen, args=(interface, table, state), daemon=True)
        worker.start()
        state['worker'] = worker
        end = time.monotonic() + seconds
        while worker.is_alive() and time.monotonic() < end:
            worker.join(0.5)
        now = time.monotonic()
        with table.lock:
            links = {host: [{'client': c, 'random': v['random'], 'count': v['count']}
                            for c, v in clients.items()] for host, clients in table.links.items()}
        near = [[key[0] for key in group] for group in table.proximity(now)]
        json.dump({'links': links, 'near': near, 'error': state.get('error'),
                   'error_reason': state.get('error_reason'), 'error_stage': state.get('error_stage')}, sys.stdout)
    finish(state, 0)


def sniff(path=None):
    """The wrapper's direct WHAD views, including the probe, have one shared lease."""
    runtime = lifecycle.Runtime()
    runtime.lock((INTERFACE, 'control'))
    try:
        if not dongle_there():
            raise Unavailable('No dongle with the firmware ButteRFly was found.', 'no_dongle')
        command = ['/opt/whad/bin/wsniff', '-i', INTERFACE]
        command += ['-o', path, 'ble', '-f'] if path else ['ble', '-a']
        status = subprocess.call(command)
        return 128 - status if status < 0 else status
    finally:
        runtime.unlock()


def dongle_there():
    """Is a dongle with the right firmware plugged in? Says no if WHAD is not installed"""
    if not os.path.exists(PYTHON):
        return False
    port.keep() # it opens and closes the port
    try:
        return INTERFACE in subprocess.run([FINDER], capture_output=True, text=True, timeout=20, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return False


def start_links(seconds):
    """The process that listens beside the built-in Bluetooth, or None without a dongle"""
    runtime = lifecycle.Runtime()
    try:
        runtime.lock((INTERFACE, 'control'))
    except Busy:
        return None
    try:
        if not dongle_there():
            return None
    finally:
        runtime.unlock()
    try:
        return subprocess.Popen([PYTHON, os.path.abspath(__file__), INTERFACE, str(seconds)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return None


def stop_listener(process):
    """Give the scanner or optional listener time to release its port before reaping it."""
    if process is None:
        return
    with lifecycle.undisturbed():
        if process.stdout is not None:
            with contextlib.suppress(OSError):
                process.stdout.close()
        try:
            if process.poll() is not None:
                return
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        except (OSError, subprocess.SubprocessError) as error:
            cleanup_warning('listener did not stop cleanly (%s)' % type(error).__name__)


def read_links(process):
    """({host: [client]}, [[address]]): who connected to whom, and whose signal moved the same way, which is only a guess.
    The first start of the dongle can take half a minute"""
    if not process:
        return {}, []
    try:
        data = json.loads(process.communicate(timeout=60)[0] or '{}')
        return ({host.lower(): [c['client'].lower() for c in clients] for host, clients in data.get('links', {}).items()},
                [[a.lower() for a in group] for group in data.get('near', [])])
    except (subprocess.SubprocessError, ValueError, OSError):
        return {}, []
    finally:
        stop_listener(process)


if __name__ == '__main__':
    from lib.bluetooth import cli
    if sys.argv[1:2] == ['--sniff'] and len(sys.argv) in (2, 3):
        sys.exit(cli.guarded(sniff, sys.argv[2] if len(sys.argv) == 3 else None))
    sys.exit(cli.guarded(tell_links, sys.argv[1], int(sys.argv[2])))
