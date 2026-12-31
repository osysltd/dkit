"""Exercise the Windows upload script with a disposable checkout and no network."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
PS = shutil.which('powershell.exe') or shutil.which('pwsh')
if not PS:
    raise SystemExit('PowerShell is required for the upload test (powershell.exe on WSL or pwsh).')


def chunk(kind, blocks, data=b''):
    return struct.pack('<2H2I', kind, 0, blocks, 12 + len(data)) + data


def write_zip(path, entries):
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)


def run(expected='', space=None):
    # The function shadows curl.exe in this process only. Count every download.
    original = (repo / 'Prepare-Upload.ps1').read_text(encoding='utf-8')
    if space is not None:
        mocked = re.sub(r'(?ms)^function Get-AvailableBytes\([^\n]*\) \{.*?^\}',
                        'function Get-AvailableBytes([string]$Path) { return ' + str(space) + ' }', original)
        (repo / 'Prepare-Upload.ps1').write_text(mocked, encoding='utf-8')
    script = """
    $ErrorActionPreference = 'Stop'
    if ($PSVersionTable.PSEdition -eq 'Desktop' -and $PSVersionTable.PSVersion.ToString(2) -ne '5.1') {
        throw 'Use Windows PowerShell 5.1'
    }
    function curl.exe {
        $url = $args[-1]
        $out = $args[-2]
        Add-Content -LiteralPath calls -Value $url -Encoding ASCII
        if ($url -like 'https://github.com/*') { $zip = 'a.zip' }
        elseif ($url -like 'https://volla.tech/*') { $zip = 'b.zip' }
        else { throw 'Unexpected download' }
        Copy-Item -LiteralPath $zip -Destination $out
        $global:LASTEXITCODE = 0
    }
    & './repo space/Prepare-Upload.ps1'
    """
    try:
        result = subprocess.run([PS, '-NoProfile', '-NonInteractive', '-Command', script],
                                cwd=temp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    finally:
        (repo / 'Prepare-Upload.ps1').write_text(original, encoding='utf-8')
    log = result.stdout.decode(errors='replace')
    assert (result.returncode != 0) == bool(expected) and expected in log, log
    assert not list(repo.glob('.upload-work-*'))


with tempfile.TemporaryDirectory(prefix='.upload-test-', dir=ROOT) as folder:
    temp = Path(folder)
    repo = temp / 'repo space'
    repo.mkdir()
    git = 'git.exe' if PS.endswith('.exe') and shutil.which('git.exe') else 'git'
    subprocess.run([git, 'init', '-q'], cwd=repo, check=True)
    assert 'Prepare-Upload.ps1' in {p.name for p in ROOT.iterdir()}
    for name in ('.gitignore', 'Prepare-Upload.ps1'):
        shutil.copyfile(ROOT / name, repo / name)
    if os.environ.get('DKIT_TEST_UPLOAD_SOURCE'):
        shutil.copyfile(os.environ['DKIT_TEST_UPLOAD_SOURCE'], repo / 'Prepare-Upload.ps1')
    shutil.copyfile(ROOT / '.gitattributes', repo / '.gitattributes')
    (repo / '.gitmodules').touch()
    installer = repo / 'install-droidian.sh'
    installer.write_bytes(b'old')
    subprocess.run([git, 'add', installer.name, '.gitignore', '.gitattributes'], cwd=repo, check=True)
    script_source = b'changed\n'
    installer.write_bytes(script_source)
    new = Path('tools/new folder/another/[test] ü.txt')
    (repo / new).parent.mkdir(parents=True)
    (repo / new).write_bytes(b'new')
    (repo / 'tools/install.sh').write_bytes(b'tools installer')
    (repo / 'tools/embedded').mkdir()
    subprocess.run([git, 'init', '-q'], cwd=repo / 'tools/embedded', check=True)
    (repo / 'tools/embedded/file').write_bytes(b'nested')
    (repo / 'tools/embedded/.gitignore').write_text('ignored.txt\n')
    (repo / 'tools/embedded/ignored.txt').touch()
    (repo / 'local.txt').touch()
    (repo / new.parent / '.gitattributes').touch()
    (repo / 'x23-backup.tar.gz').write_bytes(b'private')
    (repo / 'tools/backup/0123').mkdir(parents=True)
    (repo / 'tools/backup/0123/backup.tar.gz').write_bytes(b'private')
    (repo / 'tools/unused.IMG').touch()
    (repo / 'boot.img').write_bytes(b'local')
    (repo / '__pycache__').mkdir()
    (repo / '__pycache__/x.pyc').touch()

    images = {name: name.encode() for name in ('userdata.img', 'boot.img', 'vendor_boot.img')}
    write_zip(temp / 'a.zip', {'data/' + name: data for name, data in images.items()} |
              {'flash_all.sh': b'ignored', '../outside': b'unsafe'})
    header = struct.pack('<I4H4I', 0xED26FF3A, 1, 0, 28, 12, 4096, 261, 5, 0)
    sparse = (header + chunk(0xCAC1, 257, b'X' * (257 * 4096)) +
              chunk(0xCAC4, 0, bytes(4)) + chunk(0xCAC2, 1, b'ABCD') +
              chunk(0xCAC3, 1) + chunk(0xCAC1, 2, b'Z' * 8192))
    write_zip(temp / 'b.zip', {'super.img': sparse, 'boot.img': b'ignored'})
    images['vendor.img'] = b'X' * 4096 + b'ABCD' * 1024 + bytes(4096) + b'Z' * 4096

    def guide():
        text = (ROOT / 'README.md').read_text(encoding='utf-8')
        for name, data in (images | {'Droidian ZIP': (temp / 'a.zip').read_bytes(),
                                    'Volla ZIP': (temp / 'b.zip').read_bytes()}).items():
            row = '| `%s` | %d | `%s` |' % (name, len(data), hashlib.sha256(data).hexdigest())
            text, count = re.subn(r'^\| `' + re.escape(name) + r'` .*$', row, text, flags=re.M)
            assert count == 1, name
        (repo / 'README.md').write_text(text, encoding='utf-8')

    guide()
    run('Insufficient destination space', space=0)
    assert not (temp / 'calls').exists(), 'low space must stop before any download'
    run('Cannot determine destination free space', space='$null')
    assert not (temp / 'calls').exists(), 'unknown space must stop before any download'
    run()
    output = repo / '.upload'
    assert not (repo / 'upload').exists()
    assert not (repo / 'droidian').exists()
    archive_path = output / 'dkit.tar.gz'
    assert archive_path.is_file(), 'dkit must ship as a single archive'
    with tarfile.open(archive_path, 'r:gz') as archive:
        members = {member.name: archive.extractfile(member).read() for member in archive if member.isfile()}
    assert members == {new.as_posix(): b'new', 'tools/install.sh': b'tools installer',
                       'tools/embedded/file': b'nested'}, members.keys()
    manifest = output / 'dkit.tar.gz.manifest'
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    fields = re.fullmatch(rb'sha256 ([a-f0-9]{64})\nspace ([1-9][0-9]*)\n', manifest.read_bytes())
    assert fields and fields[1].decode() == digest
    assert int(fields[2]) >= sum(map(len, members.values()))
    assert (output / installer.name).read_bytes() == script_source
    assert installer.read_bytes() == script_source
    assert {p.name for p in output.iterdir()} == {*images, installer.name, archive_path.name, manifest.name}
    for name, data in images.items():
        assert (output / name).read_bytes() == data
    assert (repo / 'boot.img').read_bytes() == b'local'
    assert not list(temp.rglob('outside'))
    subprocess.run([git, 'check-ignore', '-q', '.upload/dkit.tar.gz'], cwd=repo, check=True)
    (output / 'mine').touch()
    (repo / new).unlink()
    run()
    assert len((temp / 'calls').read_text().splitlines()) == 4
    with tarfile.open(archive_path, 'r:gz') as archive:
        assert new.as_posix() not in archive.getnames()
    assert not (output / 'mine').exists()
    assert len(list(repo.glob('.upload-previous-*/mine'))) == 1
    (temp / 'b.zip').write_bytes(b'bad')
    run('Wrong size')
    write_zip(temp / 'b.zip', {'super.img': b'bad!' + sparse[4:]})
    guide()
    run('Invalid Android sparse header')
    write_zip(temp / 'b.zip', {'super.img': sparse[:-6000]})
    guide()
    run('Truncated raw chunk')
    write_zip(temp / 'b.zip', {'super.img': sparse.replace(b'ABCD', b'WXYZ')})
    guide()
    run('SHA-256 mismatch')
    assert (output / 'vendor.img').read_bytes() == images['vendor.img']
print('Upload layout, fresh downloads, sparse extraction, checksums and recovery passed')
