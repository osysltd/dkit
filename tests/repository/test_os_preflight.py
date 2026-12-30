"""Run the actual Android installer only against private ordinary files."""
import gzip
import hashlib
import os
import pathlib
import struct
import subprocess
import tempfile

SOURCE = pathlib.Path(__file__).resolve().parents[2] / 'install-droidian-x23.sh'


def put(path, data, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(data) if isinstance(data, (bytes, bytearray)) else data.encode())
    if executable:
        path.chmod(0o755)


def fixture(base):
    blk, sys, dl, bootset = (base / n for n in ('block', 'sys', 'download', 'menu'))
    (blk / 'by-name').mkdir(parents=True)
    (dl / 'droidian').mkdir(parents=True)
    (bootset / 'test').mkdir(parents=True)
    put(bootset / 'db/entries/test.conf', 'title Ubuntu Touch\nlinux test/zImage\ninitrd test/initrd.cpio.gz\noptions replaceme\n')
    put(blk / 'mmcblk0', bytes(2048))
    put(blk / 'mmcblk0p1', bytes(2048))
    put(blk / 'mmcblk1p1', bytes(2048))
    (blk / 'by-name/userdata').symlink_to('../mmcblk1p1')
    put(blk / 'mmcblk0p9', bytes(512) + b'LABELONE\ndroidian {\ndroidian-rootfs {\n' + bytes(1480))
    put(blk / 'mmcblk0p10', b'X' * 2048)
    actual = sys / 'devices/block/mmcblk0'
    put(actual / 'removable', '1\n')
    (sys / 'class/block').mkdir(parents=True)
    (sys / 'class/block/mmcblk0').symlink_to(actual)
    for name, dev, part in [('mmcblk0', '179:0', None), ('mmcblk0p1', '179:1', 1), ('mmcblk0p9', '179:9', 9), ('mmcblk0p10', '179:10', 10), ('mmcblk1p1', '179:17', 1)]:
        if name == 'mmcblk0':
            target = actual
        else:
            target = (actual / name) if name.startswith('mmcblk0') else (sys / 'devices/block/mmcblk1' / name)
            target.mkdir(parents=True)
            (sys / f'class/block/{name}').symlink_to(target)
        put(target / 'dev', dev + '\n')
        if part:
            put(sys / f'class/block/{name}/partition', str(part) + '\n')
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
        put(dl / 'droidian' / name, data)
    script = SOURCE.read_text()
    pins = {'BOOT_SHA256': hashlib.sha256(boot).hexdigest(), 'VBOOT_SHA256': hashlib.sha256(vboot).hexdigest(),
            'VENDOR_SHA256': hashlib.sha256(vendor).hexdigest(), 'VENDOR_BYTES': str(len(vendor))}
    import re
    for key, value in pins.items():
        script = re.sub(r'^' + key + r'=.*$', key + '=' + value, script, flags=re.M)
    put(base / 'installer.sh', script)
    bin = base / 'bin'
    put(bin / 'blockdev', '#!/bin/sh\n[ "$SIZE_ERROR" != yes ] || exit 1\nprintf "%s\\n" "${CAPACITY-2048}"\n[ "$SIZE_ERROR" != plausible ]\n', True)
    put(bin / 'getprop', '#!/bin/sh\necho fixture\n', True)
    put(bin / 'dd', '#!/bin/sh\ncase "$*" in *"of=$TARGET"*) [ "$FAIL_RAW" != yes ] || exit 1;; esac\nexec /usr/bin/dd "$@"\n', True)
    put(bin / 'sha256sum', '#!/bin/sh\nif [ $# = 0 ] && [ "$FAIL_READBACK" = yes ]; then cat >/dev/null; exit 1; fi\nexec /usr/bin/sha256sum "$@"\n', True)
    put(bin / 'sync', '#!/bin/sh\nn=$(cat "$SYNCS" 2>/dev/null || echo 0); n=$((n+1)); echo "$n" > "$SYNCS"\n[ "$n" != "$FAIL_SYNC" ]\n', True)
    put(bin / 'df', f'#!/bin/sh\necho "Filesystem 1K-blocks Used Available Use% Mounted"\necho "{blk}/mmcblk0p1 999999 1 999998 1% {bootset}"\n', True)
    env = dict(os.environ, PATH=str(bin) + ':' + os.environ['PATH'], DROIDIAN_TEST_BLK=str(blk),
               DROIDIAN_TEST_SYS=str(sys), DROIDIAN_TEST_DL=str(dl), BOOTSET=str(bootset),
               TARGET=str(blk / 'mmcblk0p10'), SYNCS=str(base / 'sync-count'))
    args = ['dash', str(base / 'installer.sh'), 'test', str(dl / 'droidian/boot.img'),
            str(dl / 'droidian/vendor_boot.img'), str(dl / 'logo.bin'), '9', '10']
    return blk, env, args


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

for capacity in ('2048', '2049'):
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base)
        env['CAPACITY'] = capacity
        result = subprocess.run(args, env=env, capture_output=True, text=True)
        assert result.returncode == 0 and 'Done:' in result.stdout, (result.stdout, result.stderr)
        assert (blk / 'mmcblk0p10').read_bytes() == (base / 'download/droidian/vendor.img').read_bytes()
        assert 'datapart=/dev/mmcblk0p10' in (base / 'menu/db/entries/test.conf').read_text()
print('OS exact and surplus capacity publish verified image and complete menu')

for fault in ('missing_userdata', 'duplicate_device', 'wrong_parent', 'bad_rom', 'damaged_vendor', 'ambiguous_vendor', 'missing_placeholder', 'foreign_lvm', 'same_partition', 'menu_partition', 'locked'):
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        blk, env, args = fixture(base)
        if fault == 'missing_userdata':
            (blk / 'by-name/userdata').unlink()
        elif fault == 'duplicate_device':
            put(base / 'sys/devices/block/mmcblk0/mmcblk0p10/dev', '179:9\n')
        elif fault == 'wrong_parent':
            link = base / 'sys/class/block/mmcblk0p10'
            link.unlink()
            foreign = base / 'sys/devices/block/mmcblk1/mmcblk0p10'
            put(foreign / 'partition', '10\n')
            put(foreign / 'dev', '179:10\n')
            link.symlink_to(foreign)
        elif fault == 'bad_rom':
            args[2] = '../test'
        elif fault == 'damaged_vendor':
            put(base / 'download/droidian/vendor.img', b'damaged')
        elif fault == 'ambiguous_vendor':
            put(base / 'download/vendor.img', b'other')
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
print('OS raw write, readback and activation failures keep entries inactive and preserve former assets')
