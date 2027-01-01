"""Exercise embedded first-boot helpers with ordinary private fixture files."""
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tarfile
import tempfile

SOURCE = (pathlib.Path(__file__).resolve().parents[2] / 'install-droidian.sh').read_text()


def helper(name):
    match = re.search(r'add x23/usr/local/sbin/' + name + r' "\$PROG" \'(.*?)\'\n', SOURCE, re.S)
    assert match, name
    return match[1]


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o700)


with tempfile.TemporaryDirectory() as temporary:
    base = pathlib.Path(temporary)
    script = base / 'backup.py'
    put(script, helper('dkit-backup'))
    root = base / 'root'
    put(root / 'proc/bootconfig', 'androidboot.serialno = "AB12"\n')
    put(root / 'proc/cmdline', 'quiet splash\n')
    for role in ('nvram', 'nvdata', 'nvcfg'):
        put(root / 'dev/disk/by-partlabel' / role, role)
    def run(action='capture'):
        return subprocess.run([sys.executable, str(script), action, str(root)], capture_output=True, text=True)
    r = run()
    assert r.returncode == 0, r.stderr
    assert (run('status').returncode, run('status').stdout.strip()) == (0, 'verified')
    archive = root / 'var/lib/dkit/backup/AB12/backup.tar.gz'
    original = archive.read_bytes()
    state = root / 'var/lib/dkit/first-boot'
    state.mkdir()
    assert run('boot').returncode == 0
    assert run('boot').stdout.strip() == ''
    assert archive.stat().st_mode & 0o777 == 0o600
    with tarfile.open(archive) as tf:
        manifest = json.load(tf.extractfile('manifest.json'))
        assert tf.extractfile('nvdata.img').read() == b'nvdata'
        assert manifest['members']['persist'] == {'state': 'absent'}
        original_members = {m.name: tf.extractfile(m).read() for m in tf}
    for kind in ('checksum', 'wrong_device', 'missing', 'duplicate', 'traversal', 'unsafe_mode'):
        content = dict(original_members)
        m = json.loads(content['manifest.json'])
        if kind == 'checksum':
            content['nvdata.img'] = b'BADBAD'
        elif kind == 'wrong_device':
            m['device'] = '0' * 64
        elif kind == 'missing':
            del content['nvram.img']
        content['manifest.json'] = json.dumps(m).encode()
        with tarfile.open(archive, 'w:gz') as tf:
            for name, value in content.items():
                entry = tarfile.TarInfo(name)
                entry.size = len(value)
                tf.addfile(entry, io.BytesIO(value))
            if kind in ('duplicate', 'traversal'):
                entry = tarfile.TarInfo('nvram.img' if kind == 'duplicate' else '../outside')
                entry.size = 1
                tf.addfile(entry, io.BytesIO(b'x'))
        archive.chmod(0o644 if kind == 'unsafe_mode' else 0o600)
        assert run('verify').returncode != 0, kind
        outcome = run('status')
        expected = 'wrong_device' if kind == 'wrong_device' else 'unsafe_permissions' if kind == 'unsafe_mode' else 'corrupt'
        assert outcome.returncode == 1 and outcome.stdout.strip() == expected, (kind, outcome.stdout)
    archive.write_bytes(original)
    archive.chmod(0o600)
    put(root / 'dev/disk/by-partlabel/nvdata', 'changed')
    assert run().returncode == 0 and archive.read_bytes() == original
    damaged = original[:-10]
    archive.write_bytes(damaged)
    assert run('verify').returncode != 0
    assert run('boot').returncode != 0 and archive.read_bytes() == damaged
    assert run().returncode != 0 and archive.read_bytes() == damaged
    archive.write_bytes(original)
    put(root / 'proc/cmdline', 'androidboot.serialno=CD34')
    assert run().returncode != 0
    assert 'AB12' not in run().stderr and 'CD34' not in run().stderr
    put(root / 'proc/bootconfig', '')
    put(root / 'proc/cmdline', 'quiet')
    assert run().returncode != 0
    assert run('status').returncode == 2 and run('status').stdout.strip() == 'identity_unknown'
    assert not (root / 'var/lib/dkit/backup/unknown').exists()
    put(root / 'proc/bootconfig', 'androidboot.serialno = "EF56"')
    (root / 'dev/disk/by-partlabel/nvram').unlink()
    assert run().returncode != 0
    assert run('status').returncode == 1 and run('status').stdout.strip() == 'missing'
    assert not (root / 'var/lib/dkit/backup/EF56/backup.tar.gz').exists()
    for bad in ('androidboot.serialno = "A B"', 'androidboot.serialno="AB12', 'androidboot.serialno=""', 'androidboot.serialno="../outside"'):
        put(root / 'proc/bootconfig', bad)
        assert run('status').returncode == 2, bad
    put(root / 'proc/bootconfig', 'androidboot.serialno\t=\t"EF56"')
    assert run('identity').stdout.strip() == 'EF56'
