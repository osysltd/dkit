"""Run the actual Android installer only against private ordinary files."""
import gzip
import hashlib
import os
import pathlib
import re
import shutil
import struct
import subprocess
import tarfile
import tempfile

SOURCE = pathlib.Path(__file__).resolve().parents[2] / 'install-droidian.sh'


def put(path, data, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(data) if isinstance(data, (bytes, bytearray)) else data.encode())
    if executable:
        path.chmod(0o755)


def fixture(base, root_num=9, data_num=10):
    blk, sys, dl, bootset = (base / n for n in ('block', 'sys', 'download', 'menu'))
    (blk / 'by-name').mkdir(parents=True)
    dl.mkdir(parents=True)
    (bootset / 'test').mkdir(parents=True)
    put(bootset / 'db/entries/test.conf', 'title Ubuntu Touch\nlinux test/zImage\ninitrd test/initrd.cpio.gz\noptions replaceme\n')
    put(blk / 'mmcblk0', bytes(2048))
    put(blk / 'mmcblk0p1', bytes(2048))
    put(blk / 'mmcblk1p1', bytes(2048))
    (blk / 'by-name/userdata').symlink_to('../mmcblk1p1')
    put(blk / f'mmcblk0p{root_num}', bytes(512) + b'LABELONE\ndroidian {\ndroidian-rootfs {\n' + bytes(1480))
    put(blk / f'mmcblk0p{data_num}', b'X' * 2048)
    actual = sys / 'devices/block/mmcblk0'
    put(actual / 'removable', '1\n')
    put(actual / 'size', '262144\n')
    for num, start, length in [(1, 2048, 2048), (root_num, 4096, 61440), (data_num, 65536, 196575)]:
        put(actual / f'mmcblk0p{num}/start', f'{start}\n')
        put(actual / f'mmcblk0p{num}/size', f'{length}\n')
    (sys / 'class/block').mkdir(parents=True)
    (sys / 'class/block/mmcblk0').symlink_to(actual)
    put(sys / 'devices/block/mmcblk1/removable', '0\n')
    devices = [('mmcblk0', '179:0', None), ('mmcblk1p1', '179:17', 1)]
    devices.extend((f'mmcblk0p{n}', f'179:{n}', n) for n in (1, root_num, data_num))
    for name, dev, part in devices:
        if name == 'mmcblk0':
            target = actual
        else:
            target = (actual / name) if name.startswith('mmcblk0') else (sys / 'devices/block/mmcblk1' / name)
            target.mkdir(parents=True, exist_ok=True)
            (sys / f'class/block/{name}').symlink_to(target)
        put(target / 'dev', dev + '\n')
        if part:
            put(sys / f'class/block/{name}/partition', str(part) + '\n')
            label = 'userdata' if name == 'mmcblk1p1' else 'userdata_backup'
            put(target / 'uevent', f'DEVTYPE=partition\nPARTNAME={label}\n')
    kernel = gzip.compress(b'Linux version 5.10.168-volla-vidofnir fixture\n')
    boot = bytearray(4096)
    boot[:8] = b'ANDROID!'
    for at, val in [(8, len(kernel)), (12, 4), (40, 4)]:
        struct.pack_into('<I', boot, at, val)
    boot += kernel + bytes((-len(kernel)) % 4096) + b'ramd'
    vboot = bytearray(4096)
    vboot[:8] = b'VNDRBOOT'
    for at, val in [(8, 4), (12, 4096), (24, 4), (2096, 2128)]:
        struct.pack_into('<I', vboot, at, val)
    vboot += b'vrd!'
    vendor = bytearray(2048)
    vendor[1080:1082] = b'\x53\xef'
    for name, data in [('boot.img', boot), ('vendor_boot.img', vboot), ('vendor.img', vendor)]:
        put(dl / name, data)
    script = SOURCE.read_text()
    pins = {'BOOT_SHA256': hashlib.sha256(boot).hexdigest(), 'VBOOT_SHA256': hashlib.sha256(vboot).hexdigest(),
            'VENDOR_SHA256': hashlib.sha256(vendor).hexdigest(), 'VENDOR_BYTES': str(len(vendor))}
    for key, value in pins.items():
        script = re.sub(r'^' + key + r'=.*$', key + '=' + value, script, flags=re.M)
    put(base / 'installer.sh', script)
    bin = base / 'bin'
    put(bin / 'mkfifo', '#!/bin/sh\necho blocked > "$BOOTSET/fifo-attempt"\nexit 1\n', True)
    put(bin / 'blockdev', '#!/bin/sh\n[ "$SIZE_ERROR" != yes ] || exit 1\nprintf "%s\\n" "${CAPACITY-2048}"\n[ "$SIZE_ERROR" != plausible ]\n', True)
    put(bin / 'getprop', '#!/bin/sh\necho fixture\n', True)
    put(bin / 'dd', '#!/bin/sh\ncase "$*" in *"of=$TARGET"*) [ "$FAIL_RAW" != yes ] || exit 1;; esac\nexec /usr/bin/dd "$@"\n', True)
    put(bin / 'sha256sum', '#!/bin/sh\nif [ $# = 0 ] && [ "$FAIL_READBACK" = yes ]; then cat >/dev/null; exit 1; fi\nexec /usr/bin/sha256sum "$@"\n', True)
    put(bin / 'sync', '#!/bin/sh\nn=$(cat "$SYNCS" 2>/dev/null || echo 0); n=$((n+1)); echo "$n" > "$SYNCS"\n[ "$n" != "$FAIL_SYNC" ]\n', True)
    put(bin / 'df', f'#!/bin/sh\necho "Filesystem 1K-blocks Used Available Use% Mounted"\necho "{blk}/mmcblk0p1 999999 1 999998 1% {bootset}"\n', True)
    env = dict(os.environ, PATH=str(bin) + ':' + os.environ['PATH'], DROIDIAN_TEST_BLK=str(blk),
               DROIDIAN_TEST_SYS=str(sys), DROIDIAN_TEST_DL=str(dl), BOOTSET=str(bootset),
               TARGET=str(blk / f'mmcblk0p{data_num}'), SYNCS=str(base / 'sync-count'))
    args = ['dash', str(base / 'installer.sh'), 'test', str(dl / 'boot.img'),
            str(dl / 'vendor_boot.img'), str(dl / 'logo.bin'), str(root_num), str(data_num)]
    return blk, env, args


