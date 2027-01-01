"""Run passive Doctor checks and publish summaries for the graphical session."""

import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from uuid import uuid4


STATE = Path('/var/lib/dkit/doctor-monitor')
REPORT = STATE / 'status.json'
DKIT = Path(__file__).resolve().parents[2] / 'dkit.sh'
OS = 'org.freedesktop.Notifications'
OBJECT = '/org/freedesktop/Notifications'
LEVELS = {'FAIL': 'fault', 'WARN': 'warning', 'UNKNOWN': 'incomplete'}

# Only fixed text is published. Doctor's terminal output can contain local paths,
# connection names and other details that do not belong on a lock screen.
FINDINGS = (
    ('storage.space', r'Only [0-9]+ MB are free', 'Root filesystem is low on space.'),
    ('storage.space-check', r'Root filesystem space', 'Root filesystem space could not be checked.'),
    ('storage.errors', r'[0-9]+ errors of the SD card', 'The kernel reported SD card or ext4 errors.'),
    ('system.services', r'Services that failed', 'A system service has failed.'),
    ('system.service-check', r'Failed-service inventory', 'System services could not be checked.'),
    ('system.kernel', r'The kernel reported', 'The kernel reported serious errors.'),
    ('system.log-check', r'Kernel log could not be read', 'The kernel log could not be read.'),
    ('system.crash-collector', r'Kernel crashes are not saved', 'The crash collector is unavailable.'),
    ('system.crash-count', r'[0-9]+ kernel crashes you have not looked at', 'There are unread kernel crash logs.'),
    ('system.crash-check', r'(New kernel-crash count|Crash count)', 'Saved kernel crashes could not be checked.'),
    ('boot.ext4', r'The abm_settings ext4 filesystem has errors', 'The Boot Manager SD filesystem has errors.'),
    ('boot.kernel', r'The Droidian kernel SHA-256 differs', 'The Droidian boot kernel has an unexpected checksum.'),
    ('boot.assets', r'(Boot Manager files|A Boot Manager file|The Droidian boot entry|Exactly one Droidian entry)',
     'Droidian boot files are missing, unreadable or invalid.'),
    ('boot.generation', r'.*Droidian boot assets differ', 'Boot assets changed since the saved ABM snapshot.'),
    ('boot.archive', r'(The ABM |ABM |.*[Aa]rchive.*ABM)', 'The ABM backup is missing, invalid or could not be verified.'),
    ('boot.check', r'(SD operation|The abm_settings ext4 check)', 'The Boot Manager SD checks could not complete.'),
    ('backup.calibration', r'(Calibration backup|There is no copy of the partitions)',
     'The calibration backup is missing, invalid or could not be verified.'),
    ('kernel.drivers', r'(Kernel .* has no modules|USB Wi-Fi drivers|The built-in Wi-Fi driver is missing)',
     'A driver is missing or differs from the running kernel.'),
    ('kernel.protection', r'(Boot image|apt may update|Kernel package|No installed kernel)',
     'Kernel update safeguards need attention.'),
    ('radio.modem', r'(Modem: failed|No modem answers|More than one connection)', 'Mobile network setup needs attention.'),
    ('radio.local', r'(Bluetooth:|Wi-Fi:|Built-in Wi-Fi:)', 'Wi-Fi or Bluetooth needs attention.'),
    ('peripherals.usb', r'(The screen off power saver|Real-time tasks|USB real-time|[0-9]+ USB timeouts)',
     'USB or power-saver diagnostics need attention.'),
    ('peripherals.cards', r'(Smart card reader:|NFC:)', 'NFC or the smart-card service needs attention.'),
    ('tools.packages', r'(The files of the tools|Missing packages:|whad |mitmproxy |The client for)',
     'An installed dkit component needs attention.'),
    ('tools.data', r'Recordings:', 'The dkit recordings directory needs attention.'),
)


def load(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def save(path, data, mode=0o600):
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, sort_keys=True)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def observations(text, profile, code):
    found = {}
    for line in text.splitlines():
        match = re.match(r'^(FAIL|WARN|UNKNOWN)[: ]+\s*(.+)', line)
        if not match:
            continue
        level, message = match.groups()
        key, label = next(((key, label) for key, pattern, label in FINDINGS if re.match(pattern, message)),
                          (f'{profile}.other', 'Another Doctor check needs attention.'))
        if key not in found or ('FAIL', 'WARN', 'UNKNOWN').index(level) < found[key][0]:
            found[key] = (('FAIL', 'WARN', 'UNKNOWN').index(level), LEVELS[level], label)
    if code not in (0, 1, 2) or (code and not found):
        found[f'{profile}.run'] = (2, 'incomplete', 'The scheduled Doctor check did not complete.')
    return {key: {'level': level, 'label': label} for key, (_, level, label) in found.items()}


def is_quick(key):
    return key.startswith(('storage.', 'system.', 'quick.'))


def update(previous, found, profile, now):
    old = previous.get('issues', {})
    state = dict(old) if f'{profile}.run' in found else {
        key: item for key, item in old.items() if profile == 'quick' and not is_quick(key)}
    for key, item in found.items():
        before = old.get(key, {})
        same = before.get('level') == item['level']
        state[key] = dict(item, count=before['count'] + 1 if same else 1,
                          episode=before['episode'] if same else uuid4().hex)
    times = dict(previous.get('checked', {}), **{profile: now})
    return {'version': 1, 'checked': times, 'issues': state}


