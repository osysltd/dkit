"""Passive observation runs and explicitly started transient user services."""
import pathlib
import re
import subprocess
import sys
import threading
import time

if __name__ == '__main__':
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from lib import session
from lib.bluetooth import advertisement_monitor, lifecycle, operations, radio
from lib.bluetooth.bluez_backend import ADAPTER, BLUEZ, DEVICE, OBJECTS, PROPERTIES, Bus, BusError
from lib.bluetooth.problems import Gone, Invalid, Unavailable
from lib.bluetooth.whad_lifetime import Owner

DEFAULTS = {'window_seconds': 10, 'min_observations': 20, 'min_distinct': 8,
            'cooldown_seconds': 60, 'notify': False}


def checked(value):
    operations.fields(value, 'monitor', (), tuple(DEFAULTS))
    out = {}
    for key, maximum in (('window_seconds', 120), ('min_observations', 512),
                         ('min_distinct', 512), ('cooldown_seconds', 3600)):
        out[key] = operations.number(value.get(key, DEFAULTS[key]), 1 if key.endswith('seconds') else 2,
                                     maximum, key)
    if out['min_distinct'] > out['min_observations']:
        raise Invalid('min_distinct cannot exceed min_observations.')
    if not isinstance(value.get('notify', False), bool):
        raise Invalid('notify is true or false.')
    out['notify'] = value.get('notify', False)
    return out


def notify(alert):
    bus = Bus(session=True)
    bus.call('org.freedesktop.Notifications', '/org/freedesktop/Notifications',
             'org.freedesktop.Notifications', 'Notify', '(susssasa{sv}i)',
             'Dkit BLE monitor', 0, 'bluetooth', 'Suspicious BLE activity',
             '%s: %d observations, %d distinct payloads. Sender and cause unconfirmed.' %
             (alert['label'], alert['observations'], alert['distinct_payloads']), [], {}, 10000, seconds=2)


class Sink:
    def __init__(self, run, settings, backend):
        self.run, self.notifications = run, settings.get('notify', False)
        self.monitor = advertisement_monitor.Monitor(backend=backend,
                           **{key: value for key, value in settings.items() if key != 'notify'})
        self.guard = threading.RLock()

    def alert(self, alert):
        with self.guard:
            if len(self.run.value['events']) < 512:
                self.run.value['events'].append(dict(alert))
            else:
                self.run.limit('monitor_event_limit')
            self.run.say('%s: %d observations and %d distinct payloads; activity unconfirmed.' %
                         (alert['label'], alert['observations'], alert['distinct_payloads']))
            if self.notifications:
                try:
                    notify(alert)
                except (OSError, BusError, Unavailable):
                    self.notifications = False
                    self.run.limit('notifications_unavailable')

    def observe(self, info):
        for alert in self.monitor.observe(info):
            self.alert(alert)

    def add(self, packet, _rssi):
        parsed = radio.parse(packet)
        if parsed:
            self.observe(parsed[3])


def information(changed):
    """Only fields in this live change, never merged cached device information."""
    if not isinstance(changed, dict):
        raise ValueError('Advertisement fields must be a dictionary.')
    makers = changed.get('ManufacturerData', {})
    data = changed.get('ServiceData', {})
    if not isinstance(makers, dict) or not isinstance(data, dict) or len(makers) > 64 or len(data) > 64:
        raise ValueError('Advertisement data must be bounded dictionaries.')
    total = 0

    def octets(value):
        nonlocal total
        if not isinstance(value, (bytes, bytearray, list, tuple)) or len(value) > 1650:
            raise ValueError('Advertisement data must be bounded octet arrays.')
        if isinstance(value, (list, tuple)) and any(type(item) is not int or not 0 <= item <= 255 for item in value):
            raise ValueError('Advertisement data must contain octets.')
        total += len(value)
        if total > 8192:
            raise ValueError('Advertisement data is too large.')
        return bytes(value)

    return {'makers': {key: octets(value) for key, value in makers.items()},
            'data': {key: octets(value) for key, value in data.items()},
            'services': changed.get('UUIDs', []), 'name': changed.get('Name', '')}