def bundle(base, files, space=4194304):
    inputs = base / 'download'
    archive = inputs / 'dkit.tar.gz'
    with tarfile.open(archive, 'w:gz', format=tarfile.USTAR_FORMAT) as tar:
        for name, data in files.items():
            path = base / 'bundle' / name
            put(path, data)
            os.utime(path, (1700000000, 1700000000))
            tar.add(path, name)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    put(inputs / 'dkit.tar.gz.manifest', f'sha256 {digest}\nspace {space}\n')
    return archive


def deny_directory_renames(base):
    put(base / 'bin/mv', '''#!/bin/sh
for source; do
    case "$source" in -*|'') continue;; esac
    if [ -d "$source" ]; then
        echo "mv: bad '$source': Permission denied" >&2
        exit 1
    fi
    break
done
exec /usr/bin/mv "$@"
''', True)


files = {'tools/install.sh': b'tools installer',
         'drivers/wlan_mt6789/wlan_mt6789_monitor.ko': b'driver 5.10.168-volla-vidofnir fixture'}
ramdisks = []
for packaged in (False, True):
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base)
        if packaged:
            archive = bundle(base, files)
            deny_directory_renames(base)
            put(base / 'bin/tar', '''#!/bin/sh
for option; do
    case "$option" in -m|-[!-]*m*) exec /usr/bin/tar "$@";; esac
done
/usr/bin/tar "$@" || exit $?
echo 'tar: settime 1700000000 tools/install.sh: Permission denied' >&2
exit 1
''', True)
        else:
            driver = base / 'download' / next(name for name in files if name.startswith('drivers/'))
            put(driver, files[driver.relative_to(base / 'download').as_posix()])
            os.utime(driver, (1700000000, 1700000000))
        result = subprocess.run(args, env=env, capture_output=True, text=True)
        assert result.returncode == 0 and 'Done:' in result.stdout, (result.stdout, result.stderr)
        report = base / 'download/install-droidian.log'
        assert report.is_file(), 'the installer must write install-droidian.log in Download'
        assert 'Done: Droidian was added to the boot menu' in report.read_text()
        menu = base / 'menu'
        config = dict(line.split(maxsplit=1) for line in (menu / 'db/entries/test.conf').read_text().splitlines())
        ramdisks.append((menu / config['initrd']).read_bytes())
        assert b'x23-wlan.ko.gz' in ramdisks[-1], result.stdout
        assert b'tools/install.sh' not in ramdisks[-1] and b'dkit.tar.gz' not in ramdisks[-1]
        payload = menu / 'test/dkit'
        if packaged:
            assert (payload / 'tools/install.sh').is_file(), 'dkit must be extracted beside the boot assets'
            assert (payload / 'tools/install.sh').stat().st_mtime != 1700000000
            assert {path.relative_to(payload).as_posix(): path.read_bytes()
                    for path in payload.rglob('*') if path.is_file()} == files
            assert archive.is_file() and not list(menu.rglob(archive.name))
        else:
            assert not payload.exists()
