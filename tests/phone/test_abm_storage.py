"""Exercise ABM backup and restore with unmounted regular-file ext4 fixtures."""

import gzip
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools/apps/phone'))
import doctor as abm


def build(path, work, kernel, initrd=b'fixture initramfs'):
    source = work / 'files'
    (source / 'db/entries').mkdir(parents=True, exist_ok=True)
    (source / 'rom0').mkdir(exist_ok=True)
    (source / 'db/entries/rom0.conf').write_text('title Droidian\nlinux rom0/zImage\ninitrd rom0/initrd\n')
    (source / 'rom0/zImage').write_bytes(kernel)
    (source / 'rom0/initrd').write_bytes(initrd)
    with path.open('wb') as stream:
        stream.truncate(16 * abm.CHUNK)
    subprocess.run(['mke2fs', '-q', '-F', '-t', 'ext4', '-d', source, path], check=True)


def must_fail(exception, action):
    try:
        action()
    except exception:
        return
    raise AssertionError(f'Expected {exception.__name__}')


with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    good = root / 'good.img'
    damaged = root / 'damaged.img'
    updated = root / 'updated.img'
    saved = root / 'backup.tar.gz'
    stage = root / 'stage'
    stage.mkdir()
    image = gzip.compress(b'fixture kernel', mtime=0)
    broken_image = image[:-8] + bytes(8)
    kernel = hashlib.sha256(image).hexdigest()
    target = 'fixture-phone-and-card'
    build(good, root, image)
    build(damaged, root, gzip.compress(b'different working kernel', mtime=0))
    build(updated, root, image, b'new generation initramfs')
    size = good.stat().st_size

    with good.open('rb') as disk:
        abm.check(disk, saved, target, size, kernel)
        abm.backup(disk, saved, target, size, kernel, stage)
        assert abm.saved_metadata(saved, target, size)['generation'] == abm.generation(disk.fileno())
    (stage / 'partition.img').unlink()
    baseline = saved.read_bytes()
    assert abm.verify_archive(saved, target, size)['sha256'] == hashlib.sha256(good.read_bytes()).hexdigest()
    must_fail(abm.Fault, lambda: abm.verify_archive(saved, 'other-card', size))

    with updated.open('r+b') as disk:
        must_fail(abm.Unavailable, lambda: abm.restore(disk, saved, target, size, kernel, stage, lambda: True))
    (stage / 'restore.img').unlink()
    assert saved.read_bytes() == baseline

    damaged_bytes = damaged.read_bytes()
    with damaged.open('r+b') as disk:
        must_fail(abm.Fault, lambda: abm.check(disk, saved, target, size, kernel))
        # A readable but unknown kernel on healthy ext4 may be a newer installation.
        must_fail(abm.Unavailable, lambda: abm.restore(disk, saved, target, size, kernel, stage, lambda: True))
    (stage / 'restore.img').unlink()
    assert damaged.read_bytes() == damaged_bytes

    build(damaged, root, broken_image)
    before = damaged.read_bytes()
    with damaged.open('r+b') as disk:
        must_fail(abm.Unavailable, lambda: abm.restore(disk, saved, target, size, kernel, stage, lambda: False))
    (stage / 'restore.img').unlink()
    assert damaged.read_bytes() == before and not (root / 'before-restore.tar.gz').exists()

    stalled = root / 'interrupted.img'
    stalled.write_bytes(before)
    with stalled.open('r+b') as disk:
        transfer = abm.transfer

        def partial_write(source, length, target=None):
            if target is disk:
                disk.write(source.read(4096))
                raise OSError('fixture write interrupted')
            return transfer(source, length, target)

        with patch.object(abm, 'transfer', partial_write):
            must_fail(OSError, lambda: abm.restore(disk, saved, target, size, kernel, stage, lambda: True))
        recovery = root / 'before-restore.tar.gz'
        assert abm.verify_archive(recovery, target, size)['sha256'] == hashlib.sha256(before).hexdigest()
        for file in stage.iterdir():
            file.unlink()
        must_fail(abm.Unavailable, lambda: abm.restore(disk, saved, target, size, kernel, stage, lambda: True))
        for file in stage.iterdir():
            file.unlink()
        recovery.unlink()

    with damaged.open('r+b') as disk:
        abm.restore(disk, saved, target, size, kernel, stage, lambda: True)
    assert damaged.read_bytes() == good.read_bytes()
    assert not (root / 'before-restore.tar.gz').exists()
    with updated.open('rb') as disk:
        abm.backup(disk, saved, target, size, kernel, stage)
        assert abm.saved_metadata(saved, target, size)['generation'] == abm.generation(disk.fileno())
    assert list(root.glob('backup*')) == [saved] and saved.read_bytes() != baseline

    broken = root / 'broken.tar.gz'
    broken.write_bytes(saved.read_bytes()[:-8])
    broken.chmod(0o600)
    must_fail(EOFError, lambda: abm.verify_archive(broken, target, size))

print('ABM checks, replacement, generation protection, cancellation and verified restore passed')
