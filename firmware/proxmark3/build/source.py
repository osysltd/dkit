"""Export the pinned Proxmark tree and apply its verified patches exactly."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'build'))
from diffs import digest, git, parse, regular, require
from verify import check_export, check_git, check_images, read, series


def prepare(repo, destination, manifest_path):
    manifest = read(manifest_path)
    component = manifest_path.parent
    patches = series(component, manifest)
    check_git(repo, manifest['source'], manifest, patches)
    require(not destination.exists() and not destination.is_symlink(), 'source destination already exists')
    destination.mkdir(mode=0o700)
    archive = destination.parent / (destination.name + '.tar')
    require(not archive.exists() and not archive.is_symlink(), 'source archive already exists')
    subprocess.run(['git', '--no-replace-objects', '--no-lazy-fetch', '-C', str(repo), 'archive',
                    '--format=tar', '--output=' + str(archive), manifest['source']['commit']], check=True)
    with tarfile.open(archive) as source:
        for member in source:
            name = member.name.rstrip('/')
            require(name and not name.startswith('/') and all(part not in ('', '.', '..') for part in name.split('/')),
                    'unsafe source archive path')
            target = destination / name
            require(member.isdir() or member.isfile(), 'non-regular source archive member')
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.extractfile(member) as incoming, target.open('xb') as outgoing:
                    shutil.copyfileobj(incoming, outgoing)
                target.chmod(0o755 if member.mode & 0o111 else 0o644)
    check_export(destination, repo, manifest, component)
    for entry, (_, data) in zip(manifest['patches'], patches):
        for (name, created, hunks), expected in zip(parse(data), entry['files']):
            path = destination / name
            before = None if created else regular(destination, name).read_bytes()
            require((before is None) == created and (before is None or digest(before) == expected['beforeSha256']),
                    'patch preimage differs: ' + name)
            lines = (before or b'').splitlines(keepends=True)
            for start, old, new in reversed(hunks):
                require(lines[start:start + len(old)] == old, 'patch context differs: ' + name)
                lines[start:start + len(old)] = new
            after = b''.join(lines)
            require(digest(after) == expected['afterSha256'], 'patch output differs: ' + name)
            if created:
                require(not path.exists() and not path.is_symlink(), 'created patch path already exists')
                path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(after)
    if patches:
        check_images(destination, manifest, True)
    patch_id = hashlib.sha256(json.dumps(manifest['patches'], sort_keys=True).encode()).hexdigest()
    timestamp = int(git(repo, 'show', '-s', '--format=%ct', manifest['source']['commit']).strip())
    version = 'Iceman/dkit/' + manifest['source']['commit'][:12] + '+' + patch_id[:12]
    date = datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    metadata = {'source': manifest['source'], 'patches': manifest['patches'], 'runtime_version': version,
                'source_date_epoch': timestamp, 'forced_date': date,
                'inputs_sha256': hashlib.sha256(json.dumps({key: manifest.get(key) for key in ('toolchain', 'packages', 'host')},
                                                          sort_keys=True).encode()).hexdigest()}
    (destination.parent / 'source.json').write_text(json.dumps(metadata, indent=2) + '\n')
    return version, date


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--manifest', type=Path, default=Path(__file__).resolve().parents[1] / 'source-manifest.json')
    options = parser.parse_args()
    try:
        print('\n'.join(prepare(options.repository, options.destination, options.manifest)))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit('Proxmark source preparation: ' + str(error))