assert ramdisks[0] == ramdisks[1], 'bundling dkit changes initrd for the same drivers'
print('dkit is extracted to its ROM directory and the initrd matches the same separately supplied drivers')


for fault, message in (
    ('missing_archive', 'missing or linked Download/dkit.tar.gz'),
    ('linked_archive', 'missing or linked Download/dkit.tar.gz'),
    ('missing_manifest', 'missing or linked Download/dkit.tar.gz.manifest'),
    ('linked_manifest', 'missing or linked Download/dkit.tar.gz.manifest'),
    ('bad_digest', 'invalid dkit bundle manifest'),
    ('bad_space', 'invalid dkit bundle manifest'),
    ('extra_field', 'invalid dkit bundle manifest'),
    ('wrong_hash', 'does not match Download/dkit.tar.gz.manifest'),
    ('space', 'insufficient boot volume space'),
    ('extract', 'cannot extract dkit.tar.gz'),
    ('existing', 'dkit already exists'),
    ('activation', 'cannot activate the verified entry'),
):
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base)
        archive = bundle(base, files, space=10**10 if fault == 'space' else 4194304)
        manifest = archive.with_name('dkit.tar.gz.manifest')
        payload = base / 'menu/test/dkit'
        if fault == 'missing_archive':
            archive.unlink()
        elif fault == 'missing_manifest':
            manifest.unlink()
        elif fault in ('linked_archive', 'linked_manifest'):
            path = archive if fault == 'linked_archive' else manifest
            target = base / 'linked-input'
            path.rename(target)
            path.symlink_to(target)
        elif fault == 'bad_digest':
            put(manifest, 'sha256 not-a-checksum\nspace 4194304\n')
        elif fault == 'bad_space':
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            put(manifest, f'sha256 {digest}\nspace 0\n')
        elif fault == 'extra_field':
            put(manifest, manifest.read_text() + 'space 1\n')
        elif fault == 'wrong_hash':
            put(archive, archive.read_bytes() + b'mismatched archive')
        elif fault == 'extract':
            put(base / 'bin/tar', '#!/bin/sh\n/usr/bin/tar "$@"\nexit 1\n', True)
        elif fault == 'existing':
            put(payload / 'mine', 'preserve')
        elif fault == 'activation':
            env['FAIL_SYNC'] = '4'
        before = (blk / 'mmcblk0p10').read_bytes()
        result = subprocess.run(args, env=env, capture_output=True, text=True)
        assert result.returncode and message in result.stdout, (fault, result.stdout, result.stderr)
        assert not list((base / 'menu/test').glob('droidian.*')), fault
        if fault == 'existing':
            assert (payload / 'mine').read_text() == 'preserve'
        else:
            assert not payload.exists(), fault
        if fault == 'activation':
            assert not (base / 'menu/db/entries/test.conf').exists()
        else:
            assert (blk / 'mmcblk0p10').read_bytes() == before, fault
            assert (base / 'menu/db/entries/test.conf').is_file(), fault
print('Bundle checks reject unsafe publication, preserve existing data and clean partial extraction and activation')


