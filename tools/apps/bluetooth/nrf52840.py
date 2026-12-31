#!/usr/bin/env python3
"""The Bluetooth LE devices around, heard by a dongle, and tests of single ones, for the tool nrf52840.

Runs with the Python of WHAD: /opt/whad/bin/python nrf52840.py uart0 [folder]. The table
only listens. After it a device can be chosen: the dongle connects to it, shows its services
and reads every value it gives away, also into a file in the folder (~/dkit-data), or it is
searched by its signal. The dongle cannot pair, and there it writes to a device only if you ask
for notifications: that is a subscription, which is taken back at the end. The tests with a
plan are in lib/bluetooth/scenarios.py. The table also shows
which client connected to which host, caught from the CONNECT_IND packets on the advertising
channels it already listens on; --links shows the same grouped by host, --trackers only tags
made to be found. With --menu FOLDER [entry] or a command it does the tests of lib/bluetooth/cli.py,
which can write and pose, but only after your consent.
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
from lib.bluetooth import ble, cli, lifecycle, menus, radio # pylint: disable=wrong-import-position
from lib.bluetooth.ble import clean # pylint: disable=wrong-import-position
from lib.bluetooth.radio import Finder, HostTable, Table, Trackers, finish, listen, release_on_error # pylint: disable=wrong-import-position
from lib.session import Session # pylint: disable=wrong-import-position
from lib.bluetooth.whad_lifetime import Owner, initialize # pylint: disable=wrong-import-position
from lib.bluetooth.problems import Unavailable # pylint: disable=wrong-import-position

STEPS = ('--scan', '--look', '--find', '--trackers', '--links') # what this program starts itself with, and the wrapper


def watch(interface, table):
    """Shows the table until Ctrl+C. Returns the state and whether the dongle was lost."""
    state = {'owner': Owner()}
    with release_on_error(state):
        worker = threading.Thread(target=listen, args=(interface, table, state), daemon=True)
        worker.start()
        state['worker'] = worker
        try:
            while worker.is_alive():
                worker.join(1)
                if sys.stdout.isatty() and state.get('ready'):
                    ble.draw(table)
        except KeyboardInterrupt:
            pass
        return state, not worker.is_alive()


def leave(state, lost):
    with release_on_error(state):
        if lost:
            print('\nThe dongle does not answer any more. ' + clean(state.get('error', '').encode()))
    finish(state, 1 if lost else 0)


def links(interface, folder):
    """Shows the hosts and their clients, caught from CONNECT_IND, until Ctrl+C."""
    table = HostTable()
    state, lost = watch(interface, table)
    with release_on_error(state):
        if state.get('ready'):
            if sys.stdout.isatty():
                sys.stdout.write('\x1b[H\x1b[J\x1b[?25h')
            report = ble.Report(folder, 'Bluetooth LE connections', 'ble-links')
            for text, full in zip(table.lines(shutil.get_terminal_size().columns), table.lines(1000)):
                report.add(text, full)
            if table.hosts:
                report.save()
    leave(state, lost)


def trackers(interface, folder):
    """Shows only tags made to be found, until Ctrl+C."""
    table = Trackers(ble.seen_trackers(folder))
    with Session('bluetooth', 'nrf52840', folder, required=True) as s:
        state, lost = watch(interface, table)
        with release_on_error(state):
            if state.get('ready'):
                ble.result(table, sys.stdout.isatty(), 'Trackers of this run:')
                ble.note_scan(s, table, ble.keep(table, 'nrf52840-tags', folder, False))
            s.end('failed' if lost else 'completed')
    leave(state, lost)


def find(interface, host, random, name):
    """Shows the signal of one device in big, until Ctrl+C."""
    table = Finder((host, random), name)
    state, lost = watch(interface, table)
    with release_on_error(state):
        if state.get('ready'):
            ble.result(table, sys.stdout.isatty(), 'Search ended:')
    leave(state, lost)


def scan(interface, result, folder):
    """Shows the table until Ctrl+C and writes the devices to the file number result."""
    table = Table()
    with Session('bluetooth', 'nrf52840', folder, required=True) as s:
        state, lost = watch(interface, table)
        with release_on_error(state):
            if state.get('ready'):
                ble.result(table, sys.stdout.isatty())
                ble.note_scan(s, table, ble.keep(table, 'nrf52840', folder))
            with table.lock:
                devices = [{'address': key[0], 'random': key[1], 'name': ble.label(d), 'opens': d['open'], 'rssi': d['rssi'],
                            'info': ble.pack(d['info'])} for key, d in sorted(table.devices.items(), key=ble.order)]
            with os.fdopen(result, 'w') as f:
                json.dump(devices, f)
            s.end('failed' if lost else 'completed')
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
            owner = state['owner']
            state['device'] = initialize(lambda: owner.create(lambda: WhadDevice.create(interface), 40), 'device_create')
            def create():
                state['scanner'] = Central(state['device'])
            initialize(lambda: owner.call(create, 20), 'central_init')
            central = state['scanner']
            state['text'] = 'it did not answer. It may be too far away, asleep, or connected to its phone'
            initialize(lambda: owner.call(central.start, 10), 'central_init')
            for left in (2, 1, 0): # a connection does not always work at once
                try:
                    peer = central.connect(host, random=random, timeout=10)
                    break
                except PeripheralNotFound:
                    if not left:
                        raise
                    owner.call(central.stop, 4)
                    owner.call(central.start, 10)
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
            if getattr(e, 'stage', None) in ('device_create', 'central_init'):
                state['error_reason'], state['error_stage'] = e.reason, e.stage
                state['error'] = str(e)
            else:
                state['error'] = type(e).__name__

    with Session('bluetooth', 'nrf52840', folder, required=True) as s:
        state['owner'] = Owner()
        reason = None
        with release_on_error(state):
            worker = threading.Thread(target=work, daemon=True)
            worker.start()
            state['worker'] = worker
            try:
                while worker.is_alive() and time.monotonic() - state['beat'] < 75:
                    worker.join(0.5)
                if not state.get('done'):
                    reason = state.get('error_reason') or ('connection_lost' if state.get('found') else 'no_connection')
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


def tests(args):
    """The tests end without waiting for the threads of WHAD"""
    if args[:1] == ['--menu'] and len(args) in (2, 3):
        code = cli.guarded(menus.main, 'nrf52840', *args[1:])
    else:
        code = cli.guarded(cli.command, 'nrf52840', args)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


def main():
    if not sys.argv[1:] or not sys.argv[1].startswith('uart') and sys.argv[1] not in STEPS:
        tests(sys.argv[1:])
    if sys.argv[1] == '--scan':
        scan(sys.argv[2], int(sys.argv[3]), sys.argv[4])
    if sys.argv[1] in ('--look', '--find'):
        device = json.load(sys.stdin)
        if sys.argv[1] == '--find':
            find(sys.argv[2], device['address'], device['random'], device['name'])
        look(sys.argv[2], device, int(sys.argv[3]), sys.argv[4])
    if sys.argv[1] in ('--trackers', '--links'):
        single(trackers if sys.argv[1] == '--trackers' else links, sys.argv[2], sys.argv[3])
    single(table_of, sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else os.path.expanduser('~/dkit-data'))


def single(action, *args):
    """The dongle belongs to one tool at a time"""
    def work():
        runtime = lifecycle.Runtime()
        runtime.lock(('uart0', 'control'))
        try:
            if not radio.dongle_there():
                raise Unavailable('No dongle with the firmware ButteRFly was found.', 'no_dongle')
            return action(*args) or 0
        finally:
            runtime.unlock()
    sys.exit(cli.guarded(work))


def table_of(interface, folder):
    """The table, each step in its own process, and then a look at single devices"""
    signal.signal(signal.SIGINT, lambda *_: None) # Ctrl+C is for the step that runs
    source, result = os.pipe()
    scanner = None
    try:
        with os.fdopen(source) as f:
            try:
                scanner = child('--scan', interface, str(result), folder, pass_fds=[result])
            finally:
                os.close(result)
            text = f.read()
        code = scanner.wait()
    except BaseException:
        radio.stop_listener(scanner)
        raise
    if code:
        sys.exit(code)
    devices = json.loads(text) if text else []
    if not devices or not sys.stdin.isatty():
        sys.exit(0)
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
