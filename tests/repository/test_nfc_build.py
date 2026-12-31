"""NFC host build ownership and package publication use isolated synthetic files."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / 'system/nfc/build/build.sh').read_text()
SHIPPED = 'libnfcdef libncicore nfcd nfcd-tools libnciplugin nfcd-binder-plugin'.split()


class NfcBuild(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.here = self.root / 'component'
        self.output = self.here / 'packages'
        self.output.mkdir(parents=True)
        self.work = self.root / 'work'
        self.work.mkdir()
        (self.work / 'complete').touch()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.old = {name + '_old_arm64.deb': b'old-' + name.encode() for name in SHIPPED}
        self.old['notes.txt'] = b'preserved non-package file'
        for name, data in self.old.items():
            (self.output / name).write_bytes(data)
        for name in SHIPPED:
            (self.work / (name + '_new_arm64.deb')).write_bytes(b'new-' + name.encode())
        self.env = {**os.environ, 'HERE': str(self.here), 'W': str(self.work),
                    'SHIP': ' '.join(SHIPPED), 'PATH': str(self.bin) + ':' + os.environ['PATH']}
        self.update = SOURCE.split('\nupdate() ', 1)[1].split('\ntests() ', 1)[0]
        self.script = 'set -euo pipefail\nupdate() ' + self.update + '\nupdate\n'

    def run_update(self):
        return subprocess.run(['bash', '-c', self.script], env=self.env,
                              capture_output=True, text=True, timeout=10)

    def contents(self):
        return {p.name: p.read_bytes() for p in self.output.iterdir()}

    def stub(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/bash\n' + body + '\n')
        path.chmod(0o700)

    def lock_script(self):
        # Skip only host/chroot prerequisites; exercise the actual ownership block.
        lock = SOURCE.split('run chroot.sh first', 1)[1].split('\n', 1)[1].split('\nverified()', 1)[0]
        return 'B="$1"; shift\n' + lock

    def test_missing_and_duplicate_inputs_preserve_originals(self):
        missing = self.work / (SHIPPED[-1] + '_new_arm64.deb')
        missing.unlink()
        self.assertNotEqual(self.run_update().returncode, 0)
        self.assertEqual(self.contents(), self.old)
        missing.write_bytes(b'new')
        (self.work / (SHIPPED[-1] + '_duplicate_arm64.deb')).write_bytes(b'duplicate')
        self.assertNotEqual(self.run_update().returncode, 0)
        self.assertEqual(self.contents(), self.old)

    def test_copy_failure_preserves_originals(self):
        self.stub('cp', 'printf partial > "${@: -1}"; exit 7')
        self.assertNotEqual(self.run_update().returncode, 0)
        self.assertEqual(self.contents(), self.old)
        self.assertFalse(list(self.here.glob('.packages-new.*')))

    def test_selected_package_copy_failure_preserves_originals(self):
        for package in (SHIPPED[0], SHIPPED[-1]):
            with self.subTest(package=package):
                self.stub('cp', 'case "$1" in */%s_new_arm64.deb) exit 7;; esac\nexec /bin/cp "$@"' % package)
                self.assertNotEqual(self.run_update().returncode, 0)
                self.assertEqual(self.contents(), self.old)
                self.assertFalse(list(self.here.glob('.packages-*')))

    def test_publish_failure_restores_originals(self):
        self.stub('mv', 'case "$1" in */.packages-new.*) exit 7;; esac\nexec /bin/mv "$@"')
        self.assertNotEqual(self.run_update().returncode, 0)
        self.assertEqual(self.contents(), self.old)
        self.assertFalse((self.here / '.packages-before').exists())

    def test_failed_restore_retains_originals_and_blocks_retry(self):
        self.stub('mv', 'case "$1" in */.packages-new.*|*/.packages-before) exit 7;; esac\nexec /bin/mv "$@"')
        result = self.run_update()
        self.assertNotEqual(result.returncode, 0)
        backup = self.here / '.packages-before'
        self.assertTrue(backup.is_dir(), result.stdout + result.stderr)
        self.assertEqual({p.name: p.read_bytes() for p in backup.iterdir()}, self.old)
        self.assertIn(str(backup), result.stderr)
        (self.bin / 'mv').unlink()
        self.assertNotEqual(self.run_update().returncode, 0)
        self.assertEqual({p.name: p.read_bytes() for p in backup.iterdir()}, self.old)

    def test_success_replaces_complete_set_and_preserves_other_files(self):
        result = self.run_update()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        expected = {name + '_new_arm64.deb': b'new-' + name.encode() for name in SHIPPED}
        expected['notes.txt'] = self.old['notes.txt']
        self.assertEqual(self.contents(), expected)
        self.assertFalse(list(self.here.glob('.packages-*')))

    def test_interruption_restores_originals(self):
        self.stub('mv', 'case "$1" in */.packages-new.*) kill -TERM "$PPID"; exit 130;; esac\nexec /bin/mv "$@"')
        self.assertNotEqual(self.run_update().returncode, 0)
        self.assertEqual(self.contents(), self.old)
        self.assertFalse(list(self.here.glob('.packages-*')))

    def test_interruption_after_publication_retains_both_sets_for_review(self):
        self.stub('mv', '/bin/mv "$@" || exit $?\ncase "$1" in */.packages-new.*) exit 7;; esac')
        result = self.run_update()
        self.assertNotEqual(result.returncode, 0)
        backup = self.here / '.packages-before'
        self.assertEqual({p.name: p.read_bytes() for p in backup.iterdir()}, self.old)
        self.assertIn(str(backup), result.stderr)
        published = self.contents()
        self.assertIn(SHIPPED[0] + '_new_arm64.deb', published)
        (self.bin / 'mv').unlink()
        self.assertNotEqual(self.run_update().returncode, 0)
        self.assertEqual(self.contents(), published)

    def test_modes_hold_exclusive_workspace_ownership(self):
        lock = self.lock_script()
        for first, second in (('test', 'test'), ('check', 'check'), ('test', 'check')):
            with self.subTest(first=first, second=second):
                process = subprocess.Popen(['bash', '-c', lock + '\necho ready; read -r done',
                                            'fixture', str(self.root), first],
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True)
                try:
                    self.assertEqual(process.stdout.readline().strip(), 'ready')
                    contender = subprocess.run(['bash', '-c', lock, 'fixture', str(self.root), second],
                                               capture_output=True, text=True, timeout=5)
                    self.assertNotEqual(contender.returncode, 0, 'concurrent mode acquired workspace')
                    self.assertIn('another build is running', contender.stderr)
                finally:
                    process.communicate('done\n', timeout=5)
        self.assertEqual(subprocess.run(['bash', '-c', lock, 'fixture', str(self.root), 'test'],
                                        capture_output=True, timeout=5).returncode, 0)

    def test_linked_lock_is_rejected_without_truncating_target(self):
        target = self.root / 'unrelated'
        target.write_bytes(b'preserve')
        (self.root / 'build.lock').symlink_to(target)
        result = subprocess.run(['bash', '-c', self.lock_script(), 'fixture', str(self.root), 'test'],
                                capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(target.read_bytes(), b'preserve')


if __name__ == '__main__':
    unittest.main()