with tempfile.TemporaryDirectory() as folder:
    base = pathlib.Path(folder)
    blk, env, args = fixture(base)
    other = base / 'menu/db/entries/.test.droidian-new'
    put(other, 'preserve')
    result = subprocess.run(args, env=env, capture_output=True, text=True)
    assert result.returncode and 'another menu transaction exists' in result.stdout
    assert other.exists() and other.read_text() == 'preserve', 'deleted another transaction'


def android_commands(base):
    bin = base / 'bin'
    put(bin / 'sm', '''#!/bin/sh
[ "$1" = list-disks ] || exit 1
if [ "$FAULT" = no_sd ]; then echo disk:8,0; else echo disk:179,0; fi
''', True)
    put(bin / 'stat', '''#!/bin/sh
case "$3" in
    "$BOOTSET") if [ "$FAULT" = wrong_menu ]; then echo 45826; else echo 45825; fi;;
    /data) if [ "$FAULT" = same_disk ]; then echo 45827; else echo 64769; fi;;
    */mmcblk0) echo b3:0;;
    */mmcblk0p3) if [ "$FAULT" = wrong_node ]; then echo b3:2; else echo b3:3; fi;;
    */mmcblk0p*) printf "b3:%x\\n" "${3##*p}";;
    *) exec /usr/bin/stat "$@";;
esac
''', True)
    put(bin / 'blockdev', '''#!/bin/sh
case "$2" in
    */mmcblk0p2) [ "$1" = --getsz ] || exit 1
        if [ "$FAULT" = wrong_capacity ]; then echo 61439; else echo 61440; fi;;
    */mmcblk0p3) if [ "$1" = --getsz ]; then echo $((END - 65535)); else echo $(((END - 65535) * 512)); fi;;
    *) exit 1;;
esac
''', True)
    put(bin / 'sgdisk', '''#!/bin/sh
set -eu
[ "$1" = "$DROIDIAN_TEST_BLK/mmcblk0" ]
if [ "$#" = 3 ] && [ "$2" = --print ] && [ "$3" = --verify ]; then
    echo "Disk $1: 262144 sectors, 128.0 MiB"
    echo "Sector size (logical/physical): 512/512 bytes"
    echo "Disk identifier (GUID): PRIVATE_GUID"
    if [ "$FAULT" = damaged ]; then echo 'Warning! Invalid main GPT header'; fi
    echo "First usable sector is 34, last usable sector is 262110"
    echo "Number  Start (sector)    End (sector)  Size       Code  Name"
    first=2048
    if [ "$FAULT" = moved ] && [ -f "$SYNCS" ]; then first=2049; fi
    echo "   1  $first  4095  1024.0 KiB  8301  abm_settings"
    echo "   2  4096  65535  30.0 MiB  8305"
    type=8302
    if [ "$FAULT" = wrong_type ] || { [ "$FAULT" = changed ] && [ -f "$SYNCS" ]; }; then type=0700; fi
    echo "   3  65536  $END  96.0 MiB  $type"
    if [ "$FAULT" = existing ]; then echo '   4  98304  262110  80.0 MiB  0700  ExistingData'; fi
    if [ "$FAULT" != broken ]; then echo 'No problems found. 2014 free sectors'; fi
    exit 0
fi
printf '%s\\n' "$*" > "$STATE/gpt-write-attempt"
exit 1
''', True)


