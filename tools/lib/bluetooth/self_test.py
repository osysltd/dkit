"""Verify the X23 radios exchange fresh GATT values in both roles."""
import contextlib
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import secrets
import subprocess
import sys
import threading
from types import SimpleNamespace
import uuid

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import session
from lib.bluetooth import att, bluez_backend, gatt, gatt_server, lifecycle, peripheral, port, scenarios, whad_backend
from lib.bluetooth.bluez_backend import ADAPTER, BLUEZ, BusError
from lib.bluetooth.problems import Problem


def packages(required):
    problems = []
    for package in required:
        result = subprocess.run(['dpkg-query', '-W', '-f=${db:Status-Abbrev}', package],
                                capture_output=True, text=True, timeout=5, check=False)
        if result.returncode or result.stdout[1:2] != 'i':
            problems.append(package + ' is missing')
    try:
        found = version('whad')
    except PackageNotFoundError:
        problems.append('WHAD is missing')
    else:
        if found != scenarios.WHAD_VERSION:
            problems.append(f'WHAD {found} is installed, expected {scenarios.WHAD_VERSION}')
        else:
            whad_backend.library()
    if problems:
        raise Problem(', '.join(problems))


def adapter():
    bus = bluez_backend.Bus()
    if not bus.running(BLUEZ):
        raise Problem('BlueZ is not running. Switch Bluetooth on in Settings.')
    found = bluez_backend.choose_adapter(bus)
    device = Path('/sys/class/bluetooth', found.name).resolve(strict=True)
    if any((path / 'idVendor').is_file() for path in device.parents):
        raise Problem('BlueZ selected a USB controller. Enable the built-in adapter.')
    if not {gatt_server.GATT, gatt_server.ADVERTISING} <= bus.objects().get(found.path, {}).keys():
        raise Problem('The built-in adapter does not offer both GATT and LE advertising.')
    return found


def dongle():
    paths = port.ports()
    if len(paths) != 1:
        raise Problem('Connect exactly one E104-BT5040U with the dkit firmware over USB.')
    device = partial(whad_backend.open_device, 'uart:' + paths[0])
    if not {'central', 'peripheral'} <= whad_backend.abilities(device):
        raise Problem('The dongle firmware does not offer both BLE roles.')
    return device


@contextlib.contextmanager
def resources():
    stack = contextlib.ExitStack()
    try:
        yield stack.callback
    finally:
        guard = lifecycle.undisturbed() if threading.current_thread() is threading.main_thread() else contextlib.nullcontext()
        with guard:
            try:
                stack.close()
            except Exception as error:
                raise Problem('Bluetooth cleanup failed (' + type(error).__name__ + ').') from error


def advertised_peer(adapter, service):
    bus = adapter.bus

    def call(method, signature=None, *args):
        return bus.call(BLUEZ, adapter.path, ADAPTER, method, signature, *args)

    def find():
        matches = [(address, data.get('AddressType')) for address, (_, data) in adapter.devices().items()
                   if service in data.get('UUIDs', [])]
        if len(matches) > 1:
            raise Problem('More than one device advertised the test service.')
        return matches[0] if matches else None

    with resources() as close:
        filt = {'Transport': bus.variant('s', 'le'), 'UUIDs': bus.variant('as', [service])}
        close(call, 'SetDiscoveryFilter', '(a{sv})', {})
        call('SetDiscoveryFilter', '(a{sv})', filt)
        call('StartDiscovery')
        close(call, 'StopDiscovery')
        peer = None

        def seen():
            nonlocal peer
            peer = find()
            return peer is not None

        if not bus.wait(15, seen):
            raise Problem('The built-in adapter did not receive the dongle test advertisement.')
        if peer[1] not in ('public', 'random'):
            raise Problem('BlueZ did not report the dongle address type.')
        return peer


def fixture(peer, backend):
    service, characteristic = str(uuid.uuid4()), str(uuid.uuid4())
    original, payload = secrets.token_bytes(16), secrets.token_bytes(16)
    data = peripheral.checked({'name': 'dkit BT', 'services': [{'uuid': service, 'characteristics': [
        {'id': 'echo', 'uuid': characteristic, 'properties': ['read', 'write'], 'value': original.hex(), 'most': 16}
    ]}]}, backend)
    return {'fixture': data, 'peers': [{'address': peer}]}, (service, characteristic, original, payload)


