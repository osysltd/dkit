"""Proxmark export provenance and client-only publication use inert build tools."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('pm3_source', ROOT / 'firmware/proxmark3/build/source.py')
source = importlib.util.module_from_spec(spec)
spec.loader.exec_module(source)


class Export(unittest.TestCase):
    def test_replacement_ref_cannot_change_pinned_source_timestamp(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / 'git'
            repo.mkdir()
            env = {**os.environ, 'GIT_AUTHOR_NAME': 'Fixture', 'GIT_COMMITTER_NAME': 'Fixture',
                   'GIT_AUTHOR_EMAIL': 'fixture@example.invalid', 'GIT_COMMITTER_EMAIL': 'fixture@example.invalid',
                   'GIT_AUTHOR_DATE': '2001-09-09T01:46:40+0000', 'GIT_COMMITTER_DATE': '2001-09-09T01:46:40+0000'}
            def git(*args, environment=env, data=None):
                return subprocess.check_output(['git', '-C', str(repo), *args], input=data,
                                               env=environment, stderr=subprocess.DEVNULL).decode().strip()
            git('init', '-q')
            (repo / 'file.c').write_text('original\n')
            git('add', '.')
            git('commit', '-qm', 'original')
            commit, tree = git('rev-parse', 'HEAD'), git('rev-parse', 'HEAD^{tree}')
            replacement = git('commit-tree', tree, data=b'replacement\n', environment={**env,
                              'GIT_AUTHOR_DATE': '2030-01-01T00:00:00+0000',
                              'GIT_COMMITTER_DATE': '2030-01-01T00:00:00+0000'})
            git('replace', commit, replacement)
            self.assertNotEqual(git('show', '-s', '--format=%ct', commit), '1000000000')
            component = root / 'component'
            component.mkdir()
            manifest = component / 'source-manifest.json'
            manifest.write_text(json.dumps({'source': {'repository': 'https://example.invalid/fixture',
                                'commit': commit, 'tree': tree}, 'patches': []}))
            _, date = source.prepare(repo, root / 'export', manifest)
            metadata = json.loads((root / 'source.json').read_text())
            self.assertEqual(metadata['source_date_epoch'], 1000000000)
            self.assertEqual(date, '2001-09-09 01:46:40')

    def test_exact_export_does_not_create_git_worktree_and_rejects_reuse(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / 'git'
            repo.mkdir()
            def git(*args):
                return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.DEVNULL).decode().strip()
            git('init', '-q')
            (repo / 'file.c').write_text('original\n')
            git('add', '.')
            git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'fixture')
            component = root / 'component'
            component.mkdir()
            manifest = component / 'source-manifest.json'
            manifest.write_text(json.dumps({'source': {'repository': 'https://example.invalid/fixture',
                'commit': git('rev-parse', 'HEAD'), 'tree': git('rev-parse', 'HEAD^{tree}')}, 'patches': []}))
            before = git('worktree', 'list', '--porcelain')
            version, date = source.prepare(repo, root / 'export', manifest)
            self.assertEqual((root / 'export/file.c').read_text(), 'original\n')
            self.assertFalse((root / 'export/.git').exists())
            self.assertEqual(before, git('worktree', 'list', '--porcelain'))
            self.assertIn(git('rev-parse', 'HEAD')[:12], version)
            self.assertRegex(date, r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$')
            with self.assertRaisesRegex(ValueError, 'already exists'):
                source.prepare(repo, root / 'export', manifest)


class ClientOnly(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.component = self.root / 'firmware/proxmark3'
        build = self.component / 'build'
        build.mkdir(parents=True)
        shutil.copyfile(ROOT / 'firmware/proxmark3/build/build.sh', build / 'build.sh')
        (build / 'inputs.py').write_text('print("fixture toolchain")\n')
        (build / 'source.py').write_text('''import json,pathlib,sys
p=pathlib.Path(sys.argv[2]);p.mkdir()
for name in ['cmdscripts','lualibs','luascripts','resources','dictionaries']:
 (p/'client'/name).mkdir(parents=True)
(p/'client/resources/test').write_text('resource')
(p/'client/resources/capk.txt').write_text('root keys')
(p/'client/dictionaries/mfc_default_keys.dic').write_text('keys')
(p.parent/'source.json').write_text(json.dumps({'source':{'commit':'fixture'},'source_date_epoch':1234567890}))
print('Iceman/dkit/fixture')
print('2026-01-01 00:00:00')
''')
        (self.root / 'build').mkdir()
        (self.root / 'build/verify.py').write_text('print("verified fixture")\n')
        self.work = self.root / 'work'
        (self.work / 'src').mkdir(parents=True)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.script('git', '''case "$*" in *worktree*) exit 95;; *--format=%ct*) echo 1;; esac
exit 0
''')
        self.script('make', '''case "$*" in *bootrom*|*fullimage*)
 echo "$*" >> "$PM3_BUILD_ROOT/firmware-options"
 [ "${FAIL_FIRMWARE:-0}" = 0 ] || exit 96
 mkdir -p "$2/armsrc/obj" "$2/bootrom/obj"
 printf 'new firmware' > "$2/armsrc/obj/fullimage.elf"
 printf 'new bootloader' > "$2/bootrom/obj/bootrom.elf"
 exit 0;;
esac
[ "${FAIL_BUILD:-0}" = 0 ] || exit 97
printf 'synthetic client' > "$2/client/proxmark3"
''')
        strip = self.work / 'tc/prepared/root/usr/bin'
        strip.mkdir(parents=True)
        path = strip / 'aarch64-linux-gnu-strip'
        path.write_text('#!/bin/sh\ncp "$3" "$2"\n')
        path.chmod(0o755)
        self.output = self.root / 'output'
        self.output.mkdir()
        self.firmware = {'fullimage.elf': b'original firmware', 'bootrom.elf': b'original bootloader'}
        for name, value in self.firmware.items():
            (self.output / name).write_bytes(value)

    def script(self, name, data):
        path = self.bin / name
        path.write_text('#!/bin/sh\n' + data)
        path.chmod(0o755)

    def run_build(self, failure=False, client_only=True, firmware_failure=False):
        return subprocess.run(['bash', str(self.component / 'build/build.sh'), '--offline',
                               *(['--client-only'] if client_only else []),
                               '--output', str(self.output)], text=True, capture_output=True, timeout=30,
                              env={**os.environ, 'PATH': str(self.bin) + ':' + os.environ['PATH'],
                                   'PM3_BUILD_ROOT': str(self.work), 'FAIL_BUILD': '1' if failure else '0',
                                   'FAIL_FIRMWARE': '1' if firmware_failure else '0'})

    def test_client_only_preserves_firmware_and_creates_provenance(self):
        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for name, value in self.firmware.items():
            self.assertEqual((self.output / name).read_bytes(), value)
        self.assertFalse(any(self.work.glob('build.*/firmware')))
        self.assertFalse((self.work / 'firmware-options').exists())
        self.assertTrue((self.output / 'proxmark3-arm64.tar.xz').is_file())
        import tarfile
        with tarfile.open(self.output / 'proxmark3-arm64.tar.xz') as archive:
            value = json.load(archive.extractfile('share/proxmark3/dkit-build.json'))
            self.assertTrue(all(item.mtime == 1234567890 for item in archive.getmembers()))
            names = archive.getnames()
        self.assertIn('share/proxmark3/resources/test', names)
        self.assertFalse([name for name in names if 'dictionaries' in name or name.endswith('capk.txt')])
        self.assertEqual(value['source']['commit'], 'fixture')
        self.assertIn('SKIPQT=1', value['client_options'])

    def test_failed_build_preserves_previous_client(self):
        artifact = self.output / 'proxmark3-arm64.tar.xz'
        artifact.write_bytes(b'previous client')
        result = self.run_build(True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(artifact.read_bytes(), b'previous client')
        for name, value in self.firmware.items():
            self.assertEqual((self.output / name).read_bytes(), value)

    def test_firmware_uses_the_chosen_platform_and_standalone_mode(self):
        result = self.run_build(client_only=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        options = (self.work / 'firmware-options').read_text().split()
        for option in ('PLATFORM=PM3GENERIC', 'STANDALONE=HF_UNISNIFF', 'bootrom', 'fullimage'):
            self.assertIn(option, options)
        self.assertEqual((self.output / 'fullimage.elf').read_bytes(), b'new firmware')
        self.assertEqual((self.output / 'bootrom.elf').read_bytes(), b'new bootloader')

    def test_failed_firmware_preserves_every_previous_file(self):
        artifact = self.output / 'proxmark3-arm64.tar.xz'
        artifact.write_bytes(b'previous client')
        result = self.run_build(client_only=False, firmware_failure=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(artifact.read_bytes(), b'previous client')
        for name, value in self.firmware.items():
            self.assertEqual((self.output / name).read_bytes(), value)


if __name__ == '__main__':
    unittest.main()