for recovering, existing in ((False, False), (False, True), (True, False)):
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base, 2, 3)
        android_commands(base)
        (blk / 'by-name/userdata').unlink()
        env.update(DROIDIAN_TEST_SYS=str(base / 'hidden'), FAULT='existing' if existing else 'ok',
                   STATE=str(base), END='98303')
        boot = base / 'menu/test'
        conf = base / 'menu/db/entries/test.conf'
        inactive = conf.with_suffix('.conf.droidian-incomplete')
        put(conf, conf.read_text() + 'xpart 2:3\ndtb test/dtb.dtb\nlogo test/logo.bin\n')
        put(boot / 'existing-asset', 'preserve')
        put(boot / 'zImage', 'original kernel')
        put(base / 'download/logo.bin', 'fixture logo')
        bundle(base, files)
        deny_directory_renames(base)
        put(base / 'bin/mkfs.exfat', '#!/bin/sh\ntouch "$STATE/format-attempt"\nexit 1\n', True)
        if recovering:
            conf.rename(inactive)
            put(blk / 'mmcblk0p3', (base / 'download/vendor.img').read_bytes())
            env['FAIL_RAW'] = 'yes'
        protected = [blk / name for name in ('mmcblk0', 'mmcblk0p1', 'mmcblk0p2', 'mmcblk1p1')]
        if existing:
            data = blk / 'mmcblk0p4'
            put(data, 'personal files')
            protected.append(data)
        before = {path: path.read_bytes() for path in protected}
        result = subprocess.run(args, env=env, capture_output=True, text=True)
        attempt = base / 'gpt-write-attempt'
        assert not attempt.exists(), attempt.read_text() if attempt.exists() else ''
        assert not (base / 'format-attempt').exists()
        assert result.returncode == 0 and 'Done:' in result.stdout, (recovering, result.stdout, result.stderr)
        assert {path: path.read_bytes() for path in protected} == before
        assert (blk / 'mmcblk0p4').exists() == existing
        assert (blk / 'mmcblk0p3').read_bytes() == (base / 'download/vendor.img').read_bytes()
        assert (boot / 'existing-asset').read_text() == 'preserve'
        assert (boot / 'zImage').read_text() == 'original kernel'
        assert (boot / 'dkit/tools/install.sh').read_bytes() == files['tools/install.sh']
        assert ('Writing the drivers' in result.stdout) == (not recovering)
        assert not inactive.exists()
        config = dict(line.split(maxsplit=1) for line in conf.read_text().splitlines())
        assert config['xpart'] == '2:3' and config['options'] == 'datapart=/dev/mmcblk0p3'
        assert config['dtb'] == 'test/dtb.dtb'
        for key in ('linux', 'initrd'):
            asset = base / 'menu' / config[key]
            assert boot in asset.parents and asset.is_file() and asset.stat().st_size
        assert (base / 'menu' / config['logo']).read_text() == 'fixture logo'
print('Restricted asset publication and recovery preserve the existing directory and partitions')


for fault in ('ok', 'hidden_target', 'unreadable_link', 'internal', 'hidden_sd', 'same_disk', 'no_sd', 'wrong_node', 'wrong_type',
              'wrong_menu', 'wrong_capacity', 'changed', 'moved', 'broken', 'damaged'):
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base, 2, 3)
        android_commands(base)
        env.update(DROIDIAN_TEST_SYS=str(base / 'hidden'), FAULT=fault, STATE=str(base), END='262110')
        (blk / 'by-name/userdata').unlink()
        if fault in ('hidden_target', 'unreadable_link'):
            (blk / 'by-name/userdata').symlink_to('../sdc38')
        if fault == 'unreadable_link':
            put(base / 'bin/readlink', '''#!/bin/sh
case "$*" in *by-name/userdata*) exit 1;; esac
exec /usr/bin/readlink "$@"
''', True)
        if fault == 'hidden_sd':
            (blk / 'by-name/userdata').symlink_to('../mmcblk0p5')
        if fault == 'internal':
            (blk / 'by-name/userdata').symlink_to('../mmcblk0p3')
        result = subprocess.run(args, env=env, capture_output=True, text=True)
        report = (base / 'download/install-droidian.log').read_text()
        accepted = fault in ('ok', 'hidden_target', 'unreadable_link')
        assert (result.returncode == 0) == accepted, (fault, report, result.stderr)
        assert 'PRIVATE_GUID' not in report + result.stdout
        assert (blk / 'mmcblk1p1').read_bytes() == bytes(2048)
        if accepted:
            assert 'Done:' in report and 'GPT' in report
            assert not (base / 'menu/fifo-attempt').exists()
            assert (blk / 'mmcblk0p3').read_bytes() == (base / 'download/vendor.img').read_bytes()
        else:
            assert 'Storage check failed' in report and 'Done:' not in report
            assert (blk / 'mmcblk0p3').read_bytes() == b'X' * 2048
            if fault in ('changed', 'moved'):
                assert 'before driver write' in report
            if fault == 'hidden_sd':
                assert 'userdata link points to MMC storage' in report
                assert 'link visible, target unavailable' in report
            if fault == 'no_sd':
                assert '2 4096 65535 8305' in report and '3 65536 262110 8302' in report
print('Restricted Boot Manager verifies SD, menu, internal storage and stable GPT without sysfs')


