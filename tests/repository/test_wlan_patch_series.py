"""The MT6789 build consumes every verified patch before invoking a compiler."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SUBDIR = 'drivers/misc/mediatek/connectivity/wlan/core/gen4m'
OLD, MID, FINAL = b'one\ntwo\n', b'one\nthree\n', b'one\nfour\n'
FIRST = b'--- a/file.c\n+++ b/file.c\n@@ -1,2 +1,2 @@\n one\n-two\n+three\n'
SECOND = (b'--- a/file.c\n+++ b/file.c\n@@ -2 +2 @@\n-three\n+four\n'
          b'--- a/second.c\n+++ b/second.c\n@@ -1 +1 @@\n-old\n+new\n')


def sha(data):
    return hashlib.sha256(data).hexdigest()


class PatchSeries(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.work = self.root / 'work'
        self.repo = self.work / 'kern'
        self.driver = self.root / 'drivers/wlan_mt6789'
        self.scripts = self.driver / 'build'
        self.scripts.mkdir(parents=True)
        for name in ('03-patch.sh', '04-build.sh', 'tree.sh'):
            shutil.copyfile(ROOT / 'drivers/wlan_mt6789/build' / name, self.scripts / name)
        (self.driver / 'patches').mkdir()
        (self.root / 'build').mkdir()
        (self.root / 'firmware').mkdir()
        for name in ('verify.py', 'diffs.py'):
            shutil.copyfile(ROOT / 'build' / name, self.root / 'build' / name)
        self.g = self.work / 'k' / SUBDIR
        self.s = self.work / 'src' / SUBDIR
        for folder in (self.g, self.s, self.repo / SUBDIR):
            folder.mkdir(parents=True)
            (folder / 'file.c').write_bytes(OLD)
            (folder / 'second.c').write_bytes(b'old\n')
            (folder / 'untouched.c').write_bytes(b'preserve\n')
        env = dict(os.environ, GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.invalid',
                   GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.invalid')
        for args in (('init', '-q'), ('add', '.'), ('commit', '-qm', 'fixture')):
            subprocess.run(['git', '-C', str(self.repo), *args], env=env, check=True, capture_output=True)
        def revision(value):
            return subprocess.check_output(['git', '-C', str(self.repo), 'rev-parse', value], text=True).strip()
        source = {'repository': 'https://example.invalid/kernel', 'commit': revision('HEAD'),
                  'tree': revision('HEAD^{tree}')}
        self.manifest = {'source': 'kernel', 'toolchain': 'drivers/toolchain/source-manifest.json',
                         'subdir': SUBDIR, 'subtree': revision('HEAD:' + SUBDIR), 'patches': [
            {'path': 'patches/monitor.patch', 'bytes': len(FIRST), 'sha256': sha(FIRST), 'files': [
                {'path': 'file.c', 'beforeSha256': sha(OLD), 'afterSha256': sha(MID)}]},
            {'path': 'patches/sae.patch', 'bytes': len(SECOND), 'sha256': sha(SECOND), 'files': [
                {'path': 'file.c', 'beforeSha256': sha(MID), 'afterSha256': sha(FINAL)},
                {'path': 'second.c', 'beforeSha256': sha(b'old\n'), 'afterSha256': sha(b'new\n')}]}]}
        (self.driver / 'patches/monitor.patch').write_bytes(FIRST)
        (self.driver / 'patches/sae.patch').write_bytes(SECOND)
        self.save_manifest()
        toolchain = self.root / 'drivers/toolchain'
        toolchain.mkdir()
        packages = [{'path': name + '.deb', 'bytes': 1, 'sha256': sha(b'x'), 'version': '1',
                     'url': 'https://releases.droidian.org/snapshots/next/pool/' + name + '_1.deb'}
                    for name in ('clang-test', 'linux-headers-test-kernel')]
        (toolchain / 'source-manifest.json').write_text(json.dumps(
            {'source': source, 'release': 'test-kernel', 'packages': packages}))
        (toolchain / 'kernel.sh').write_text(
            '. "%s/drivers/toolchain/kernel.sh"\nexport PATH="$HOST_PATH"\nW="%s"\nRELEASE=test-kernel\nCOMMIT=%s\nSOURCE=%s\nCLANG=clang-test\n'
            'VERIFY="%s/build/verify.py"\nverify_inputs() { python3 -B "$VERIFY" "$@"; }\n' %
            (ROOT, self.work, source['commit'], source['repository'], self.root))
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.env = dict(os.environ, PATH=str(self.bin) + ':' + os.environ['PATH'])
        (self.work / 'out').mkdir()
        (self.work / 'out/check.ko').write_bytes(b'previous valid output')
        self.command('make', 'printf invoked > "%s"; exit 7' % (self.work / 'make-called'))
        self.command('modinfo', 'exit 0')

    def command(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(0o755)

    def save_manifest(self):
        (self.driver / 'source-manifest.json').write_text(json.dumps(self.manifest))

    def run_script(self, name='03-patch.sh', *args):
        return subprocess.run(['bash', str(self.scripts / name), *map(str, args)],
                              env=self.env, capture_output=True, text=True, timeout=15)

    def assert_final(self):
        self.assertEqual((self.g / 'file.c').read_bytes(), FINAL)
        self.assertEqual((self.g / 'second.c').read_bytes(), b'new\n')
        self.assertEqual((self.g / 'untouched.c').read_bytes(), b'preserve\n')

    def test_explicit_target_applies_two_ordered_patches(self):
        result = self.run_script('03-patch.sh', self.g)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_final()

    def test_normal_mode_resets_union_from_pristine_source(self):
        (self.g / 'file.c').write_bytes(b'old experiment\n')
        (self.g / 'second.c').write_bytes(b'other experiment\n')
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_final()

    def test_invalid_second_patch_changes_no_target(self):
        invalid = SECOND.replace(b'-three\n', b'-absent\n')
        (self.driver / 'patches/sae.patch').write_bytes(invalid)
        self.manifest['patches'][1].update(bytes=len(invalid), sha256=sha(invalid))
        self.save_manifest()
        result = self.run_script('03-patch.sh', self.g)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.g / 'file.c').read_bytes(), OLD)
        self.assertEqual((self.g / 'second.c').read_bytes(), b'old\n')

    def test_reversed_order_is_rejected(self):
        self.manifest['patches'].reverse()
        self.save_manifest()
        self.assertNotEqual(self.run_script('03-patch.sh', self.g).returncode, 0)
        self.assertEqual((self.g / 'file.c').read_bytes(), OLD)

    def test_offset_context_is_rejected_even_without_git_cache(self):
        shutil.rmtree(self.repo)
        shifted = FIRST.replace(b'@@ -1,2 +1,2 @@', b'@@ -2,2 +2,2 @@')
        (self.driver / 'patches/monitor.patch').write_bytes(shifted)
        self.manifest['patches'][0].update(bytes=len(shifted), sha256=sha(shifted))
        self.save_manifest()
        self.assertNotEqual(self.run_script('03-patch.sh', self.g).returncode, 0)
        self.assertEqual((self.g / 'file.c').read_bytes(), OLD)

    def test_already_applied_explicit_target_is_rejected(self):
        (self.g / 'file.c').write_bytes(FINAL)
        (self.g / 'second.c').write_bytes(b'new\n')
        self.assertNotEqual(self.run_script('03-patch.sh', self.g).returncode, 0)
        self.assert_final()

    def test_build_rejects_partial_tree_before_make(self):
        (self.g / 'file.c').write_bytes(MID)
        result = self.run_script('04-build.sh', 'check')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.work / 'make-called').exists(), 'unverified source reached compiler')
        self.assertEqual((self.work / 'out/check.ko').read_bytes(), b'previous valid output')

    def test_failed_compiler_preserves_last_valid_output(self):
        self.assertEqual(self.run_script().returncode, 0)
        result = self.run_script('04-build.sh', 'check')
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.work / 'make-called').exists())
        self.assertEqual((self.work / 'out/check.ko').read_bytes(), b'previous valid output')

    def test_stock_mode_accepts_only_verified_pristine_source(self):
        result = self.run_script('04-build.sh', 'stock')
        self.assertNotEqual(result.returncode, 0)  # inert compiler deliberately fails
        self.assertTrue((self.work / 'make-called').exists())
        (self.work / 'make-called').unlink()
        (self.g / 'file.c').write_bytes(MID)
        self.assertNotEqual(self.run_script('04-build.sh', 'stock').returncode, 0)
        self.assertFalse((self.work / 'make-called').exists())

    def test_missing_git_cache_blocks_normal_build_and_normal_reset(self):
        shutil.rmtree(self.repo)
        self.assertNotEqual(self.run_script().returncode, 0)
        self.assertNotEqual(self.run_script('04-build.sh', 'check').returncode, 0)
        self.assertFalse((self.work / 'make-called').exists())
        self.assertEqual((self.g / 'file.c').read_bytes(), OLD)

    def test_explicit_target_without_git_still_checks_exact_series(self):
        shutil.rmtree(self.repo)
        result = self.run_script('03-patch.sh', self.g)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_final()

    def test_linked_second_destination_blocks_all_changes(self):
        (self.g / 'second.c').unlink()
        (self.g / 'second.c').symlink_to(self.s / 'second.c')
        self.assertNotEqual(self.run_script().returncode, 0)
        self.assertEqual((self.g / 'file.c').read_bytes(), OLD)
        self.assertEqual((self.s / 'second.c').read_bytes(), b'old\n')

    def test_new_compiler_output_is_published_only_after_inspection(self):
        self.assertEqual(self.run_script().returncode, 0)
        self.command('make', 'printf fresh > "%s"' % (self.g / 'wlan_drv_gen4m_6789.ko'))
        self.command('modinfo', 'exit 9')
        self.assertNotEqual(self.run_script('04-build.sh', 'check').returncode, 0)
        self.assertEqual((self.work / 'out/check.ko').read_bytes(), b'previous valid output')
        self.command('modinfo', 'exit 0')
        result = self.run_script('04-build.sh', 'check')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.work / 'out/check.ko').read_bytes(), b'fresh')


if __name__ == '__main__':
    unittest.main()