def bluez(context, sink):
    bus, adapter, run = context.bus, context.adapter, context.run
    prefix = adapter.path + '/'
    fields = {'ManufacturerData', 'ServiceData', 'UUIDs', 'Name'}

    def changed(path, values):
        interface, value = values[:2]
        if path.startswith(prefix) and interface == DEVICE and fields.intersection(value):
            try:
                sink.observe(information(value))
            except (TypeError, ValueError, OverflowError):
                run.limit('invalid_advertisement_fields')

    def added(path, values):
        device_path, interfaces = values
        if DEVICE in interfaces:
            changed(device_path, (DEVICE, interfaces[DEVICE]))

    run.close_with('monitor_properties', bus.listen(BLUEZ, PROPERTIES, 'PropertiesChanged', changed))
    run.close_with('monitor_objects', bus.listen(BLUEZ, OBJECTS, 'InterfacesAdded', added))
    run.close_with('monitor_filter', lambda: bus.call(BLUEZ, adapter.path, ADAPTER, 'SetDiscoveryFilter', '(a{sv})', {}))
    bus.call(BLUEZ, adapter.path, ADAPTER, 'SetDiscoveryFilter', '(a{sv})',
             {'Transport': bus.variant('s', 'le'), 'DuplicateData': bus.variant('b', True)})

    def stop():
        try:
            bus.call(BLUEZ, adapter.path, ADAPTER, 'StopDiscovery')
        except BusError as error:
            if error.name not in ('NotReady', 'DoesNotExist', 'NotDiscovering'):
                raise
    run.close_with('monitor_discovery', stop)
    bus.call(BLUEZ, adapter.path, ADAPTER, 'StartDiscovery')
    run.limit('bluez_observations_are_coalesced')
    if bus.wait(context.plan['limits']['monitor_seconds'], lambda: not adapter.get('Powered')):
        raise Gone('Bluetooth was switched off during monitoring.', 'adapter_off')


def whad(context, sink):
    state = {'owner': Owner()}
    context.run.close_with('dongle', lambda: radio.close(state))
    primary = None
    try:
        try:
            worker = threading.Thread(target=radio.listen, args=('uart0', sink, state), daemon=True)
            state['worker'] = worker  # Also owned if a signal interrupts start().
            worker.start()
        except Exception:
            if 'worker' in state and getattr(state['worker'], 'ident', None) is None:
                # Ordinary start refusal created no joinable native thread.
                state.pop('worker')
            raise Unavailable('The WHAD monitor worker could not start.', 'monitor_worker_start_failed') from None
        deadline = time.monotonic() + context.plan['limits']['monitor_seconds']
        while time.monotonic() < deadline:
            lifecycle.go_on()
            worker.join(min(.2, max(0, deadline - time.monotonic())))
            if not worker.is_alive():
                reason = state.get('error_reason', 'monitor_receiver_stopped')
                raise Unavailable('The WHAD monitor receiver stopped; check adapter capabilities.', reason)
        if not state.get('ready'):
            raise Unavailable('The WHAD receiver did not become ready before the deadline.', 'monitor_start_timeout')
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            radio.close(state)
        except BaseException as error:
            if primary is not None:
                primary.bluetooth_cleanup_failure = 'dongle'
                raise primary from error
            raise


def run(context):
    settings = checked(context.plan['monitor'])
    sink = Sink(context.run, settings, context.plan['backend'])
    context.run.limit('observation_events_are_not_rf_packet_counts')
    context.run.say('Monitoring BLE advertisements. A format alone does not prove spam or sender identity.')
    try:
        (bluez if context.plan['backend'] == 'bluez' else whad)(context, sink)
    finally:
        with sink.guard:
            summary = sink.monitor.snapshot()
            context.run.value['events'].append({'event': 'monitor_summary', **summary})
            for key in ('observations', 'alerts', 'invalid_observations', 'discarded_samples'):
                context.run.session.observe('bluetooth.monitor_' + key, summary[key], 'events', scope='receiver')