for setting, value in [('SIZE_ERROR', 'yes'), ('SIZE_ERROR', 'plausible'), ('CAPACITY', ''), ('CAPACITY', '0'), ('CAPACITY', 'no'), ('CAPACITY', '99999999999999999999'), ('CAPACITY', '2047')]:
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base)
        before = (blk / 'mmcblk0p10').read_bytes()
        env[setting] = value
        result = subprocess.run(args, env=env, capture_output=True, text=True)
        assert result.returncode != 0, (setting, value, result.stdout)
        assert ('destination capacity' if value != '2047' else 'ut_data is too small') in result.stdout, result.stdout
        assert (blk / 'mmcblk0p10').read_bytes() == before, (setting, value, 'preflight wrote data')
        assert 'Done:' not in result.stdout, result.stdout
print('OS preflight rejects failed, malformed, zero and insufficient capacities without writes')

for capacity in ('2048', '2049', '3221225472'):
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base)
        env['CAPACITY'] = capacity
        if capacity == '3221225472':
            args[0] = shutil.which('mksh') or args[0]
            put(base / 'bin/df', '#!/bin/sh\necho Header\necho boot 4000000 1 3145728 1% /menu\n', True)
        result = subprocess.run(args, env=env, capture_output=True, text=True)
        assert result.returncode == 0 and 'Done:' in result.stdout, (result.stdout, result.stderr)
        assert (blk / 'mmcblk0p10').read_bytes() == (base / 'download/vendor.img').read_bytes()
        assert 'datapart=/dev/mmcblk0p10' in (base / 'menu/db/entries/test.conf').read_text()
print('OS exact and surplus capacity publish verified image and complete menu')

with tempfile.TemporaryDirectory() as folder:
    base = pathlib.Path(folder)
    blk, env, args = fixture(base)
    (blk / 'by-name/userdata').unlink()
    result = subprocess.run(args, env=env, capture_output=True, text=True)
    assert result.returncode == 0 and 'Done:' in result.stdout, (result.stdout, result.stderr)
    assert 'userdata verified through sysfs' in (base / 'download/install-droidian.log').read_text()
    assert (blk / 'mmcblk1p1').read_bytes() == bytes(2048)
    assert (blk / 'mmcblk0p10').read_bytes() == (base / 'download/vendor.img').read_bytes()

for has_label in (True, False):
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base, 2, 3)
        (blk / 'by-name/userdata').unlink()
        if not has_label:
            put(base / 'sys/class/block/mmcblk1p1/uevent', 'PARTNAME=other\nPARTUUID=PRIVATE_UUID\n')
            put(base / 'sys/class/block/mmcblk0p2/uevent', 'PARTNAME=ut\nSERIAL=PRIVATE_SERIAL\n')
            put(base / 'sys/class/block/mmcblk0p3/uevent', 'PARTNAME=ut_data\n')
        protected = [blk / name for name in ('mmcblk0p1', 'mmcblk0p2', 'mmcblk1p1')]
        before = [path.read_bytes() for path in protected]
        result = subprocess.run(args, env=env, capture_output=True, text=True)
        report = (base / 'download/install-droidian.log').read_text()
        assert [path.read_bytes() for path in protected] == before
        if has_label:
            assert result.returncode == 0 and 'Done:' in report, report
            assert 'Partition layout' not in report
            assert (blk / 'mmcblk0p3').read_bytes() == (base / 'download/vendor.img').read_bytes()
            assert 'datapart=/dev/mmcblk0p3' in (base / 'menu/db/entries/test.conf').read_text()
        else:
            assert result.returncode != 0 and 'no PARTNAME=userdata' in report, report
            assert (blk / 'mmcblk0p3').read_bytes() == b'X' * 2048
            for line in ('Partition layout', 'by-name/userdata: unavailable',
                         'mmcblk0p2 parent=mmcblk0 removable=1 start=4096 sectors=61440 PARTNAME=ut',
                         'mmcblk0p3 parent=mmcblk0 removable=1 start=65536 sectors=196575 PARTNAME=ut_data',
                         'mmcblk1p1 parent=mmcblk1 removable=0 start=? sectors=? PARTNAME=other'):
                assert line in report and line in result.stdout, (line, report)
            assert 'PRIVATE_' not in report + result.stdout
        digest = hashlib.sha256((base / 'installer.sh').read_bytes()).hexdigest()
        for line in (f'Installer SHA-256: {digest}', f'ut={blk}/mmcblk0p2 ut_data={blk}/mmcblk0p3'):
            assert line in report and line in result.stdout, (line, report)