def run_check(profile):
    STATE.mkdir(parents=True, exist_ok=True, mode=0o755)
    with (STATE / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            result = subprocess.run([DKIT, 'doctor'], env=dict(os.environ, DKIT_DOCTOR_MONITOR=profile),
                                    capture_output=True, stdin=subprocess.DEVNULL, encoding='utf-8',
                                    errors='replace', timeout=360)
            found = observations(result.stdout + '\n' + result.stderr, profile, result.returncode)
        except (OSError, subprocess.TimeoutExpired):
            found = observations('', profile, 3)
        report = update(load(REPORT), found, profile, datetime.now().astimezone().isoformat(timespec='seconds'))
        save(REPORT, report, 0o644)
        print(f'Doctor {profile} check recorded {len(found)} findings.')
    return 0


def pending(report, delivered):
    return [item for item in report.get('issues', {}).values()
            if item['episode'] not in delivered and (item['level'] != 'incomplete' or item['count'] >= 2)]


def status():
    report = load(REPORT)
    if not report.get('checked'):
        print('No scheduled Doctor result yet.')
        return 2
    for profile, date in sorted(report['checked'].items()):
        print(f'{profile.title()} check: {date}')
    for item in report['issues'].values():
        print(f'{item["level"].upper()}: {item["label"]}')
    if not report['issues']:
        print('No findings in the completed checks.')
    return 0


def watch():
    from gi.repository import Gio, GLib

    cache = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'dkit'
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    sent = cache / 'doctor-notifications.json'
    delivered = set(load(sent).get('episodes', []))
    notification_id = 0
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def refresh(*_):
        nonlocal delivered, notification_id
        report = load(REPORT)
        current = report.get('issues', {})
        new = pending(report, delivered)
        active = {item['episode'] for item in current.values()}
        next_delivered = delivered & active
        try:
            if new:
                headline = 'Doctor found a problem' if any(item['level'] == 'fault' for item in new) else 'Doctor needs attention'
                body = '\n'.join(item['label'] for item in new[:3])
                if len(new) > 3:
                    body += f'\n{len(new) - 3} more findings in Doctor.'
                data = GLib.Variant('(susssasa{sv}i)', (
                    'dkit Doctor', notification_id, 'dialog-warning', headline, body,
                    ['default', 'Open Doctor status'],
                    {'desktop-entry': GLib.Variant('s', 'dkit-doctor')}, -1))
                response = bus.call_sync(OS, OBJECT, OS, 'Notify', data, GLib.VariantType.new('(u)'),
                                         Gio.DBusCallFlags.NO_AUTO_START, 3000, None)
                notification_id, = response.unpack()
                next_delivered.update(item['episode'] for item in new)
                print(f'Phosh accepted Doctor notification {notification_id} for {len(new)} new findings.', flush=True)
            elif notification_id and not active:
                bus.call_sync(OS, OBJECT, OS, 'CloseNotification', GLib.Variant('(u)', (notification_id,)),
                              None, Gio.DBusCallFlags.NO_AUTO_START, 3000, None)
                notification_id = 0
        except GLib.Error as error:
            print(f'Doctor notification delivery deferred: {error}', file=sys.stderr)
        if next_delivered != delivered:
            delivered = next_delivered
            try:
                save(sent, {'episodes': sorted(delivered)})
            except OSError as error:
                print(f'Could not persist Doctor notification acknowledgements: {error}', file=sys.stderr)

    def activated(_bus, _sender, _path, _interface, _member, data):
        identifier, action = data.unpack()
        if notification_id and identifier == notification_id and action == 'default':
            try:
                subprocess.Popen(['kgx', '--', str(DKIT), 'doctor', 'status', '--wait'])
            except OSError as error:
                print(f'Could not open Doctor status: {error}', file=sys.stderr)

    def vanished(*_):
        nonlocal notification_id
        notification_id = 0

    # Watch the directory because the report is replaced atomically. Watching
    # the parent also covers the report directory being created after login.
    report_monitor = None

    def report_changed(_monitor, file, other, _event):
        if any(path is not None and path.get_basename() == REPORT.name for path in (file, other)):
            refresh()

    def check_directory():
        nonlocal report_monitor
        if not STATE.is_dir():
            return True
        report_monitor = Gio.File.new_for_path(str(STATE)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
        report_monitor.connect('changed', report_changed)
        refresh()
        return False

    bus.signal_subscribe(OS, OS, 'ActionInvoked', OBJECT, None, Gio.DBusSignalFlags.NONE, activated)
    Gio.bus_watch_name_on_connection(bus, OS, Gio.BusNameWatcherFlags.NONE, refresh, vanished)
    if check_directory():
        GLib.timeout_add_seconds(10, check_directory)
    GLib.MainLoop().run()


if __name__ == '__main__':
    args = sys.argv[1:]
    if args == ['status']:
        sys.exit(status())
    if args == ['notify'] and os.geteuid() != 0:
        sys.exit(watch())
    if len(args) == 2 and args[0] == 'run' and args[1] in ('quick', 'full') and os.geteuid() == 0:
        sys.exit(run_check(args[1]))
    sys.exit(2)
