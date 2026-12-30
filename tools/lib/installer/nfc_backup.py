"""Bounded inventory of the original NFC packages and pre-existing holds."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

PACKAGES = {'libglibutil', 'libnfcdef', 'libncicore', 'libnciplugin',
            'nfcd', 'nfcd-tools', 'nfcd-binder-plugin'}
INVENTORY = 'inventory.json'


def owned(path, directory=False):
    info = path.lstat()
    if (info.st_uid != os.getuid() or info.st_mode & 0o022 or
            not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise ValueError('backup paths must be owned and not writable by other users')
    return info


def item(path, limit):
    info = owned(path)
    if info.st_size > limit:
        raise ValueError('backup file exceeds its limit')
    digest = hashlib.sha256()
    total = 0
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            total += len(block)
            if total > limit:
                raise ValueError('backup file grew beyond its limit')
            digest.update(block)
    if total != info.st_size:
        raise ValueError('backup file changed while being checked')
    return {'file': path.name, 'bytes': info.st_size, 'sha256': digest.hexdigest()}


def snapshot(folder):
    owned(folder, directory=True)
    files = sorted(folder.iterdir())
    if len(files) > len(PACKAGES) + 2:
        raise ValueError('too many files in the original backup')
    held = folder / 'held'
    holds = item(held, 4096)
    with held.open('rb') as stream:
        values = stream.read(4097).decode().splitlines()
    if len(set(values)) != len(values) or any(value not in PACKAGES - {'libglibutil'} for value in values):
        raise ValueError('invalid original hold list')
    packages, names = [], set()
    for path in files:
        if path.name in ('held', INVENTORY):
            continue
        if path.suffix != '.deb':
            raise ValueError('unexpected file in the original backup')
        entry = item(path, 64 * 1024 * 1024)
        output = subprocess.check_output(['dpkg-deb', '-f', str(path), 'Package', 'Version', 'Architecture'], text=True)
        lines = output.splitlines()
        metadata = dict(line.split(': ', 1) for line in lines)
        if (len(lines) != 3 or set(metadata) != {'Package', 'Version', 'Architecture'} or
                metadata['Package'] not in PACKAGES or metadata['Package'] in names or
                metadata['Architecture'] != 'arm64' or not metadata['Version'] or
                len(metadata['Version']) > 200 or '+x23.' in metadata['Version']):
            raise ValueError('invalid or duplicate original package identity')
        names.add(metadata['Package'])
        entry.update(name=metadata['Package'], version=metadata['Version'], architecture='arm64')
        packages.append(entry)
    if 'nfcd' not in names:
        raise ValueError('the original nfcd package is missing')
    return {'format': 'dkit-nfc-package-backup', 'schema_version': 1,
            'packages': packages, 'held': holds}


def main(mode, folder):
    path = folder / INVENTORY
    if mode == 'create':
        value = snapshot(folder)
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o644)
        with os.fdopen(descriptor, 'w') as stream:
            json.dump(value, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
    elif mode == 'verify':
        if owned(path).st_size > 32768:
            raise ValueError('backup inventory exceeds its limit')
        with path.open('rb') as stream:
            expected = json.loads(stream.read(32769))
        if expected != snapshot(folder):
            raise ValueError('the original package set, bytes or holds changed')
    else:
        raise ValueError('unknown backup operation')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3:
            raise ValueError('use create or verify and the backup folder')
        main(sys.argv[1], Path(sys.argv[2]))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit('NFC backup invalid: ' + str(error))