diagnostics = {
    'missing_userdata': 'internal userdata missing or inaccessible',
    'two_labels': 'multiple PARTNAME=userdata partitions',
    'sd_label': 'internal userdata points to the selected SD disk',
    'removable_userdata': 'userdata parent is not confirmed non-removable',
    'alias_conflict': 'userdata link disagrees with sysfs',
    'unreadable_metadata': 'cannot read partition metadata',
    'lost_label': 'Storage check failed before driver write: internal userdata missing',
    'duplicate_device': 'ut and ut_data have the same device number',
    'wrong_parent': 'ut_data parent is mmcblk1, expected mmcblk0',
    'fixed_disk': 'mmcblk0/removable is 0, expected 1',
    'missing_dev': 'cannot read mmcblk1p1/dev',
    'wrong_number': 'mmcblk0p9/partition is 8, expected 9',
    'late_change': 'Storage check failed before driver write: mmcblk0/removable is 0, expected 1',
}
for fault in (*diagnostics, 'bad_rom', 'damaged_vendor', 'linked_vendor', 'missing_placeholder', 'foreign_lvm', 'same_partition', 'menu_partition', 'locked'):
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base)
        blocks = base / 'sys/class/block'
        if fault in ('missing_userdata', 'two_labels', 'sd_label', 'removable_userdata', 'unreadable_metadata', 'lost_label'):
            (blk / 'by-name/userdata').unlink()
            if fault in ('missing_userdata', 'sd_label'):
                put(blocks / 'mmcblk1p1/uevent', 'PARTNAME=userdata_other\n')
            if fault in ('sd_label', 'two_labels'):
                put(blocks / 'mmcblk0p1/uevent', 'PARTNAME=userdata\n')
            if fault == 'removable_userdata':
                put(base / 'sys/devices/block/mmcblk1/removable', '1\n')
            if fault == 'unreadable_metadata':
                (blocks / 'mmcblk0p1/uevent').unlink()
            if fault == 'lost_label':
                put(base / 'bin/sync', '#!/bin/sh\necho PARTNAME=other > "$DROIDIAN_TEST_SYS/class/block/mmcblk1p1/uevent"\n', True)
        elif fault == 'alias_conflict':
            (blk / 'by-name/userdata').unlink()
            (blk / 'by-name/userdata').symlink_to('../mmcblk0p1')
        elif fault == 'duplicate_device':
            put(base / 'sys/devices/block/mmcblk0/mmcblk0p10/dev', '179:9\n')
        elif fault == 'wrong_parent':
            link = base / 'sys/class/block/mmcblk0p10'
            link.unlink()
            foreign = base / 'sys/devices/block/mmcblk1/mmcblk0p10'
            put(foreign / 'partition', '10\n')
            put(foreign / 'uevent', 'PARTNAME=ut_data\n')
            put(foreign / 'dev', '179:10\n')
            link.symlink_to(foreign)
        elif fault == 'fixed_disk':
            put(base / 'sys/class/block/mmcblk0/removable', '0\n')
        elif fault == 'missing_dev':
            (base / 'sys/class/block/mmcblk1p1/dev').unlink()
        elif fault == 'wrong_number':
            put(base / 'sys/class/block/mmcblk0p9/partition', '8\n')
        elif fault == 'late_change':
            put(base / 'bin/sync', '#!/bin/sh\necho 0 > "$DROIDIAN_TEST_SYS/class/block/mmcblk0/removable"\n', True)
        elif fault == 'bad_rom':
            args[2] = '../test'
        elif fault == 'damaged_vendor':
            put(base / 'download/vendor.img', b'damaged')
        elif fault == 'linked_vendor':
            vendor = base / 'download/vendor.img'
            vendor.rename(base / 'outside-vendor.img')
            vendor.symlink_to(base / 'outside-vendor.img')
        elif fault == 'missing_placeholder':
            put(base / 'menu/db/entries/test.conf', 'title Ubuntu\noptions no-placeholder\n')
        elif fault == 'foreign_lvm':
            put(blk / 'mmcblk0p9', bytes(512) + b'LABELONE\nforeign {\nroot {\n')
        elif fault == 'same_partition':
            args[-1] = '9'
        elif fault == 'menu_partition':
            args[-1] = '1'
        else:
            (base / 'menu/.droidian-install.lock').mkdir()
        before = (blk / 'mmcblk0p10').read_bytes()
        result = subprocess.run(args, env=env, capture_output=True, text=True)
        assert result.returncode != 0 and 'Done:' not in result.stdout, (fault, result.stdout)
        assert (blk / 'mmcblk0p10').read_bytes() == before, fault
        if fault in diagnostics:
            report = (base / 'download/install-droidian.log').read_text()
            assert diagnostics[fault] in report and diagnostics[fault] in result.stdout, (fault, report)
            assert report.count('Partition layout') == 1
            if fault == 'unreadable_metadata':
                assert 'PARTNAME=?' in report
                assert 'PARTNAME=userdata\n' in report
        if fault == 'locked':
            assert (base / 'menu/.droidian-install.lock').is_dir()