def exchange(client, service, characteristic, original, payload):
    with resources() as close:
        close(client.close)
        attribute = gatt.Database(client).find({'service': service, 'characteristic': characteristic})
        if client.read(attribute) != original:
            raise Problem('Initial test value did not match.')
        client.write(attribute, payload)
        if client.read(attribute) != payload:
            raise Problem('GATT write read-back did not match.')


def phone_client(adapter, device):
    plan, values = fixture(adapter.address, 'whad')

    def exercise():
        address, kind = advertised_peer(adapter, values[0])
        exchange(att.RawClient(address, kind == 'random', adapter.address, 5), *values)
        return address

    with resources() as close:
        cleanup = SimpleNamespace(close_with=lambda _name, action: close(action))
        address = whad_backend.serve(cleanup, plan, lambda *_: None, exercise=exercise, device=device)
    wait_for_disconnect(adapter, address)
    return address


def wait_for_disconnect(adapter, address):
    """Closing the raw ATT socket does not synchronously release the kernel's BLE link."""
    def disconnected():
        _, properties = adapter.devices().get(address, (None, {}))
        return not properties.get('Connected', False)

    if not adapter.bus.wait(12, disconnected):
        raise Problem('The built-in adapter still has the first BLE link open.')


def dongle_client(adapter, device, address):
    plan, values = fixture(address, 'bluez')
    data = peripheral.Fixture(plan['fixture'], plan['peers'])
    bus = adapter.bus
    server = gatt_server.Server(bus, adapter, data, lambda *_: None, disconnect_unknown=False)

    def exercise():
        exchange(whad_backend.Client(adapter.address, adapter.random, 5, device=device), *values)

    with resources() as close:
        server.start(lambda _name, action: close(action))
        with ThreadPoolExecutor(max_workers=1) as worker:
            result = worker.submit(exercise)
            try:
                while not result.done():
                    bus.wait(0.2, result.done)
            finally:
                # The worker may still be awaiting a BlueZ reply after Ctrl+C.
                with lifecycle.undisturbed():
                    while not result.done():
                        bus.wait(0.2, result.done)
            result.result()


def check(required, runtime, say=print):
    verdicts = []

    def step(label, action=None):
        if action is None:
            verdicts.append(False)
            say('SKIP  ' + label)
            return None
        try:
            value = action()
        except (Problem, BusError, gatt.Denied, gatt.Lost, gatt.NoAnswer, gatt.NotPossible,
                OSError, subprocess.SubprocessError, ImportError) as error:
            verdicts.append(False)
            detail = str(error) if isinstance(error, (Problem, BusError)) else type(error).__name__
            say(f'FAIL  {label}: {detail}')
            return None
        verdicts.append(True)
        say('PASS  ' + label)
        return value

    try:
        with lifecycle.signals():
            step('Bluetooth packages', lambda: packages(required))
            packages_ok = verdicts[-1]
            built_in = step('Built-in Bluetooth adapter', adapter)

            def open_dongle():
                locks = [(scenarios.DONGLE, 'control')]
                if built_in:
                    locks.append((built_in.radio, 'control'))
                runtime.lock(*locks)
                return dongle()

            try:
                device = step('E104-BT5040U USB dongle', open_dongle if packages_ok else None)
                address = step('BLE: built-in client, dongle server',
                               (lambda: phone_client(built_in, device)) if device and built_in else None)
                step('BLE: dongle client, built-in server',
                     (lambda: dongle_client(built_in, device, address)) if address else None)
            finally:
                runtime.unlock()
    except (KeyboardInterrupt, session.Closed):
        say('Bluetooth self-test: INTERRUPTED')
        return 130
    passed = all(verdicts)
    say('Bluetooth self-test: ' + ('PASS' if passed else 'FAIL'))
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(check(sys.argv[1].split(), lifecycle.Runtime(), lambda line: print(line, flush=True)))