print('Backup verifies manifests and identities, preserves existing data and rejects missing mandatory roles')

with tempfile.TemporaryDirectory() as temporary:
    base = pathlib.Path(temporary)
    script = base / 'wait.sh'
    put(script, helper('dkit-wait-sim'))
    put(base / 'clock', '0')
    put(base / 'bin/awk', '#!/bin/sh\ncat "$CLOCK"\n')
    put(base / 'bin/gdbus', '''#!/bin/sh
echo "$*" >> "$CALLS"
n=$(cat "$CLOCK"); echo $((n + DELAY)) > "$CLOCK"
printf '%s\n' "$ANSWER"
exit "${STATUS:-0}"
''')
    put(base / 'bin/sleep', '#!/bin/sh\nn=$(cat "$CLOCK"); echo $((n + 500)) > "$CLOCK"\n')
    env = dict(os.environ, PATH=str(base / 'bin') + ':' + os.environ['PATH'], CLOCK=str(base / 'clock'), CALLS=str(base / 'calls'))
    for delay, answer, status in [(0, "({'Present': <true>, 'PinRequired': <'pin'>},)", '0'), (2000, '', '1'), (0, "({'Present': <false>},)", '0')]:
        put(base / 'clock', '0')
        env.update(DELAY=str(delay), ANSWER=answer, STATUS=status)
        r = subprocess.run(['dash', str(script)], env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert int((base / 'clock').read_text()) <= 20000, r.stdout
        assert ('SIM card ready' in r.stdout) == bool(answer and 'true' in answer), r.stdout
print('SIM helper includes command delays in one bounded monotonic budget')


def setup_fixture(base, failure=''):
    root = base / 'root'
    bin = base / 'bin'
    put(root / 'proc/bootconfig', 'androidboot.serialno="AB12"')
    put(root / 'proc/cmdline', 'quiet')
    put(root / 'etc/flash-bootimage/99-volla-multiboot.conf', 'FLASH_BOOTIMAGE=no\n')
    for role in ('nvram', 'nvdata', 'nvcfg'):
        put(root / 'dev/disk/by-partlabel' / role, role)
    put(root / 'dev/mmcblk0p9', 'pv')
    actual = root / 'sys/devices/block/mmcblk0'
    put(actual / 'removable', '0')
    put(actual / 'device/type', 'SD\n')
    put(actual / 'device/cid', 'test-card\n')
    put(actual / 'mmcblk0p9/partition', '9')
    (root / 'sys/class/block').mkdir(parents=True)
    (root / 'sys/class/block/mmcblk0').symlink_to(actual)
    (root / 'sys/class/block/mmcblk0p9').symlink_to(actual / 'mmcblk0p9')
    put(root / 'dev/dm-0', 'lv')
    (root / 'dev/droidian').mkdir()
    (root / 'dev/droidian/droidian-rootfs').symlink_to('../dm-0')
    put(root / 'usr/local/sbin/dkit-backup', helper('dkit-backup'))
    body = helper('dkit-setup')
    body = re.sub(r'/(?:var/lib/|usr/lib/|lib/systemd/|etc/|sys/|dev/droidian/|dev/mmcblk0p)', lambda m: str(root) + m[0], body)
    body = re.sub(r'/usr/local/sbin/dkit-backup (capture|boot)',
                  lambda m: str(root / 'usr/local/sbin/dkit-backup') + ' ' + m[1] + ' ' + str(root), body)
    put(base / 'setup.sh', body)
    put(base / 'extents', '5')
    put(base / 'pvsize', '536870912' if failure == 'pvresize' else '1072693248')
    put(base / 'physical', '1073741824')
    put(base / 'blocks', '1000')
    put(base / 'holds', '')
    put(root / 'var/lib/halium/requires-lvm-resize', '')
    common = '#!/bin/sh\necho "${0##*/} $*" >> "$CALLS"\n[ "$FAIL" != "${0##*/}" ] || exit 1\n'
    commands = {
        'uname': 'echo 5.10.168-volla-vidofnir\n',
        'dpkg-query': 'echo "installed linux-image-5.10.168-volla-vidofnir"\n',
        'apt-mark': 'if [ "$1" = showhold ]; then cat "$STATE/holds"; else shift; printf "%s\\n" "$@" > "$STATE/holds"; fi\n',
        'pvs': 'case "$*" in *pv_size*) cat "$STATE/pvsize";; *) echo "$ROOT/dev/mmcblk0p9";; esac\n',
        'lvs': 'echo droidian\n',
        'findmnt': 'echo "$ROOT/dev/droidian/droidian-rootfs"\n',
        'blockdev': 'case "$*" in *mmcblk0p*) cat "$STATE/physical";; *) echo 1073741824;; esac\n',
        'vgs': 'cat "$STATE/extents"\n',
        'lvextend': 'echo 0 > "$STATE/extents"\n',
        'pvresize': 'echo 1072693248 > "$STATE/pvsize"\n',
        'stat': 'case "$*" in *%b*) cat "$STATE/blocks";; *%S*) echo 4096;; *) exec /usr/bin/stat "$@";; esac\n',
        'glib-compile-schemas': 'exit 0\n',
        'depmod': 'exit 0\n',
    }
    for name, tail in commands.items():
        put(bin / name, common + tail)
    put(root / 'usr/lib/systemd/systemd-growfs', common + 'echo 262144 > "$STATE/blocks"\n')
    env = dict(os.environ, PATH=str(bin) + ':' + os.environ['PATH'], ROOT=str(root), STATE=str(base), CALLS=str(base / 'calls'), FAIL=failure)
    return root, env, ['dash', str(base / 'setup.sh')]


for failure in ('', 'pvs', 'lvs', 'findmnt', 'vgs', 'lvextend', 'systemd-growfs', 'blockdev', 'pvresize'):
    with tempfile.TemporaryDirectory() as temporary:
        base = pathlib.Path(temporary)
        root, env, command = setup_fixture(base, failure)
        r = subprocess.run(command, env=env, capture_output=True, text=True)
        assert r.returncode == 0, (failure, r.stderr)
        ready = root / 'var/lib/dkit/first-boot/ready'
        assert ready.exists() == (not failure), (failure, r.stdout, r.stderr, (base / 'calls').read_text())
        assert (root / 'var/lib/halium/requires-lvm-resize').exists() == bool(failure)
        assert (root / 'var/lib/dkit/backup/AB12/backup.tar.gz').exists(), (failure, r.stdout, r.stderr)
        assert (ready.parent / 'held').exists(), (failure, r.stdout, r.stderr)
        if not failure:
            calls = (base / 'calls').read_text()
            r = subprocess.run(command, env=env, capture_output=True, text=True)
            later = (base / 'calls').read_text()[len(calls):]
            assert r.returncode == 0 and ready.exists()
            assert 'lvextend' not in later and 'systemd-growfs' not in later and 'apt-mark hold ' not in later, later
            assert not any(line.startswith(('pvs ', 'lvs ', 'vgs ')) for line in later.splitlines()), later
            assert later.count('apt-mark showhold') == 1, later
            calls += later
            r = subprocess.run(command, env=env, capture_output=True, text=True)
            later = (base / 'calls').read_text()[len(calls):]
            assert r.returncode == 0 and 'calibration backup verified' not in r.stdout
            calls += later
            (root / 'var/lib/halium/requires-lvm-resize').touch()
            r = subprocess.run(command, env=env, capture_output=True, text=True)
            later = (base / 'calls').read_text()[len(calls):]
            assert r.returncode == 0 and 'pvs ' in later and 'vgs ' in later, later
            calls += later
            put(base / 'physical', '1074790400')
            r = subprocess.run(command, env=env, capture_output=True, text=True)
            later = (base / 'calls').read_text()[len(calls):]
            assert r.returncode == 0 and 'pvs ' in later and 'vgs ' in later, later

for card_type in ('MMC', None):
    with tempfile.TemporaryDirectory() as temporary:
        base = pathlib.Path(temporary)
        root, env, command = setup_fixture(base)
        disk = root / 'sys/devices/block/mmcblk0'
        put(disk / 'removable', '1')
        if card_type is None:
            (disk / 'device/type').unlink()
        else:
            put(disk / 'device/type', card_type + '\n')
        put(base / 'pvsize', '536870912')
        r = subprocess.run(command, env=env, capture_output=True, text=True)
        assert r.returncode == 0, (card_type, r.stderr)
        assert 'root growth refused: mmcblk0 is not identified as an SD card' in r.stdout
        assert not (root / 'var/lib/dkit/first-boot/ready').exists(), card_type
        assert (root / 'var/lib/halium/requires-lvm-resize').exists(), card_type
        calls = (base / 'calls').read_text().splitlines()
        assert not any(line.startswith(('pvresize ', 'lvextend ', 'systemd-growfs ')) for line in calls), calls
print('First boot grows verified SD roots, rejects other cards, and preserves independent backup and holds')