print('OS rejects ambiguous identities, images and menu metadata without raw writes')

for setting, value in [('FAIL_RAW', 'yes'), ('FAIL_READBACK', 'yes'), ('FAIL_SYNC', '4')]:
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base)
        put(base / 'menu/test/existing-asset', 'preserve')
        env[setting] = value
        result = subprocess.run(args, env=env, capture_output=True, text=True)
        assert result.returncode != 0 and 'Done:' not in result.stdout, (setting, result.stdout)
        assert not (base / 'menu/db/entries/test.conf').exists(), (setting, 'incomplete entry stayed active')
        assert (base / 'menu/db/entries/test.conf.droidian-incomplete').exists()
        assert (base / 'menu/test/existing-asset').read_text() == 'preserve'
        assert not list((base / 'menu/test').glob('droidian.*'))
print('OS raw write, readback and activation failures keep entries inactive and preserve former assets')

for fault in ('reader', 'short', 'corrupt', 'mismatch', 'conflict', 'resume'):
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base, 2, 3)
        conf = base / 'menu/db/entries/test.conf'
        backup = conf.with_name('test.conf.droidian-incomplete')
        put(conf, conf.read_text() + 'xpart 2:3\n')
        put(base / 'bin/head', '''#!/bin/sh
if [ "$3" = "$TARGET" ]; then
    case "$FAULT" in
        reader) /usr/bin/head "$@"; exit 1;;
        short) exec /usr/bin/head -c 100 "$3";;
        corrupt) exec /usr/bin/head -c "$2" /dev/zero;;
    esac
fi
exec /usr/bin/head "$@"
''', True)
        env['FAULT'] = fault if fault in ('reader', 'short', 'corrupt') else 'reader'
        r = subprocess.run(args, env=env, capture_output=True, text=True)
        assert r.returncode != 0 and 'driver readback' in r.stdout, r.stdout
        assert not conf.exists() and backup.is_file()
        assert not (base / 'menu/fifo-attempt').exists()
        env.update(FAULT='', FAIL_RAW='yes')
        if fault == 'mismatch':
            put(backup, backup.read_text().replace('2:3', '2:4'))
        if fault == 'conflict':
            put(conf, 'preserve')
        if fault == 'corrupt':
            put(blk / 'mmcblk0p3', b'bad data')
        before = (blk / 'mmcblk0p3').read_bytes()
        r = subprocess.run(args, env=env, capture_output=True, text=True)
        assert (blk / 'mmcblk0p3').read_bytes() == before
        if fault in ('mismatch', 'conflict', 'corrupt'):
            assert r.returncode != 0 and backup.exists() and 'Done:' not in r.stdout
            assert conf.read_text() == 'preserve' if fault == 'conflict' else not conf.exists()
        else:
            assert r.returncode == 0 and 'Writing the drivers' not in r.stdout, r.stdout
            assert 'datapart=/dev/mmcblk0p3' in conf.read_text() and not backup.exists()
print('No FIFO required, read errors block activation and matching inactive entries resume without raw writes')