def background(tool, plan, action, folder=None):
    backend = plan['backend']
    tools = {'bt-audit': 'bluez', 'ble-radio': 'whad'}
    if tool not in tools or tools[tool] != backend or action not in ('start', 'stop', 'status'):
        raise Invalid('A monitor service needs one supported receiver backend and action.')
    unit = 'dkit-ble-monitor-' + backend + '.service'
    if action == 'start':
        # Reuse the plan boundary for every value serialized to a new process.
        plan = operations.checked(operations.draft('monitor', 'le', backend, monitor=plan['monitor'],
                      limits={'monitor_seconds': plan['limits']['monitor_seconds']}, adapter=plan.get('adapter')))
        python = '/opt/whad/bin/python' if backend == 'whad' else sys.executable
        app = pathlib.Path(__file__).resolve().parents[2] / 'apps' / 'bluetooth' / (tool + '.py')
        seconds = plan['limits']['monitor_seconds']
        try:
            data_root = str(pathlib.Path(folder if folder is not None else session.data_root()).expanduser().absolute())
            if '\0' in data_root:
                raise ValueError
        except (TypeError, ValueError):
            raise Invalid('The monitor data directory is invalid.') from None
        command = ['systemd-run', '--user', '--quiet', '--collect', '--unit=' + unit, '--service-type=exec',
                   '--property=RuntimeMaxSec=%d' % (seconds + 30), '--property=UMask=0077',
                   '--setenv=OUT=' + data_root,
                   '--', python, str(app), 'monitor', '--timeout', str(seconds)]
        for key in DEFAULTS:
            value = plan['monitor'][key]
            if key == 'notify':
                if value:
                    command.append('--notify')
            else:
                command += ['--' + key.replace('_', '-'), str(value)]
        if plan['adapter']:
            command += ['--adapter', plan['adapter']]
    else:
        command = ['systemctl', '--user', action if action == 'stop' else 'show', unit]
        if action == 'status':
            command += ['--property=ActiveState,SubState,Result', '--no-pager']
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise Unavailable('The user service manager is unavailable.', 'monitor_service_unavailable') from None
    if result.returncode:
        raise Unavailable('The monitor user service could not %s; check the user systemd session.' % action,
                          'monitor_service_' + action + '_failed')
    if action == 'status':
        properties, names = {}, ('ActiveState', 'SubState', 'Result')
        for line in result.stdout.splitlines():
            key, separator, value = line.partition('=')
            if not separator or key not in names or key in properties or not re.fullmatch('[a-z0-9-]{0,40}', value):
                raise Unavailable('The user service manager returned an invalid monitor status.', 'monitor_service_status_invalid')
            properties[key] = value
        if set(properties) != set(names):
            raise Unavailable('The user service manager returned an incomplete monitor status.', 'monitor_service_status_invalid')
        print('\n'.join(key + '=' + properties[key] for key in names))
    else:
        print('BLE monitor %s: %s.' % (backend, 'started' if action == 'start' else 'stopped'))
    return 0


def stop_owned(backend, program):
    """Installer hook: stop only this app's unchanged transient invocation."""
    if backend not in ('bluez', 'whad') or not isinstance(program, str) or not pathlib.Path(program).is_absolute() or '\0' in program:
        raise Invalid('Invalid monitor runtime ownership boundary.')
    unit = 'dkit-ble-monitor-' + backend + '.service'

    def command(arguments):
        try:
            result = subprocess.run(['systemctl', '--user', *arguments], stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, timeout=15, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise Unavailable('Monitor runtime state could not be established.', 'monitor_runtime_unavailable') from None
        if result.returncode:
            raise Unavailable('Monitor runtime state could not be changed or verified.', 'monitor_runtime_failed')
        return result.stdout.strip()

    properties = {}
    text = command(['show', '-p', 'LoadState', '-p', 'ActiveState', '-p', 'Transient',
                    '-p', 'ExecStart', '-p', 'DropInPaths', unit])
    for line in text.splitlines():
        key, separator, value = line.partition('=')
        if not separator or key in properties:
            raise Unavailable('Monitor unit state is invalid.', 'monitor_runtime_invalid')
        properties[key] = value
    if properties.get('LoadState') == 'not-found' or properties.get('ActiveState') in ('inactive', 'failed'):
        return 0
    owned = properties.get('LoadState') == 'loaded' and properties.get('ActiveState') in ('active', 'activating', 'deactivating')
    owned = owned and properties.get('Transient') == 'yes' and properties.get('DropInPaths') == ''
    owned = owned and (' ' + program + ' monitor ') in properties.get('ExecStart', '')
    if not owned:
        raise Unavailable('The monitor unit does not match this app; it was preserved.', 'monitor_runtime_not_owned')
    command(['stop', unit])
    if command(['show', '-p', 'ActiveState', '--value', unit]) not in ('inactive', 'failed'):
        raise Unavailable('The owned monitor has not stopped.', 'monitor_runtime_still_active')
    return 0


if __name__ == '__main__':
    from lib.bluetooth.cli import guarded
    if len(sys.argv) == 4 and sys.argv[1] == 'remove-runtime':
        sys.exit(guarded(stop_owned, sys.argv[2], sys.argv[3]))
    print('Internal usage: advertisement_watch.py remove-runtime BACKEND APP_PATH', file=sys.stderr)
    sys.exit(2)
